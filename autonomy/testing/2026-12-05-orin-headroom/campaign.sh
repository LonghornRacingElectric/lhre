#!/usr/bin/env bash
# Every replay of this writeup in the current power mode (#363).
#
#   campaign.sh [repeats]     # repeats of each recorded run, default 2
#
# - Each run record.sh recorded (autocross, skidpad), through the full car
#   stack at 1x, with the launch arguments it was recorded with.
# - The 10/4 Mid-360 recordings through the detector alone: once with the
#   gate's detector parameters (the mount from the bag's TF, since the sensor
#   sat on a tripod) and once at the node's defaults, as the 12/2 replay ran.
# - At MAXN, the CPU-cap sweep on the autocross run (README).
# Labels start with the power mode. Results in ~/hr-data/runs.
HERE=$(cd "$(dirname "$0")" && pwd)
INPUTS=${INPUTS:-$HOME/hr-data/inputs/gate/runs}
REAL=${REAL:-$HOME/bench/replay/bags}  # the 10/4 recordings, from SharePoint
REPEATS=${1:-2}
mode=$(nvpmodel -q | sed -n 's/^NV Power Mode: //p')
# args.txt is one token per line; drop "ros2 launch lhr_gazebo gazebo_demo.launch.py".
launch_args() { tail -n +5 "$1/args.txt" | tr '\n' ' '; }
autocross=$(find "$INPUTS" -maxdepth 1 -name 'autocross_*' | sort | head -1)

# shellcheck disable=SC2046  # launch_args prints one word per argument
for run in "$INPUTS"/*/; do
    run=${run%/}
    for rep in $(seq "$REPEATS"); do
        "$HERE/headroom.sh" "$mode-$(basename "$run")-$rep" "$run/bag" $(launch_args "$run")
    done
done
# shellcheck disable=SC2046  # as above
for bag in "$REAL"/*.mcap; do
    name=$(basename "$bag" .mcap)
    CAR_STACK_ONLY=lidar_cone_detector PLAYER_ARGS="--topics /lhr/lidar/points /lhr/vehicle/odom" \
        "$HERE/headroom.sh" "$mode-real-$name" "$bag" \
        $(launch_args "$autocross") lidar_sensor_transform_source:=tf
    STACK=detector-defaults PLAYER_ARGS="--topics /lhr/lidar/points /lhr/vehicle/odom" \
        "$HERE/headroom.sh" "$mode-realdefaults-$name" "$bag"
done
if [ "$mode" = MAXN ]; then
    # shellcheck disable=SC2046  # as above
    for cap in 1467 1100 730; do
        CAP_MHZ=$cap "$HERE/headroom.sh" "$mode-cap$cap-$(basename "$autocross")" \
            "$autocross/bag" $(launch_args "$autocross")
    done
fi
