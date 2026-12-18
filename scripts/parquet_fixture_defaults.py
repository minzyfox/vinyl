"""The fixtures of alpha step A7: tables written by pinned pyarrow and pinned Polars with default
settings, and the same writers' tables with a string column, which a scan skips.

`pyarrow_defaults` and `polars_defaults` hold one numeric table: each physical type that Vinyl
reads, with nulls and without. Neither writer gets a setting. pyarrow then writes format 2.6, V1
pages, Snappy, a dictionary for every column but a BOOLEAN one, and keeps required columns
required; Polars writes V1 pages, ZSTD, every column optional, and a dictionary only for the
integer columns of few distinct values (`POLARS_DICTIONARY`). Both write one row group and one
page for each column here.

`pyarrow_strings` and `polars_strings` hold a required `id`, an optional string column `name`,
an optional FLOAT `value` and a required INT64 `count`. Their references never read `name`.
"""
import hashlib
import struct

import pyarrow as pa
import pyarrow.parquet as pq
from parquet_fixture_tools import column_values, dump_reference, inspect_pages, write_json

POLARS_VERSION = '2.2.0'
ROWS = 1025

INTS = [0, -1, 2147483647, -2147483648, 7, 42, -17, 256]
LONGS = [0, -1, 2**63 - 1, -2**63, 2**31, -2**31 - 1, 2**32, 7, -42]
FLOAT_BITS = [0, 0x80000000, 1, 0x80000001, 0x007fffff, 0x807fffff,
              0x00800000, 0x80800000, 0x3f800000, 0xbf800000,
              0x41a00000, 0x41a80000, 0x7f7fffff, 0xff7fffff,
              0x7f800000, 0xff800000, 0x7fc00001, 0xffc00042]
DOUBLE_BITS = [0, 0x8000000000000000, 1, 0x8000000000000001,
               0x000fffffffffffff, 0x800fffffffffffff, 0x0010000000000000, 0x8010000000000000,
               0x3ff0000000000000, 0xbff0000000000000, 0x4034000000000000, 0x4035000000000000,
               0x7fefffffffffffff, 0xffefffffffffffff, 0x7ff0000000000000, 0xfff0000000000000,
               0x7ff8000000000001, 0xfff8000000000042]

# The numeric table. Each type has a column with nulls and one without:
#   id     INT32    required, i
#   note   INT32    optional, null when i % 4 == 1
#   wide   INT64    required, all different, of both signs
#   big    INT64    optional, null when i % 3 == 0
#   ratio  FLOAT    required, FLOAT_BITS with their NaN payloads
#   value  FLOAT    optional, null when i % 7 == 3
#   real   DOUBLE   required, DOUBLE_BITS
#   mean   DOUBLE   optional, null when i % 6 == 5
#   even   BOOLEAN  required, i % 2 == 0
#   flag   BOOLEAN  optional, null when i % 5 == 2
DEFAULTS_SCHEMA = pa.schema([pa.field('id', pa.int32(), nullable=False),
                             pa.field('note', pa.int32()),
                             pa.field('wide', pa.int64(), nullable=False),
                             pa.field('big', pa.int64()),
                             pa.field('ratio', pa.float32(), nullable=False),
                             pa.field('value', pa.float32()),
                             pa.field('real', pa.float64(), nullable=False),
                             pa.field('mean', pa.float64()),
                             pa.field('even', pa.bool_(), nullable=False),
                             pa.field('flag', pa.bool_())])
# The reference queries, as dump_reference takes them; scripts/generate-collect-reference.py
# restates them.
DEFAULTS_QUERIES = {
    'full': (None, None),
    'note_gt_zero': (None, ('note', 'Gt', 0)),
    'big_ne_zero_project_id_big': (['id', 'big'], ('big', 'Ne', 0)),
    'wide_gt_zero_project_id_wide': (['id', 'wide'], ('wide', 'Gt', 0)),
    'value_le_20_project_value_id': (['value', 'id'], ('value', 'Le', 20.0)),
    'ratio_gt_zero_project_id_ratio': (['id', 'ratio'], ('ratio', 'Gt', 0.0)),
    'real_lt_zero_project_real': (['real'], ('real', 'Lt', 0.0)),
    'mean_ge_20_project_mean_flag': (['mean', 'flag'], ('mean', 'Ge', 20.0)),
    'even_eq_true_project_id_even': (['id', 'even'], ('even', 'Eq', True)),
    'flag_eq_false_project_id_flag': (['id', 'flag'], ('flag', 'Eq', False)),
    'id_lt_100_project_note_value_flag': (['note', 'value', 'flag'], ('id', 'Lt', 100)),
}

STRINGS_SCHEMA = pa.schema([pa.field('id', pa.int32(), nullable=False),
                            pa.field('name', pa.string()),
                            pa.field('value', pa.float32()),
                            pa.field('count', pa.int64(), nullable=False)])
STRINGS_QUERIES = {
    'project_id_value_count': (['id', 'value', 'count'], None),
    'value_gt_20_project_id_count': (['id', 'count'], ('value', 'Gt', 20.0)),
    'count_lt_zero_project_value': (['value'], ('count', 'Lt', 0)),
}
STRINGS_SKIP = {'name'}
# The columns that pinned Polars dictionary-encodes with its default settings, which
# `check_defaults` checks: integer columns of few distinct values, never FLOAT, DOUBLE or BOOLEAN.
POLARS_DICTIONARY = {'polars_defaults': {'note', 'big'}, 'polars_strings': {'count'}}


def bits_array(dtype, code, bits):
    """An Arrow FLOAT or DOUBLE array with these exact bits, and nulls where `bits` has None."""
    raw = b''.join(struct.pack(code, 0 if b is None else b) for b in bits)
    nulls = sum(b is None for b in bits)
    validity = pa.array([b is not None for b in bits], type=pa.bool_()).buffers()[1] if nulls else None
    return pa.Array.from_buffers(dtype, len(bits), [validity, pa.py_buffer(raw)], null_count=nulls)


def defaults_columns(n):
    """The columns of the numeric table, as Python values (FLOAT and DOUBLE as bits)."""
    return {
        'id': list(range(n)),
        'note': [None if i % 4 == 1 else INTS[i % len(INTS)] for i in range(n)],
        'wide': [(i * 2654435761) % (1 << 40) - (1 << 39) for i in range(n)],
        'big': [None if i % 3 == 0 else LONGS[i % len(LONGS)] for i in range(n)],
        'ratio': [FLOAT_BITS[(i * 3) % len(FLOAT_BITS)] for i in range(n)],
        'value': [None if i % 7 == 3 else FLOAT_BITS[i % len(FLOAT_BITS)] for i in range(n)],
        'real': [DOUBLE_BITS[(i * 5) % len(DOUBLE_BITS)] for i in range(n)],
        'mean': [None if i % 6 == 5 else DOUBLE_BITS[(i * 7) % len(DOUBLE_BITS)] for i in range(n)],
        'even': [i % 2 == 0 for i in range(n)],
        'flag': [None if i % 5 == 2 else i % 3 == 0 for i in range(n)],
    }


def strings_columns(n):
    return {
        'id': list(range(n)),
        'name': [None if i % 6 == 4 else f'name {i % 37}' + 'x' * (i % 5) for i in range(n)],
        'value': [None if i % 7 == 3 else FLOAT_BITS[i % len(FLOAT_BITS)] for i in range(n)],
        'count': [LONGS[(i * 2) % len(LONGS)] for i in range(n)],
    }


def arrow_table(schema, columns):
    arrays = []
    for field in schema:
        values = columns[field.name]
        if pa.types.is_float32(field.type):
            arrays.append(bits_array(field.type, '<I', values))
        elif pa.types.is_float64(field.type):
            arrays.append(bits_array(field.type, '<Q', values))
        else:
            arrays.append(pa.array(values, type=field.type))
    return pa.Table.from_arrays(arrays, schema=schema)


def expected_values(field, values):
    """`values` as column_values gives them back."""
    if pa.types.is_float32(field.type):
        return [None if b is None else f'{b:08x}' for b in values]
    if pa.types.is_float64(field.type):
        return [None if b is None else f'{b:016x}' for b in values]
    return values


def write(table, path, writer):
    """Write `table` with `writer`'s default settings: none are passed."""
    if writer == 'pyarrow':
        pq.write_table(table, path)
    else:
        import polars as pl
        if pl.__version__ != POLARS_VERSION:
            raise RuntimeError(f'expected polars {POLARS_VERSION}, got {pl.__version__}')
        pl.from_arrow(table).write_parquet(path)


def check_defaults(name, path, writer, schema, skip):
    """The shape that each writer's defaults give, as the module docstring says."""
    file = pq.ParquetFile(path)
    md = file.metadata
    want_codec = 'SNAPPY' if writer == 'pyarrow' else 'ZSTD'
    if md.num_row_groups != 1:
        raise ValueError(f'{name}: {md.num_row_groups} row groups, not one')
    for c, field in enumerate(schema):
        column = md.row_group(0).column(c)
        if column.compression != want_codec:
            raise ValueError(f'{name}: column {field.name} is {column.compression}, not {want_codec}')
        level = file.schema.column(c).max_definition_level
        want_level = 1 if writer == 'polars' or field.nullable else 0
        if level != want_level:
            raise ValueError(f'{name}: column {field.name} has definition level {level}, not {want_level}')
        if field.name in skip:
            continue
        dictionary = column.has_dictionary_page
        if writer == 'pyarrow':
            want_dictionary = not pa.types.is_boolean(field.type)
        else:
            want_dictionary = field.name in POLARS_DICTIONARY[name]
        if dictionary != want_dictionary:
            raise ValueError(f'{name}: column {field.name} has_dictionary_page {dictionary}')


def generate_fixture(output, name, writer, schema, columns, queries, skip=()):
    path = output / f'{name}.parquet'
    write(arrow_table(schema, columns), path, writer)
    actual = pq.ParquetFile(path).read(use_threads=False)
    for field in schema:
        if field.name in skip:
            if actual[field.name].to_pylist() != columns[field.name]:
                raise ValueError(f'{name}: column {field.name} does not round-trip')
            continue
        if column_values(actual[field.name]) != expected_values(field, columns[field.name]):
            raise ValueError(f'{name}: column {field.name} does not round-trip with its bits')
    check_defaults(name, path, writer, schema, skip)
    groups = inspect_pages(path, skip)
    for c, col in enumerate(groups[0]):
        col.pop('payload')
        found = col.pop('values')
        field = schema.field(c)
        if field.name not in skip and found != expected_values(field, columns[field.name]):
            raise ValueError(f'{name}: column {field.name} decodes to other values')
    references = {q: dump_reference(path, projection, filter=flt) for q, (projection, flt) in queries.items()}
    reference = output / f'{name}.reference.json'
    write_json(reference, references)
    entry = {'file': path.name, 'rows': len(columns['id']),
             'classification': 'initial_scope' if not skip else 'skips_columns',
             'reference': reference.name, 'writer': writer, 'writer_settings': 'defaults',
             'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
             'reference_sha256': hashlib.sha256(reference.read_bytes()).hexdigest(),
             'row_groups': groups}
    if skip:
        entry['skipped_columns'] = sorted(skip)
    return entry


def generate_defaults(output):
    """The four fixtures of alpha step A7, as manifest entries."""
    fixtures = []
    for writer in ('pyarrow', 'polars'):
        fixtures.append(generate_fixture(output, f'{writer}_defaults', writer, DEFAULTS_SCHEMA,
                                         defaults_columns(ROWS), DEFAULTS_QUERIES))
        fixtures.append(generate_fixture(output, f'{writer}_strings', writer, STRINGS_SCHEMA,
                                         strings_columns(ROWS), STRINGS_QUERIES, STRINGS_SKIP))
    return fixtures
