#!/usr/bin/env bash
# Runs the probes in probes/ with the pinned Vx compiler.
#
#   scripts/probe.sh                 # every probe
#   scripts/probe.sh probes/X.vx     # one probe
#
# Each probe runs three times:
#   flat    the default code generator, with VX_FLAT_DBG=1 to show any fallback
#   ast     the AST code generator (--legacy-codegen)
#   O3      the default code generator at -O3, for timings
set -uo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
vxc="$root/scripts/vxc"

if [ $# -eq 0 ]; then
  set -- "$root"/probes/*.vx
fi

for probe in "$@"; do
  name=$(basename "$probe" .vx)
  echo "=== $name: flat"
  VX_FLAT_DBG=1 "$vxc" --package "vinyl=$root/src" --run "$probe" 2>&1 | grep -vE '^\[JIT\]' || true
  echo "=== $name: ast"
  "$vxc" --legacy-codegen --package "vinyl=$root/src" --run "$probe" 2>&1 | grep -vE '^\[JIT\]' || true
  echo "=== $name: O3"
  "$vxc" -O3 --package "vinyl=$root/src" --run "$probe" 2>&1 | grep -vE '^\[JIT\]' || true
done
