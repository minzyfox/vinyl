#!/usr/bin/env bash
# Host file-input checks on the pinned compiler; run from any directory.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
if [ -e fixtures/generated/vinyl-probe-missing-file ]; then
  echo 'error: the missing-file probe path unexpectedly exists' >&2
  exit 1
fi
logs=$(mktemp -d "${TMPDIR:-/tmp}/vinyl-file-input.XXXXXX")
trap 'rm -rf "$logs"' EXIT
for variant in flat ast O3; do
  case "$variant" in
    flat) set -- ;;
    ast) set -- --legacy-codegen ;;
    O3) set -- -O3 ;;
  esac
  if ! VX_FLAT_DBG=1 scripts/vxc "$@" --run probes/file_input/io.vx > "$logs/io" 2>&1; then
    cat "$logs/io"; exit 1
  fi
  grep -qx 'file input: read/EOF/error, null open, mmap success/failure verified' "$logs/io"
  if [ "$variant" != ast ]; then
    grep -q 'emitted module via the flat path' "$logs/io"
    if grep -q 'declined' "$logs/io"; then cat "$logs/io"; exit 1; fi
  fi
  if scripts/vxc "$@" --emit-mlir repros/byte_slice_parameter.vx > "$logs/slice" 2>&1; then
    echo 'error: slices now compile; recheck F8 and update this probe' >&2
    exit 1
  fi
  if ! grep -q 'Expected type identifier' "$logs/slice"; then cat "$logs/slice"; exit 1; fi
  echo "$variant: file input verified; byte-slice syntax gap reproduced"
done

if scripts/vxc --legacy-codegen --run repros/mmap_duplicate_imports.vx > "$logs/duplicate" 2>&1; then
  echo 'error: duplicate extern declarations now work; recheck F10' >&2
  exit 1
fi
grep -q "redefinition of symbol named 'mmap'" "$logs/duplicate"
VX_FLAT_DBG=1 scripts/vxc --run repros/mmap_duplicate_imports.vx > "$logs/duplicate-flat" 2>&1
grep -q 'emitted module via the flat path' "$logs/duplicate-flat"
echo 'duplicate mmap imports: legacy gap reproduced; default path works'
