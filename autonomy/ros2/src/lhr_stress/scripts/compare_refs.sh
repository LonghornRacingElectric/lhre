#!/usr/bin/env bash
# Run the same random cases on two versions of the stack. Print what got better and worse.
#
#   compare_refs.sh BASE NEW [SEEDS [WORKERS]]
#
# BASE and NEW are git refs of this clone. SEEDS is '0-1999' or a file (see the README).
# The harness is the one beside this script, so the two versions do not need to have it.
#
#   STRESS_SHELL  a command that runs bash from its input where the work is done
#                 (default: 'bash -s', for a server: 'ssh SERVER bash -s')
#   STRESS_DIR    the folder for builds and results there, from its home folder
#   and the variables of stress.sh
set -euo pipefail

if (($# < 2)); then
  sed -n '2,13s/^# \{0,1\}//p' "$0"
  exit 2
fi
seeds=${3:-0-1999} workers=${4:-8}
package=$(cd "$(dirname "$0")/.." && pwd)
repo=$(git -C "$package" rev-parse --show-toplevel)
dir=${STRESS_DIR:-agents/stress}

# Run one line of bash in the work folder. The rest of the input is for that line.
there() {
  {
    printf '%s\n' "export LHR_IN_IMAGE='${LHR_IN_IMAGE:-}' STRESS_DOCKER='${STRESS_DOCKER:-docker}' \
STRESS_MEMORY='${STRESS_MEMORY:-10g}'; cd && mkdir -p $dir && cd $dir && { $1; }; exit"
    cat
  } | ${STRESS_SHELL:-bash -s}
}

tar -c -C "$package/.." --exclude __pycache__ lhr_stress |
  there "rm -rf harness && mkdir -p harness refs results && tar -x -C harness"
names=()
for ref in "$1" "$2"; do
  sha=$(git -C "$repo" rev-parse --verify "$ref^{commit}")
  name=${sha:0:12}
  names+=("$name")
  if ! there "test -e refs/$name/.built" </dev/null; then
    echo "Build $ref ($name)" >&2
    # A clone on Windows can have other line endings, and scripts in Linux cannot.
    git -C "$repo" -c core.autocrlf=false -c core.eol=lf archive "$sha" \
      autonomy/ros2 vehicle .github/workflows/ci.yml |
      there "mkdir -p refs/$name && tar -x -C refs/$name"
    there "bash harness/lhr_stress/scripts/stress.sh build refs/$name $workers \
      > results/build-$name.log 2>&1 && touch refs/$name/.built || {
        tail -n 30 results/build-$name.log; exit 1; }" </dev/null >&2
  fi
done
if [[ -f $seeds ]]; then
  there "cat > results/seeds.txt" <"$seeds"
  seeds=seeds.txt
fi
for name in "${names[@]}"; do
  echo "Run $name" >&2
  there "cd results && bash ../harness/lhr_stress/scripts/stress.sh run ../refs/$name $workers \
    run $seeds --out run-$name.jsonl > run-$name.txt" </dev/null
done
echo "base: $1 (${names[0]}), new: $2 (${names[1]}), seeds: ${3:-0-1999}"
echo
there "cd results && bash ../harness/lhr_stress/scripts/stress.sh run ../refs/${names[1]} \
  $workers compare run-${names[0]}.jsonl run-${names[1]}.jsonl" </dev/null
