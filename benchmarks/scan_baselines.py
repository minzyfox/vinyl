#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1", "polars==2.2.0", "numpy>=2.3"]
# ///
"""Time pyarrow and Polars on one scan of a file from scripts/generate-scan-file.py.

One reader and one scan per process, so the peak memory is that scan's. The scans are the ones
benchmarks/scan_speed.vx runs:

    full   both columns, no filter
    id     the `id` column only
    lt1    both columns where value < 1.0  (about 1% of the rows)
    lt50   both columns where value < 50.0 (about half)

Readers: `pyarrow` (`read_table` with its default threads), `pyarrow1` (one thread), `polars`
(`scan_parquet(..).collect()` with its default threads) and `polars1` (one thread). It prints the
first run, the median of the runs after it, the rows, a checksum of the values (the rows, the
sum of `id`, and the wrapping sum of the bits of `value`), and the peak resident memory above
what the process held before the first run. Run it with

    uv run --script benchmarks/scan_baselines.py /tmp/scan.parquet pyarrow lt1

`--versions` prints the readers' versions, and `--layout FILE` the file's row groups and each
column's codec, encodings and repetition (benchmarks/scan_report.sh prints both).
"""
import argparse
import os
import resource
import statistics
import sys
import time


def peak_bytes():
    # macOS reports ru_maxrss in bytes, Linux in KiB.
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r if sys.platform == 'darwin' else r * 1024


def checksum(ids, values):
    import numpy as np
    rows = len(values)
    id_sum = int(ids.astype(np.int64).sum()) if ids is not None else 0
    bits = values.view(np.uint32).astype(np.uint64).sum() & np.uint64(0xFFFFFFFFFFFFFFFF)
    return rows, id_sum, int(bits)


def describe(argv):
    import numpy as np
    import pyarrow as pa
    import pyarrow.parquet as pq
    import polars as pl
    if argv[0] == '--versions':
        print(f'readers: pyarrow {pa.__version__}, polars {pl.__version__}, numpy {np.__version__}, '
              f'Python {sys.version.split()[0]}')
        return
    meta = pq.ParquetFile(argv[1]).metadata
    print(f'layout: {meta.num_rows} rows in {meta.num_row_groups} row groups, written by '
          f'{meta.created_by}')
    for k in range(meta.num_columns):
        c = meta.row_group(0).column(k)
        rep = 'optional' if meta.schema.column(k).max_definition_level else 'required'
        print(f'  {c.path_in_schema}: {meta.schema.column(k).physical_type}, {rep}, '
              f'{c.compression}, {"/".join(sorted(set(c.encodings)))}')


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ('--versions', '--layout'):
        return describe(sys.argv[1:])
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('path')
    parser.add_argument('reader', choices=['pyarrow', 'pyarrow1', 'polars', 'polars1'])
    parser.add_argument('scan', choices=['full', 'id', 'lt1', 'lt50'])
    parser.add_argument('--runs', type=int, default=5)
    args = parser.parse_args()
    if args.reader == 'polars1':
        os.environ['POLARS_MAX_THREADS'] = '1'

    import numpy as np
    import pyarrow as pa
    import pyarrow.parquet as pq
    import polars as pl
    columns = ['id'] if args.scan == 'id' else ['id', 'value']
    limit = {'lt1': 1.0, 'lt50': 50.0}.get(args.scan)

    def run():
        if args.reader.startswith('pyarrow'):
            filters = [('value', '<', limit)] if limit is not None else None
            t = pq.read_table(args.path, columns=columns, filters=filters,
                              use_threads=args.reader == 'pyarrow')
            ids = t.column('id').to_numpy()
            values = t.column('value').to_numpy() if 'value' in columns else None
        else:
            lf = pl.scan_parquet(args.path)
            if limit is not None:
                lf = lf.filter(pl.col('value') < limit)
            t = lf.select(columns).collect()
            ids = t['id'].to_numpy()
            values = t['value'].to_numpy() if 'value' in columns else None
        return ids, values

    base = peak_bytes()
    times = []
    out = None
    for _ in range(args.runs + 1):
        start = time.perf_counter()
        out = run()
        times.append((time.perf_counter() - start) * 1000.0)
        if _ < args.runs:
            out = None
    peak = peak_bytes() - base
    ids, values = out
    if values is None:
        rows, id_sum, bits = len(ids), int(ids.astype(np.int64).sum()), 0
    else:
        rows, id_sum, bits = checksum(ids, values)
    version = pa.__version__ if args.reader.startswith('pyarrow') else pl.__version__
    print(f'{args.reader} {version} {args.scan}: first {times[0]:.1f} ms, median '
          f'{statistics.median(times[1:]):.1f} ms of {args.runs}, rows {rows}, '
          f'checksum {id_sum} {bits}, peak +{peak // (1 << 20)} MiB')


if __name__ == '__main__':
    main()
