#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1", "numpy>=2.3"]
# ///
"""Write a Parquet file for the selective-decode benchmark (benchmarks/selective_decode.vx).

A filter column and one output column of each way a page stores its values, so a filter on
`key` selects any fraction of the rows, and each output column is decoded at that selectivity:

    key      INT32 required, PLAIN       a multiplicative hash of the row number mod 100,000,
                                         so `key < k` keeps about k / 100,000 of the rows
    plain    INT64 required, PLAIN       the row number
    opt      DOUBLE optional, PLAIN      the row number / 2, null in 1 row of 10
    dict     INT32 required, dictionary  1,000 values (indexes of 10 bits)
    optdict  INT64 optional, dictionary  1,000 values, null in 1 row of 10

Uncompressed V1 pages of pyarrow's default size (1 MiB), with row groups of 1,000,000 rows,
pyarrow's default. The default is 16,000,000 rows. The file is not kept in the repository.

    uv run --script scripts/generate-selective-file.py /tmp/selective.parquet
"""
import argparse
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

ROW_GROUP = 1_000_000
SCHEMA = pa.schema([pa.field('key', pa.int32(), nullable=False),
                    pa.field('plain', pa.int64(), nullable=False),
                    pa.field('opt', pa.float64()),
                    pa.field('dict', pa.int32(), nullable=False),
                    pa.field('optdict', pa.int64())])
SETTINGS = dict(version='2.6', use_dictionary=['dict', 'optdict'], compression='NONE',
                data_page_version='1.0', write_statistics=True, store_schema=False,
                write_page_index=False, write_page_checksum=False, use_byte_stream_split=False)


def table_of(start, n):
    ids = np.arange(start, start + n, dtype=np.int64)
    key = ((ids.astype(np.uint64) * np.uint64(2654435761)) & np.uint64(0xFFFFFFFF)) % np.uint64(100_000)
    null = ids % 10 == 0
    small = (ids * 7919) % 1000
    return pa.table([pa.array(key.astype(np.int32)), pa.array(ids),
                     pa.array(ids / 2.0, mask=null), pa.array(small.astype(np.int32)),
                     pa.array(small * 1_000_003, mask=null)], schema=SCHEMA)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('path', type=Path)
    parser.add_argument('--rows', type=int, default=16_000_000)
    args = parser.parse_args()
    if pa.__version__ != '26.0.1':
        raise SystemExit(f'error: pyarrow {pa.__version__}; this script pins 26.0.1')
    if not 0 < args.rows < 2**31:
        raise SystemExit('error: --rows must be between 1 and 2^31 - 1')
    with pq.ParquetWriter(args.path, SCHEMA, **SETTINGS) as writer:
        start = 0
        while start < args.rows:
            n = min(ROW_GROUP, args.rows - start)
            writer.write_table(table_of(start, n), row_group_size=n)
            start += n
    meta = pq.ParquetFile(args.path).metadata
    rg = meta.row_group(0)
    encodings = {rg.column(c).path_in_schema: rg.column(c).encodings for c in range(rg.num_columns)}
    # key, plain and opt hold PLAIN values; dict and optdict dictionary indexes.
    if (any('RLE_DICTIONARY' in encodings[c] for c in ('key', 'plain', 'opt'))
            or any('RLE_DICTIONARY' not in encodings[c] for c in ('dict', 'optdict'))):
        raise SystemExit(f'error: unexpected encodings {encodings}')
    print(f'{args.path}: {args.path.stat().st_size} bytes, {meta.num_rows} rows in '
          f'{meta.num_row_groups} row groups, pyarrow {pa.__version__}, numpy {np.__version__}')
    print(encodings)


if __name__ == '__main__':
    main()
