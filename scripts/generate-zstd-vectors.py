#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Generate tests/vx/zstd_vectors.vx: ZSTD frames for src/codec/zstd.vx, checked against pinned
pyarrow's ZSTD (libzstd).

Three kinds of vector:

- frames that pyarrow's compressor wrote, at several levels, from inputs of random, repeated and
  column-like bytes, some over 128 KiB (several blocks, repeated tables and Huffman trees) and some
  over the window of their level (a window descriptor in place of a single segment);
- frames built here: raw and RLE blocks, a frame with no content size, a checksum, a skippable
  frame, several frames back to back, and a compressed block of RLE sequence tables whose match
  repeats a byte;
- malformed frames, each with the error kind and file offset that the Vx decoder must report.

pyarrow decompresses every good frame, and must give the bytes the generator meant. pyarrow must
refuse each malformed frame too: its codec, or for frames that end before the page's size, its
Parquet reader.

    uv run --script scripts/generate-zstd-vectors.py           # rewrite the test
    uv run --script scripts/generate-zstd-vectors.py --check   # fail if it is out of date
"""
import argparse
import importlib.metadata
import random
import sys
from pathlib import Path

import pyarrow as pa

PYARROW_VERSION = '26.0.1'
SEED = 20261218
OUT = Path(__file__).resolve().parent.parent / 'tests' / 'vx' / 'zstd_vectors.vx'

# Error kinds, as error_kind_code in src/error.vx.
TRUNCATED, BAD_LENGTH, MALFORMED, UNSUPPORTED = 2, 4, 5, 6

MAGIC = (0xFD2FB528).to_bytes(4, 'little')
M64 = (1 << 64) - 1


def xxh64(data):
    """XXH64 with seed 0, as the ZSTD checksum uses."""
    p1, p2, p3, p4, p5 = (11400714785074694791, 14029467366897019727, 1609587929392839161,
                          9650029242287828579, 2870177450012600261)

    def rotl(x, r):
        return ((x << r) | (x >> (64 - r))) & M64

    def rnd(acc, lane):
        return (rotl((acc + lane * p2) & M64, 31) * p1) & M64

    def merge(acc, v):
        return ((acc ^ rnd(0, v)) * p1 + p4) & M64

    n = len(data)
    i = 0
    if n >= 32:
        v = [(p1 + p2) & M64, p2, 0, (-p1) & M64]
        while n - i >= 32:
            for k in range(4):
                v[k] = rnd(v[k], int.from_bytes(data[i + 8 * k:i + 8 * k + 8], 'little'))
            i += 32
        h = (rotl(v[0], 1) + rotl(v[1], 7) + rotl(v[2], 12) + rotl(v[3], 18)) & M64
        for k in range(4):
            h = merge(h, v[k])
    else:
        h = p5
    h = (h + n) & M64
    while n - i >= 8:
        h ^= rnd(0, int.from_bytes(data[i:i + 8], 'little'))
        h = (rotl(h, 27) * p1 + p4) & M64
        i += 8
    if n - i >= 4:
        h ^= (int.from_bytes(data[i:i + 4], 'little') * p1) & M64
        h = (rotl(h, 23) * p2 + p3) & M64
        i += 4
    while i < n:
        h ^= (data[i] * p5) & M64
        h = (rotl(h, 11) * p1) & M64
        i += 1
    h ^= h >> 33
    h = (h * p2) & M64
    h ^= h >> 29
    h = (h * p3) & M64
    h ^= h >> 32
    return h


def block_header(last, kind, size):
    return ((size << 3) | (kind << 1) | int(last)).to_bytes(3, 'little')


def raw_block(data, last=True):
    return block_header(last, 0, len(data)) + data


def rle_block(byte, count, last=True):
    return block_header(last, 1, count) + bytes([byte])


def header(content_size=None, checksum=False, window=0x00):
    """A frame header: with a content size, a single segment of 1 to 4 bytes of size; without
    one, the window descriptor `window` (0 is 1 KiB)."""
    if content_size is None:
        return MAGIC + bytes([int(checksum) << 2, window])
    if content_size < 256:
        return MAGIC + bytes([0x20 | (int(checksum) << 2), content_size])
    return MAGIC + bytes([0xA0 | (int(checksum) << 2)]) + content_size.to_bytes(4, 'little')


def seq_block(literals, of_code, last=True):
    """A compressed block of `literals` (raw) and one sequence, with every table in RLE mode:
    literal length code len(literals) (at most 15, no extra bits), match length code 1 (a match
    of 4), and offset code `of_code`, whose extra bits are all 0, so its offset value is
    2^of_code and its offset 2^of_code - 3."""
    assert len(literals) <= 15 and of_code in (2, 3, 4, 5)
    body = bytes([len(literals) << 3]) + literals
    # One sequence; LL, OF and ML in RLE mode; their symbols; then `of_code` zero bits and the
    # end mark.
    body += bytes([1, 0x54, len(literals), of_code, 1, 1 << of_code])
    return block_header(last, 2, len(body)) + body


def fill(n, seed):
    return random.Random(seed).randbytes(n)


def column_like(n, seed):
    rng = random.Random(seed)
    words = [rng.choice((0, 7, -1, 1 << 40, rng.randrange(1 << 20))) for _ in range(n // 8)]
    return b''.join(w.to_bytes(8, 'little', signed=True) for w in words)


def few_words(n, seed):
    """`n` bytes of 8-byte words, each one of four, most of them 0."""
    rng = random.Random(seed)
    words = [w.to_bytes(8, 'little', signed=True) for w in (0, 7, -1, 1 << 40)]
    return b''.join(rng.choices(words, weights=(94, 2, 2, 2), k=n // 8))


def runs(n, seed):
    """At least `n` bytes of runs of 1 to 64 bytes, each of one of four values."""
    rng = random.Random(seed)
    out = bytearray()
    while len(out) < n:
        out += bytes([rng.choice((0, 1, 0x7F, 0xFF))]) * rng.randint(1, 64)
    return bytes(out)


def pyarrow_cases():
    inputs = [
        ('no bytes', b'', 3),
        ('a short text', b'hello hello hello hello', 3),
        ('1500 random bytes', fill(1500, 1), 3),
        ('100000 zeros', bytes(100000), 3),
        ('repeated text', b'the quick brown fox jumps over the lazy dog. ' * 400, 3),
        ('INT32 values 0 to 2999', b''.join(i.to_bytes(4, 'little') for i in range(3000)), 3),
        ('INT64 column-like values', column_like(24000, 2), 3),
        ('INT64 column-like values, level 1', column_like(24000, 3), 1),
        ('INT64 column-like values, level 19', column_like(24000, 4), 19),
        ('INT64 column-like values, level -5', column_like(24000, 5), -5),
        ('300000 bytes of four words, several blocks', few_words(300000, 6), 3),
        ('about 300000 bytes of runs, several blocks', runs(300000, 7), 9),
        ('2 MiB over a 512 KiB window', (fill(4096, 8) + bytes(4096)) * 256, 1),
    ]
    return [(f'pyarrow: {name}', compress(data, level), data) for name, data, level in inputs]


def compress(data, level):
    """`data` compressed by pyarrow's ZSTD codec at `level`, as one frame."""
    return pa.Codec('zstd', compression_level=level).compress(data, asbytes=True)


def built_cases():
    text = b'parquet pages in zstd frames'
    checked = header(len(text), checksum=True) + raw_block(text)
    checked += (xxh64(text) & 0xFFFFFFFF).to_bytes(4, 'little')
    skippable = (0x184D2A53).to_bytes(4, 'little') + (5).to_bytes(4, 'little') + b'12345'
    two = compress(b'first frame ' * 20, 3) + skippable + compress(b'second frame ' * 30, 3)
    return [
        ('a raw block', header(5) + raw_block(b'abcde'), b'abcde'),
        ('an RLE block', header(200) + rle_block(0x7A, 200), b'z' * 200),
        ('an empty raw block, then an RLE block', header(4) + raw_block(b'', last=False) + rle_block(1, 4),
         b'\x01' * 4),
        ('no content size, three blocks', header(None, window=0x10) + raw_block(b'ab', last=False)
         + rle_block(0x63, 1000, last=False) + raw_block(b'de'), b'ab' + b'c' * 1000 + b'de'),
        ('a checksum', checked, text),
        ('a skippable frame first', skippable + header(3) + raw_block(b'xyz'), b'xyz'),
        ('two frames with a skippable frame between', two, b'first frame ' * 20 + b'second frame ' * 30),
        ('a sequence that repeats a byte', header(None) + seq_block(b'abcd', 2), b'abcddddd'),
        ('a sequence with offset 5', header(None) + seq_block(b'abcdefgh', 3), b'abcdefghdefg'),
    ]


def malformed_cases():
    """(name, frames, expected length, kind, offset of the error in the frames)."""
    good = header(5) + raw_block(b'abcde')
    pages = compress(column_like(24000, 9), 3)
    # A frame of 16 raw bytes, then a frame whose match reaches 13 bytes back, into the first.
    reach = header(16) + raw_block(b'0123456789abcdef') + header(None) + seq_block(b'wxyz', 4)
    return [
        ('a magic number that ends early', MAGIC[:2], 1, TRUNCATED, 0),
        ('another magic number', b'\x29' + MAGIC[1:] + bytes(3), 1, MALFORMED, 0),
        ('a frame header that ends early', MAGIC + b'\xa0\x01', 1, TRUNCATED, 0),
        ('the reserved bit', MAGIC + b'\x28\x05' + raw_block(b'abcde'), 5, MALFORMED, 0),
        ('a dictionary id', MAGIC + b'\x21\x07\x05' + raw_block(b'abcde'), 5, UNSUPPORTED, 0),
        ('a content size past the page', header(6) + raw_block(b'abcdef'), 5, BAD_LENGTH, 0),
        ('a block header that ends early', header(5) + b'\x29\x00', 5, TRUNCATED, 6),
        ('the reserved block type', header(5) + block_header(True, 3, 5) + b'abcde', 5, MALFORMED, 6),
        ('a block larger than its frame', header(5) + raw_block(b'abcdef'), 5, MALFORMED, 6),
        ('a raw block past the end', header(5) + block_header(True, 0, 5) + b'abc', 5, TRUNCATED, 6),
        ('an RLE block with no byte', header(5) + block_header(True, 1, 5), 5, TRUNCATED, 6),
        ('a block past the page', header(None) + rle_block(1, 9), 5, BAD_LENGTH, 6),
        ('literals past the page', header(None) + seq_block(b'abcdefgh', 3), 6, BAD_LENGTH, 6),
        ('a match past the page', header(None) + seq_block(b'abcd', 2), 6, BAD_LENGTH, 6),
        ('a compressed block of garbage', header(None) + block_header(True, 2, 4) + b'\xff\xff\xff\xff', 5,
         MALFORMED, 6),
        ('a compressed block cut short', pages[:len(pages) // 2], 24000, TRUNCATED, 7),
        ('a match before its frame', reach, 24, MALFORMED, 6 + 19 + 6),
        ('output short of its content size', header(6) + raw_block(b'abcde'), 6, MALFORMED, 0),
        ('a checksum that does not match', header(5, checksum=True) + raw_block(b'abcde') + bytes(4), 5,
         MALFORMED, 14),
        ('a checksum that ends early', header(5, checksum=True) + raw_block(b'abcde') + b'\x01', 5, TRUNCATED, 14),
        ('a skippable frame past the end', (0x184D2A50).to_bytes(4, 'little') + (9).to_bytes(4, 'little') + b'abc',
         0, TRUNCATED, 0),
        ('bytes after the last frame', good + b'\x28\xb5', 5, TRUNCATED, 14),
        ('frames that end before the page size', good, 6, TRUNCATED, 14),
    ]


# Malformed frames that the codec accepts and the Parquet reader refuses.
PAGE_CHECKS = {'frames that end before the page size'}


def reference_decompress(frames, size):
    return pa.decompress(frames, decompressed_size=size, codec='zstd', asbytes=True)


def refused(frames, size):
    try:
        reference_decompress(frames, size)
    except (OSError, ValueError, pa.ArrowException):
        return True
    return False


def fnv(data):
    """FNV-1a over bytes, 64 bits. tests/vx/zstd_vectors.vx computes the same."""
    h = 14695981039346656037
    for b in data:
        h = ((h ^ b) * 1099511628211) & M64
    return h


def vectors():
    good = pyarrow_cases() + built_cases()
    for name, frames, out in good:
        if reference_decompress(frames, len(out)) != out:
            sys.exit(f'error: pyarrow decompresses "{name}" to other bytes')
    bad = malformed_cases()
    for name, frames, size, _kind, _at in bad:
        if name in PAGE_CHECKS:
            # Arrow's codec decompresses frames shorter than its buffer; Arrow's Parquet reader
            # then refuses the page ("Page didn't decompress to expected size").
            if refused(frames, size - 1) or len(reference_decompress(frames, size - 1)) != size - 1:
                sys.exit(f'error: "{name}" does not hold one byte fewer than its page size')
        elif not refused(frames, size):
            sys.exit(f'error: pyarrow accepts the malformed frames "{name}"')
    return good, bad


def render():
    good, bad = vectors()
    lines = [
        '// Generated by scripts/generate-zstd-vectors.py; do not edit.',
        f'// pyarrow {PYARROW_VERSION} (ZSTD), seed {SEED}: {len(good)} good inputs and {len(bad)} malformed ones.',
        '//',
        '// Each good input decompresses with src/codec/zstd.vx to the bytes that pinned pyarrow',
        '// gives: their length and FNV-1a digest. Each malformed input is refused with its error kind',
        '// and file offset, and pyarrow refuses it too. It prints "zstd_vectors: ok".',
        (Path(__file__).resolve().parent / 'zstd_vectors_main.vx.in').read_text().rstrip(),
        '',
        'fn main() -> i32 {',
        '  let mut z = zstd_decoder();',
    ]
    for name, frames, out in good:
        lines.append(f'  // {name}')
        lines.append(f'  good(&mut z, "{frames.hex(" ")}", {len(out)}u64, {fnv(out)}u64);')
    for name, frames, size, kind, at in bad:
        lines.append(f'  // {name}')
        lines.append(f'  bad(&mut z, "{frames.hex(" ")}", {size}u64, {kind}, {at}u64);')
    lines += ['  println!("zstd_vectors: ok");', '  return 0;', '}', '']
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
            sys.exit(f'error: {OUT} is out of date; rerun scripts/generate-zstd-vectors.py')
        print(f'{OUT} is up to date')
        return
    OUT.write_text(text)
    print(f'wrote {OUT}')


if __name__ == '__main__':
    main()
