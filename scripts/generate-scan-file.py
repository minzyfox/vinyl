#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1", "polars==2.2.0", "numpy>=2.3"]
# ///
"""Write a large Parquet file for the data-read benchmarks.

Two columns: `id` INT32, the row number, and `value` FLOAT, spread evenly over [0, 100) by a
multiplicative hash of the row number, so `value < 1` keeps about 1% of the rows and
`value < 50` about half. The default is 125,000,000 rows: 1,000,000,000 bytes of values. The
file is not kept in the repository. `--writer` chooses how the table is written:

    plain    milestone 1's scope, as in the fixtures: required columns, PLAIN, uncompressed,
             V1 data pages, no dictionary, in row groups of 8,000,000 rows (the default)
    pyarrow  pinned pyarrow's `write_table` with its default settings
    polars   pinned Polars' `write_parquet` with its default settings

With `pyarrow` and `polars` the columns are optional, as each writer makes them by default,
though no row is null.

    uv run --script scripts/generate-scan-file.py /tmp/scan.parquet
    uv run --script scripts/generate-scan-file.py /tmp/scan-pyarrow.parquet --writer pyarrow
    uv run --script scripts/generate-scan-file.py /tmp/scan.parquet --rows 1000000
"""
import argparse
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

ROW_GROUP = 8_000_000
SCHEMA = pa.schema([pa.field('id', pa.int32(), nullable=False),
                    pa.field('value', pa.float32(), nullable=False)])
SETTINGS = dict(version='1.0', use_dictionary=False, compression='NONE',
                column_encoding='PLAIN', data_page_version='1.0', write_statistics=True,
                store_schema=False, write_page_index=False, write_page_checksum=False,
                use_byte_stream_split=False)


def values_of(ids):
    """`value` of each row: (id * 2654435761 mod 2^32) / 2^32 * 100, as a float32."""
    h = (ids.astype(np.uint64) * np.uint64(2654435761)) & np.uint64(0xFFFFFFFF)
    return (h.astype(np.float64) / 4294967296.0 * 100.0).astype(np.float32)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('path', type=Path)
    parser.add_argument('--rows', type=int, default=125_000_000)
    parser.add_argument('--writer', choices=['plain', 'pyarrow', 'polars'], default='plain')
    args = parser.parse_args()
    if pa.__version__ != '26.0.1':
        raise SystemExit(f'error: pyarrow {pa.__version__}; this script pins 26.0.1')
    if not 0 < args.rows < 2**31:
        raise SystemExit('error: --rows must be between 1 and 2^31 - 1')

    if args.writer == 'plain':
        with pq.ParquetWriter(args.path, SCHEMA, **SETTINGS) as writer:
            start = 0
            while start < args.rows:
                n = min(ROW_GROUP, args.rows - start)
                ids = np.arange(start, start + n, dtype=np.int32)
                table = pa.table([pa.array(ids), pa.array(values_of(ids))], schema=SCHEMA)
                writer.write_table(table, row_group_size=n)
                start += n
    else:
        ids = np.arange(0, args.rows, dtype=np.int32)
        values = values_of(ids)
        if args.writer == 'pyarrow':
            pq.write_table(pa.table({'id': ids, 'value': values}), args.path)
        else:
            import polars as pl
            if pl.__version__ != '2.2.0':
                raise SystemExit(f'error: polars {pl.__version__}; this script pins 2.2.0')
            pl.DataFrame({'id': ids, 'value': values}).write_parquet(args.path)

    meta = pq.ParquetFile(args.path).metadata
    size = args.path.stat().st_size
    print(f'{args.path}: {size} bytes, {meta.num_rows} rows in {meta.num_row_groups} row groups, '
          f'written by {args.writer}, pyarrow {pa.__version__}, numpy {np.__version__}')
    for k in range(meta.num_columns):
        c = meta.row_group(0).column(k)
        print(f'  {c.path_in_schema}: {c.compression}, {"/".join(sorted(set(c.encodings)))}, '
              f'{meta.schema.column(k).max_definition_level and "optional" or "required"}')


if __name__ == '__main__':
    main()
