#!/usr/bin/env bash
# Runs the Vx tests in tests/vx/ with the pinned compiler.
#
#   scripts/test-vx.sh                       # every test
#   scripts/test-vx.sh tests/vx/X.vx         # one test
#   scripts/test-vx.sh --fast [tests...]     # flat code generator only, for edits
#
# Each test runs with the flat code generator (VX_FLAT_DBG=1 shows any fallback to the AST
# code generator), with the AST code generator, and at -O3. `--fast` runs only the first.
# Run all three before a pull request. A test passes when it exits 0.
# `import vinyl::x` resolves to src/x.vx.
set -uo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
vxc="$root/scripts/vxc"
cd "$root"

modes="flat ast O3"
if [ "${1:-}" = --fast ]; then
  modes=flat
  shift
fi
if [ $# -eq 0 ]; then
  set -- "$root"/tests/vx/*.vx
fi

failed=0
for test in "$@"; do
  name=$(basename "$test" .vx)
  for mode in $modes; do
    case $mode in
      flat) out=$(VX_FLAT_DBG=1 "$vxc" --package "vinyl=$root/src" --run "$test" 2>&1) ;;
      ast)  out=$("$vxc" --legacy-codegen --package "vinyl=$root/src" --run "$test" 2>&1) ;;
      O3)   out=$("$vxc" -O3 --package "vinyl=$root/src" --run "$test" 2>&1) ;;
    esac
    status=$?
    out=$(printf '%s\n' "$out" | grep -vE '^\[JIT\]')
    if [ $status -eq 0 ]; then
      echo "pass $name ($mode)"
      if [ "$mode" = flat ] && printf '%s\n' "$out" | grep -qi fallback; then
        printf '%s\n' "$out" | grep -i fallback | sed 's/^/  /'
      fi
    else
      echo "FAIL $name ($mode), exit $status"
      printf '%s\n' "$out" | sed 's/^/  /'
      failed=1
    fi
  done
done
exit $failed
