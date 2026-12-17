#!/usr/bin/env bash
# Installs the system dependencies of the ROS packages under a source
# directory, with rosdep. The autonomy CI image's build runs it, and so does
# the install step of every autonomy job in ci.yml, so the image and the jobs
# install the same set (README.md next to this file).
#
#   install_deps.sh SRC_DIR          install what is missing
#   install_deps.sh --check SRC_DIR  install nothing, fail if anything is missing
#
# If rosdep's cache resolves every key and nothing is missing, it stops there:
# no apt and no network. In a current image that takes a few seconds. If not,
# it updates apt's lists and rosdep's cache and installs what is missing.
set -euo pipefail

check_only=false
if [ "${1:-}" = --check ]; then
  check_only=true
  shift
fi
src=${1:?usage: install_deps.sh [--check] SRC_DIR}

# CI starts no simulator, so it skips Gazebo's runtime packages. The
# pose-follower tests still need the ros_gz_interfaces messages and services.
skip_keys="ros_gz_sim ros_gz_bridge"

if rosdep check --from-paths "$src" --ignore-src --skip-keys "$skip_keys"; then
  exit 0
fi
if $check_only; then
  echo "install_deps.sh: the image lacks a dependency of $src" >&2
  exit 1
fi

echo "install_deps.sh: installing what is missing"
apt-get update
# `rosdep update` pulls half a dozen YAML files from GitHub and fails the
# whole command on one reset connection, hence the retries.
for attempt in 1 2 3; do
  rosdep update --rosdistro jazzy && break
  echo "rosdep update failed (attempt $attempt), retrying"
  sleep 10
done
rosdep install --from-paths "$src" --ignore-src -y --skip-keys "$skip_keys"
