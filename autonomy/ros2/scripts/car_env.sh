#!/usr/bin/env bash
# Puts this shell in the ROS network of the car. On the car computer, source it before
# you use ros2 commands: source scripts/car_env.sh
# no set -e: you source this file, and set -e would close your shell on the next error.

_ros2_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$_ros2_dir/scripts/_ros_env.sh"
source "$_ros2_dir/install/setup.bash" || true
set -a
source "$_ros2_dir/src/lhr_jetson/config/car_network.env"
set +a
unset _ros2_dir
