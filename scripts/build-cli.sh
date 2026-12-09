#!/usr/bin/env bash
# Builds the `vinyl` command-line program (cli/) at -O3, into build/vinyl or the path given.
#
#   scripts/build-cli.sh                # with the Apple GPU driver on a Mac with Apple silicon,
#                                       # without it elsewhere
#   scripts/build-cli.sh --cpu          # without the Apple GPU driver
#   scripts/build-cli.sh --gpu          # with it; fails where the GPU build cannot be made
#   scripts/build-cli.sh --cpu -o FILE  # into FILE
#
# The GPU build needs the machine file of the pinned Vx build (fleet/m4-uma.vx). The build stops
# if the program leaves the flat code generator.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
# shellcheck source=scripts/vx-dir.sh
source scripts/vx-dir.sh

kind=auto
out=$root/build/vinyl
while [ $# -gt 0 ]; do
  case $1 in
    --cpu) kind=cpu ;;
    --gpu) kind=gpu ;;
    -o) out=$2; shift ;;
    *) echo "usage: scripts/build-cli.sh [--cpu|--gpu] [-o FILE]" >&2; exit 2 ;;
  esac
  shift
done
if [ "$kind" = auto ]; then
  if [ "$(uname -s)" = Darwin ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = 1 ]; then
    kind=gpu
  else
    kind=cpu
  fi
fi

if [ "$kind" = gpu ]; then
  set -- --host default --machine "$vx_dir/fleet/m4-uma.vx" cli/main_gpu.vx
else
  set -- cli/main_cpu.vx
fi
mkdir -p "$(dirname "$out")"
log=$(mktemp "${TMPDIR:-/tmp}/vinyl-cli-build.XXXXXX")
trap 'rm -f "$log"' EXIT
if ! VX_FLAT_DBG=1 scripts/vxc -a emit-exe -O3 --package vinyl=src --package cli=cli -o "$out" "$@" > "$log" 2>&1; then
  grep -vE '^Warning|^\[JIT\]|note: dimension' "$log" >&2
  exit 1
fi
if ! grep -q 'emitted module via the flat path' "$log" || grep -qE 'declined|outside the flat subset' "$log"; then
  echo "error: the program left the flat code generator:" >&2
  grep -E 'declined|outside the flat subset' "$log" >&2
  exit 1
fi
echo "built $out ($kind)"
