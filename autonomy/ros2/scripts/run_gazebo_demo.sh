#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."

source "$(dirname "$0")/_ros_env.sh"
source install/setup.bash || true

# Foxglove is the stack's only viewer (ADR-036), so the demo serves it unless
# told not to: connect Foxglove to ws://localhost:8765. The launch itself
# defaults to foxglove:=false, which keeps the gate and fault runners off the
# bridge. foxglove:=false here turns it off; gui:=false drops the Gazebo window.
viewer=foxglove:=true
for arg in "$@"; do
    case $arg in
        foxglove:=*) viewer='' ;;
    esac
done

# The launch resolves the world from track_style and seed (autocross seed 1
# by default), so the world, cones, mission and pairing width always agree.
# Picking the first .sdf here used to load acceleration_seed1 under an
# autocross configuration once that world sorted first.
ros2 launch lhr_gazebo gazebo_demo.launch.py ${viewer:+"$viewer"} "$@"
