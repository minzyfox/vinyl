#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
rev=$(tr -d '[:space:]' < "$root/fixtures/parquet-testing/revision.txt")
dir=${PARQUET_TESTING_DIR:-$root/.parquet-testing}
repo=${PARQUET_TESTING_REPO:-https://github.com/apache/parquet-testing.git}
if [ ! -d "$dir/.git" ]; then
  git clone --quiet "$repo" "$dir"
fi
if [ -n "$(git -C "$dir" status --porcelain --untracked-files=no)" ]; then
  echo "error: corpus checkout has local tracked changes: $dir" >&2
  exit 1
fi
if ! git -C "$dir" cat-file -e "$rev^{commit}" 2>/dev/null; then
  git -C "$dir" fetch --quiet --depth 1 "$repo" "$rev"
fi
git -C "$dir" checkout --quiet --detach "$rev"
echo "Pinned parquet-testing at $rev in $dir"
