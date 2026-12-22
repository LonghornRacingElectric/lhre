#!/usr/bin/env bash
# FMU-plant gate campaign on the Jetson, isolated from any other ROS graph or
# Gazebo on the network (#350). Needs an aarch64 OrionFMI.fmu from
# `make -C simulation fmu` (simulation/out/fmu/).
HERE=$(cd "$(dirname "$0")" && pwd)
cd "$HERE/../../ros2" || exit 2
source scripts/_ros_env.sh
source install/setup.bash
source "$HERE/env.sh"
export ROS_DOMAIN_ID=74 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST GZ_PARTITION=jet-sone-fmu GZ_IP=127.0.0.1
exec "$HERE/run_pending.sh" fmu
