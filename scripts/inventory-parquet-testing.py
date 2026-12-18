# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Inventory a clean, pinned corpus; classifications are expectations, not reader results."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess

import pyarrow.parquet as pq
from parquet_fixture_tools import PYARROW_VERSION, PageHeader, chunk_start, inspect_pages, write_json

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'https://github.com/apache/parquet-testing'
BAD = {
    'PARQUET-1481': 'Corrupted schema Thrift value.',
    'ARROW-RS-GH-6229-DICTHEADER': 'Negative dictionary page value count.',
    'ARROW-RS-GH-6229-LEVELS': 'Insufficient repetition levels.',
    'ARROW-RS-GH-11261-FLBA-DICT': 'BYTE_ARRAY dictionary payload contradicts fixed-length schema.',
    'ARROW-GH-41321': 'Decoded level count is smaller than the page value count.',
    'ARROW-GH-41317': 'Column lengths disagree.',
    'ARROW-GH-43605': 'Dictionary index RLE stream has zero bit width.',
    'ARROW-GH-45185': 'First repetition level is one instead of zero.',
    'ARROW-GH-47662': 'Required column contains null values.',
}


def git(corpus, *args):
    return subprocess.check_output(['git', '-C', str(corpus), *args], text=True).strip()


def upstream_issue(relative, case):
    name = Path(relative).stem
    if relative.startswith('bad_data/variants/'):
        if name in ('unknown_primitive_type', 'variant_version_2_header'):
            return ('unsupported', 'variant_version_or_type', name.replace('_', ' '), 'bad_data/README.md')
        return ('malformed', 'invalid_variant_payload', name.replace('_', ' '), 'bad_data/README.md')
    if relative.startswith('bad_data/'):
        return ('malformed', 'invalid_' + name.lower(), BAD[name], 'bad_data/README.md')
    if 'corrupt-checksum' in relative:
        return ('malformed', 'checksum_mismatch', 'Page CRC does not match its contents.', 'data/README.md')
    if relative == 'data/incorrect_map_schema.parquet':
        return ('malformed', 'optional_map_key', 'Map keys are optional; upstream documents this as noncompliant.', 'data/README.md')
    if case:
        if 'INVALID' in relative or ('error_message' in case and not case['error_message'].startswith('Unsupported')):
            return ('malformed', 'invalid_shredded_variant', case.get('error_message', case.get('notes')), 'shredded_variant/cases.json')
        return ('unsupported', 'variant', case.get('error_message', 'Variant decoding is outside milestone 1.'), 'shredded_variant/cases.json')
    if relative.endswith('.encrypted'):
        return ('unsupported', 'encryption', 'Parquet modular encryption is outside scope.', 'data/README.md')
    return None


def page_types(path):
    """The PageHeader.type of every page of every column chunk, from the page headers: a data
    page V2 is visible only there, not in the column-chunk metadata."""
    data = path.read_bytes()
    metadata = pq.ParquetFile(path).metadata
    types = set()
    for r in range(metadata.num_row_groups):
        group = metadata.row_group(r)
        for c in range(group.num_columns):
            column = group.column(c)
            start = chunk_start(column)
            reader = PageHeader(data[start:start + column.total_compressed_size])
            while reader.pos < len(reader.data):
                header = reader.fields()
                types.add(header.get(1))
                reader.take(header[3])
    return types


def classify(path):
    file = pq.ParquetFile(path)
    reasons = set()
    columns = []
    for i in range(len(file.schema)):
        col = file.schema.column(i)
        columns.append({'path': col.path, 'physical_type': col.physical_type,
                        'logical_type': str(col.logical_type),
                        'definition_level': col.max_definition_level,
                        'repetition_level': col.max_repetition_level})
        if col.max_repetition_level or '.' in col.path:
            reasons.add('nested_schema')
        if col.physical_type not in ('INT32', 'INT64', 'FLOAT', 'DOUBLE', 'BOOLEAN'):
            reasons.add('physical_type_' + col.physical_type.lower())
        if str(col.logical_type) != 'None':
            reasons.add('logical_type')
    for r in range(file.metadata.num_row_groups):
        group = file.metadata.row_group(r)
        for c in range(group.num_columns):
            col = group.column(c)
            # Vinyl reads UNCOMPRESSED, SNAPPY and ZSTD chunks (alpha steps A5 and A5b).
            if col.compression not in ('UNCOMPRESSED', 'SNAPPY', 'ZSTD'):
                reasons.add('codec_' + col.compression.lower())
            for encoding in set(col.encodings) - {'PLAIN', 'RLE', 'BIT_PACKED', 'PLAIN_DICTIONARY', 'RLE_DICTIONARY'}:
                reasons.add('encoding_' + encoding.lower())
    if not reasons and 3 in page_types(path):
        # PageType.DATA_PAGE_V2 = 3.
        reasons.add('data_page_v2')
    if not reasons:
        # Only the strict initial-scope candidates are decoded. Known corrupt files
        # never reach this branch. Verify V1 headers, plain or dictionary payloads and page CRCs.
        inspect_pages(path)
        file = pq.ParquetFile(path, page_checksum_verification=True)
        file.read(use_threads=False)
    return {'classification': 'unsupported' if reasons else 'supported',
            'reason_codes': sorted(reasons) or ['initial_scope'],
            'evidence': 'schema and column-chunk metadata' if reasons else 'V1 page inspection and checksum-verified pyarrow read',
            'rows': file.metadata.num_rows, 'row_groups': file.metadata.num_row_groups,
            'columns': columns}


def inventory(corpus):
    revision = (ROOT / 'fixtures/parquet-testing/revision.txt').read_text().strip()
    if git(corpus, 'rev-parse', 'HEAD') != revision:
        raise ValueError('corpus HEAD differs from revision.txt')
    if git(corpus, 'status', '--porcelain', '--untracked-files=no'):
        raise ValueError('corpus tracked files have local changes')
    cases = json.loads((corpus / 'shredded_variant/cases.json').read_text())
    cases = {'shredded_variant/' + c['parquet_file']: c for c in cases if 'parquet_file' in c}
    result = {'format': 1, 'repository': REPOSITORY, 'revision': revision,
              'pyarrow': PYARROW_VERSION, 'scope': 'flat_required_or_optional_INT32_INT64_FLOAT_DOUBLE_BOOLEAN_plain_or_dictionary_uncompressed_snappy_or_zstd_V1',
              'reader_results': 'not_run_reader_not_implemented', 'parquet_files': [], 'auxiliary_files': []}
    for relative in sorted(git(corpus, 'ls-files').splitlines()):
        path = corpus / relative
        entry = {'file': relative, 'bytes': path.stat().st_size,
                 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        if not relative.endswith(('.parquet', '.parquet.encrypted')):
            result['auxiliary_files'].append(entry)
            continue
        known = upstream_issue(relative, cases.get(relative))
        if known:
            kind, code, reason, evidence = known
            entry.update(classification=kind, reason_codes=[code], reason=reason,
                         evidence=f'{REPOSITORY}/blob/{revision}/{evidence}',
                         validation='upstream_intent_not_decoded')
        else:
            # Unexpected inspection errors abort inventory; they are never silently
            # reclassified as malformed or as an unsupported feature.
            entry.update(classify(path))
        result['parquet_files'].append(entry)
    result['counts'] = dict(sorted(Counter(e['classification'] for e in result['parquet_files']).items()))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--corpus', type=Path, default=ROOT / '.parquet-testing')
    parser.add_argument('--output', type=Path, default=ROOT / 'fixtures/parquet-testing/manifest.json')
    args = parser.parse_args()
    result = inventory(args.corpus)
    write_json(args.output, result)
    print(json.dumps(result['counts'], sort_keys=True))
