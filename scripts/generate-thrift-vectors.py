#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["thrift==0.25.0"]
# ///
"""Generate tests/vx/thrift_vectors.vx from Apache Thrift's own compact protocol writer.

Each vector is a random struct (seeded), written with thrift's TCompactProtocol. The expected
digest is computed from the Python values, not from the bytes, so the Vx test checks that its
reader decodes the same field ids, types and values that thrift wrote.

    uv run --script scripts/generate-thrift-vectors.py           # rewrite the test
    uv run --script scripts/generate-thrift-vectors.py --check   # fail if it is out of date
"""
import argparse
import importlib.metadata
import random
import struct
import sys
from pathlib import Path

from thrift.Thrift import TType
from thrift.protocol import TCompactProtocol
from thrift.transport import TTransport

THRIFT_VERSION = '0.25.0'
SEED = 20261126
VECTORS = 120
OUT = Path(__file__).resolve().parent.parent / 'tests' / 'vx' / 'thrift_vectors.vx'

# Compact wire codes, as in src/file/thrift.vx. A bool is 1 here; on the wire it is 1 or 2.
BOOL, I8, I16, I32, I64, DOUBLE, BINARY, LIST, SET, MAP, STRUCT = 1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12
TTYPE = {BOOL: TType.BOOL, I8: TType.BYTE, I16: TType.I16, I32: TType.I32, I64: TType.I64,
         DOUBLE: TType.DOUBLE, BINARY: TType.STRING, LIST: TType.LIST, SET: TType.SET,
         MAP: TType.MAP, STRUCT: TType.STRUCT}
RANGES = {I8: 8, I16: 16, I32: 32, I64: 64}
SCALARS = [BOOL, I8, I16, I32, I64, DOUBLE, BINARY]
DOUBLES = [0.0, -0.0, 1.0, -2.5, 1e308, 5e-324, float('inf'), float('-inf')]

MASK = (1 << 64) - 1


class Digest:
    """FNV-1a over 64-bit words. tests/vx/thrift_vectors.vx folds the same words."""
    def __init__(self):
        self.h = 14695981039346656037

    def add(self, *words):
        for w in words:
            self.h = ((self.h ^ (w & MASK)) * 1099511628211) & MASK


def int_value(rng, kind):
    bits = RANGES[kind]
    lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    # Values at the edges of the type and of one- and two-byte varints, kept inside the type.
    picks = [0, 1, -1, lo, hi, lo + 1, hi - 1, 63, -64, 64, -65, 8191, -8192,
             rng.randint(lo, hi), rng.randint(-300, 300)]
    return rng.choice([x for x in picks if lo <= x <= hi])


def binary_value(rng):
    n = rng.choice([0, 1, 5, 17, 127, 128, 200])
    return bytes(rng.getrandbits(8) for _ in range(n))


def value(rng, kind, depth):
    if kind == BOOL:
        return rng.random() < 0.5
    if kind in RANGES:
        return int_value(rng, kind)
    if kind == DOUBLE:
        if rng.random() < 0.5:
            return rng.choice(DOUBLES)
        # A random finite double, from its bits.
        while True:
            d = struct.unpack('<d', struct.pack('<Q', rng.getrandbits(64)))[0]
            if d == d and d not in (float('inf'), float('-inf')):
                return d
    if kind == BINARY:
        return binary_value(rng)
    if kind in (LIST, SET):
        elem = element_kind(rng, depth)
        size = rng.choice([0, 1, 3, 14, 15, 16, 40])
        return (elem, [value(rng, elem, depth + 1) for _ in range(size)])
    if kind == MAP:
        key, val = element_kind(rng, depth), element_kind(rng, depth)
        size = rng.choice([0, 1, 2, 5])
        return (key, val, [(value(rng, key, depth + 1), value(rng, val, depth + 1))
                           for _ in range(size)])
    return struct_value(rng, depth + 1)


def element_kind(rng, depth):
    if depth >= 3:
        return rng.choice(SCALARS)
    return rng.choice(SCALARS + [LIST, SET, MAP, STRUCT])


def field_ids(rng, n):
    """Field ids that use both header forms: small steps, jumps past 15, steps down, and ids
    near the top of the i16 range."""
    ids, last = [], 0
    for _ in range(n):
        step = rng.choice(['short', 'short', 'short', 'jump', 'down', 'top'])
        if step == 'short':
            fid = last + rng.randint(1, 15)
        elif step == 'jump':
            fid = last + rng.randint(16, 400)
        elif step == 'down':
            fid = rng.randint(1, max(1, last))
        else:
            fid = rng.randint(32700, 32767)
        fid = min(fid, 32767)
        ids.append(fid)
        last = fid
    return ids


def struct_value(rng, depth):
    n = rng.randint(0, 6) if depth < 3 else rng.randint(0, 3)
    kinds = [element_kind(rng, depth) for _ in range(n)]
    return [(fid, kind, value(rng, kind, depth)) for fid, kind in zip(field_ids(rng, n), kinds)]


def write(p, kind, v):
    if kind == BOOL:
        p.writeBool(v)
    elif kind == I8:
        p.writeByte(v)
    elif kind == I16:
        p.writeI16(v)
    elif kind == I32:
        p.writeI32(v)
    elif kind == I64:
        p.writeI64(v)
    elif kind == DOUBLE:
        p.writeDouble(v)
    elif kind == BINARY:
        p.writeBinary(v)
    elif kind in (LIST, SET):
        elem, items = v
        (p.writeListBegin if kind == LIST else p.writeSetBegin)(TTYPE[elem], len(items))
        for item in items:
            write(p, elem, item)
        (p.writeListEnd if kind == LIST else p.writeSetEnd)()
    elif kind == MAP:
        key, val, pairs = v
        p.writeMapBegin(TTYPE[key], TTYPE[val], len(pairs))
        for k, x in pairs:
            write(p, key, k)
            write(p, val, x)
        p.writeMapEnd()
    else:
        p.writeStructBegin('s')
        for fid, fkind, fv in v:
            p.writeFieldBegin('f', TTYPE[fkind], fid)
            write(p, fkind, fv)
            p.writeFieldEnd()
        p.writeFieldStop()
        p.writeStructEnd()


def digest(d, kind, v):
    if kind == BOOL:
        d.add(5, 1 if v else 0)
    elif kind in RANGES:
        d.add(4, v)
    elif kind == DOUBLE:
        d.add(6, struct.unpack('<Q', struct.pack('<d', v))[0])
    elif kind == BINARY:
        d.add(7, len(v), *v)
    elif kind in (LIST, SET):
        elem, items = v
        d.add(8, kind, elem, len(items))
        for item in items:
            digest(d, elem, item)
    elif kind == MAP:
        key, val, pairs = v
        if pairs:
            d.add(9, len(pairs), key, val)
        else:
            d.add(9, 0, 0, 0)
        for k, x in pairs:
            digest(d, key, k)
            digest(d, val, x)
    else:
        d.add(1)
        for fid, fkind, fv in v:
            d.add(2, fid, fkind)
            digest(d, fkind, fv)
        d.add(3)


def vectors():
    rng = random.Random(SEED)
    out = []
    while len(out) < VECTORS:
        s = struct_value(rng, 0)
        buf = TTransport.TMemoryBuffer()
        write(TCompactProtocol.TCompactProtocol(buf), STRUCT, s)
        data = buf.getvalue()
        if len(data) > 1500:
            continue
        d = Digest()
        digest(d, STRUCT, s)
        out.append((data, d.h))
    return out


def render():
    lines = [
        '// Generated by scripts/generate-thrift-vectors.py; do not edit.',
        f'// thrift {THRIFT_VERSION} (TCompactProtocol), seed {SEED}, {VECTORS} vectors.',
        '//',
        '// Each vector is a struct that Apache Thrift wrote. The test decodes it with',
        '// src/file/thrift.vx, folds every field id, type and value into the digest that the',
        '// generator computed from its Python values, and checks that the skip ends at the last',
        '// byte. It prints "thrift_vectors: ok" when every vector matches.',
        (Path(__file__).resolve().parent / 'thrift_vectors_main.vx.in').read_text().rstrip(),
        '',
        'fn main() -> i32 {',
    ]
    for i, (data, h) in enumerate(vectors()):
        lines.append(f'  vector({i}, "{data.hex(" ")}", {h}u64);')
    lines += ['  println!("thrift_vectors: ok");', '  return 0;', '}', '']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true', help='fail if the test is out of date')
    args = parser.parse_args()
    have = importlib.metadata.version('thrift')
    if have != THRIFT_VERSION:
        sys.exit(f'error: thrift {have}; this script pins {THRIFT_VERSION}')
    text = render()
    if args.check:
        if OUT.read_text() != text:
            sys.exit(f'error: {OUT} is out of date; rerun scripts/generate-thrift-vectors.py')
        print(f'{OUT} is up to date')
        return
    OUT.write_text(text)
    print(f'wrote {OUT}')


if __name__ == '__main__':
    main()
