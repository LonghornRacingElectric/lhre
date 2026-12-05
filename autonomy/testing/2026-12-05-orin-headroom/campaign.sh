#!/usr/bin/env bash
# Every replay of this writeup in the current power mode (#363).
#
#   campaign.sh [repeats]           # repeats of each recorded run, default 2
#   PARTS="sweep" campaign.sh       # some parts only (default: replays real sweep)
#
# - replays: each run record.sh recorded (autocross, skidpad), through the
#   full car stack at 1x, with the launch arguments it was recorded with.
# - real: the 10/4 Mid-360 recordings through the detector alone, once with
#   the gate's detector parameters (the mount from the bag's TF, since the
#   sensor sat on a tripod) and once at the node's defaults, as the 12/2
#   replay ran it.
# - sweep (MAXN only): the autocross run with every CPU core pinned at
#   2.2, 1.42, 1.11 and 0.73 GHz (README).
# Labels start with the power mode. Results in ~/hr-data/runs.
HERE=$(cd "$(dirname "$0")" && pwd)
INPUTS=${INPUTS:-$HOME/hr-data/inputs/gate/runs}
REAL=${REAL:-$HOME/bench/replay/bags}  # the 10/4 recordings, from SharePoint
REPEATS=${1:-2}
PARTS=${PARTS:-replays real sweep}
mode=$(nvpmodel -q | sed -n 's/^NV Power Mode: //p')
# args.txt is one token per line; drop "ros2 launch lhr_gazebo gazebo_demo.launch.py".
launch_args() { tail -n +5 "$1/args.txt" | tr '\n' ' '; }
autocross=$(find "$INPUTS" -maxdepth 1 -name 'autocross_*' | sort | head -1)

# shellcheck disable=SC2046  # launch_args prints one word per argument
if [[ " $PARTS " == *" replays "* ]]; then
    for run in "$INPUTS"/*/; do
        run=${run%/}
        for rep in $(seq "$REPEATS"); do
            "$HERE/headroom.sh" "$mode-$(basename "$run")-$rep" "$run/bag" $(launch_args "$run")
        done
    done
fi
# shellcheck disable=SC2046  # as above
if [[ " $PARTS " == *" real "* ]]; then
    for bag in "$REAL"/*.mcap; do
        name=$(basename "$bag" .mcap)
        CAR_STACK_ONLY=lidar_cone_detector PLAYER_ARGS="--topics /lhr/lidar/points /lhr/vehicle/odom" \
            "$HERE/headroom.sh" "$mode-real-$name" "$bag" \
            $(launch_args "$autocross") lidar_sensor_transform_source:=tf
        STACK=detector-defaults PLAYER_ARGS="--topics /lhr/lidar/points /lhr/vehicle/odom" \
            "$HERE/headroom.sh" "$mode-realdefaults-$name" "$bag"
    done
fi
# shellcheck disable=SC2046  # as above
if [[ " $PARTS " == *" sweep "* ]] && [ "$mode" = MAXN ]; then
    for khz in 2201600 1420800 1113600 729600; do
        CAP_KHZ=$khz "$HERE/headroom.sh" "$mode-pin$((khz / 1000))-$(basename "$autocross")" \
            "$autocross/bag" $(launch_args "$autocross")
    done
fi
