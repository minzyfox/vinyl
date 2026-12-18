#!/usr/bin/env python3
"""Generate tests/vx/collect_reference.vx from the fixture references.

For each fixture in scope (fixtures/generated/manifest.json), or whose queries skip the columns
out of scope, each query of its `*.reference.json` becomes one case: the Vx test makes the same request with the scan API,
collects it on the CPU, and compares the row count, the output columns and their order, and
every value with what pyarrow read. FLOAT and DOUBLE values are compared as IEEE binary32 and
binary64 bits, and a null as `null`, which also checks each array's validity bitmap and its null
count.

The references record each query's name, projection and values, but not its filter, so the
filters are restated below from scripts/generate-parquet-fixtures.py. A query this script does
not know is an error. Each reference must match the sha256 in the manifest. It needs no
package beyond the standard library.

    python3 scripts/generate-collect-reference.py           # rewrite the test
    python3 scripts/generate-collect-reference.py --check   # fail if the test is out of date
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / 'fixtures' / 'generated'
TEMPLATE = ROOT / 'scripts' / 'collect_reference_main.vx.in'
OUT = ROOT / 'tests' / 'vx' / 'collect_reference.vx'

# The request of each query in scripts/generate-parquet-fixtures.py: the projection it passes to
# dump_reference (None selects nothing, so every column is output) and its filter as
# (column, operator, Vx constant).
QUERIES = {
    'full': (None, None),
    'project_id': (['id'], None),
    'float_gt_20_project_id': (['id'], ('value', 'Gt', 'float32_bits(0x41a0_0000u32)')),
    'float_gt_zero': (None, ('value', 'Gt', 'float32_bits(0u32)')),
    'no_matches': (None, ('id', 'Gt', 'int32(2147483647)')),
    # The `types` fixture (TYPES_QUERIES in scripts/generate-parquet-fixtures.py).
    'project_big_real_flag': (['big', 'real', 'flag'], None),
    'int64_lt_zero': (None, ('big', 'Lt', 'int64(0i64)')),
    'int64_eq_max_project_id': (['id'], ('big', 'Eq', 'int64(9223372036854775807i64)')),
    'double_gt_20_project_id_real': (['id', 'real'], ('real', 'Gt', 'float64_bits(0x4034_0000_0000_0000u64)')),
    'double_ne_zero_project_real': (['real'], ('real', 'Ne', 'float64_bits(0u64)')),
    'bool_eq_true_project_id': (['id'], ('flag', 'Eq', 'boolean(true)')),
    'bool_lt_true': (None, ('flag', 'Lt', 'boolean(true)')),
    # The `nullable` fixture (NULLABLE_QUERIES in scripts/generate-parquet-fixtures.py).
    'project_flag_gone_note': (['flag', 'gone', 'note'], None),
    'note_gt_zero': (None, ('note', 'Gt', 'int32(0)')),
    'big_ne_zero_project_id_big': (['id', 'big'], ('big', 'Ne', 'int64(0i64)')),
    'value_le_20_project_value_id': (['value', 'id'], ('value', 'Le', 'float32_bits(0x41a0_0000u32)')),
    'real_lt_zero_project_real': (['real'], ('real', 'Lt', 'float64_bits(0u64)')),
    'flag_eq_false_project_id_flag': (['id', 'flag'], ('flag', 'Eq', 'boolean(false)')),
    'gone_eq_zero': (None, ('gone', 'Eq', 'int32(0)')),
    'id_lt_100_project_note_value_flag': (['note', 'value', 'flag'], ('id', 'Lt', 'int32(100)')),
    # The `dictionary` fixtures (DICTIONARY_QUERIES in scripts/generate-parquet-fixtures.py), which
    # also run `full`, `big_ne_zero_project_id_big` and `gone_eq_zero` above.
    'project_gone_small_value': (['gone', 'small', 'value'], None),
    'small_eq_7_project_id_small': (['id', 'small'], ('small', 'Eq', 'int32(7)')),
    'id_lt_300_project_id_value': (['id', 'value'], ('id', 'Lt', 'int32(300)')),
    'value_gt_20_project_value': (['value'], ('value', 'Gt', 'float32_bits(0x41a0_0000u32)')),
    'real_le_zero_project_id_real': (['id', 'real'], ('real', 'Le', 'float64_bits(0u64)')),
    'wide_gt_zero_project_wide_small': (['wide', 'small'], ('wide', 'Gt', 'int64(0i64)')),
    'flag_eq_true_project_small_flag': (['small', 'flag'], ('flag', 'Eq', 'boolean(true)')),
    # The fixtures that pyarrow and Polars write with default settings (DEFAULTS_QUERIES and
    # STRINGS_QUERIES in scripts/parquet_fixture_defaults.py), which also run `full`,
    # `note_gt_zero`, `big_ne_zero_project_id_big`, `value_le_20_project_value_id`,
    # `real_lt_zero_project_real`, `flag_eq_false_project_id_flag` and
    # `id_lt_100_project_note_value_flag` above.
    'wide_gt_zero_project_id_wide': (['id', 'wide'], ('wide', 'Gt', 'int64(0i64)')),
    'ratio_gt_zero_project_id_ratio': (['id', 'ratio'], ('ratio', 'Gt', 'float32_bits(0u32)')),
    'mean_ge_20_project_mean_flag': (['mean', 'flag'], ('mean', 'Ge', 'float64_bits(0x4034_0000_0000_0000u64)')),
    'even_eq_true_project_id_even': (['id', 'even'], ('even', 'Eq', 'boolean(true)')),
    'project_id_value_count': (['id', 'value', 'count'], None),
    'value_gt_20_project_id_count': (['id', 'count'], ('value', 'Gt', 'float32_bits(0x41a0_0000u32)')),
    'count_lt_zero_project_value': (['value'], ('count', 'Lt', 'int64(0i64)')),
}


def vx_string(s):
    if any(c in s for c in '"\\\n') or not s.isascii():
        raise ValueError(f'cannot write {s!r} as a Vx string literal')
    return f'"{s}"'


def render_value(physical_type, v):
    if v is None:
        return 'null'
    if physical_type in ('INT32', 'INT64'):
        return str(int(v))
    if physical_type in ('FLOAT', 'DOUBLE'):
        digits = 8 if physical_type == 'FLOAT' else 16
        if len(v) != digits or v != v.lower():
            raise ValueError(f'a {physical_type} reference value is not {digits} lowercase hex digits: {v!r}')
        return v
    if physical_type == 'BOOLEAN':
        if not isinstance(v, bool):
            raise ValueError('a BOOLEAN reference value is not true or false')
        return 'true' if v else 'false'
    raise ValueError(f'collect does not read {physical_type} yet')


def render_values(physical_type, values):
    return ' '.join(render_value(physical_type, v) for v in values)


def case(index, path, query, ref):
    if query not in QUERIES:
        sys.exit(f'error: {path} has query {query!r}, which this script does not know')
    projection, flt = QUERIES[query]
    expected_projection = projection or [c['name'] for c in ref['schema']]
    if ref['projection'] != expected_projection:
        sys.exit(f'error: {path} {query}: the projection is {ref["projection"]}, not {expected_projection}')
    if ref['float_representation'] != 'IEEE binary32 hex bits':
        sys.exit(f'error: {path} {query}: unknown float representation')
    if ref.get('double_representation', 'IEEE binary64 hex bits') != 'IEEE binary64 hex bits':
        sys.exit(f'error: {path} {query}: unknown double representation')
    types = {c['name']: c['physical_type'] for c in ref['schema']}
    rows = len(ref['row_ids'])
    what = vx_string(f'{path} {query}')
    lines = [f'// {path}: {query}', f'fn case_{index}(files: &Files, decode: i32) -> void {{',
             f'  let mut s = open(files, {vx_string("fixtures/generated/" + path)});']
    if projection is not None:
        names = ', '.join(vx_string(n) for n in projection)
        lines.append(f'  s.select(names{len(projection)}({names}));')
    if flt is not None:
        column, op, constant = flt
        lines.append(f'  s.filter(compare(text({vx_string(column)}), CompareOp::{op}, {constant}));')
    lines.append('  let b = run(&mut s, decode);')
    lines.append(f'  batch_is(&b, {rows}i64, {len(ref["projection"])}, {what});')
    for k, name in enumerate(ref['projection']):
        values = ref['columns'][name]
        if len(values) != rows:
            sys.exit(f'error: {path} {query}: column {name} has {len(values)} values for {rows} rows')
        rendered = render_values(types[name], values)
        lines.append(f'  column_is(&b, {k}, {vx_string(name)}, {vx_string(rendered)}, {what});')
    lines.append('}')
    return '\n'.join(lines)


def render():
    manifest = json.loads((FIXTURES / 'manifest.json').read_text())
    cases = []
    for f in manifest['fixtures']:
        # A fixture with a column out of scope (`skips_columns`, a string) is in too: its queries
        # never read that column.
        if f['classification'] not in ('initial_scope', 'skips_columns'):
            continue
        ref_path = FIXTURES / f['reference']
        data = ref_path.read_bytes()
        if hashlib.sha256(data).hexdigest() != f['reference_sha256']:
            sys.exit(f'error: {ref_path} does not match the sha256 in the manifest')
        refs = json.loads(data)
        for query in sorted(refs):
            cases.append(case(len(cases), f['file'], query, refs[query]))
    head = ('// Generated by scripts/generate-collect-reference.py from the fixture references. Do not\n'
            '// edit: rerun the script. It collects every reference query of every fixture in scope on\n'
            '// the CPU, with its output columns decoded each way, and compares the rows, the columns and\n'
            '// every value with pyarrow\'s. Run with\n'
            '// scripts/test-vx.sh. It prints "collect_reference: ok".\n')
    main = ['fn main(root: Root) -> i32 {',
            '  // Each case with its output columns decoded each way: chosen, every row, and only the',
            '  // selected rows.',
            '  let mut decode: i32 = 0;', '  while decode < 3 {']
    main += [f'    case_{i}(&root.files, decode);' for i in range(len(cases))]
    main += ['    decode += 1;', '  }', '  println!("collect_reference: ok");', '  return 0;', '}']
    return head + TEMPLATE.read_text() + '\n' + '\n\n'.join(cases) + '\n\n' + '\n'.join(main) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true', help='fail if the test is out of date')
    args = parser.parse_args()
    out = render()
    if args.check:
        if not OUT.exists() or OUT.read_text() != out:
            sys.exit(f'error: {OUT} is out of date; rerun scripts/generate-collect-reference.py')
        print(f'{OUT} is up to date')
    else:
        OUT.write_text(out)
        print(f'wrote {OUT}')


if __name__ == '__main__':
    main()
