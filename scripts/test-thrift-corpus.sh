#!/usr/bin/env bash
# Skips the FileMetaData of every Parquet file in the pinned parquet-testing corpus with the
# Thrift compact reader, then decodes it with src/file/metadata.vx (tests/corpus/thrift_skip.vx).
#
#   scripts/fetch-parquet-testing.sh     # once
#   scripts/test-thrift-corpus.sh        # flat, AST and -O3
#   scripts/test-thrift-corpus.sh flat   # one mode
#
# Files that fixtures/parquet-testing/manifest.json marks malformed may fail with any
# ParseError. Every other file must either be refused as encrypted, or skip to exactly the
# end of its metadata (or to its 28-byte footer signature, when FileMetaData has
# encryption_algorithm), and decode to the digest in fixtures/parquet-testing/metadata.json,
# which scripts/generate-metadata-reference.py computes with Apache Thrift.
#
# Then it decompresses every ZSTD page of the corpus with src/codec/zstd.vx
# (tests/corpus/zstd_pages.vx). Each must give the bytes that pinned pyarrow gives: the digests
# in fixtures/parquet-testing/zstd_pages.json, which scripts/generate-zstd-corpus-pages.py
# computes.
set -uo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
vxc="$root/scripts/vxc"
corpus=${PARQUET_TESTING_DIR:-$root/.parquet-testing}
cd "$root"

if [ ! -d "$corpus/.git" ]; then
  echo "error: no corpus at $corpus. Run scripts/fetch-parquet-testing.sh" >&2
  exit 1
fi
want=$(tr -d '[:space:]' < fixtures/parquet-testing/revision.txt)
have=$(git -C "$corpus" rev-parse HEAD)
if [ "$want" != "$have" ]; then
  echo "error: the corpus is at $have, the manifest at $want. Run scripts/fetch-parquet-testing.sh" >&2
  exit 1
fi

# Triples of words for the program: walk or any, the path, and the expected digest.
args=()
while IFS= read -r line; do
  args+=($line)
done < <(python3 -I - "$root/fixtures/parquet-testing/manifest.json" "$corpus" \
  "$root/fixtures/parquet-testing/metadata.json" <<'EOF'
import json, sys
manifest, corpus, metadata = sys.argv[1], sys.argv[2], sys.argv[3]
digests = json.load(open(metadata))
if digests['revision'] != json.load(open(manifest))['revision']:
    sys.exit('error: fixtures/parquet-testing/metadata.json is for another corpus revision')
for f in json.load(open(manifest))['parquet_files']:
    if ' ' in f['file']:
        sys.exit(f"a corpus path has a space: {f['file']}")
    expect = f['classification'] if f['classification'] == 'supported' else 'walk'
    if f['classification'] == 'malformed':
        expect = 'any'
    want = '-' if expect == 'any' else digests['files'][f['file']]
    print(expect, f"{corpus}/{f['file']}", want)
EOF
)

if [ $# -eq 0 ]; then
  set -- flat ast O3
fi

failed=0
for mode in "$@"; do
  case $mode in
    flat) out=$(VX_FLAT_DBG=1 "$vxc" --package "vinyl=$root/src" --run tests/corpus/thrift_skip.vx -- "${args[@]}" 2>&1) ;;
    ast)  out=$("$vxc" --legacy-codegen --package "vinyl=$root/src" --run tests/corpus/thrift_skip.vx -- "${args[@]}" 2>&1) ;;
    O3)   out=$("$vxc" -O3 --package "vinyl=$root/src" --run tests/corpus/thrift_skip.vx -- "${args[@]}" 2>&1) ;;
    *) echo "error: unknown mode $mode" >&2; exit 1 ;;
  esac
  status=$?
  out=$(printf '%s\n' "$out" | grep -vE '^\[JIT\]|W1007')
  printf '%s\n' "$out" | grep -E '^FAIL|fallback|declined' | sed 's/^/  /'
  summary=$(printf '%s\n' "$out" | grep -E '^walked' | tail -1)
  if [ $status -eq 0 ]; then
    echo "pass thrift_skip ($mode): $summary"
  else
    echo "FAIL thrift_skip ($mode), exit $status: $summary"
    failed=1
  fi
done

# Quintuples of words for tests/corpus/zstd_pages.vx: the path, the offset and length of the
# page's ZSTD bytes, its uncompressed length and pyarrow's digest.
pages=()
while IFS= read -r line; do
  pages+=($line)
done < <(python3 -I - "$root/fixtures/parquet-testing/zstd_pages.json" \
  "$root/fixtures/parquet-testing/manifest.json" "$corpus" <<'EOF'
import json, sys
pages, manifest, corpus = json.load(open(sys.argv[1])), json.load(open(sys.argv[2])), sys.argv[3]
if pages['revision'] != manifest['revision']:
    sys.exit('error: fixtures/parquet-testing/zstd_pages.json is for another corpus revision')
for p in pages['pages']:
    print(f"{corpus}/{p['file']}", p['offset'], p['compressed'], p['uncompressed'], p['fnv'])
EOF
)

for mode in "$@"; do
  case $mode in
    flat) out=$(VX_FLAT_DBG=1 "$vxc" --package "vinyl=$root/src" --run tests/corpus/zstd_pages.vx -- "${pages[@]}" 2>&1) ;;
    ast)  out=$("$vxc" --legacy-codegen --package "vinyl=$root/src" --run tests/corpus/zstd_pages.vx -- "${pages[@]}" 2>&1) ;;
    O3)   out=$("$vxc" -O3 --package "vinyl=$root/src" --run tests/corpus/zstd_pages.vx -- "${pages[@]}" 2>&1) ;;
  esac
  status=$?
  out=$(printf '%s\n' "$out" | grep -vE '^\[JIT\]|W1007')
  printf '%s\n' "$out" | grep -E '^FAIL|^  |fallback|declined' | sed 's/^/  /'
  summary=$(printf '%s\n' "$out" | grep -E '^decompressed' | tail -1)
  if [ $status -eq 0 ]; then
    echo "pass zstd_pages ($mode): $summary"
  else
    echo "FAIL zstd_pages ($mode), exit $status: $summary"
    failed=1
  fi
done
exit $failed
