"""Run with the pinned fixture environment: python tests/test_parquet_fixtures.py."""
import contextlib
import importlib.util
import io
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from parquet_fixture_tools import dump_reference, inspect_pages, PageHeader, pa, pq

spec = importlib.util.spec_from_file_location(
    'fixture_generator', Path(__file__).resolve().parents[1] / 'scripts/generate-parquet-fixtures.py')
generator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generator)


class FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.output = Path(cls.temp.name) / 'fixtures'
        with contextlib.redirect_stdout(io.StringIO()):
            generator.generate(cls.output)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_reproducible_bytes_and_references(self):
        other = Path(self.temp.name) / 'second'
        with contextlib.redirect_stdout(io.StringIO()):
            generator.generate(other)
        originals = {p.relative_to(self.output) for p in self.output.rglob('*') if p.is_file()}
        copies = {p.relative_to(other) for p in other.rglob('*') if p.is_file()}
        self.assertEqual(originals, copies)
        for relative in originals:
            self.assertEqual((self.output / relative).read_bytes(), (other / relative).read_bytes(), str(relative))

    def test_float_filter_preserves_subnormal_and_excludes_nan_and_zeros(self):
        result = dump_reference(self.output / 'edges.parquet', ['id'], float_gt_bits=0)
        first = [2, 4, 6, 8, 10, 11, 12, 14]
        self.assertEqual(result['row_ids'], first + [i + 18 for i in first])
        self.assertEqual(result['projection'], ['id'])
        self.assertEqual(list(result['columns']), ['id'])
        full = dump_reference(self.output / 'edges.parquet')
        self.assertEqual(full['columns']['value'][:4], ['00000000', '80000000', '00000001', '80000001'])
        self.assertEqual(full['columns']['value'][16:18], ['7fc00001', 'ffc00042'])
        self.assertEqual(dump_reference(self.output / 'edges.parquet', float_gt_bits=0x7fc00001)['row_ids'], [])

    def test_empty_file_and_no_match_keep_schema(self):
        result = dump_reference(self.output / 'empty.parquet')
        self.assertEqual(result['source_rows'], 0)
        self.assertEqual(result['columns'], {'id': [], 'value': []})
        self.assertTrue(all(c['required'] for c in result['schema']))
        self.assertEqual(dump_reference(self.output / 'edges.parquet', int_gt=2147483647)['row_ids'], [])

    def test_actual_pages_and_row_groups(self):
        manifest = json.loads((self.output / 'manifest.json').read_text())
        fixtures = {f['file']: f for f in manifest['fixtures']}
        groups = fixtures['multi_page_groups.parquet']['row_groups']
        self.assertEqual(len(groups), 4)
        for group in groups[:3]:
            for column in group:
                self.assertGreater(len(column['pages']), 1)
                self.assertEqual(sum(p['rows'] for p in column['pages']), 257)

    def test_unsupported_cases_are_valid_and_have_the_named_feature(self):
        manifest = json.loads((self.output / 'cases.manifest.json').read_text())
        cases = {Path(c['file']).stem: c for c in manifest['cases']
                 if c['classification'] == 'unsupported'}
        self.assertEqual(set(cases), {'gzip', 'page_v2', 'byte_array', 'nested_list', 'mixed'})
        for name, case in cases.items():
            file = pq.ParquetFile(self.output / case['file'])
            self.assertGreater(file.read().num_rows, 0, name)
            self.assertEqual(case['expected']['category'], 'unsupported')
            self.assertTrue(case['expected']['reason_code'])
            if name == 'gzip':
                self.assertEqual(file.metadata.row_group(0).column(0).compression, 'GZIP')
            elif name == 'mixed':
                rg = file.metadata.row_group(0)
                self.assertEqual(file.schema_arrow.names, ['id', 'big', 'value', 'note', 'packed'])
                self.assertEqual(file.schema_arrow.field('big').type, pa.int64())
                self.assertGreater(file.read().column('note').null_count, 0)
                self.assertEqual([rg.column(c).compression for c in range(5)],
                                 ['UNCOMPRESSED'] * 3 + ['SNAPPY', 'GZIP'])
            elif name == 'page_v2':
                path = self.output / case['file']
                start = file.metadata.row_group(0).column(0).data_page_offset
                self.assertEqual(PageHeader(path.read_bytes()[start:]).fields()[1], 3)
            else:
                dtype = file.schema_arrow.field(0).type
                types = {'byte_array': pa.binary(), 'nested_list': pa.list_(pa.int32())}
                self.assertEqual(dtype, types[name])

    def test_types_fixture_has_each_type_and_bit_pages(self):
        file = pq.ParquetFile(self.output / 'types.parquet')
        self.assertEqual([file.schema.column(c).physical_type for c in range(5)],
                         ['INT32', 'INT64', 'FLOAT', 'DOUBLE', 'BOOLEAN'])
        self.assertTrue(all(file.schema.column(c).max_definition_level == 0 for c in range(5)))
        groups = inspect_pages(self.output / 'types.parquet')
        self.assertEqual([sum(p['rows'] for p in g[4]['pages']) for g in groups], [257, 257, 257, 254])
        # A BOOLEAN page of 10 values takes 2 bytes; the page walk checked each size.
        self.assertTrue(all(p['rows'] == 10 for g in groups[:3] for p in g[4]['pages'][:-1]))
        full = dump_reference(self.output / 'types.parquet')
        self.assertEqual(full['double_representation'], 'IEEE binary64 hex bits')
        self.assertEqual(full['columns']['big'][:4], [0, -1, 2**63 - 1, -2**63])
        self.assertEqual(full['columns']['flag'][:4], [True, False, False, True])
        # NaN is unordered, -0 equals +0, and False < True.
        ne_zero = dump_reference(self.output / 'types.parquet', ['real'], filter=('real', 'Ne', 0.0))
        self.assertIn('7ff8000000000001', ne_zero['columns']['real'])
        self.assertNotIn('8000000000000000', ne_zero['columns']['real'])
        below_true = dump_reference(self.output / 'types.parquet', ['flag'], filter=('flag', 'Lt', True))
        self.assertEqual(set(below_true['columns']['flag']), {False})

    def test_nullable_fixture_has_levels_and_null_references(self):
        path = self.output / 'nullable.parquet'
        file = pq.ParquetFile(path)
        self.assertEqual([file.schema.column(c).max_definition_level for c in range(7)], [0, 1, 1, 1, 1, 1, 1])
        table = file.read()
        self.assertEqual([table.column(c).null_count for c in range(7)], [0, 256, 342, 367, 0, 285, 1025])
        groups = inspect_pages(path)
        # Optional pages record the values their levels count; row group 1 of `value` has none.
        self.assertEqual(sum(p['present'] for p in groups[1][3]['pages']), 0)
        self.assertTrue(all('present' not in p for g in groups for p in g[0]['pages']))
        full = dump_reference(path)
        self.assertEqual(full['columns']['note'][:3], [0, None, 2147483647])
        self.assertEqual(full['columns']['flag'][:3], [True, False, None])
        self.assertEqual(set(full['columns']['gone']), {None})
        # A null never matches, not even `!=`.
        ne = dump_reference(path, ['big'], filter=('big', 'Ne', 0))
        self.assertNotIn(None, ne['columns']['big'])
        self.assertEqual(dump_reference(path, filter=('gone', 'Eq', 0))['row_ids'], [])

    def test_dictionary_fixtures_switch_to_plain_and_name_both_encodings(self):
        for name, data, dictionary in [('dictionary', 'RLE_DICTIONARY', 'PLAIN'),
                                       ('dictionary_v1', 'PLAIN_DICTIONARY', 'PLAIN_DICTIONARY')]:
            path = self.output / f'{name}.parquet'
            file = pq.ParquetFile(path)
            names = file.schema_arrow.names
            self.assertEqual(names, ['id', 'small', 'big', 'value', 'real', 'flag', 'gone', 'wide'])
            for g in range(file.metadata.num_row_groups):
                for c, column in enumerate(names):
                    chunk = file.metadata.row_group(g).column(c)
                    self.assertEqual(chunk.has_dictionary_page, column != 'flag', (name, g, column))
                    if column != 'flag':
                        self.assertIn(data, chunk.encodings)
                        self.assertIn(dictionary, chunk.encodings)
            groups = inspect_pages(path)
            for g in groups:
                for c, column in enumerate(names):
                    kinds = {p.get('encoding', 'PLAIN') for p in g[c]['pages'] if 'rows' in p}
                    if column in ('id', 'wide'):
                        self.assertEqual(kinds, {data, 'PLAIN'}, (name, column))
                    elif column == 'flag':
                        self.assertEqual(kinds, {'PLAIN'})
                    else:
                        self.assertEqual(kinds, {data}, (name, column))
                # The dictionary page comes first; `gone` has one of no entries.
                self.assertEqual(g[6]['pages'][0], {'offset': g[6]['pages'][0]['offset'], 'dictionary': 0})
                self.assertEqual(set(g[6]['values']), {None})
            full = dump_reference(path)
            # The dictionary keeps both NaN payloads apart.
            self.assertEqual([full['columns']['value'][i] for i in (16, 35)], ['7fc00001', 'ffc00042'])
            self.assertEqual(sum(v > 0 for v in full['columns']['wide']), 512)

    def test_page_inspector_checks_dictionary_pages(self):
        source = self.output / 'dictionary.parquet'
        data = bytearray(source.read_bytes())
        page = inspect_pages(source)[0][1]['pages'][0]
        offset = page['offset']
        # PageHeader: type (2), both sizes, then DictionaryPageHeader with num_values 8, as
        # the zigzag varint 16.
        header = PageHeader(bytes(data[offset:]))
        fields = header.fields()
        self.assertEqual((fields[1], fields[7][1]), (2, 8))
        at = data.index(b'\x15\x10', offset, offset + header.pos)
        data[at + 1] = 0x0e  # 7 entries for 8 values' bytes
        mutant = Path(self.temp.name) / 'short-dictionary.parquet'
        mutant.write_bytes(data)
        with self.assertRaisesRegex(ValueError, 'dictionary page length'):
            inspect_pages(mutant)

    def test_hybrid_levels_reads_both_run_kinds(self):
        from parquet_fixture_tools import hybrid_levels
        # An RLE run of three 1s, then one bit-packed group of 1 0 1 1 0 0 0 0.
        self.assertEqual(hybrid_levels(bytes([0x06, 0x01, 0x03, 0x0D]), 8, 1), [1, 1, 1, 1, 0, 1, 1, 0])
        with self.assertRaisesRegex(ValueError, 'no values'):
            hybrid_levels(bytes([0x00]), 1, 1)

    def test_default_settings_fixtures_have_each_writers_shape(self):
        # Alpha step A7: pinned pyarrow's and pinned Polars' default settings, numeric tables and
        # tables with a string column that their queries skip.
        manifest = json.loads((self.output / 'manifest.json').read_text())
        fixtures = {f['file']: f for f in manifest['fixtures']}
        for writer, codec in (('pyarrow', 'SNAPPY'), ('polars', 'ZSTD')):
            for table in ('defaults', 'strings'):
                entry = fixtures[f'{writer}_{table}.parquet']
                self.assertEqual((entry['writer'], entry['writer_settings']), (writer, 'defaults'))
                file = pq.ParquetFile(self.output / entry['file'])
                group = file.metadata.row_group(0)
                self.assertEqual({group.column(c).compression for c in range(group.num_columns)}, {codec})
                levels = [file.schema.column(c).max_definition_level for c in range(group.num_columns)]
                if writer == 'polars':
                    self.assertEqual(set(levels), {1})
                else:
                    self.assertEqual(set(levels), {0, 1})
                if table == 'strings':
                    self.assertEqual(entry['classification'], 'skips_columns')
                    self.assertEqual(entry['skipped_columns'], ['name'])
                    self.assertEqual(entry['row_groups'][0][1]['skipped'], 'BYTE_ARRAY')
                    refs = json.loads((self.output / entry['reference']).read_text())
                    self.assertTrue(all('name' not in r['projection'] for r in refs.values()))
                else:
                    self.assertEqual(entry['classification'], 'initial_scope')
                    self.assertEqual(len(file.schema_arrow), 10)

    def test_malformed_cases_are_distinct_from_unsupported(self):
        manifest = json.loads((self.output / 'cases.manifest.json').read_text())
        cases = [c for c in manifest['cases'] if c['classification'] == 'malformed']
        self.assertEqual(len(cases), 10)
        for case in cases:
            self.assertEqual(case['expected']['category'], 'malformed')
            self.assertIn(case['expected']['stage'], {'footer', 'metadata', 'page'})
            self.assertTrue(case['expected']['reason'])
            path = self.output / case['file']
            if path.stem == 'bad_prefix':
                self.assertNotEqual(path.read_bytes()[:4], b'PAR1')
                # A valid footer alone is not evidence of valid file framing.
                continue
            with self.assertRaises((pa.ArrowException, OSError), msg=path.name):
                pq.ParquetFile(path).read(use_threads=False)
        payload = pq.ParquetFile(self.output / 'malformed/truncated_payload.parquet')
        self.assertEqual(payload.metadata.num_rows, 1)  # footer still readable

    def test_case_manifest_hashes_and_provenance(self):
        manifest = json.loads((self.output / 'cases.manifest.json').read_text())
        for case in manifest['cases']:
            path = self.output / case['file']
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), case['sha256'])
            if case['classification'] == 'malformed':
                source = self.output / case['source']
                self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), case['source_sha256'])
            else:
                ref = self.output / case['reference']
                self.assertEqual(hashlib.sha256(ref.read_bytes()).hexdigest(), case['reference_sha256'])

    def test_page_inspector_rejects_wrong_page_type(self):
        source = self.output / 'edges.parquet'
        pages = inspect_pages(source)
        data = bytearray(source.read_bytes())
        offset = pages[0][0]['pages'][0]['offset']
        # First field is PageHeader.type, i32 with value DATA_PAGE (0).
        self.assertEqual(data[offset:offset + 2], b'\x15\x00')
        data[offset + 1] = 6  # zigzag 3 = DATA_PAGE_V2
        mutant = Path(self.temp.name) / 'wrong-page.parquet'
        mutant.write_bytes(data)
        with self.assertRaisesRegex(ValueError, 'data page V1'):
            inspect_pages(mutant)


if __name__ == '__main__':
    unittest.main()
