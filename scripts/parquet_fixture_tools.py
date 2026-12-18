"""Fixture-only inspection and canonical references, not the Vinyl reader."""
import json
import operator
import struct

import pyarrow as pa
import pyarrow.parquet as pq

PYARROW_VERSION = '26.0.1'
if pa.__version__ != PYARROW_VERSION:
    raise RuntimeError(f'expected pyarrow {PYARROW_VERSION}, got {pa.__version__}')


class PageHeader:
    """Read only the compact-protocol field types used by our V1 page headers.

    Fail on unsupported shapes. Input is bounded to one column chunk; this is a
    fixture assertion utility, not a general or untrusted-input Thrift parser.
    """
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, n):
        if n < 0 or n > len(self.data) - self.pos:
            raise ValueError('truncated page header/body')
        result = self.data[self.pos:self.pos + n]
        self.pos += n
        return result

    def varint(self):
        value = 0
        for shift in range(0, 70, 7):
            byte = self.take(1)[0]
            value |= (byte & 127) << shift
            if byte < 128:
                return value
        raise ValueError('overlong compact integer')

    def integer(self):
        value = self.varint()
        return (value >> 1) ^ -(value & 1)

    def fields(self, depth=0):
        if depth > 8:
            raise ValueError('page header nesting limit')
        result = {}
        previous = 0
        while True:
            byte = self.take(1)[0]
            if byte == 0:
                return result
            kind = byte & 15
            field = previous + (byte >> 4) if byte >> 4 else self.integer()
            if field <= 0 or field in result:
                raise ValueError('invalid page header field')
            if kind in (1, 2):
                value = kind == 1
            elif kind == 3:
                value = self.take(1)[0]
            elif kind in (4, 5, 6):
                value = self.integer()
            elif kind == 7:
                value = self.take(8)
            elif kind == 8:
                value = self.take(self.varint())
            elif kind == 12:
                value = self.fields(depth + 1)
            else:
                raise ValueError(f'unsupported fixture header type {kind}')
            result[field] = value
            previous = field


def hybrid_levels(data, n, width):
    """The first `n` values of an RLE/bit-packed hybrid stream of `width`-bit values. A plain
    reading of the Parquet spec, written for the fixtures; it shares no code with Vinyl."""
    out = []
    pos = 0
    while len(out) < n:
        header = 0
        shift = 0
        while True:
            if pos >= len(data):
                raise ValueError('levels end inside a run header')
            byte = data[pos]
            pos += 1
            header |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                break
        count = header >> 1
        if count == 0:
            raise ValueError('a run of no values')
        if header & 1:
            size = count * width
            bits = int.from_bytes(data[pos:pos + size], 'little')
            values = [(bits >> (i * width)) & ((1 << width) - 1) for i in range(count * 8)]
            pos += size
        else:
            size = (width + 7) // 8
            values = [int.from_bytes(data[pos:pos + size], 'little')] * count
            pos += size
        out.extend(values)
    if pos > len(data):
        raise ValueError('levels run past their stream')
    return out[:n]


# Encoding ids of the Parquet format.
PLAIN, PLAIN_DICTIONARY, RLE, RLE_DICTIONARY = 0, 2, 3, 8
ENCODING_NAMES = {PLAIN: 'PLAIN', PLAIN_DICTIONARY: 'PLAIN_DICTIONARY', RLE_DICTIONARY: 'RLE_DICTIONARY'}


def plain_values(physical_type, body, count):
    """`count` PLAIN values of `body`, as `column_values` writes them: integers, booleans, and
    FLOAT and DOUBLE as lowercase hex of their bits."""
    if physical_type == 'BOOLEAN':
        return [bool((body[i // 8] >> (i % 8)) & 1) for i in range(count)]
    code, width, digits = {'INT32': ('<i', 4, 0), 'INT64': ('<q', 8, 0),
                           'FLOAT': ('<I', 4, 8), 'DOUBLE': ('<Q', 8, 16)}[physical_type]
    values = [struct.unpack_from(code, body, i * width)[0] for i in range(count)]
    return [f'{v:0{digits}x}' for v in values] if digits else values


def chunk_start(column):
    """The file offset of a column chunk's first page: its dictionary page when that is inside
    the data (past the opening magic) and comes before the first data page, or when there is no
    data page (a data_page_offset inside the magic, as some writers give a chunk of no rows)."""
    start = column.data_page_offset
    if column.has_dictionary_page:
        d = column.dictionary_page_offset
        if d >= 4 and (d < start or start < 4):
            return d
    return start


def inspect_pages(path, skip=()):
    """Walk every page of every column chunk with a reader of its own, check it, and decode its
    values: PLAIN, or dictionary indexes looked up in the chunk's dictionary page. Each column
    gets its pages, `payload` (the PLAIN value bytes of a required column without a dictionary)
    and `values` (one per row, None for a null), which callers pop before writing a manifest.
    A SNAPPY or ZSTD chunk's pages are decompressed with pyarrow's codec first, and the column
    gets `codec`: 'SNAPPY' or 'ZSTD'; an uncompressed one has no `codec`. A column named in
    `skip` (a string column, alpha step A7) is not walked: it gets no pages, and `skipped`, its
    physical type."""
    data = path.read_bytes()
    if data[:4] != b'PAR1' or data[-4:] != b'PAR1':
        raise ValueError('invalid fixture magic')
    footer_start = len(data) - 8 - int.from_bytes(data[-8:-4], 'little')
    metadata = pq.ParquetFile(path).metadata
    groups = []
    for r in range(metadata.num_row_groups):
        group = metadata.row_group(r)
        columns = []
        for c in range(group.num_columns):
            column = group.column(c)
            optional = metadata.schema.column(c).max_definition_level == 1
            if column.path_in_schema in skip:
                columns.append({'name': column.path_in_schema, 'skipped': column.physical_type,
                                'pages': [], 'payload': b'', 'values': []})
                continue
            if column.compression not in ('UNCOMPRESSED', 'SNAPPY', 'ZSTD'):
                raise ValueError('fixture must be uncompressed, SNAPPY or ZSTD')
            codec = None if column.compression == 'UNCOMPRESSED' else column.compression

            def take_body(header):
                body = reader.take(header[3])
                if codec is None:
                    if header.get(2) != header.get(3):
                        raise ValueError('fixture page sizes differ')
                    return body
                out = pa.decompress(body, decompressed_size=header[2], codec=codec.lower(), asbytes=True)
                if len(out) != header[2]:
                    raise ValueError(f'a {codec} page did not decompress to its uncompressed size')
                return out
            if group.num_rows == 0 and column.total_compressed_size == 0:
                columns.append({'name': column.path_in_schema, 'pages': [], 'payload': b'', 'values': []})
                continue
            start = chunk_start(column)
            end = start + column.total_compressed_size
            if not 4 <= start <= end <= footer_start:
                raise ValueError('invalid fixture chunk bounds')
            reader = PageHeader(data[start:end])
            pages = []
            payload = bytearray()
            values = []
            dictionary = None
            while reader.pos < len(reader.data):
                offset = start + reader.pos
                header = reader.fields()
                if header.get(1) == 2:
                    # PageType.DICTIONARY_PAGE: first, PLAIN values (named PLAIN or PLAIN_DICTIONARY).
                    page = header.get(7, {})
                    if pages or dictionary is not None or page.get(2) not in (PLAIN, PLAIN_DICTIONARY):
                        raise ValueError('fixture dictionary page is not first or not PLAIN')
                    count = page[1]
                    body = take_body(header)
                    if count < 0 or len(body) != plain_bytes(column.physical_type, count):
                        raise ValueError('dictionary page length mismatch')
                    dictionary = plain_values(column.physical_type, body, count)
                    pages.append({'offset': offset, 'dictionary': count})
                    continue
                # PageType.DATA_PAGE=0; values PLAIN or dictionary indexes; definition levels
                # Encoding.RLE=3. A flat column has no repetition levels, so their encoding may be
                # RLE or BIT_PACKED (4).
                page = header.get(5, {})
                encoding = page.get(2)
                if (header.get(1) != 0 or encoding not in ENCODING_NAMES
                        or page.get(3) != RLE or page.get(4) not in (RLE, 4)):
                    raise ValueError('fixture is not data page V1')
                count = page[1]
                body = take_body(header)
                entry = {'offset': offset, 'rows': count}
                if encoding != PLAIN:
                    entry['encoding'] = ENCODING_NAMES[encoding]
                levels = [1] * count
                if optional:
                    # V1: a 4-byte length, the RLE definition levels, then the present values.
                    size = int.from_bytes(body[:4], 'little')
                    levels = hybrid_levels(body[4:4 + size], count, 1)
                    present = sum(levels)
                    body = body[4 + size:]
                    entry['present'] = present
                else:
                    present = count
                if count < 0:
                    raise ValueError('a page of fewer than no values')
                if encoding == PLAIN:
                    if len(body) != plain_bytes(column.physical_type, present):
                        raise ValueError('page payload length mismatch')
                    found = plain_values(column.physical_type, body, present)
                    payload.extend(body)
                else:
                    # A bit width, then `present` indexes in the RLE/bit-packed hybrid encoding.
                    if dictionary is None:
                        raise ValueError('a dictionary-encoded page before any dictionary page')
                    if present and (not body or body[0] > 32):
                        raise ValueError('a dictionary-encoded page without a valid bit width')
                    indexes = hybrid_levels(body[1:], present, body[0]) if present else []
                    if any(i >= len(dictionary) for i in indexes):
                        raise ValueError('a dictionary index past its dictionary')
                    found = [dictionary[i] for i in indexes]
                it = iter(found)
                values.extend(next(it) if level else None for level in levels)
                pages.append(entry)
            if sum(p.get('rows', 0) for p in pages) != group.num_rows:
                raise ValueError('page row counts disagree with metadata')
            entry = {'name': column.path_in_schema, 'pages': pages,
                     'payload': bytes(payload), 'values': values}
            if codec is not None:
                entry['codec'] = codec
            columns.append(entry)
        groups.append(columns)
    return groups


def plain_bytes(physical_type, count):
    """The bytes of `count` PLAIN values of a required column."""
    if physical_type == 'BOOLEAN':
        return (count + 7) // 8
    if physical_type in ('INT64', 'DOUBLE'):
        return count * 8
    if physical_type in ('INT32', 'FLOAT'):
        return count * 4
    raise ValueError(f'unsupported fixture physical type {physical_type}')


def column_values(column):
    """Values as the references write them: integers and booleans as JSON values, FLOAT and
    DOUBLE as lowercase hex of their bits (8 and 16 digits), so -0 and NaN payloads stay exact,
    and a null as JSON null."""
    column = column.combine_chunks()
    valid = column.is_valid().to_pylist()
    if pa.types.is_float32(column.type) or pa.types.is_float64(column.type):
        width, code, digits = (4, '<I', 8) if pa.types.is_float32(column.type) else (8, '<Q', 16)
        raw = column.buffers()[1]
        start = column.offset * width
        bits = [x[0] for x in struct.iter_unpack(code, raw[start:start + len(column) * width])] if raw else []
        return [f'{b:0{digits}x}' if ok else None for b, ok in zip(bits, valid)]
    if pa.types.is_int32(column.type) or pa.types.is_int64(column.type) or pa.types.is_boolean(column.type):
        return column.to_pylist()
    raise ValueError(f'unsupported reference type {column.type}')


OPERATORS = {'Eq': operator.eq, 'Ne': operator.ne, 'Lt': operator.lt, 'Le': operator.le,
             'Gt': operator.gt, 'Ge': operator.ge}


def comparable(value):
    """A reference value as Python compares it: FLOAT and DOUBLE hex bits as a float, which
    follows IEEE rules (NaN unordered, -0 == +0); booleans with False < True; a null as None,
    which `matches` never passes."""
    if isinstance(value, str) and len(value) == 8:
        return struct.unpack('!f', bytes.fromhex(value))[0]
    if isinstance(value, str) and len(value) == 16:
        return struct.unpack('!d', bytes.fromhex(value))[0]
    return value


def matches(op, value, constant):
    """`value op constant`, where a null never matches, whatever the operator."""
    return value is not None and OPERATORS[op](comparable(value), constant)


def dump_reference(path, columns=None, float_gt_bits=None, int_gt=None, filter=None):
    """`filter` is (column, operator name, constant), the constant as `comparable` returns
    values; `float_gt_bits` and `int_gt` are the older filters on `value` and `id`."""
    file = pq.ParquetFile(path)
    table = file.read(use_threads=False)
    projection = table.column_names if columns is None else columns
    # Only the columns that the query reads, so a query may skip a column that column_values
    # cannot read (a string, alpha step A7).
    used = set(projection) | ({filter[0]} if filter is not None else set())
    used |= ({'value'} if float_gt_bits is not None else set()) | ({'id'} if int_gt is not None else set())
    values = {name: column_values(table[name]) for name in table.column_names if name in used}
    selected = list(range(table.num_rows))
    if float_gt_bits is not None:
        threshold = struct.unpack('<f', struct.pack('<I', float_gt_bits))[0]
        selected = [i for i in selected if struct.unpack('!f', bytes.fromhex(values['value'][i]))[0] > threshold]
    if int_gt is not None:
        selected = [i for i in selected if values['id'][i] > int_gt]
    if filter is not None:
        name, op, constant = filter
        selected = [i for i in selected if matches(op, values[name][i], constant)]
    schema = []
    for i, field in enumerate(table.schema):
        physical = file.schema.column(i)
        schema.append({'name': field.name, 'physical_type': physical.physical_type,
                       'required': physical.max_definition_level == 0,
                       'max_repetition_level': physical.max_repetition_level})
    reference = {'format': 1, 'float_representation': 'IEEE binary32 hex bits',
            'schema': schema, 'source_rows': table.num_rows,
            'row_groups': [file.metadata.row_group(i).num_rows for i in range(file.metadata.num_row_groups)],
            'projection': projection, 'row_ids': selected,
            'columns': {name: [values[name][i] for i in selected] for name in projection}}
    if any(c['physical_type'] == 'DOUBLE' for c in schema):
        reference['double_representation'] = 'IEEE binary64 hex bits'
    return reference


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + '\n')
