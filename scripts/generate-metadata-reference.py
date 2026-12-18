#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1", "thrift==0.25.0"]
# ///
"""Generate the metadata references: tests/vx/metadata_reference.vx and a corpus digest file.

Each footer, and each page header of each column chunk, is decoded with Apache Thrift's own
TCompactProtocol, as a generic walk by field id, so the reference shares no code with
src/file/thrift.vx. The fields that src/file/metadata.vx reads (docs/THRIFT.md) are taken from that walk
by their parquet.thrift ids, and checked against pyarrow's metadata, which reads the same file
through another implementation. The page walk is checked against the page offsets that
fixtures/generated/manifest.json records. The Vx test decodes each fixture with
src/file/metadata.vx and checks every value.

When the pinned parquet-testing corpus is present (scripts/fetch-parquet-testing.sh), it also
writes fixtures/parquet-testing/metadata.json: for each file that is not malformed, a digest of
the same fields, or "fail" when the footer breaks a rule that src/file/metadata.vx enforces.
scripts/test-thrift-corpus.sh decodes each file and compares.

    uv run --script scripts/generate-metadata-reference.py           # rewrite both
    uv run --script scripts/generate-metadata-reference.py --check   # fail if one is out of date
"""
import argparse
import importlib.metadata
import json
import struct
import sys
from pathlib import Path

import pyarrow.parquet as pq
from thrift.Thrift import TType
from thrift.protocol import TCompactProtocol
from thrift.transport import TTransport

PINS = {'pyarrow': '26.0.1', 'thrift': '0.25.0'}
ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / 'fixtures' / 'generated'
OUT = ROOT / 'tests' / 'vx' / 'metadata_reference.vx'
CORPUS_MANIFEST = ROOT / 'fixtures' / 'parquet-testing' / 'manifest.json'
CORPUS_OUT = ROOT / 'fixtures' / 'parquet-testing' / 'metadata.json'
MASK = (1 << 64) - 1
FOOTER_SIGNATURE = 28
TEMPLATE = Path(__file__).resolve().parent / 'metadata_reference_main.vx.in'

# parquet.thrift enum values, by the names pyarrow uses.
TYPES = {'BOOLEAN': 0, 'INT32': 1, 'INT64': 2, 'INT96': 3, 'FLOAT': 4, 'DOUBLE': 5,
         'BYTE_ARRAY': 6, 'FIXED_LEN_BYTE_ARRAY': 7}
ENCODINGS = {'PLAIN': 0, 'PLAIN_DICTIONARY': 2, 'RLE': 3, 'BIT_PACKED': 4,
             'DELTA_BINARY_PACKED': 5, 'DELTA_LENGTH_BYTE_ARRAY': 6, 'DELTA_BYTE_ARRAY': 7,
             'RLE_DICTIONARY': 8, 'BYTE_STREAM_SPLIT': 9}
CODECS = {'UNCOMPRESSED': 0, 'SNAPPY': 1, 'GZIP': 2, 'LZO': 3, 'BROTLI': 4, 'LZ4': 5,
          'ZSTD': 6, 'LZ4_RAW': 7}
FORMAT_VERSIONS = {1: '1.0', 2: '2.6'}


def read_value(p, ttype):
    """One value of `ttype`: a struct is {field id: (ttype, value)}."""
    if ttype == TType.STRUCT:
        p.readStructBegin()
        fields = {}
        while True:
            _, t, fid = p.readFieldBegin()
            if t == TType.STOP:
                break
            fields[fid] = (t, read_value(p, t))
            p.readFieldEnd()
        p.readStructEnd()
        return fields
    if ttype in (TType.LIST, TType.SET):
        etype, size = p.readListBegin() if ttype == TType.LIST else p.readSetBegin()
        items = [read_value(p, etype) for _ in range(size)]
        p.readListEnd() if ttype == TType.LIST else p.readSetEnd()
        return (etype, items)
    if ttype == TType.MAP:
        ktype, vtype, size = p.readMapBegin()
        pairs = [(read_value(p, ktype), read_value(p, vtype)) for _ in range(size)]
        p.readMapEnd()
        return pairs
    return {TType.BOOL: p.readBool, TType.BYTE: p.readByte, TType.I16: p.readI16,
            TType.I32: p.readI32, TType.I64: p.readI64, TType.DOUBLE: p.readDouble,
            TType.STRING: p.readBinary}[ttype]()


def decode(data):
    """The struct at the start of `data`, and the bytes it took."""
    buf = TTransport.TMemoryBuffer(data)
    value = read_value(TCompactProtocol.TCompactProtocol(buf), TType.STRUCT)
    return value, buf._buffer.tell()


def get(s, fid, ttype, default=None):
    """Field `fid` of struct `s` when it has wire type `ttype`, else `default`."""
    if fid in s and s[fid][0] == ttype:
        return s[fid][1]
    return default


def struct_list(s, fid):
    etype, items = get(s, fid, TType.LIST)
    assert etype == TType.STRUCT, fid
    return items


def footer_bytes(data):
    assert data[:4] == b'PAR1' and data[-4:] == b'PAR1'
    n = struct.unpack('<I', data[-8:-4])[0]
    return data[len(data) - 8 - n:len(data) - 8]


def opt(v):
    return -1 if v is None else v


def schema_element(s):
    logical = get(s, 10, TType.STRUCT)
    if logical is not None:
        assert len(logical) <= 1
    return {'name': get(s, 4, TType.STRING), 'type': opt(get(s, 1, TType.I32)),
            'type_length': opt(get(s, 2, TType.I32)), 'repetition': opt(get(s, 3, TType.I32)),
            'num_children': opt(get(s, 5, TType.I32)),
            'converted_type': opt(get(s, 6, TType.I32)),
            'logical_type': next(iter(logical), 0) if logical else 0}


def column(c, data):
    assert 1 not in c and 8 not in c and 9 not in c, 'file_path or encryption in a fixture'
    m = get(c, 3, TType.STRUCT)
    etype, encodings = get(m, 2, TType.LIST)
    ptype, path = get(m, 3, TType.LIST)
    assert etype == TType.I32 and ptype == TType.STRING
    col = {'type': get(m, 1, TType.I32), 'encodings': encodings, 'path': path,
           'codec': get(m, 4, TType.I32), 'num_values': get(m, 5, TType.I64),
           'total_uncompressed_size': get(m, 6, TType.I64),
           'total_compressed_size': get(m, 7, TType.I64),
           'data_page_offset': get(m, 9, TType.I64),
           'dictionary_page_offset': opt(get(m, 11, TType.I64))}
    col['pages'] = pages(col, data)
    return col


def pages(col, data):
    """Every page header of the chunk, from its first page to its compressed size."""
    start = col['data_page_offset']
    if col['dictionary_page_offset'] >= 0:
        start = min(start, col['dictionary_page_offset'])
    end = start + col['total_compressed_size']
    out = []
    at = start
    while at < end:
        h, n = decode(data[at:])
        dph = get(h, 5, TType.STRUCT)
        dict_header = get(h, 7, TType.STRUCT)
        out.append({'offset': at, 'type': get(h, 1, TType.I32),
                    'uncompressed': get(h, 2, TType.I32), 'compressed': get(h, 3, TType.I32),
                    'header_len': n,
                    'data_page_header': None if dph is None else
                    [get(dph, i, TType.I32) for i in (1, 2, 3, 4)],
                    'dictionary_page_header': None if dict_header is None else
                    [get(dict_header, i, TType.I32) for i in (1, 2)]})
        at += n + get(h, 3, TType.I32)
    assert at == end, 'pages do not end at the chunk size'
    return out


def file_reference(path):
    data = path.read_bytes()
    fm, n = decode(footer_bytes(data))
    assert n == len(footer_bytes(data))
    ref = {'version': get(fm, 1, TType.I32), 'num_rows': get(fm, 3, TType.I64),
           'schema': [schema_element(s) for s in struct_list(fm, 2)],
           'row_groups': [{'num_rows': get(rg, 3, TType.I64),
                           'columns': [column(c, data) for c in struct_list(rg, 1)]}
                          for rg in struct_list(fm, 4)],
           'encrypted_columns': 8 in fm}
    cross_check(path, ref)
    return ref


def cross_check(path, ref):
    """pyarrow, a second reader, must see the same metadata."""
    md = pq.ParquetFile(path).metadata
    assert FORMAT_VERSIONS[ref['version']] == md.format_version
    assert md.num_rows == ref['num_rows'] and md.num_row_groups == len(ref['row_groups'])
    leaves = [e for e in ref['schema'] if e['type'] >= 0]
    assert len(leaves) == len(md.schema)
    for i, e in enumerate(leaves):
        c = md.schema.column(i)
        assert c.name == e['name'].decode() and TYPES[c.physical_type] == e['type']
    for i, rg in enumerate(ref['row_groups']):
        g = md.row_group(i)
        assert g.num_rows == rg['num_rows'] and g.num_columns == len(rg['columns'])
        for j, col in enumerate(rg['columns']):
            c = g.column(j)
            assert TYPES[c.physical_type] == col['type']
            assert sorted({ENCODINGS[e] for e in c.encodings}) == sorted(set(col['encodings']))
            assert c.path_in_schema == '.'.join(p.decode() for p in col['path'])
            assert CODECS[c.compression] == col['codec']
            assert c.num_values == col['num_values']
            assert c.total_compressed_size == col['total_compressed_size']
            assert c.total_uncompressed_size == col['total_uncompressed_size']
            assert c.data_page_offset == col['data_page_offset']
            if c.has_dictionary_page:
                assert c.dictionary_page_offset == col['dictionary_page_offset']


def manifest_check(name, ref):
    """The page walk finds the data and dictionary pages that the fixture manifest records."""
    manifest = json.loads((FIXTURES / 'manifest.json').read_text())
    for f in manifest['fixtures']:
        if f['file'] != name:
            continue
        for rg, want in zip(ref['row_groups'], f['row_groups']):
            for col, w in zip(rg['columns'], want):
                # A column the fixture skips (a string, alpha step A7) has no pages recorded.
                if 'skipped' in w:
                    continue
                data = [p for p in col['pages'] if p['data_page_header'] is not None]
                want = [p for p in w['pages'] if 'rows' in p]
                assert [p['offset'] for p in data] == [p['offset'] for p in want]
                assert [p['data_page_header'][0] for p in data] == [p['rows'] for p in want]
                dictionary = [p for p in col['pages'] if p['dictionary_page_header'] is not None]
                want = [p for p in w['pages'] if 'dictionary' in p]
                assert [p['offset'] for p in dictionary] == [p['offset'] for p in want]
                assert [p['dictionary_page_header'][0] for p in dictionary] == [p['dictionary'] for p in want]


def fixtures():
    """(file, reference, or None when the metadata must fail to decode)."""
    out = []
    for f in json.loads((FIXTURES / 'manifest.json').read_text())['fixtures']:
        ref = file_reference(FIXTURES / f['file'])
        manifest_check(f['file'], ref)
        out.append((f['file'], ref))
    for c in json.loads((FIXTURES / 'cases.manifest.json').read_text())['cases']:
        if c['classification'] == 'unsupported':
            out.append((c['file'], file_reference(FIXTURES / c['file'])))
        elif c['expected'].get('stage') == 'metadata':
            out.append((c['file'], None))
    return out


def text(b):
    s = b.decode('ascii')
    assert s.isprintable() and '"' not in s and '\\' not in s and '.' not in s, s
    return s


def render_fixture(i, name, ref):
    path = f'fixtures/generated/{name}'
    lines = [f'// {name}', f'fn fixture_{i}(files: &Files) -> void {{']
    if ref is None:
        lines += [f'  decode_fails(files, "{path}");', '}', '']
        return lines
    lines += [f'  let f = load(files, "{path}");',
              f'  file_is(&f, {ref["version"]}, {ref["num_rows"]}i64, {len(ref["schema"])}, '
              f'{len(ref["row_groups"])}, {str(ref["encrypted_columns"]).lower()});']
    for k, e in enumerate(ref['schema']):
        lines.append(f'  element_is(&f, {k}, "{text(e["name"])}", {e["type"]}, {e["type_length"]}, '
                     f'{e["repetition"]}, {e["num_children"]}, {e["converted_type"]}, '
                     f'{e["logical_type"]});')
    for g, rg in enumerate(ref['row_groups']):
        lines.append(f'  row_group_is(&f, {g}, {rg["num_rows"]}i64, {len(rg["columns"])});')
        for c, col in enumerate(rg['columns']):
            encodings = ' '.join(str(e) for e in sorted(set(col['encodings'])))
            path_text = '.'.join(text(p) for p in col['path'])
            lines.append(
                f'  column_is(&f, {g}, {c}, {col["type"]}, "{encodings}", "{path_text}", '
                f'{len(col["path"])}, {col["codec"]}, {col["num_values"]}i64, '
                f'{col["total_uncompressed_size"]}i64, {col["total_compressed_size"]}i64, '
                f'{col["data_page_offset"]}i64, {col["dictionary_page_offset"]}i64);')
            lines.append(f'  pages_are(&f, {g}, {c}, {len(col["pages"])});')
            for k, p in enumerate(col['pages']):
                d = p['data_page_header'] or [-1, -1, -1, -1]
                lines.append(
                    f'  page_is(&f, {g}, {c}, {k}, {p["offset"]}u64, {p["type"]}, '
                    f'{p["uncompressed"]}, {p["compressed"]}, {p["header_len"]}u64, '
                    f'{d[0]}, {d[1]}, {d[2]}, {d[3]});')
                if p['dictionary_page_header'] is not None:
                    n, e = p['dictionary_page_header']
                    lines.append(f'  dictionary_page_is(&f, {g}, {c}, {k}, {n}, {e});')
    lines += ['}', '']
    return lines


def render():
    cases = fixtures()
    lines = [
        '// Generated by scripts/generate-metadata-reference.py; do not edit.',
        f'// pyarrow {PINS["pyarrow"]}, thrift {PINS["thrift"]} (TCompactProtocol), '
        f'{len(cases)} fixtures.',
        '//',
        '// The expected values come from Apache Thrift decoding each footer and page header by',
        '// field id, checked against pyarrow. The test decodes the same files with',
        '// src/file/metadata.vx and checks every value. It prints "metadata_reference: ok".',
        TEMPLATE.read_text().rstrip(),
        '',
    ]
    for i, (name, ref) in enumerate(cases):
        lines += render_fixture(i, name, ref)
    lines += ['fn main(root: Root) -> i32 {']
    lines += [f'  fixture_{i}(&root.files);' for i in range(len(cases))]
    lines += ['  println!("metadata_reference: ok");', '  return 0;', '}', '']
    return '\n'.join(lines)


class Refused(Exception):
    """The footer breaks a rule of src/file/metadata.vx, which must refuse it."""


def need(s, fid, ttype):
    if fid not in s or s[fid][0] != ttype:
        raise Refused(fid)
    return s[fid][1]


def need_list(s, fid, etype):
    t, items = need(s, fid, TType.LIST)
    if t != etype:
        raise Refused(fid)
    return items


def optional(s, fid, ttype):
    """An optional field: absent (-1) when missing or of another wire type."""
    return opt(get(s, fid, ttype))


class Digest:
    """FNV-1a over 64-bit words. tests/corpus/thrift_skip.vx folds the same words."""
    def __init__(self):
        self.h = 14695981039346656037

    def add(self, *words):
        for w in words:
            self.h = ((self.h ^ (w & MASK)) * 1099511628211) & MASK

    def bytes(self, b):
        self.add(len(b), *b)


def corpus_digest(data):
    """The digest of a footer's decoded metadata, by the rules of src/file/metadata.vx."""
    meta = footer_bytes(data)
    fm, n = decode(meta)
    encrypted = 8 in fm
    if n != len(meta) and not (encrypted and len(meta) - n == FOOTER_SIGNATURE):
        raise Refused('trailing')
    d = Digest()
    schema = need_list(fm, 2, TType.STRUCT)
    row_groups = need_list(fm, 4, TType.STRUCT)
    d.add(need(fm, 1, TType.I32), need(fm, 3, TType.I64), len(schema))
    for s in schema:
        logical = get(s, 10, TType.STRUCT)
        if logical is not None and len(logical) > 1:
            raise Refused('union')
        d.bytes(need(s, 4, TType.STRING))
        d.add(*(optional(s, i, TType.I32) for i in (1, 2, 3, 5, 6)))
        d.add(next(iter(logical), 0) if logical else 0)
    d.add(len(row_groups))
    for rg in row_groups:
        columns = need_list(rg, 1, TType.STRUCT)
        d.add(need(rg, 3, TType.I64), len(columns))
        for c in columns:
            m = get(c, 3, TType.STRUCT)
            d.add(1 in c, 8 in c or 9 in c, m is not None)
            if m is None:
                continue
            encodings = need_list(m, 2, TType.I32)
            path = need_list(m, 3, TType.STRING)
            mask = 0
            for e in encodings:
                mask |= 1 << e if 0 <= e <= 30 else 1 << 31
            d.add(need(m, 1, TType.I32), mask, len(path))
            for part in path:
                d.bytes(part)
            d.add(need(m, 4, TType.I32), *(need(m, i, TType.I64) for i in (5, 6, 7, 9)),
                  optional(m, 11, TType.I64))
    d.add(encrypted)
    return d.h


def corpus():
    """{path: digest or "fail"} for the corpus files that are not malformed, or None when the
    corpus is not present."""
    manifest = json.loads(CORPUS_MANIFEST.read_text())
    root = ROOT / '.parquet-testing'
    if not (root / '.git').exists():
        return None
    out = {}
    for f in manifest['parquet_files']:
        if f['classification'] == 'malformed':
            continue
        data = (root / f['file']).read_bytes()
        if data[-4:] == b'PARE':
            out[f['file']] = 'encrypted'
            continue
        try:
            out[f['file']] = str(corpus_digest(data))
        except Refused:
            out[f['file']] = 'fail'
    return {'format': 1, 'revision': manifest['revision'], 'pins': PINS, 'files': out}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true', help='fail if the test is out of date')
    args = parser.parse_args()
    for name, want in PINS.items():
        have = importlib.metadata.version(name)
        if have != want:
            sys.exit(f'error: {name} {have}; this script pins {want}')
    outputs = [(OUT, render())]
    digests = corpus()
    if digests is None:
        print('the parquet-testing corpus is not present; skipped its digests')
    else:
        outputs.append((CORPUS_OUT, json.dumps(digests, indent=1, sort_keys=True) + '\n'))
    for path, text_out in outputs:
        if args.check:
            if path.read_text() != text_out:
                sys.exit(f'error: {path} is out of date; rerun scripts/generate-metadata-reference.py')
            print(f'{path} is up to date')
        else:
            path.write_text(text_out)
            print(f'wrote {path}')


if __name__ == '__main__':
    main()
