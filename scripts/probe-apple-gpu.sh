#!/usr/bin/env bash
# Requires access to an Apple Metal GPU. Logs must show real GPU launches.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
# The machine description ships with Vx, in the build that scripts/vxc uses.
# shellcheck source=scripts/vx-dir.sh
source scripts/vx-dir.sh
machine=$vx_dir/fleet/m4-uma.vx
log_dir=$(mktemp -d "${TMPDIR:-/tmp}/vinyl-metal.XXXXXX")
trap 'rm -rf "$log_dir"' EXIT
python3 scripts/generate-float-comparison-probe.py "$log_dir/comparisons.vx"
python3 scripts/generate-float-comparison-probe.py --double "$log_dir/double_comparisons.vx"
cat > "$log_dir/expected" <<'EXPECTED'
GPU scan probe: 0 decoded, 0 selected, bits/order/consumer verified
GPU scan probe: 1 decoded, 1 selected, bits/order/consumer verified
GPU scan probe: 256 decoded, 256 selected, bits/order/consumer verified
GPU scan probe: 513 decoded, 128 selected, bits/order/consumer verified
GPU scan probe: 513 decoded, 0 selected, bits/order/consumer verified
GPU scan probe: 513 decoded, 256 selected, bits/order/consumer verified
EXPECTED
for variant in flat ast O3; do
  case "$variant" in
    flat) set -- ;;
    ast) set -- --legacy-codegen ;;
    O3) set -- -O3 ;;
  esac
  for metal in 1 0; do
    log="$log_dir/$variant-$metal.log"
    if ! VX_METAL="$metal" VX_DISPATCH_VERBOSE=1 VX_FLAT_DBG=1 \
      scripts/vxc "$@" --package vinyl=src --host default --machine "$machine" \
      --run probes/apple_gpu/scan.vx > "$log" 2>&1; then
      cat "$log"
      exit 1
    fi
    grep '^GPU scan probe:' "$log" > "$log_dir/actual"
    diff -u "$log_dir/expected" "$log_dir/actual"
    if [ "$metal" = 1 ]; then
      launches=$(grep -cE '\[Vx Metal\].*: grid ' "$log" || true)
      if [ "$launches" -ne 18 ] || ! grep -qE '\[Vx Metal\] waited for [0-9]+ kernels?,' "$log"; then
        cat "$log"
        echo "error: expected 18 real Metal launches and GPU completion" >&2
        exit 1
      fi
    fi
    if [ "$variant" != ast ]; then
      grep -q 'emitted module via the flat path' "$log"
      if grep -q 'declined' "$log"; then cat "$log"; exit 1; fi
    fi
    echo "$variant VX_METAL=$metal: six scan cases passed"
    for kind in FLOAT DOUBLE; do
      probe=$log_dir/comparisons.vx
      if [ "$kind" = DOUBLE ]; then
        probe=$log_dir/double_comparisons.vx
      fi
      comparison_log="$log_dir/$variant-$metal-$kind-comparisons.log"
      if ! VX_METAL="$metal" VX_DISPATCH_VERBOSE=1 VX_FLAT_DBG=1 \
        scripts/vxc "$@" --package vinyl=src --host default \
        --machine "$machine" --run "$probe" \
        > "$comparison_log" 2>&1; then
        cat "$comparison_log"
        exit 1
      fi
      if ! grep -qx "$kind comparisons: 2320 pairs, six predicates, CPU/device match Python oracle" "$comparison_log"; then
        cat "$comparison_log"; exit 1
      fi
      if [ "$metal" = 1 ]; then
        launches=$(grep -cE '\[Vx Metal\].*: grid ' "$comparison_log" || true)
        if [ "$launches" -ne 1 ] || ! grep -q '\[Vx Metal\] waited for 1 kernel,' "$comparison_log"; then
          cat "$comparison_log"; exit 1
        fi
      fi
      if [ "$variant" != ast ]; then
        grep -q 'emitted module via the flat path' "$comparison_log"
        if grep -q 'declined' "$comparison_log"; then cat "$comparison_log"; exit 1; fi
      fi
      echo "$variant VX_METAL=$metal: 2320 $kind comparison pairs passed"
    done
    plain_log="$log_dir/$variant-$metal-plain.log"
    if ! VX_METAL="$metal" VX_DISPATCH_VERBOSE=1 VX_FLAT_DBG=1 \
      scripts/vxc "$@" --package vinyl=src --host default \
      --machine "$machine" --run probes/apple_gpu/plain_values.vx \
      > "$plain_log" 2>&1; then
      cat "$plain_log"
      exit 1
    fi
    if ! grep -qx 'plain values: 600 words, 300 double words, 600 bits, CPU and GPU agree' "$plain_log"; then
      cat "$plain_log"; exit 1
    fi
    if [ "$metal" = 1 ]; then
      launches=$(grep -cE '\[Vx Metal\].*: grid ' "$plain_log" || true)
      if [ "$launches" -ne 1 ] || ! grep -q '\[Vx Metal\] waited for 1 kernel,' "$plain_log"; then
        cat "$plain_log"; exit 1
      fi
    fi
    if [ "$variant" != ast ]; then
      grep -q 'emitted module via the flat path' "$plain_log"
      if grep -q 'declined' "$plain_log"; then cat "$plain_log"; exit 1; fi
    fi
    echo "$variant VX_METAL=$metal: 600 plain values passed"
  done
done
