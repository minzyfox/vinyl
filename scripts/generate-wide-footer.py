#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Write a Parquet file with a wide footer, and time pyarrow reading its metadata.

The file has 1,000 required INT32 columns and 100 row groups of one row each, so its footer
holds 100,000 ColumnChunks with statistics. benchmarks/thrift_footer_speed.vx times Vinyl's
Thrift reader on the same file.

    uv run --script scripts/generate-wide-footer.py /tmp/wide.parquet
"""
import argparse
import statistics
import struct
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

COLUMNS = 1000
ROW_GROUPS = 100
RUNS = 20


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    if pa.__version__ != '26.0.1':
        raise SystemExit(f'error: pyarrow {pa.__version__}; this script pins 26.0.1')

    fields = [pa.field(f'c{i:04d}', pa.int32(), nullable=False) for i in range(COLUMNS)]
    table = pa.table([pa.array(list(range(ROW_GROUPS)), pa.int32()) for _ in fields],
                     schema=pa.schema(fields))
    pq.write_table(table, args.path, row_group_size=1, compression='none',
                   use_dictionary=False, write_page_index=False, store_schema=False)

    data = args.path.read_bytes()
    footer = struct.unpack('<I', data[-8:-4])[0]
    times = []
    for _ in range(RUNS):
        start = time.perf_counter()
        meta = pq.read_metadata(args.path)
        times.append(time.perf_counter() - start)
    assert meta.num_row_groups == ROW_GROUPS and meta.num_columns == COLUMNS
    median = statistics.median(times)
    print(f'{args.path}: {len(data)} bytes, footer {footer} bytes, '
          f'{ROW_GROUPS} row groups x {COLUMNS} columns')
    print(f'pyarrow {pa.__version__} read_metadata: median {median * 1000:.2f} ms of {RUNS} '
          f'({footer / median / 1e6:.0f} MB/s), file read and full decode')


if __name__ == '__main__':
    main()
