#!/usr/bin/env bash
# Runs the tests of the Apple GPU driver in tests/gpu/, which need the machine file and an Apple
# Metal GPU. Each test runs on every code generator (flat, AST, flat at -O3), on Metal and on the
# CPU copy of its kernels (VX_METAL=0). Each test prints "launches: N", the Metal launches that
# its scans make, then its "<name>: ok" line. On Metal the log must show exactly N real kernel
# launches; on the flat path no function may be declined or leave the flat subset.
#
#   scripts/test-gpu.sh
#
# Then it runs scripts/test-cli.sh --gpu: the `vinyl` program with the GPU driver, whose scans on
# the GPU must print the rows that the CPU's print.
#
# scripts/test-all.sh does not run it, as CI machines may have no Metal GPU.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
# shellcheck source=scripts/vx-dir.sh
source scripts/vx-dir.sh
machine=$vx_dir/fleet/m4-uma.vx
log_dir=$(mktemp -d "${TMPDIR:-/tmp}/vinyl-gpu-tests.XXXXXX")
trap 'rm -rf "$log_dir"' EXIT

tests=(batches_gpu collect_gpu forced_gpu page_of runs_gpu select types_gpu)

failed=0
for name in "${tests[@]}"; do
  ok="$name: ok"
  for variant in flat ast O3; do
    case "$variant" in
      flat) set -- ;;
      ast) set -- --legacy-codegen ;;
      O3) set -- -O3 ;;
    esac
    for metal in 1 0; do
      log="$log_dir/$name-$variant-$metal.log"
      result=pass
      if ! VX_METAL="$metal" VX_DISPATCH_VERBOSE=1 VX_FLAT_DBG=1 \
        scripts/vxc "$@" --package vinyl=src --host default --machine "$machine" \
        --run "tests/gpu/$name.vx" > "$log" 2>&1; then
        result="FAIL (exit)"
      elif ! grep -qx "$ok" "$log" || ! grep -qE '^launches: [0-9]+$' "$log"; then
        result="FAIL (no '$ok' or 'launches: N')"
      elif launches=$(grep -E '^launches: [0-9]+$' "$log" | head -1 | cut -d' ' -f2) &&
        [ "$metal" = 1 ] && [ "$(grep -cE '\[Vx Metal\].*: grid ' "$log" || true)" -ne "$launches" ]; then
        result="FAIL (expected $launches Metal launches)"
      elif [ "$variant" != ast ] && { ! grep -q 'emitted module via the flat path' "$log" ||
        grep -qE 'declined|outside the flat subset' "$log"; }; then
        result="FAIL (left the flat path)"
      fi
      echo "$result $name ($variant, VX_METAL=$metal)"
      if [ "$result" != pass ]; then
        grep -v 'W1007\|^\[JIT\]' "$log" | tail -20 | sed 's/^/  /'
        failed=1
      fi
    done
  done
done
if ! scripts/test-cli.sh --gpu; then
  failed=1
fi
exit $failed
