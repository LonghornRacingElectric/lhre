#!/usr/bin/env bash
# Build a tree of the repo, or run the harness on a tree that is built, in the CI image.
#
#   stress.sh build TREE WORKERS
#   stress.sh run TREE WORKERS COMMAND...   (COMMAND as for python3 -m lhr_stress)
#
# The harness is the one beside this script. Files have paths from the current folder.
#
#   LHR_IN_IMAGE=1   the shell is already in the CI image, so do not start Docker
#   STRESS_DOCKER    the docker command (default: docker)
#   STRESS_MEMORY    the memory limit for Docker (default: 10g)
set -euo pipefail

if (($# < 3)); then
  sed -n '2,11s/^# \{0,1\}//p' "$0"
  exit 2
fi
package=$(cd "$(dirname "$0")/.." && pwd)
tree=$(cd "$2" && pwd)

if [[ ${LHR_IN_IMAGE:-} != 1 ]]; then
  image=$(grep -om1 'ghcr.io/longhornracingelectric/autonomy-ci@sha256:[0-9a-f]*' \
    "$tree/.github/workflows/ci.yml")
  # The folders have the same paths inside, so the arguments mean the same there.
  # The folder above the tree also holds the compiler cache.
  above=$(dirname "$tree")
  # shellcheck disable=SC2086 # STRESS_DOCKER can be two words.
  exec ${STRESS_DOCKER:-docker} run --rm --init --network none --cpus "$3" \
    --memory "${STRESS_MEMORY:-10g}" --user "$(id -u):$(id -g)" -e HOME=/tmp \
    -e LHR_IN_IMAGE=1 -v "$above:$above" -v "$package:$package" -v "$PWD:$PWD" -w "$PWD" \
    "$image" bash "$package/scripts/stress.sh" "$@"
fi

command=$1 workers=$3
shift 3
set +u # The setup files of ROS read variables that are not set.
# shellcheck disable=SC1091
source /opt/ros/jazzy/setup.bash
if [[ $command == build ]]; then
  cd "$tree/autonomy/ros2"
  if command -v ccache >/dev/null; then
    CCACHE_DIR=$(dirname "$tree")/ccache
    export CCACHE_DIR CMAKE_CXX_COMPILER_LAUNCHER=ccache
  fi
  MAKEFLAGS=-j$(((workers + 3) / 4)) colcon build --parallel-workers 4 \
    --cmake-args -DBUILD_TESTING=OFF --packages-up-to lhr_gazebo
else
  # shellcheck disable=SC1091
  source "$tree/autonomy/ros2/install/setup.bash"
  # Each worker is one process, so its math library must not start more threads.
  export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
  PYTHONPATH=$package:$PYTHONPATH exec python3 -m lhr_stress "$@" --workers "$workers"
fi
