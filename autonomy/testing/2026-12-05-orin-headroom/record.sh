#!/usr/bin/env bash
# Record the replay inputs on the Orin: one gate-stack autocross (seed 1) and
# one skidpad run, on the Gazebo plant, with every topic the car-side stack
# reads from its sensors plus the left ZED image the camera fusion uses. The
# hil campaign bags carry the LiDAR, IMU and wheel speeds but no camera, so
# fusion would have nothing to do on them.
#
#   record.sh            # bags under ~/hr-data/inputs/gate/runs/*/bag
#
# The Gazebo plant only moves the car; which plant drove it does not change
# the work the stack does per message. Raw bags never go in git (README).
# Needs the gate harness (../tools/gate) and no other gz sim on the machine.
HERE=$(cd "$(dirname "$0")" && pwd)
WS=$(cd "$HERE/../../ros2" && pwd)
OUT=${OUT:-$HOME/hr-data/inputs}
mkdir -p "$OUT"
cd "$WS" || exit 2
source scripts/_ros_env.sh
source install/setup.bash
set -u  # after the ROS setup, which reads unset variables
grep -v '^plant:=' ../testing/tools/gate/stack.args > "$OUT/stack.args"
export ROS_DOMAIN_ID=74 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST \
    GZ_PARTITION=headroom-record GZ_IP=127.0.0.1
# The same locks as headroom.sh (BENCH_LOCK, lock.sh): a recording loads the box.
# shellcheck source=lock.sh
source "$HERE/lock.sh"
take_bench_locks
# run_gate.sh's cleanup kills every gz sim it can see (gate README).
if pgrep -f 'gz sim' > /dev/null; then echo "a gz sim is running; not recording" >&2; exit 2; fi
stack_file=$OUT/stack.args gate_out=$OUT/gate  # run_gate.sh takes its own OUT
GATE_STACK_FILE=$stack_file EXTRA="plant:=gazebo" \
    SEEDS=1 REPEATS=1 ACCEL_REPEATS=0 SKIDPAD_REPEATS=1 \
    RECORD_TOPICS="/lhr/lidar/points /lhr/imu/data /lhr/sensor/wheel_speeds \
/lhr/vehicle/steering_measured /lhr/vehicle/odom_truth \
/lhr/sensor/zed2i/left/image_rect /lhr/sensor/zed2i/left/camera_info" \
    OUT=$gate_out ../testing/tools/gate/run_gate.sh
