#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Write the Snappy streams of benchmarks/snappy_speed.vx, and time pinned pyarrow on them.

Eleven raw Snappy blocks of 4 MiB of output each, with 0, 10, ..., 100% of the output from copies
(alpha step A5): copies of every kind, from the token-level encoder of
scripts/generate-snappy-vectors.py. Mostly-copy blocks are limited by tokens per step, and
mostly-literal blocks by bytes moved. Each block is checked against pyarrow's decompression,
then timed with it: the median of 5 runs, in MB/s of output.

    uv run --script scripts/generate-snappy-sweep.py [DIR]    # default /tmp/snappy-sweep
"""
import importlib.util
import random
import sys
import time
from pathlib import Path

import pyarrow as pa

SIZE = 4 * 1024 * 1024
SEED = 20261217


def vectors_module():
    path = Path(__file__).resolve().parent / 'generate-snappy-vectors.py'
    spec = importlib.util.spec_from_file_location('snappy_vectors', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else '/tmp/snappy-sweep')
    out.mkdir(parents=True, exist_ok=True)
    vectors = vectors_module()
    rng = random.Random(SEED)
    print(f'pyarrow {pa.__version__}, {SIZE} bytes of output each, median of 5')
    for percent in range(0, 101, 10):
        block, data = vectors.sweep_block(percent, rng, SIZE).block()
        if pa.decompress(block, decompressed_size=SIZE, codec='snappy', asbytes=True) != data:
            sys.exit(f'error: pyarrow decompresses the {percent}% block to other bytes')
        (out / f'{percent}.snappy').write_bytes(block)
        times = []
        for _ in range(5):
            t = time.perf_counter()
            pa.decompress(block, decompressed_size=SIZE, codec='snappy')
            times.append(time.perf_counter() - t)
        median = sorted(times)[2]
        print(f'{percent:3d}% copies: {len(block):8d} bytes, {SIZE / median / 1e6:7.0f} MB/s')
    print(f'wrote {out}')


if __name__ == '__main__':
    main()
