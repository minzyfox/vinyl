# shellcheck shell=bash
# Chooses the Vx build that the scripts use. Source it, or run it to print the folder:
#
#   source "$(dirname "$0")/vx-dir.sh"    # sets vx_dir and vx_stamp
#   scripts/vx-dir.sh                     # prints vx_dir, e.g. for --machine "$(scripts/vx-dir.sh)/fleet/m4-uma.vx"
#
# It uses the first of:
#   1. $VX_DIR, when it is set.
#   2. The shared snapshot in $VX_SNAPSHOT (default: ~/dev/vx-snapshot), when its vx/ was built at
#      the revision in vx-revision.txt. Build it with $VX_SNAPSHOT/build.sh.
#   3. .vx/ in this repository, which scripts/build-vx.sh builds.
#
# vx_dir is the Vx clone, and vx_stamp is the file in it that names the revision it was built
# from. vx_stamp is empty when the build has no stamp.

vx_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
vx_rev=$(tr -d '[:space:]' < "$vx_root/vx-revision.txt")
vx_snapshot=${VX_SNAPSHOT:-$HOME/dev/vx-snapshot}

# The stamp that scripts/build-vx.sh writes, and the one that the snapshot's build.sh writes.
vx_local_stamp_name=.vinyl-built-revision
vx_snapshot_stamp_name=.vx-snapshot-built-revision

if [ -n "${VX_DIR:-}" ]; then
  vx_dir=$VX_DIR
elif [ -f "$vx_snapshot/vx/$vx_snapshot_stamp_name" ] &&
  [ "$(tr -d '[:space:]' < "$vx_snapshot/vx/$vx_snapshot_stamp_name")" = "$vx_rev" ]; then
  vx_dir=$vx_snapshot/vx
else
  vx_dir=$vx_root/.vx
fi

# shellcheck disable=SC2034 # used by the scripts that source this file
vx_stamp=""
for vx_name in "$vx_local_stamp_name" "$vx_snapshot_stamp_name"; do
  if [ -f "$vx_dir/$vx_name" ]; then
    # shellcheck disable=SC2034 # used by the scripts that source this file
    vx_stamp=$vx_dir/$vx_name
    break
  fi
done

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  echo "$vx_dir"
fi
