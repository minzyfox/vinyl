#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Write the ZSTD frames of benchmarks/zstd_speed.vx, and time pinned pyarrow on them.

Five inputs of 4 MiB, each compressed by pyarrow at level 3 (its default, and Polars') and at
level 1, one frame each (alpha step A5b): INT64 column-like values from a few, INT32 values that
count up, English-like text, runs of a few byte values, and random bytes, which compress to raw
blocks. Each frame is checked against pyarrow's decompression, then timed with it: the median
of 5 runs, in MB/s of output.

    uv run --script scripts/generate-zstd-bench.py [DIR]    # default /tmp/zstd-bench
"""
import random
import sys
import time
from pathlib import Path

import pyarrow as pa

SIZE = 4 * 1024 * 1024
SEED = 20261218


def inputs(rng):
    words = [w.to_bytes(8, 'little', signed=True) for w in (0, 7, -1, 1 << 40, 123456789, -42)]
    yield 'int64', b''.join(rng.choice(words) for _ in range(SIZE // 8))
    yield 'int32', b''.join((i * 3).to_bytes(4, 'little') for i in range(SIZE // 4))
    vocabulary = [bytes(rng.choice(b'etaoinshrdlucmfw') for _ in range(rng.randint(2, 9))) for _ in range(400)]
    text = bytearray()
    while len(text) < SIZE:
        text += rng.choice(vocabulary) + b' '
    yield 'text', bytes(text[:SIZE])
    runs = bytearray()
    while len(runs) < SIZE:
        runs += bytes([rng.choice((0, 1, 0x7F, 0xFF))]) * rng.randint(1, 64)
    yield 'runs', bytes(runs[:SIZE])
    yield 'random', rng.randbytes(SIZE)


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else '/tmp/zstd-bench')
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)
    print(f'pyarrow {pa.__version__}, {SIZE} bytes of output each, median of 5')
    for name, data in inputs(rng):
        for level in (3, 1):
            frame = pa.Codec('zstd', compression_level=level).compress(data, asbytes=True)
            if pa.decompress(frame, decompressed_size=SIZE, codec='zstd', asbytes=True) != data:
                sys.exit(f'error: pyarrow decompresses {name} at level {level} to other bytes')
            (out / f'{name}-{level}.zst').write_bytes(frame)
            times = []
            for _ in range(5):
                t = time.perf_counter()
                pa.decompress(frame, decompressed_size=SIZE, codec='zstd')
                times.append(time.perf_counter() - t)
            median = sorted(times)[2]
            print(f'{name:6s} level {level}: {len(frame):8d} bytes, {SIZE / median / 1e6:7.0f} MB/s')
    print(f'wrote {out}')


if __name__ == '__main__':
    main()
