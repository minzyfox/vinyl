"""Generate negative cases for the initial reader scope, with checked provenance."""
import hashlib
import struct

import pyarrow as pa
import pyarrow.parquet as pq
from parquet_fixture_tools import PageHeader, write_json


def generate_variants(output, settings):
    manifest = {'format': 1, 'scope': 'milestone_1', 'cases': []}
    required = pa.schema([pa.field('id', pa.int32(), nullable=False),
                          pa.field('value', pa.float32(), nullable=False)])
    basic = pa.Table.from_arrays([pa.array([0, -1, 7, 42], type=pa.int32()),
                                  pa.array([0, 1, 20, 21], type=pa.float32())], schema=required)
    variants = [
        ('nullable', 'nullable_columns', 'Definition levels and nulls require milestone 2.',
         pa.table({'id': pa.array([0, None, 7, 42], type=pa.int32()),
                   'value': pa.array([0, 1, None, 21], type=pa.float32())}), {}),
        ('dictionary', 'dictionary_encoding', 'Dictionary pages require milestone 2.', basic,
         {'use_dictionary': ['id'], 'column_encoding': None}),
        ('snappy', 'compression_snappy', 'Snappy requires milestone 3.', basic, {'compression': 'SNAPPY'}),
        ('page_v2', 'data_page_v2', 'Data page V2 requires milestone 2.', basic, {'data_page_version': '2.0'}),
    ]
    # Required INT32 and FLOAT columns that milestone 1 reads, between and before columns it
    # does not: INT64, optional, and Snappy-compressed. A scan of only `id` and `value` reads it.
    mixed_schema = pa.schema([pa.field('id', pa.int32(), nullable=False),
                              pa.field('big', pa.int64(), nullable=False),
                              pa.field('value', pa.float32(), nullable=False),
                              pa.field('note', pa.int32(), nullable=True),
                              pa.field('packed', pa.int32(), nullable=False)])
    mixed = pa.Table.from_arrays([pa.array([0, -1, 7, 42], type=pa.int32()),
                                  pa.array([-9223372036854775808, 0, 1, 9223372036854775807], type=pa.int64()),
                                  pa.array([0, 1, 20, 21], type=pa.float32()),
                                  pa.array([1, None, 3, None], type=pa.int32()),
                                  pa.array([5, 6, 7, 8], type=pa.int32())], schema=mixed_schema)
    variants.append(('mixed', 'type_int64',
                     'Columns big (INT64), note (optional) and packed (Snappy) are outside the initial '
                     'scope; id and value are inside it, so a scan of only those reads the file.',
                     mixed, {'compression': {'id': 'NONE', 'big': 'NONE', 'value': 'NONE',
                                             'note': 'NONE', 'packed': 'SNAPPY'}}))
    for name, dtype, values in [
        ('int64', pa.int64(), [-9223372036854775808, 9223372036854775807]),
        ('double', pa.float64(), [-1.5, 1.5]),
        ('boolean', pa.bool_(), [False, True]),
        ('byte_array', pa.binary(), [b'', b'hello']),
        ('nested_list', pa.list_(pa.int32()), [[1, 2], []]),
    ]:
        schema = pa.schema([pa.field('unsupported', dtype, nullable=False)])
        table = pa.Table.from_arrays([pa.array(values, type=dtype)], schema=schema)
        variants.append((name, 'nested_schema' if name == 'nested_list' else f'type_{name}',
                         f'{name} is outside required flat INT32/FLOAT scope.', table, {}))

    for name, code, reason, table, overrides in variants:
        path = output / 'unsupported' / f'{name}.parquet'
        path.parent.mkdir(exist_ok=True)
        writer = dict(settings, **overrides)
        pq.write_table(table, path, row_group_size=257, **writer)
        file = pq.ParquetFile(path)
        actual = file.read(use_threads=False)
        if actual.to_pydict() != table.to_pydict():
            raise ValueError(f'{name}: unsupported fixture must roundtrip as valid Parquet')
        if name == 'dictionary' and not file.metadata.row_group(0).column(0).has_dictionary_page:
            raise ValueError('dictionary fixture did not write a dictionary')
        if name == 'snappy' and file.metadata.row_group(0).column(0).compression != 'SNAPPY':
            raise ValueError('Snappy fixture was not compressed')
        if name == 'mixed':
            rg = file.metadata.row_group(0)
            codecs = [rg.column(c).compression for c in range(rg.num_columns)]
            if codecs != ['UNCOMPRESSED'] * 4 + ['SNAPPY']:
                raise ValueError(f'mixed fixture has codecs {codecs}')
            if [file.schema.column(c).max_definition_level for c in range(5)] != [0, 0, 0, 1, 0]:
                raise ValueError('mixed fixture: only note may be optional')
        if name == 'page_v2':
            data = path.read_bytes()
            start = file.metadata.row_group(0).column(0).data_page_offset
            if PageHeader(data[start:]).fields().get(1) != 3:
                raise ValueError('V2 fixture did not write DATA_PAGE_V2')
        reference = path.with_suffix('.reference.json')
        write_json(reference, {'format': 1, 'rows': table.num_rows,
            'schema': [{'name': f.name, 'arrow_type': str(f.type), 'nullable': f.nullable} for f in table.schema],
            'columns': {name: [v.hex() if isinstance(v, bytes) else v for v in values]
                        for name, values in actual.to_pydict().items()},
            'binary_representation': 'hex'})
        manifest['cases'].append({'file': str(path.relative_to(output)),
            'classification': 'unsupported', 'expected': {'category': 'unsupported', 'reason_code': code, 'reason': reason},
            'validation': {'pyarrow_read': 'accepted', 'values_match_source': True},
            'writer_settings': writer, 'reference': str(reference.relative_to(output)),
            'reference_sha256': hashlib.sha256(reference.read_bytes()).hexdigest(),
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})

    source = output / 'single.parquet'
    baseline = source.read_bytes()
    footer_size = int.from_bytes(baseline[-8:-4], 'little')
    footer_start = len(baseline) - 8 - footer_size
    page = PageHeader(baseline[4:footer_start])
    page.fields()
    payload_offset = 4 + page.pos
    cases = [
        ('zero_bytes', b'', 'file_too_short', 'footer', 'Zero-byte file has no Parquet framing.'),
        ('short_magic', b'PAR', 'file_too_short', 'footer', 'Truncated opening magic.'),
        ('bad_prefix', b'NOPE' + baseline[4:], 'invalid_magic', 'footer', 'Opening magic is not PAR1.'),
        ('bad_suffix', baseline[:-4] + b'NOPE', 'invalid_magic', 'footer', 'Closing magic is not PAR1.'),
        # The bytes alone cannot tell a missing last byte from a corrupted closing magic,
        # so this case expects the same code as bad_suffix.
        ('truncated_trailer', baseline[:-1], 'invalid_magic', 'footer',
         'Final trailer byte is missing, so the closing magic is not PAR1.'),
        ('oversized_footer', baseline[:-8] + struct.pack('<I', 0xffffffff) + b'PAR1',
         'footer_out_of_bounds', 'footer', 'Footer length exceeds the file size.'),
        ('zero_footer_length', baseline[:-8] + bytes(4) + b'PAR1',
         'invalid_metadata', 'metadata', 'Declared metadata is empty.'),
        ('truncated_metadata', baseline[:footer_start] + baseline[footer_start + 1:],
         'invalid_metadata', 'metadata', 'First metadata byte removed; declared footer length retained.'),
        ('truncated_page_header', baseline[:5] + baseline[footer_start:],
         'truncated_page_header', 'page', 'Only the first page-header byte retained; footer preserved.'),
        ('truncated_payload', baseline[:payload_offset + 2] + baseline[footer_start:],
         'truncated_column_chunk', 'page', 'Only two of four first-page payload bytes retained; later column removed.'),
    ]
    for name, data, code, stage, reason in cases:
        path = output / 'malformed' / f'{name}.parquet'
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
        try:
            pq.ParquetFile(path).read(use_threads=False)
        except (pa.ArrowException, OSError):
            arrow_read = 'rejected'
        else:
            arrow_read = 'accepted'
        # Arrow ignores the opening magic when it can read a valid footer.
        # Retain this case: Vinyl must validate both magic values independently.
        if name != 'bad_prefix' and arrow_read != 'rejected':
            raise ValueError(f'{name}: intended corruption was not rejected by pyarrow')
        if name == 'bad_prefix' and data[:4] == b'PAR1':
            raise ValueError('opening magic mutation was not applied')
        manifest['cases'].append({'file': str(path.relative_to(output)),
            'classification': 'malformed', 'source': source.name,
            'source_sha256': hashlib.sha256(baseline).hexdigest(),
            'expected': {'category': 'malformed', 'stage': stage, 'reason_code': code, 'reason': reason},
            'validation': {'pyarrow_read': arrow_read},
            'sha256': hashlib.sha256(data).hexdigest()})
    write_json(output / 'cases.manifest.json', manifest)
    return len(manifest['cases'])
