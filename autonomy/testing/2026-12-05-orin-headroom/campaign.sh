#!/usr/bin/env bash
# Every replay of this writeup in the current power mode (#363).
#
#   campaign.sh [repeats]           # repeats of each recorded run, default 2
#   PARTS="sweep" campaign.sh       # some parts only (default: replays real sweep)
#
# - replays: each run record.sh recorded (autocross, skidpad), through the
#   full car stack at 1x, with the launch arguments it was recorded with.
# - real: the 10/4 Mid-360 recordings through the detector alone, three ways:
#   the gate's detector parameters (the mount from the bag's TF, since the
#   sensor sat on a tripod), the same with 0.5 s scan stacking, and the
#   node's defaults, as the 12/2 replay ran it.
# - sweep (MAXN only): the autocross run with every CPU core pinned at
#   2.2, 1.42, 1.11 and 0.73 GHz (README). Needs passwordless sudo.
# Labels start with the power mode. Results in ~/hr-data/runs.
#
# Environment:
#   INPUTS  record.sh's runs, one directory per run holding bag/ and
#           args.txt (default ~/hr-data/inputs/gate/runs). Every part needs
#           the autocross run's launch arguments
#   REAL    a directory of the 10/4 Mid-360 recordings as .mcap files, from
#           SharePoint (README, Data) (default ~/bench/replay/bags, where the
#           12/2 benchmark keeps them)
# Exits 2 if a part's inputs are missing rather than run on nothing.
HERE=$(cd "$(dirname "$0")" && pwd)
INPUTS=${INPUTS:-$HOME/hr-data/inputs/gate/runs}
REAL=${REAL:-$HOME/bench/replay/bags}
REPEATS=${1:-2}
PARTS=${PARTS:-replays real sweep}
mode=$(nvpmodel -q | sed -n 's/^NV Power Mode: //p')
[ -n "$mode" ] || { echo "nvpmodel reports no power mode" >&2; exit 2; }
shopt -s nullglob
# args.txt is one token per line; drop "ros2 launch lhr_gazebo gazebo_demo.launch.py".
launch_args() { tail -n +5 "$1/args.txt" | tr '\n' ' '; }
runs=("$INPUTS"/*/)
autocross=$(find "$INPUTS" -maxdepth 1 -name 'autocross_*' 2> /dev/null | sort | head -1)
if [ ${#runs[@]} -eq 0 ] || [ ! -f "$autocross/args.txt" ]; then
    echo "no recorded runs, or no autocross run, in $INPUTS: run record.sh or set INPUTS" >&2
    exit 2
fi

# shellcheck disable=SC2046  # launch_args prints one word per argument
if [[ " $PARTS " == *" replays "* ]]; then
    for run in "${runs[@]}"; do
        run=${run%/}
        for rep in $(seq "$REPEATS"); do
            "$HERE/headroom.sh" "$mode-$(basename "$run")-$rep" "$run/bag" $(launch_args "$run")
        done
    done
fi
# shellcheck disable=SC2046  # as above
if [[ " $PARTS " == *" real "* ]]; then
    bags=("$REAL"/*.mcap)
    if [ ${#bags[@]} -eq 0 ]; then
        echo "no .mcap recordings in $REAL: fetch them from SharePoint or set REAL" >&2
        exit 2
    fi
    export PLAYER_ARGS="--topics /lhr/lidar/points /lhr/vehicle/odom"
    for bag in "${bags[@]}"; do
        name=$(basename "$bag" .mcap)
        CAR_STACK_ONLY=lidar_cone_detector "$HERE/headroom.sh" "$mode-real-$name" "$bag" \
            $(launch_args "$autocross") lidar_sensor_transform_source:=tf
        CAR_STACK_ONLY=lidar_cone_detector "$HERE/headroom.sh" "$mode-realstack-$name" "$bag" \
            $(launch_args "$autocross") lidar_sensor_transform_source:=tf \
            lidar_stack_window_sec:=0.5
        STACK=detector-defaults "$HERE/headroom.sh" "$mode-realdefaults-$name" "$bag"
    done
    unset PLAYER_ARGS
fi
# shellcheck disable=SC2046  # as above
if [[ " $PARTS " == *" sweep "* ]] && [ "$mode" = MAXN ]; then
    for khz in 2201600 1420800 1113600 729600; do
        CAP_KHZ=$khz "$HERE/headroom.sh" "$mode-pin$((khz / 1000))-$(basename "$autocross")" \
            "$autocross/bag" $(launch_args "$autocross")
    done
fi
