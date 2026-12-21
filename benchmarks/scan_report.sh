#!/usr/bin/env bash
# Runs the data-read benchmarks on one file from scripts/generate-scan-file.py (any `--writer`):
# every scan (full, id, lt1, lt50) in pyarrow and Polars, with their default threads and with one
# thread (benchmarks/scan_baselines.py), in Vinyl's CPU driver, `collect`, `batches` and
# `phases` (benchmarks/scan_speed.vx), and in its Apple GPU driver, `collect` and `batches`
# (benchmarks/scan_speed_gpu.vx). One scan per process.
#
# It first prints what the numbers depend on: the machine, the OS, the Vx revision, the reader
# versions, the file and its layout, and the cache state. The file is read once before the runs,
# so every reader finds it in the page cache; each process reports its first run apart from the
# median of the five after it, which is where Vinyl's GPU compiles its kernels.
#
#   benchmarks/scan_report.sh /tmp/scan.parquet
#
# It prints one line per reader and scan. Every line of a scan must give the same rows and
# checksum; the script fails when they differ. A GPU line that says `refused` is a file whose
# columns the Apple GPU does not read (`vinyl explain` gives the reason).
set -euo pipefail
if [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = "1" ]; then
  exec arch -arm64 /bin/bash "$0" "$@"
fi
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
file=${1:?give the path of a file from scripts/generate-scan-file.py}
machine="$(scripts/vx-dir.sh)/fleet/m4-uma.vx"

echo "machine: $(sysctl -n hw.model), $(sysctl -n machdep.cpu.brand_string)," \
  "$(sysctl -n hw.perflevel0.physicalcpu 2>/dev/null || echo ?) performance and" \
  "$(sysctl -n hw.perflevel1.physicalcpu 2>/dev/null || echo 0) efficiency cores," \
  "$(($(sysctl -n hw.memsize) / 1073741824)) GiB; macOS $(sw_vers -productVersion)"
echo "Vx $(cut -c1-12 vx-revision.txt), -O3; Vinyl $(git rev-parse --short=12 HEAD)$(git diff --quiet HEAD -- src benchmarks || echo ' with local changes')"
uv run --script benchmarks/scan_baselines.py --versions 2>/dev/null
echo "file: $file, $(stat -f %z "$file") bytes"
uv run --script benchmarks/scan_baselines.py --layout "$file" 2>/dev/null
cat "$file" > /dev/null
echo "cache: warm (the file was read once just now)"
echo "date: $(date -u +%Y-%m-%dT%H:%MZ)"

failed=0
for scan in full id lt1 lt50; do
  lines=()
  for reader in pyarrow pyarrow1 polars polars1; do
    lines+=("$(uv run --script benchmarks/scan_baselines.py "$file" "$reader" "$scan" 2>/dev/null | tail -1)")
  done
  for mode in collect batches phases; do
    lines+=("$(scripts/vxc -O3 --package vinyl=src --run benchmarks/scan_speed.vx -- "$file" "$scan" "$mode" 2>/dev/null | grep '^vinyl')")
  done
  for mode in collect batches; do
    gpu=$(scripts/vxc -O3 --package vinyl=src --host default --machine "$machine" \
      --run benchmarks/scan_speed_gpu.vx -- "$file" "$scan" "$mode" 2>/dev/null | grep '^vinyl' || true)
    lines+=("${gpu:-vinyl gpu $mode $scan: refused}")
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
