#!/usr/bin/env bash
# Builds the Vx compiler at the revision in vx-revision.txt, for this repository alone.
#
#   scripts/build-vx.sh
#
# The build lives in .vx/ at the root of this repository, which git ignores. It is a
# clone of the Vx repository, so building it does not touch your own Vx checkout.
#
# A shared build in $VX_SNAPSHOT (default: ~/dev/vx-snapshot) serves every project with the same
# pin, and scripts/vxc prefers it (scripts/vx-dir.sh). Run this script only when the snapshot is
# missing or pins another revision.
#
# Environment:
#   VX_REPO   the Vx repository to clone from (default: ~/dev/vx)
#   VX_DIR    where to put the pinned build (default: <this repository>/.vx)
#
# Use scripts/vxc to run the compiler that this script builds.
set -euo pipefail

# On Apple Silicon, a shell that runs under Rosetta starts the linker as x86_64, and the
# build fails. Start this script again as arm64.
if [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = "1" ]; then
  exec arch -arm64 /bin/bash "$0" "$@"
fi

root=$(cd "$(dirname "$0")/.." && pwd)
rev=$(tr -d '[:space:]' < "$root/vx-revision.txt")
vx_repo=${VX_REPO:-$HOME/dev/vx}
vx_dir=${VX_DIR:-$root/.vx}

if [ -z "$rev" ]; then
  echo "error: vx-revision.txt is empty" >&2
  exit 1
fi

if [ ! -d "$vx_dir/.git" ]; then
  echo "Cloning $vx_repo into $vx_dir"
  git clone --quiet "$vx_repo" "$vx_dir"
fi

# The pinned revision may be newer than the clone. Fetch it from the source repository.
if ! git -C "$vx_dir" cat-file -e "$rev^{commit}" 2>/dev/null; then
  echo "Fetching $rev from $vx_repo"
  git -C "$vx_dir" fetch --quiet "$vx_repo"
fi
if ! git -C "$vx_dir" cat-file -e "$rev^{commit}" 2>/dev/null; then
  echo "error: $vx_repo does not have the commit $rev" >&2
  exit 1
fi

current=$(git -C "$vx_dir" rev-parse HEAD 2>/dev/null || true)
if [ "$current" != "$rev" ]; then
  echo "Checking out $rev"
  git -C "$vx_dir" checkout --quiet --detach "$rev"
fi

cd "$vx_dir"
if [ ! -f config.local ]; then
  ./setup.sh
fi
# shellcheck disable=SC1091
source config.local

# Remove the stamp first, so that a failed build does not leave an old stamp behind.
rm -f "$vx_dir/.vinyl-built-revision"
cargo build --release
# Since Vx 0b8dc589 (#4557), vxc answers contract queries with the solver written in Vx, which it
# loads from libvx_solver beside it. cargo does not build that library, and without it every
# contract fails to prove. Older revisions use z3 and have no such script.
if [ -f scripts/build_solver_library.sh ]; then
  scripts/build_solver_library.sh "$vx_dir/target/release/vxc"
fi
echo "$rev" > "$vx_dir/.vinyl-built-revision"

echo "Built vxc at $rev"
echo "  $vx_dir/target/release/vxc"
