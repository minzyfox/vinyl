#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Write fixtures/parquet-testing/zstd_pages.json: every ZSTD-compressed page of the pinned
parquet-testing corpus, with the FNV-1a digest of what pinned pyarrow's ZSTD codec gives.

No file of the corpus that has ZSTD chunks is one that Vinyl reads (each has strings, an encoding
or a page version of a later milestone), so the reader never decompresses them. This list lets
tests/corpus/zstd_pages.vx compare src/codec/zstd.vx with pyarrow on those pages all the same
(alpha step A5b): scripts/test-thrift-corpus.sh runs it.

Each page is walked from its chunk's first page header with the fixture tools' own reader. A V1
page or a dictionary page is ZSTD frames from its header to its compressed_page_size; a V2 page
keeps its levels uncompressed, so only the bytes after them are, and a V2 page whose
is_compressed is false has none. Files that the manifest marks malformed or encrypted are skipped.

    uv run --script scripts/generate-zstd-corpus-pages.py           # rewrite the list
    uv run --script scripts/generate-zstd-corpus-pages.py --check   # fail if it is out of date
"""
import argparse
import json
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parquet_fixture_tools import PYARROW_VERSION, PageHeader, chunk_start  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'fixtures' / 'parquet-testing' / 'zstd_pages.json'
PAGE_DATA_V2 = 3


def fnv(data):
    """FNV-1a over bytes, 64 bits, as tests/corpus/zstd_pages.vx computes it."""
    h = 14695981039346656037
    for b in data:
        h = ((h ^ b) * 1099511628211) & ((1 << 64) - 1)
    return h


def zstd_pages(corpus, relative):
    """The ZSTD pages of one file: (file offset, compressed bytes, uncompressed bytes)."""
    path = corpus / relative
    data = path.read_bytes()
    metadata = pq.ParquetFile(path).metadata
    pages = []
    for r in range(metadata.num_row_groups):
        group = metadata.row_group(r)
        for c in range(group.num_columns):
            column = group.column(c)
            if column.compression != 'ZSTD':
                continue
            start = chunk_start(column)
            reader = PageHeader(data[start:start + column.total_compressed_size])
            while reader.pos < len(reader.data):
                header = reader.fields()
                body_at = start + reader.pos
                compressed, uncompressed = header[3], header[2]
                reader.take(compressed)
                skip = 0
                if header[1] == PAGE_DATA_V2:
                    v2 = header[8]
                    if not v2.get(7, True):
                        continue
                    skip = v2[5] + v2[6]
                pages.append((body_at + skip, compressed - skip, uncompressed - skip))
    return pages


def build(corpus):
    manifest = json.loads((ROOT / 'fixtures/parquet-testing/manifest.json').read_text())
    result = {'format': 1, 'revision': manifest['revision'], 'pyarrow': PYARROW_VERSION, 'pages': []}
    for entry in manifest['parquet_files']:
        reasons = entry.get('reason_codes', [])
        if entry['classification'] == 'malformed' or any('encrypt' in r for r in reasons):
            continue
        try:
            pages = zstd_pages(corpus, entry['file'])
        except (OSError, pa.ArrowException):
            # pyarrow cannot read this file's metadata; it has no pages to compare.
            continue
        for offset, compressed, uncompressed in pages:
            body = (corpus / entry['file']).read_bytes()[offset:offset + compressed]
            out = pa.decompress(body, decompressed_size=uncompressed, codec='zstd', asbytes=True)
            if len(out) != uncompressed:
                sys.exit(f'error: a page of {entry["file"]} at {offset} decompresses to {len(out)} bytes')
            result['pages'].append({'file': entry['file'], 'offset': offset, 'compressed': compressed,
                                    'uncompressed': uncompressed, 'fnv': fnv(out)})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true', help='fail if the list is out of date')
    parser.add_argument('--corpus', type=Path, default=ROOT / '.parquet-testing')
    args = parser.parse_args()
    text = json.dumps(build(args.corpus), indent=1, sort_keys=True) + '\n'
    if args.check:
        if OUT.read_text() != text:
            sys.exit(f'error: {OUT} is out of date; rerun scripts/generate-zstd-corpus-pages.py')
        print(f'{OUT} is up to date')
        return
    OUT.write_text(text)
    print(f'wrote {OUT}')


if __name__ == '__main__':
    main()
