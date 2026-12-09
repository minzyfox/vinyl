#!/usr/bin/env bash
# Tests the `vinyl` command-line program: builds it, runs each case of tests/cli/cases.txt, and
# compares its standard output, standard error and exit code with tests/cli/expected/NAME.txt.
# The time a scan took is written as X there.
#
#   scripts/test-cli.sh            # the build without the GPU driver
#   scripts/test-cli.sh --gpu      # the build with it: every case, then each scan_ case again
#                                  # with --engine apple_gpu, which must give the same rows
#   scripts/test-cli.sh --update   # rewrite the expected files from this build's output; with
#                                  # --gpu, also each NAME.apple_gpu.txt that exists
set -uo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root" || exit 1

kind=cpu
update=0
for a in "$@"; do
  case $a in
    --gpu) kind=gpu ;;
    --update) update=1 ;;
    *) echo "usage: scripts/test-cli.sh [--gpu] [--update]" >&2; exit 2 ;;
  esac
done

work=$(mktemp -d "${TMPDIR:-/tmp}/vinyl-cli-tests.XXXXXX")
trap 'rm -rf "$work"' EXIT
if ! scripts/build-cli.sh "--$kind" -o "$work/vinyl" > /dev/null; then
  echo "FAIL build ($kind)"
  exit 1
fi
run_vinyl=("$work/vinyl")
# Under Rosetta, start the arm64 program as arm64.
if [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = "1" ]; then
  run_vinyl=(arch -arm64 "$work/vinyl")
fi

# The output of `vinyl ARGS...`, in the form of an expected file.
transcript() {
  local code
  "${run_vinyl[@]}" "$@" > "$work/out" 2> "$work/err"
  code=$?
  echo "\$ vinyl $*"
  sed -E 's/ in [0-9]+\.[0-9] ms on / in X ms on /' "$work/out"
  if [ -s "$work/err" ]; then
    echo "-- stderr"
    cat "$work/err"
  fi
  echo "-- exit $code"
}

failed=0
count=0
while read -r name args; do
  case $name in ''|'#'*) continue ;; esac
  # shellcheck disable=SC2086 # the arguments are words
  set -- $args
  expected=tests/cli/expected/$name.txt
  got=$(transcript "$@")
  count=$((count + 1))
  if [ $update = 1 ]; then
    printf '%s\n' "$got" > "$expected"
    echo "wrote $expected"
  elif ! diff -u "$expected" <(printf '%s\n' "$got") > "$work/diff"; then
    echo "FAIL $name"
    sed 's/^/  /' "$work/diff"
    failed=1
  else
    echo "pass $name"
  fi
  if [ $kind = gpu ] && [ "${name#scan_}" != "$name" ]; then
    # The same rows on the GPU: the expected output with the engine's name changed. A case whose
    # batches differ, as each driver packs them by its own cost, has its own NAME.apple_gpu.txt.
    gpu_expected=tests/cli/expected/$name.apple_gpu.txt
    got=$(transcript "$@" --engine apple_gpu)
    if [ -f "$gpu_expected" ]; then
      want=$(cat "$gpu_expected")
    else
      want=$(sed -e 's/ on cpu$/ on apple_gpu/' -e '1s/$/ --engine apple_gpu/' "$expected")
    fi
    if [ $update = 1 ] && [ -f "$gpu_expected" ]; then
      printf '%s\n' "$got" > "$gpu_expected"
      echo "wrote $gpu_expected"
    elif [ $update = 1 ]; then
      :
    elif [ "$got" != "$want" ]; then
      echo "FAIL $name (apple_gpu)"
      diff -u <(printf '%s\n' "$want") <(printf '%s\n' "$got") | sed 's/^/  /'
      failed=1
    else
      echo "pass $name (apple_gpu)"
    fi
  fi
done < tests/cli/cases.txt
[ $update = 1 ] && exit 0
if [ $failed = 0 ]; then
  echo "cli: $count cases pass ($kind)"
fi
exit $failed
