#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Generate tests/vx/snappy_vectors.vx: Snappy blocks for src/codec/snappy.vx, checked against
pinned pyarrow's Snappy.

Three kinds of vector:

- edge cases from a token-level encoder written here: every tag kind, every length encoding of a
  literal, the shortest and longest copy of each kind, the largest offset of each, and copies
  that overlap the bytes they write;
- a sweep of the share of output that copies produce, from 0 to 100% in steps of 10, at 2048
  bytes each, with copies of every kind (milestone A5 in docs/TODO.md);
- blocks that pyarrow's compressor wrote, from inputs of random, repeated and column-like bytes.

pyarrow decompresses every good block, and must give the bytes the encoder meant. Then the
malformed blocks: each has the error kind and file offset that the Vx decoder must report, and
pyarrow must refuse each one too: its codec, or for a length other than the page's, its Parquet
reader.

    uv run --script scripts/generate-snappy-vectors.py           # rewrite the test
    uv run --script scripts/generate-snappy-vectors.py --check   # fail if it is out of date
"""
import argparse
import importlib.metadata
import random
import sys
from pathlib import Path

import pyarrow as pa

PYARROW_VERSION = '26.0.1'
SEED = 20261216
SWEEP_BYTES = 2048
OUT = Path(__file__).resolve().parent.parent / 'tests' / 'vx' / 'snappy_vectors.vx'

# Error kinds, as error_kind_code in src/error.vx.
TRUNCATED, BAD_LENGTH, MALFORMED = 2, 4, 5


def varint(n):
    out = bytearray()
    while True:
        b = n & 127
        n >>= 7
        if n:
            out.append(b | 128)
        else:
            out.append(b)
            return bytes(out)


def literal(data, extra=None):
    """A literal token. `extra` forces the number of length bytes (0 to 4); by default the
    shortest form."""
    n = len(data) - 1
    if extra is None:
        extra = 0 if n < 60 else (n.bit_length() + 7) // 8
    if extra == 0:
        assert n < 60
        return bytes([n << 2]) + data
    return bytes([(59 + extra) << 2]) + n.to_bytes(extra, 'little') + data


def copy1(length, offset):
    assert 4 <= length <= 11 and 0 <= offset < 2048
    return bytes([((offset >> 8) << 5) | ((length - 4) << 2) | 1, offset & 255])


def copy2(length, offset):
    assert 1 <= length <= 64 and 0 <= offset < 65536
    return bytes([((length - 1) << 2) | 2]) + offset.to_bytes(2, 'little')


def copy4(length, offset):
    assert 1 <= length <= 64 and 0 <= offset < 2**32
    return bytes([((length - 1) << 2) | 3]) + offset.to_bytes(4, 'little')


class Builder:
    """Tokens and the output they mean, built side by side."""
    def __init__(self):
        self.tokens = bytearray()
        self.out = bytearray()

    def lit(self, data, extra=None):
        self.tokens += literal(data, extra)
        self.out += data
        return self

    def copy(self, token, length, offset):
        self.tokens += token(length, offset)
        if offset >= length:
            start = len(self.out) - offset
            self.out += self.out[start:start + length]
        else:
            for _ in range(length):
                self.out.append(self.out[-offset])
        return self

    def block(self):
        return varint(len(self.out)) + bytes(self.tokens), bytes(self.out)


def fill(n, seed):
    return bytes(random.Random(seed).randrange(256) for _ in range(n))


def long_prefix(n, seed):
    """At least `n` bytes of output from few tokens: 251 random bytes, then copies of them. 251 is
    prime, so a copy whose offset were misread would read another byte."""
    b = Builder().lit(fill(251, seed))
    while len(b.out) < n:
        b.copy(copy2, 64, 251)
    return b


def edge_cases():
    cases = []

    def case(name, b):
        cases.append((name,) + b.block())

    case('empty output', Builder())
    case('one literal byte', Builder().lit(b'x'))
    case('literal of 60, the longest inline length', Builder().lit(fill(60, 1)))
    case('literal of 61, one length byte', Builder().lit(fill(61, 2)))
    case('literal of 256, one length byte', Builder().lit(fill(256, 3)))
    case('literal of 257, two length bytes', Builder().lit(fill(257, 4)))
    case('literal of 3 with two length bytes', Builder().lit(fill(3, 5), extra=2))
    case('literal of 9 with three length bytes', Builder().lit(fill(9, 5), extra=3))
    case('literal of 5 with four length bytes', Builder().lit(fill(5, 6), extra=4))
    case('literal of 1 with one length byte', Builder().lit(b'y', extra=1))
    case('copy1 of 4, offset 1', Builder().lit(b'a').copy(copy1, 4, 1))
    case('copy1 of 11, offset 2047', long_prefix(2047, 7).copy(copy1, 11, 2047))
    case('copy1 of 8, offset 3, overlapping', Builder().lit(b'abc').copy(copy1, 8, 3))
    case('copy2 of 1', Builder().lit(b'pq').copy(copy2, 1, 2))
    case('copy2 of 64, offset 1, a run', Builder().lit(b'z').copy(copy2, 64, 1))
    case('copy2 of 64, offset 65535', long_prefix(65535, 8).copy(copy2, 64, 65535))
    case('copy2 of 7, offset 2, overlapping', Builder().lit(b'01').copy(copy2, 7, 2))
    case('copy4 of 64, offset 70000', long_prefix(70000, 9).copy(copy4, 64, 70000))
    case('copy4 of 1, offset 1', Builder().lit(b'k').copy(copy4, 1, 1))
    case('copy reaching the first byte', Builder().lit(fill(40, 10)).copy(copy2, 40, 40))
    case('copy offset 64 of length 64', Builder().lit(fill(64, 11)).copy(copy2, 64, 64))
    b = Builder().lit(b'a')
    for _ in range(200):
        b.copy(copy2, 64, 1)
    case('a run of 12801 bytes', b)
    return cases


def sweep_case(percent, rng):
    return (f'{percent}% copies', *sweep_block(percent, rng, SWEEP_BYTES).block())


def sweep_block(percent, rng, size):
    """`size` bytes of output, about `percent`% of them from copies, with copies of every kind.
    The first byte must be a literal. scripts/generate-snappy-sweep.py uses it too."""
    b = Builder().lit(bytes([rng.randrange(256)]))
    copied = 0
    while len(b.out) < size:
        room = size - len(b.out)
        if copied * 100 < percent * len(b.out):
            kind = rng.choice((copy1, copy2, copy4))
            if kind is copy1:
                length = rng.randint(4, 11)
                offset = rng.randint(1, min(len(b.out), 2047))
            else:
                length = rng.randint(1, 64)
                offset = rng.randint(1, len(b.out) if kind is copy4 else min(len(b.out), 65535))
            length = min(length, room)
            if kind is copy1 and length < 4:
                kind = copy2
            b.copy(kind, length, offset)
            copied += length
        else:
            length = min(rng.randint(1, 80), room)
            b.lit(bytes(rng.randrange(256) for _ in range(length)))
    return b


def pyarrow_cases():
    rng = random.Random(SEED + 1)
    inputs = [
        ('pyarrow: 1500 random bytes', fill(1500, 12)),
        ('pyarrow: 100000 zeros', bytes(100000)),
        ('pyarrow: repeated text', b'the quick brown fox jumps over the lazy dog. ' * 400),
        ('pyarrow: INT32 values 0 to 1999', b''.join(i.to_bytes(4, 'little') for i in range(2000))),
        ('pyarrow: INT64 values from a few', b''.join(rng.choice((7, -1, 1 << 40)).to_bytes(8, 'little', signed=True)
                                                     for _ in range(3000))),
    ]
    return [(name, pa.compress(data, codec='snappy', asbytes=True), data) for name, data in inputs]


def malformed_cases():
    """(name, block, expected length, kind, offset of the error in the block)."""
    lit3 = varint(3) + literal(b'abc')
    return [
        ('no bytes at all', b'', 0, TRUNCATED, 0),
        ('a length that ends early', bytes([0x80]), 0, TRUNCATED, 0),
        ('a length of 33 bits', bytes([0xFF, 0xFF, 0xFF, 0xFF, 0x1F]), 0, MALFORMED, 0),
        ('a length other than the page size', lit3, 4, BAD_LENGTH, 0),
        ('a literal length byte past the end', varint(100) + bytes([60 << 2]), 100, TRUNCATED, 1),
        ('a literal past the end', varint(10) + bytes([9 << 2]) + b'abc', 10, TRUNCATED, 1),
        ('a literal past the length', varint(2) + literal(b'abc'), 2, BAD_LENGTH, 1),
        ('a copy1 offset past the end', varint(8) + literal(b'abcd') + bytes([0x01]), 8, TRUNCATED, 6),
        ('a copy2 offset past the end', varint(8) + literal(b'abcd') + bytes([0x0E, 0x01]), 8, TRUNCATED, 6),
        ('a copy4 offset past the end', varint(8) + literal(b'abcd') + bytes([0x0F, 1, 0, 0]), 8, TRUNCATED, 6),
        ('a copy with offset 0', varint(8) + literal(b'abcd') + copy2(4, 0), 8, MALFORMED, 6),
        ('a copy before the output', varint(8) + literal(b'abcd') + copy2(4, 5), 8, MALFORMED, 6),
        ('a copy1 before the output', varint(12) + literal(b'abcd') + copy1(8, 1000), 12, MALFORMED, 6),
        ('a copy past the length', varint(6) + literal(b'abcd') + copy2(4, 4), 6, BAD_LENGTH, 6),
        ('a token after the output is full', lit3 + literal(b'd'), 3, BAD_LENGTH, 5),
        ('a block that ends early', varint(8) + literal(b'abc'), 8, TRUNCATED, 5),
    ]


# Malformed blocks that the codec accepts and the Parquet reader refuses.
PAGE_CHECKS = {'a length other than the page size'}


def reference_decompress(block, size):
    return pa.decompress(block, decompressed_size=size, codec='snappy', asbytes=True)


def refused(block, size):
    try:
        reference_decompress(block, size)
    except (OSError, ValueError, pa.ArrowException):
        return True
    return False


def fnv(data):
    """FNV-1a over bytes, 64 bits. tests/vx/snappy_vectors.vx computes the same."""
    h = 14695981039346656037
    for b in data:
        h = ((h ^ b) * 1099511628211) & ((1 << 64) - 1)
    return h


def vectors():
    rng = random.Random(SEED)
    good = edge_cases() + [sweep_case(p, rng) for p in range(0, 101, 10)] + pyarrow_cases()
    for name, block, out in good:
        if reference_decompress(block, len(out)) != out:
            sys.exit(f'error: pyarrow decompresses "{name}" to other bytes')
    bad = malformed_cases()
    for name, block, size, _kind, _at in bad:
        if name in PAGE_CHECKS:
            # Arrow's codec decompresses a block shorter than its buffer; Arrow's Parquet reader
            # then refuses the page ("Page didn't decompress to expected size").
            if refused(block, size - 1) or len(reference_decompress(block, size - 1)) != size - 1:
                sys.exit(f'error: "{name}" does not hold one byte fewer than its page size')
        elif not refused(block, size):
            sys.exit(f'error: pyarrow accepts the malformed block "{name}"')
    return good, bad


def render():
    good, bad = vectors()
    lines = [
        '// Generated by scripts/generate-snappy-vectors.py; do not edit.',
        f'// pyarrow {PYARROW_VERSION} (Snappy), seed {SEED}: {len(good)} blocks and {len(bad)} malformed blocks.',
        '//',
        '// Each good block decompresses with src/codec/snappy.vx to the bytes that pinned pyarrow',
        '// gives: their length and FNV-1a digest. Each malformed block is refused with its error kind',
        '// and file offset, and pyarrow refuses it too. It prints "snappy_vectors: ok".',
        (Path(__file__).resolve().parent / 'snappy_vectors_main.vx.in').read_text().rstrip(),
        '',
        'fn main() -> i32 {',
    ]
    for name, block, out in good:
        lines.append(f'  // {name}')
        lines.append(f'  good("{block.hex(" ")}", {len(out)}u64, {fnv(out)}u64);')
    for name, block, size, kind, at in bad:
        lines.append(f'  // {name}')
        lines.append(f'  bad("{block.hex(" ")}", {size}u64, {kind}, {at}u64);')
    lines += ['  println!("snappy_vectors: ok");', '  return 0;', '}', '']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true', help='fail if the test is out of date')
    args = parser.parse_args()
    have = importlib.metadata.version('pyarrow')
    if have != PYARROW_VERSION:
        sys.exit(f'error: pyarrow {have}; this script pins {PYARROW_VERSION}')
    text = render()
    if args.check:
        if OUT.read_text() != text:
            sys.exit(f'error: {OUT} is out of date; rerun scripts/generate-snappy-vectors.py')
        print(f'{OUT} is up to date')
        return
    OUT.write_text(text)
    print(f'wrote {OUT}')


if __name__ == '__main__':
    main()
