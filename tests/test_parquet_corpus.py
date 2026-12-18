"""Run in the pinned pyarrow environment after fetching parquet-testing."""
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
spec = importlib.util.spec_from_file_location('corpus_inventory', ROOT / 'scripts/inventory-parquet-testing.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CorpusTests(unittest.TestCase):
    def test_manifest_exactly_matches_pinned_corpus(self):
        expected = json.loads((ROOT / 'fixtures/parquet-testing/manifest.json').read_text())
        actual = module.inventory(ROOT / '.parquet-testing')
        self.assertEqual(actual, expected)
        self.assertEqual(sum(actual['counts'].values()), 257)
        self.assertEqual(len(actual['auxiliary_files']), 234)
        supported = [e['file'] for e in actual['parquet_files'] if e['classification'] == 'supported']
        self.assertEqual(supported, ['data/column_chunk_key_value_metadata.parquet',
                                     'data/datapage_v1-snappy-compressed-checksum.parquet',
                                     'data/datapage_v1-uncompressed-checksum.parquet',
                                     'data/dict-page-offset-zero.parquet',
                                     'data/empty_data_pages_v1.parquet',
                                     'data/int32_with_null_pages.parquet',
                                     'data/nan_in_stats.parquet',
                                     'data/overflow_i16_page_cnt.parquet',
                                     'data/single_nan.parquet'])
        self.assertEqual(actual['reader_results'], 'not_run_reader_not_implemented')

    def test_error_case_is_not_automatically_malformed(self):
        unsupported = module.upstream_issue('shredded_variant/case-127.parquet',
            {'error_message': 'Unsupported shredded value type: INTEGER(32,false)'})
        self.assertEqual(unsupported[0], 'unsupported')
        malformed = module.upstream_issue('shredded_variant/case-040.parquet',
            {'error_message': 'Invalid variant, conflicting value and typed_value'})
        self.assertEqual(malformed[0], 'malformed')
        self.assertEqual(module.upstream_issue('data/datapage_v1-corrupt-checksum.parquet', None)[0], 'malformed')
        self.assertEqual(module.upstream_issue('data/incorrect_map_schema.parquet', None)[0], 'malformed')
        self.assertEqual(module.upstream_issue('data/encrypted.parquet.encrypted', None)[0], 'unsupported')
        self.assertEqual(module.upstream_issue('bad_data/variants/variant_version_2_header.parquet', None)[0], 'unsupported')

    def test_unsupported_features_have_specific_reasons(self):
        result = module.classify(ROOT / 'fixtures/generated/unsupported/gzip.parquet')
        self.assertEqual(result['classification'], 'unsupported')
        self.assertIn('codec_gzip', result['reason_codes'])
        result = module.classify(ROOT / 'fixtures/generated/types_zstd.parquet')
        self.assertEqual(result['classification'], 'supported')
        for writer in ('pyarrow', 'polars'):
            result = module.classify(ROOT / f'fixtures/generated/{writer}_defaults.parquet')
            self.assertEqual(result['classification'], 'supported', writer)
            result = module.classify(ROOT / f'fixtures/generated/{writer}_strings.parquet')
            self.assertEqual(result['classification'], 'unsupported', writer)
            self.assertIn('physical_type_byte_array', result['reason_codes'])
        result = module.classify(ROOT / 'fixtures/generated/types_snappy.parquet')
        self.assertEqual(result['classification'], 'supported')
        result = module.classify(ROOT / 'fixtures/generated/nullable.parquet')
        self.assertEqual(result['classification'], 'supported')
        result = module.classify(ROOT / 'fixtures/generated/unsupported/byte_array.parquet')
        self.assertIn('physical_type_byte_array', result['reason_codes'])
        result = module.classify(ROOT / 'fixtures/generated/types.parquet')
        self.assertEqual(result['classification'], 'supported')
        result = module.classify(ROOT / 'fixtures/generated/dictionary.parquet')
        self.assertEqual(result['classification'], 'supported')

    def test_metadata_failure_is_not_silently_classified(self):
        with patch.object(module.pq, 'ParquetFile', side_effect=ValueError('inspection failed')):
            with self.assertRaisesRegex(ValueError, 'inspection failed'):
                module.classify(Path('unclassified.parquet'))

    def test_wrong_revision_is_rejected(self):
        with patch.object(module, 'git', return_value='wrong revision'):
            with self.assertRaisesRegex(ValueError, 'HEAD differs'):
                module.inventory(ROOT / '.parquet-testing')

    def test_dirty_corpus_is_rejected(self):
        revision = (ROOT / 'fixtures/parquet-testing/revision.txt').read_text().strip()
        with patch.object(module, 'git', side_effect=[revision, ' M data/example.parquet']):
            with self.assertRaisesRegex(ValueError, 'local changes'):
                module.inventory(ROOT / '.parquet-testing')


if __name__ == '__main__':
    unittest.main()
