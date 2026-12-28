#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."

source "$(dirname "$0")/_ros_env.sh"
source install/setup.bash || true

# Without a mission manager this node can drive at once. A later -p in "$@" wins.
ros2 run lhr_control pursuit_node_cpp --ros-args -p wait_for_mission:=true "$@"
