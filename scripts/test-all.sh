#!/usr/bin/env bash
# Runs every test suite that needs no GPU, and fails if any suite fails.
#
#   scripts/test-all.sh           # every code generator mode: run this before a pull request
#   scripts/test-all.sh --fast    # the flat code generator only, for edits
#
# The suites, in order:
#   1. the Vx tests in tests/vx/ (scripts/test-vx.sh), then a check that the generated
#      tests/vx/collect_reference.vx matches the fixture references
#   2. the walk of the parquet-testing corpus (scripts/test-thrift-corpus.sh). The pinned
#      corpus is fetched first when it is not there.
#   3. the Python fixture and corpus tests, with pyarrow 26.0.1, and checks that the generated
#      tests/vx/snappy_vectors.vx and tests/vx/zstd_vectors.vx match what pyarrow's Snappy and
#      ZSTD give, and that fixtures/parquet-testing/zstd_pages.json matches the corpus
#   4. the `vinyl` command-line program, built without the GPU driver (scripts/test-cli.sh)
#
# The Python tests use $VINYL_PYTHON when it is set: a Python that has pyarrow 26.0.1 and
# polars 2.2.0, which writes fixtures of alpha step A7. Otherwise they use
# `uv run --with pyarrow==26.0.1 --with polars==2.2.0 python`. Without either, suite 3 fails.
# The Apple GPU and file-input probes are not part of this script. Run them by themselves
# (scripts/probe-apple-gpu.sh, scripts/probe-file-input.sh).
set -uo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"

fast=()
corpus_modes=()
if [ "${1:-}" = --fast ]; then
  fast=(--fast)
  corpus_modes=(flat)
  shift
fi
if [ $# -ne 0 ]; then
  echo "usage: scripts/test-all.sh [--fast]" >&2
  exit 2
fi

failed=()

echo "== Vx tests"
if ! scripts/test-vx.sh "${fast[@]+"${fast[@]}"}"; then
  failed+=("Vx tests")
fi

echo "== generated collect reference test"
if ! python3 -I scripts/generate-collect-reference.py --check; then
  failed+=("collect reference test out of date")
fi

echo "== parquet-testing corpus walk"
corpus=${PARQUET_TESTING_DIR:-$root/.parquet-testing}
if [ ! -d "$corpus/.git" ] && ! scripts/fetch-parquet-testing.sh; then
  failed+=("corpus fetch")
elif ! scripts/test-thrift-corpus.sh "${corpus_modes[@]+"${corpus_modes[@]}"}"; then
  failed+=("corpus walk")
fi

echo "== Python fixture and corpus tests"
if [ -n "${VINYL_PYTHON:-}" ]; then
  python=("$VINYL_PYTHON")
elif command -v uv >/dev/null; then
  python=(uv run --with pyarrow==26.0.1 --with polars==2.2.0 python)
else
  python=()
  echo "error: set VINYL_PYTHON to a Python with pyarrow 26.0.1 and polars 2.2.0, or install uv" >&2
  failed+=("Python tests (no Python with pyarrow)")
fi
if [ ${#python[@]} -ne 0 ]; then
  for test in tests/test_parquet_fixtures.py tests/test_parquet_corpus.py; do
    if ! "${python[@]}" "$test"; then
      failed+=("$test")
    fi
  done
  if ! "${python[@]}" scripts/generate-snappy-vectors.py --check; then
    failed+=("Snappy vectors out of date")
  fi
  if ! "${python[@]}" scripts/generate-zstd-vectors.py --check; then
    failed+=("ZSTD vectors out of date")
  fi
  if ! "${python[@]}" scripts/generate-zstd-corpus-pages.py --check --corpus "$corpus"; then
    failed+=("ZSTD corpus pages out of date")
  fi
fi

echo "== vinyl command-line tests"
if ! scripts/test-cli.sh; then
  failed+=("command-line tests")
fi

if [ ${#failed[@]} -ne 0 ]; then
  echo "== FAILED:"
  printf '  %s\n' "${failed[@]}"
  exit 1
fi
echo "== all suites passed"
