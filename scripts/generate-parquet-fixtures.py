# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1", "polars==2.2.0"]
# ///
"""Generate and verify the initial supported Parquet fixtures and references."""
import argparse
import hashlib
import struct
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from parquet_fixture_defaults import generate_defaults
from parquet_fixture_variants import generate_variants
from parquet_fixture_tools import PYARROW_VERSION, column_values, dump_reference, inspect_pages, write_json

SETTINGS = dict(version='1.0', use_dictionary=False, compression='NONE',
                column_encoding='PLAIN', data_page_version='1.0', data_page_size=128,
                write_batch_size=16, write_statistics=True, store_schema=False,
                write_page_index=False, write_page_checksum=False,
                use_byte_stream_split=False)
SCHEMA = pa.schema([pa.field('id', pa.int32(), nullable=False),
                    pa.field('value', pa.float32(), nullable=False)])
INTS = [0, -1, 2147483647, -2147483648, 7, 42, -17, 256]
FLOAT_BITS = [0, 0x80000000, 1, 0x80000001, 0x007fffff, 0x807fffff,
              0x00800000, 0x80800000, 0x3f800000, 0xbf800000,
              0x41a00000, 0x41a80000, 0x7f7fffff, 0xff7fffff,
              0x7f800000, 0xff800000, 0x7fc00001, 0xffc00042]

# The `types` fixture (alpha step A2): one required column of each physical type that Vinyl
# reads, PLAIN and uncompressed, with edge values. Pages of 10 values, so a BOOLEAN page starts
# inside a byte of the output bitmap, and row groups of 257 rows, so a row group does too.
TYPES_SETTINGS = dict(SETTINGS, data_page_size=1, write_batch_size=10)
TYPES_SCHEMA = pa.schema([pa.field('id', pa.int32(), nullable=False),
                          pa.field('big', pa.int64(), nullable=False),
                          pa.field('value', pa.float32(), nullable=False),
                          pa.field('real', pa.float64(), nullable=False),
                          pa.field('flag', pa.bool_(), nullable=False)])
TYPES_ROWS = 1025
LONGS = [0, -1, 2**63 - 1, -2**63, 2**31, -2**31 - 1, 2**32, 7, -42]
# Zeros, subnormals, the smallest normals, 1, 20 and 21, the largest finite values, infinities
# and NaNs, of both signs: the binary64 counterparts of FLOAT_BITS.
DOUBLE_BITS = [0, 0x8000000000000000, 1, 0x8000000000000001,
               0x000fffffffffffff, 0x800fffffffffffff, 0x0010000000000000, 0x8010000000000000,
               0x3ff0000000000000, 0xbff0000000000000, 0x4034000000000000, 0x4035000000000000,
               0x7fefffffffffffff, 0xffefffffffffffff, 0x7ff0000000000000, 0xfff0000000000000,
               0x7ff8000000000001, 0xfff8000000000042]
# The reference queries of `types`: (projection, filter), as dump_reference takes them.
TYPES_QUERIES = {
    'full': (None, None),
    'project_big_real_flag': (['big', 'real', 'flag'], None),
    'int64_lt_zero': (None, ('big', 'Lt', 0)),
    'int64_eq_max_project_id': (['id'], ('big', 'Eq', 2**63 - 1)),
    'double_gt_20_project_id_real': (['id', 'real'], ('real', 'Gt', 20.0)),
    'double_ne_zero_project_real': (['real'], ('real', 'Ne', 0.0)),
    'bool_eq_true_project_id': (['id'], ('flag', 'Eq', True)),
    'bool_lt_true': (None, ('flag', 'Lt', True)),
}


def check_codec(name, groups, settings):
    """Every chunk is SNAPPY or ZSTD when `settings` ask for it (alpha steps A5 and A5b), and
    none otherwise."""
    want = settings['compression'] if settings['compression'] in ('SNAPPY', 'ZSTD') else None
    for columns in groups:
        for col in columns:
            if col.get('codec') != want:
                raise ValueError(f'{name}: column {col["name"]} has codec {col.get("codec")}, not {want}')


def generate_types(output, name='types', settings=TYPES_SETTINGS):
    n = TYPES_ROWS
    longs = [LONGS[i % len(LONGS)] for i in range(n)]
    floats = [FLOAT_BITS[i % len(FLOAT_BITS)] for i in range(n)]
    doubles = [DOUBLE_BITS[(i * 5) % len(DOUBLE_BITS)] for i in range(n)]
    flags = [i % 3 == 0 for i in range(n)]
    f_raw = b''.join(struct.pack('<I', b) for b in floats)
    d_raw = b''.join(struct.pack('<Q', b) for b in doubles)
    table = pa.Table.from_arrays([
        pa.array(range(n), type=pa.int32()), pa.array(longs, type=pa.int64()),
        pa.Array.from_buffers(pa.float32(), n, [None, pa.py_buffer(f_raw)]),
        pa.Array.from_buffers(pa.float64(), n, [None, pa.py_buffer(d_raw)]),
        pa.array(flags, type=pa.bool_())], schema=TYPES_SCHEMA)
    path = output / f'{name}.parquet'
    pq.write_table(table, path, row_group_size=257, **settings)
    file = pq.ParquetFile(path)
    actual = file.read(use_threads=False)
    if (column_values(actual['id']) != list(range(n)) or column_values(actual['big']) != longs
            or column_values(actual['value']) != [f'{b:08x}' for b in floats]
            or column_values(actual['real']) != [f'{b:016x}' for b in doubles]
            or column_values(actual['flag']) != flags):
        raise ValueError(f'{name}: value/bit roundtrip mismatch')
    if any(file.schema.column(c).max_definition_level != 0 for c in range(5)):
        raise ValueError(f'{name}: fixture columns must be required')
    groups = inspect_pages(path)
    check_codec(name, groups, settings)
    for columns in groups:
        for col in columns:
            col.pop('payload')
            col.pop('values')
    flag_pages = [p['rows'] for g in groups[:3] for p in g[4]['pages']]
    if len(groups) != 4 or len(flag_pages) < 3 or all(r % 8 == 0 for r in flag_pages):
        raise ValueError(f'{name}: BOOLEAN pages must not all hold a multiple of 8 values')
    queries = {q: dump_reference(path, projection, filter=flt)
               for q, (projection, flt) in TYPES_QUERIES.items()}
    reference = output / f'{name}.reference.json'
    write_json(reference, queries)
    return {'file': path.name, 'rows': n, 'classification': 'initial_scope',
            'reference': reference.name, 'writer_settings': settings,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'reference_sha256': hashlib.sha256(reference.read_bytes()).hexdigest(),
            'row_groups': groups}


# The `nullable` fixture (alpha step A3): a required `id`, then one optional column of each
# physical type that Vinyl reads, PLAIN and uncompressed, with pages of 10 rows and row groups of
# 257 rows as in `types`. Each optional column has its own pattern of nulls, so the definition
# levels come out as bit-packed runs (mixed nulls), RLE runs (long stretches) and both in one page:
#   note  INT32   null when i % 4 == 1
#   big   INT64   null when i % 3 == 0
#   value FLOAT   null in all of row group 1 (rows 257 to 513), and when i % 7 == 3 elsewhere
#   real  DOUBLE  optional, but never null
#   flag  BOOLEAN null when i % 5 == 2, and in rows 600 to 699
#   gone  INT32   always null
NULLABLE_SCHEMA = pa.schema([pa.field('id', pa.int32(), nullable=False),
                             pa.field('note', pa.int32()),
                             pa.field('big', pa.int64()),
                             pa.field('value', pa.float32()),
                             pa.field('real', pa.float64()),
                             pa.field('flag', pa.bool_()),
                             pa.field('gone', pa.int32())])
NULLABLE_ROWS = 1025
NULLABLE_QUERIES = {
    'full': (None, None),
    'project_flag_gone_note': (['flag', 'gone', 'note'], None),
    'note_gt_zero': (None, ('note', 'Gt', 0)),
    'big_ne_zero_project_id_big': (['id', 'big'], ('big', 'Ne', 0)),
    'value_le_20_project_value_id': (['value', 'id'], ('value', 'Le', 20.0)),
    'real_lt_zero_project_real': (['real'], ('real', 'Lt', 0.0)),
    'flag_eq_false_project_id_flag': (['id', 'flag'], ('flag', 'Eq', False)),
    'gone_eq_zero': (None, ('gone', 'Eq', 0)),
    'id_lt_100_project_note_value_flag': (['note', 'value', 'flag'], ('id', 'Lt', 100)),
}


def nullable_values(n):
    """The columns of the `nullable` fixture, as Python values (FLOAT and DOUBLE as bits)."""
    note = [None if i % 4 == 1 else INTS[i % len(INTS)] for i in range(n)]
    big = [None if i % 3 == 0 else LONGS[i % len(LONGS)] for i in range(n)]
    value = [None if 257 <= i < 514 or i % 7 == 3 else FLOAT_BITS[i % len(FLOAT_BITS)] for i in range(n)]
    real = [DOUBLE_BITS[(i * 5) % len(DOUBLE_BITS)] for i in range(n)]
    flag = [None if i % 5 == 2 or 600 <= i < 700 else i % 3 == 0 for i in range(n)]
    return note, big, value, real, flag


def bits_array(dtype, width, code, bits):
    """An Arrow FLOAT or DOUBLE array with these exact bits, and nulls where `bits` has None."""
    raw = b''.join(struct.pack(code, 0 if b is None else b) for b in bits)
    mask = pa.array([b is not None for b in bits], type=pa.bool_())
    nulls = sum(b is None for b in bits)
    validity = mask.buffers()[1] if nulls else None
    return pa.Array.from_buffers(dtype, len(bits), [validity, pa.py_buffer(raw)], null_count=nulls)


def generate_nullable(output, name='nullable', settings=TYPES_SETTINGS):
    n = NULLABLE_ROWS
    note, big, value, real, flag = nullable_values(n)
    table = pa.Table.from_arrays([
        pa.array(range(n), type=pa.int32()), pa.array(note, type=pa.int32()),
        pa.array(big, type=pa.int64()), bits_array(pa.float32(), 4, '<I', value),
        bits_array(pa.float64(), 8, '<Q', real), pa.array(flag, type=pa.bool_()),
        pa.array([None] * n, type=pa.int32())], schema=NULLABLE_SCHEMA)
    path = output / f'{name}.parquet'
    pq.write_table(table, path, row_group_size=257, **settings)
    file = pq.ParquetFile(path)
    actual = file.read(use_threads=False)
    if (column_values(actual['id']) != list(range(n)) or column_values(actual['note']) != note
            or column_values(actual['big']) != big
            or column_values(actual['value']) != [None if b is None else f'{b:08x}' for b in value]
            or column_values(actual['real']) != [f'{b:016x}' for b in real]
            or column_values(actual['flag']) != flag
            or column_values(actual['gone']) != [None] * n):
        raise ValueError(f'{name}: value/bit roundtrip mismatch')
    levels = [file.schema.column(c).max_definition_level for c in range(7)]
    if levels != [0, 1, 1, 1, 1, 1, 1]:
        raise ValueError(f'{name}: definition levels {levels}, not id required and the rest optional')
    groups = inspect_pages(path)
    check_codec(name, groups, settings)
    # inspect_pages checked each page's size against the values its levels count; check the
    # counts against pyarrow's nulls too.
    for g, columns in enumerate(groups):
        for c, col in enumerate(columns):
            col.pop('payload')
            col.pop('values')
            if c == 0:
                continue
            chunk = actual.column(c).slice(g * 257, file.metadata.row_group(g).num_rows)
            present = sum(p['present'] for p in col['pages'])
            if present != len(chunk) - chunk.null_count:
                raise ValueError(f'{name}: group {g} column {c} levels count {present} values')
    queries = {q: dump_reference(path, projection, filter=flt)
               for q, (projection, flt) in NULLABLE_QUERIES.items()}
    reference = output / f'{name}.reference.json'
    write_json(reference, queries)
    return {'file': path.name, 'rows': n, 'classification': 'initial_scope',
            'reference': reference.name, 'writer_settings': settings,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'reference_sha256': hashlib.sha256(reference.read_bytes()).hexdigest(),
            'row_groups': groups}


# The `dictionary` fixtures (alpha step A4): pyarrow's default dictionary encoding, written twice,
# once in format version 2.6, pyarrow's default, whose data pages are RLE_DICTIONARY, and once in
# version 1.0, whose data pages are PLAIN_DICTIONARY. Pages of 10 rows and row groups of 257 rows,
# as in `types`. pyarrow switches a chunk to PLAIN pages once its dictionary passes
# `dictionary_pagesize_limit` (1 MiB by default). The limit is 256 bytes here, so the fixtures
# stay small: `id` and `wide`, whose values are all different, switch inside every row group,
# while the dictionaries of the other columns (at most 18 entries) stay below it. pyarrow writes
# no dictionary for a BOOLEAN column, so `flag` is PLAIN among dictionary columns.
#   id     INT32    required, i                      switches to PLAIN
#   small  INT32    required, INTS[i % 8]
#   big    INT64    optional, null when i % 3 == 0
#   value  FLOAT    optional, null when i % 7 == 3, FLOAT_BITS with their NaN payloads
#   real   DOUBLE   required, DOUBLE_BITS
#   flag   BOOLEAN  optional, null when i % 5 == 2  PLAIN
#   gone   INT32    optional, always null            a dictionary of no entries
#   wide   INT64    required, all different, of both signs  switches to PLAIN
DICTIONARY_SETTINGS = dict(TYPES_SETTINGS, version='2.6', use_dictionary=True, column_encoding=None,
                           dictionary_pagesize_limit=256)
DICTIONARY_V1_SETTINGS = dict(DICTIONARY_SETTINGS, version='1.0')
SNAPPY_TYPES_SETTINGS = dict(TYPES_SETTINGS, compression='SNAPPY')
SNAPPY_DICTIONARY_SETTINGS = dict(DICTIONARY_SETTINGS, compression='SNAPPY')
ZSTD_TYPES_SETTINGS = dict(TYPES_SETTINGS, compression='ZSTD')
ZSTD_DICTIONARY_SETTINGS = dict(DICTIONARY_SETTINGS, compression='ZSTD')
DICTIONARY_SCHEMA = pa.schema([pa.field('id', pa.int32(), nullable=False),
                               pa.field('small', pa.int32(), nullable=False),
                               pa.field('big', pa.int64()),
                               pa.field('value', pa.float32()),
                               pa.field('real', pa.float64(), nullable=False),
                               pa.field('flag', pa.bool_()),
                               pa.field('gone', pa.int32()),
                               pa.field('wide', pa.int64(), nullable=False)])
DICTIONARY_ROWS = 1025
DICTIONARY_QUERIES = {
    'full': (None, None),
    'project_gone_small_value': (['gone', 'small', 'value'], None),
    'small_eq_7_project_id_small': (['id', 'small'], ('small', 'Eq', 7)),
    'id_lt_300_project_id_value': (['id', 'value'], ('id', 'Lt', 300)),
    'big_ne_zero_project_id_big': (['id', 'big'], ('big', 'Ne', 0)),
    'value_gt_20_project_value': (['value'], ('value', 'Gt', 20.0)),
    'real_le_zero_project_id_real': (['id', 'real'], ('real', 'Le', 0.0)),
    'wide_gt_zero_project_wide_small': (['wide', 'small'], ('wide', 'Gt', 0)),
    'flag_eq_true_project_small_flag': (['small', 'flag'], ('flag', 'Eq', True)),
    'gone_eq_zero': (None, ('gone', 'Eq', 0)),
}
# The dictionary-encoded columns, and those that switch to PLAIN pages in every row group.
DICTIONARY_ENCODED = {'id', 'small', 'big', 'value', 'real', 'gone', 'wide'}
DICTIONARY_SWITCHED = {'id', 'wide'}


def dictionary_values(n):
    """The columns of the `dictionary` fixtures, as Python values (FLOAT and DOUBLE as bits)."""
    small = [INTS[i % len(INTS)] for i in range(n)]
    big = [None if i % 3 == 0 else LONGS[i % len(LONGS)] for i in range(n)]
    value = [None if i % 7 == 3 else FLOAT_BITS[i % len(FLOAT_BITS)] for i in range(n)]
    real = [DOUBLE_BITS[(i * 5) % len(DOUBLE_BITS)] for i in range(n)]
    flag = [None if i % 5 == 2 else i % 3 == 0 for i in range(n)]
    wide = [(i - 512) * 9007199254740997 for i in range(n)]
    return small, big, value, real, flag, wide


def generate_dictionary(output, name, settings, data_encoding):
    n = DICTIONARY_ROWS
    small, big, value, real, flag, wide = dictionary_values(n)
    table = pa.Table.from_arrays([
        pa.array(range(n), type=pa.int32()), pa.array(small, type=pa.int32()),
        pa.array(big, type=pa.int64()), bits_array(pa.float32(), 4, '<I', value),
        bits_array(pa.float64(), 8, '<Q', real), pa.array(flag, type=pa.bool_()),
        pa.array([None] * n, type=pa.int32()), pa.array(wide, type=pa.int64())], schema=DICTIONARY_SCHEMA)
    path = output / f'{name}.parquet'
    pq.write_table(table, path, row_group_size=257, **settings)
    file = pq.ParquetFile(path)
    actual = file.read(use_threads=False)
    if (column_values(actual['id']) != list(range(n)) or column_values(actual['small']) != small
            or column_values(actual['big']) != big
            or column_values(actual['value']) != [None if b is None else f'{b:08x}' for b in value]
            or column_values(actual['real']) != [f'{b:016x}' for b in real]
            or column_values(actual['flag']) != flag
            or column_values(actual['gone']) != [None] * n or column_values(actual['wide']) != wide):
        raise ValueError(f'{name}: value/bit roundtrip mismatch')
    groups = inspect_pages(path)
    check_codec(name, groups, settings)
    names = [f.name for f in DICTIONARY_SCHEMA]
    # inspect_pages decoded every page with a reader of its own, dictionary indexes included;
    # check its values against pyarrow's, chunk by chunk, and the encodings against the plan above.
    first = 0
    for g, columns in enumerate(groups):
        rows = file.metadata.row_group(g).num_rows
        for c, col in enumerate(columns):
            col.pop('payload')
            if col.pop('values') != column_values(actual.column(c).slice(first, rows)):
                raise ValueError(f'{name}: group {g} column {names[c]} decodes to other values')
            kinds = {p.get('encoding', 'PLAIN') for p in col['pages'] if 'rows' in p}
            has_dictionary = any('dictionary' in p for p in col['pages'])
            if has_dictionary != (names[c] in DICTIONARY_ENCODED):
                raise ValueError(f'{name}: group {g} column {names[c]} has_dictionary {has_dictionary}')
            if names[c] in DICTIONARY_ENCODED and data_encoding not in kinds:
                raise ValueError(f'{name}: group {g} column {names[c]} has no {data_encoding} page')
            switched = names[c] in DICTIONARY_SWITCHED
            if switched != ('PLAIN' in kinds and has_dictionary):
                raise ValueError(f'{name}: group {g} column {names[c]} pages {sorted(kinds)}')
        first += rows
    gone = groups[0][names.index('gone')]['pages'][0]
    if gone.get('dictionary') != 0:
        raise ValueError(f'{name}: gone should have a dictionary of no entries')
    queries = {q: dump_reference(path, projection, filter=flt)
               for q, (projection, flt) in DICTIONARY_QUERIES.items()}
    reference = output / f'{name}.reference.json'
    write_json(reference, queries)
    return {'file': path.name, 'rows': n, 'classification': 'initial_scope',
            'reference': reference.name, 'writer_settings': settings,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'reference_sha256': hashlib.sha256(reference.read_bytes()).hexdigest(),
            'row_groups': groups}


def generate(output):
    output.mkdir(parents=True, exist_ok=True)
    manifest = {'format': 1, 'pyarrow': PYARROW_VERSION, 'writer_settings': SETTINGS,
                'row_group_size': 257, 'fixtures': []}
    for name, n in [('empty', 0), ('single', 1), ('edges', 36), ('multi_page_groups', 1025)]:
        ids = [INTS[i % len(INTS)] for i in range(n)]
        bits = [FLOAT_BITS[i % len(FLOAT_BITS)] for i in range(n)]
        raw = b''.join(struct.pack('<I', b) for b in bits)
        floats = pa.Array.from_buffers(pa.float32(), n, [None, pa.py_buffer(raw)])
        table = pa.Table.from_arrays([pa.array(ids, type=pa.int32()), floats], schema=SCHEMA)
        path = output / f'{name}.parquet'
        pq.write_table(table, path, row_group_size=257, **SETTINGS)
        actual = pq.ParquetFile(path).read(use_threads=False)
        if column_values(actual['id']) != ids or column_values(actual['value']) != [f'{b:08x}' for b in bits]:
            raise ValueError(f'{name}: value/bit roundtrip mismatch')
        if any(pq.ParquetFile(path).schema.column(c).max_definition_level != 0 for c in range(2)):
            raise ValueError('fixture columns must be required')
        groups = inspect_pages(path)
        offset = 0
        for columns, group_rows in zip(groups, [pq.ParquetFile(path).metadata.row_group(i).num_rows for i in range(len(groups))]):
            expected = [b''.join(struct.pack('<i', v) for v in ids[offset:offset + group_rows]),
                        raw[offset * 4:(offset + group_rows) * 4]]
            for col, payload in zip(columns, expected):
                col.pop('values')
                if col.pop('payload') != payload:
                    raise ValueError('page payload differs from original values')
            offset += group_rows
        if n == 1025 and (len(groups) != 4 or any(len(c['pages']) < 2 for g in groups[:3] for c in g)):
            raise ValueError('multi-page fixture must have four groups and multiple pages in full chunks')
        queries = {'full': dump_reference(path),
                   'project_id': dump_reference(path, ['id']),
                   'float_gt_20_project_id': dump_reference(path, ['id'], 0x41a00000),
                   'float_gt_zero': dump_reference(path, float_gt_bits=0),
                   'no_matches': dump_reference(path, int_gt=2147483647)}
        reference = output / f'{name}.reference.json'
        write_json(reference, queries)
        manifest['fixtures'].append({'file': path.name, 'rows': n,
            'classification': 'initial_scope', 'reference': reference.name,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'reference_sha256': hashlib.sha256(reference.read_bytes()).hexdigest(),
            'row_groups': groups})
    manifest['fixtures'].append(generate_types(output))
    manifest['fixtures'].append(generate_nullable(output))
    manifest['fixtures'].append(generate_dictionary(output, 'dictionary', DICTIONARY_SETTINGS, 'RLE_DICTIONARY'))
    manifest['fixtures'].append(generate_dictionary(output, 'dictionary_v1', DICTIONARY_V1_SETTINGS, 'PLAIN_DICTIONARY'))
    # The same tables with Snappy, pyarrow's default codec (alpha step A5). inspect_pages
    # decompresses each page with pyarrow's codec and checks it as it checks the others.
    manifest['fixtures'].append(generate_types(output, 'types_snappy', SNAPPY_TYPES_SETTINGS))
    manifest['fixtures'].append(generate_nullable(output, 'nullable_snappy', SNAPPY_TYPES_SETTINGS))
    manifest['fixtures'].append(generate_dictionary(output, 'dictionary_snappy', SNAPPY_DICTIONARY_SETTINGS,
                                                    'RLE_DICTIONARY'))
    # And with ZSTD, pinned Polars' default codec (alpha step A5b), at pyarrow's default level.
    manifest['fixtures'].append(generate_types(output, 'types_zstd', ZSTD_TYPES_SETTINGS))
    manifest['fixtures'].append(generate_nullable(output, 'nullable_zstd', ZSTD_TYPES_SETTINGS))
    manifest['fixtures'].append(generate_dictionary(output, 'dictionary_zstd', ZSTD_DICTIONARY_SETTINGS,
                                                    'RLE_DICTIONARY'))
    # Tables that pinned pyarrow and pinned Polars write with default settings, numeric and with
    # a string column (alpha step A7).
    manifest['fixtures'].extend(generate_defaults(output))
    count = generate_variants(output, SETTINGS)
    manifest['case_manifest'] = 'cases.manifest.json'
    write_json(output / 'manifest.json', manifest)
    print(f'Generated and verified {len(manifest["fixtures"])} initial fixtures and {count} negative cases in {output}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('fixtures/generated'))
    generate(parser.parse_args().output)
