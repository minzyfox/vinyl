# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Generate and verify the initial supported Parquet fixtures and references."""
import argparse
import hashlib
import struct
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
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
    count = generate_variants(output, SETTINGS)
    manifest['case_manifest'] = 'cases.manifest.json'
    write_json(output / 'manifest.json', manifest)
    print(f'Generated and verified {len(manifest["fixtures"])} initial fixtures and {count} negative cases in {output}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('fixtures/generated'))
    generate(parser.parse_args().output)
