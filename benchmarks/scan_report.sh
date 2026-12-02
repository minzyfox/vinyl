#!/usr/bin/env bash
# Runs the data-read benchmarks on one file from scripts/generate-scan-file.py: every scan
# (full, id, lt1, lt50) in pyarrow and Polars, with their default threads and with one thread
# (benchmarks/scan_baselines.py), and in Vinyl's CPU and Apple GPU drivers, `collect` and
# `batches` (benchmarks/scan_speed.vx, benchmarks/scan_speed_gpu.vx). One scan per process.
# The file is read once first, so every reader finds it in the page cache.
#
#   benchmarks/scan_report.sh /tmp/scan.parquet
#
# It prints one line per reader and scan. Every line of a scan must give the same rows and
# checksum; the script fails when they differ.
set -euo pipefail
if [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = "1" ]; then
  exec arch -arm64 /bin/bash "$0" "$@"
fi
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
file=${1:?give the path of a file from scripts/generate-scan-file.py}
machine="$(scripts/vx-dir.sh)/fleet/m4-uma.vx"

echo "file: $file, $(stat -f %z "$file") bytes"
echo "machine: $(sysctl -n machdep.cpu.brand_string), $(($(sysctl -n hw.memsize) / 1073741824)) GiB;" \
  "Vx $(cut -c1-12 vx-revision.txt)"
cat "$file" > /dev/null

failed=0
for scan in full id lt1 lt50; do
  lines=()
  for reader in pyarrow pyarrow1 polars polars1; do
    lines+=("$(uv run --script benchmarks/scan_baselines.py "$file" "$reader" "$scan" 2>/dev/null | tail -1)")
  done
  for mode in collect batches; do
    lines+=("$(scripts/vxc -O3 --package vinyl=src --run benchmarks/scan_speed.vx -- "$file" "$scan" "$mode" 2>/dev/null | grep '^vinyl')")
    lines+=("$(scripts/vxc -O3 --package vinyl=src --host default --machine "$machine" \
      --run benchmarks/scan_speed_gpu.vx -- "$file" "$scan" "$mode" 2>/dev/null | grep '^vinyl')")
  done
  for l in "${lines[@]}"; do
    echo "$l"
  done
  # Every reader of this scan gives the same rows and checksum.
  sums=$(printf '%s\n' "${lines[@]}" | grep -oE 'rows [0-9]+, checksum [0-9]+ [0-9]+' | sort -u | wc -l)
  if [ "$sums" -ne 1 ]; then
    echo "FAIL $scan: the readers give different rows or checksums"
    failed=1
  fi
done
exit $failed
