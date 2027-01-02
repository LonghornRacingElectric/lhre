#!/usr/bin/env bash
# Run the #117 fault-injection matrix in Gazebo and score every run.
#
# Run from autonomy/ros2 after ./scripts/build.sh, on Ubuntu or inside the
# Docker container. Each run is one headless launch of the gate stack in
# ../gate/stack.args, shared with run_gate.sh (#237), with at most one fault
# from fault_injector. Bags go to $OUT/bags (never into git,
# see testing/README.md) and analyze_run.py writes one row per run to
# $OUT/results.csv (a rerun replaces its row); summarize.py turns that into
# $OUT/summary.md. The defaults are the Sim v2 fault matrix, on the FMU plant
# that stack.args selects (the gate README says what a run needs).
#
#   ../testing/tools/fault_injection/run_faults.sh
#   CASES="ekf_kill lidar_drop" SPEEDS=5 REPEATS=1 CLEAN_SEEDS= \
#       ../testing/tools/fault_injection/run_faults.sh
#   EXTRA="safety_lidar_timeout_s:=1.5" ...   # CPU-rendered machines (#123), diagnostic only
#   RECORD_TOPICS="/lhr/imu/data /lhr/mission/reset" ...  # more topics in every bag
# no set -e: one failed run must not end the campaign. The score reports it.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
ROS2=$(cd "$HERE/../../../ros2" && pwd)
source "$HERE/../gate/stack.sh"
STACK=$(gate_stack) || exit 2

# Empty means none, like CLEAN_SEEDS: CASES= runs only the clean laps.
CASES=${CASES-"ekf_kill controller_kill controller_pause odom_nan odom_spike lidar_drop cmd_nan steer_freeze imu_drop wheel_drop mission_kill planner_kill lidar_blind lidar_old detector_kill fusion_kill detector_kill_corner fusion_kill_corner planner_kill_corner geofence phone_stop phone_lost remote_stop"}
SPEEDS=${SPEEDS:-"3 5 8"}
REPEATS=${REPEATS:-2}
CLEAN_SEEDS=${CLEAN_SEEDS-"1 2 3 4 5"}   # clean laps: false trips
TRACK=${TRACK:-oval}
CLEAN_TRACK=${CLEAN_TRACK:-rules_autocross}  # the Sim v2 courses; autocross for the MVP's
AFTER=${AFTER:-28}          # fault starts this many sim seconds after DRIVING; the car stands for the first 3
AT_SPEED=${AT_SPEED:-0.92}  # ...and once the car is at this share of v_max
CORNER=0.1                  # 1/m. A *_corner case also waits for the tight end of the oval (1/9 m)
CORNER_V=5                  # m/s. a_lat_max caps the car near 5.2 m/s there, so no faster tier
RUN_S=${RUN_S:-63}          # sim seconds per faulted run
CLEAN_S=${CLEAN_S:-180}     # sim seconds per clean lap: the gate's cap on the same courses
HANG_S=${HANG_S:-60}        # wall seconds of a stopped /clock: hung (#227)
FENCE=${FENCE:-20}          # geofence case: radius well inside the track
OUT=${OUT:-$HOME/lhr-test-data/$(date +%F)-fault-injection}
EXTRA=${EXTRA:-}
# awk reads a typo such as 0,95 as 0, which would silently turn the gate off.
if ! [[ $AT_SPEED =~ ^[0-9]*\.?[0-9]+$ ]] \
        || ! awk -v f="$AT_SPEED" 'BEGIN { exit !(f <= 1) }'; then
    echo "run_faults: AT_SPEED must be a number from 0 to 1 (0 fires on time alone), got '$AT_SPEED'" >&2
    exit 2
fi
if [ -n "$EXTRA" ]; then
    # No run gets its own settings in the Sim v2 criteria. analyze_run.py
    # records EXTRA on every row, so none of them can pass.
    echo "run_faults: EXTRA is set, so this campaign is diagnostic and cannot pass acceptance" >&2
fi

TOPICS="/clock /lhr/safety/status /lhr/safety/heartbeat /lhr/mission/status
/lhr/vehicle/odom /lhr/vehicle/odom_truth /lhr/vehicle/cmd /lhr/sim/fault
/lhr/vehicle/steering_measured /lhr/metrics/lap_complete /lhr/sim/ebs
/lhr/sensor/cones_detected /lhr/perception/cones_classified /lhr/track/centerline
/lhr/vehicle/shutdown_closed /lhr/vehicle/brake_applied
/lhr/mission/emergency /lhr/sim/fmu_pose_lag /tf /lhr/vehicle/joint_states /lhr/vehicle/scene"
TOPICS=$(recorded_topics "$TOPICS") || exit 2
RECORD_QOS=$(record_qos) || exit 2
mkdir -p "$OUT/bags"
failed=''

cleanup() {
    # [x] keeps pkill -f from matching this script's own command line.
    pkill -f '[g]z sim'
    pkill -f '[p]arameter_bridge'
    sleep 2
    clean_shm
}

stop_launch() {  # pid of a setsid launch: stop it and every node it started
    # TERM to ros2 launch alone leaves its nodes running, still publishing
    # into the next run, so the whole process group gets it.
    kill -TERM -- -"$1" 2>/dev/null
    # The timer can outlive its shell. Close its copy of the ROS domain lock.
    ( sleep 15; kill -KILL -- -"$1" ) 9<&- 2>/dev/null &
    local guard=$!
    wait "$1" 2>/dev/null
    kill "$guard" 2>/dev/null
    sleep 1
    kill -KILL -- -"$1" 2>/dev/null  # whatever ignored TERM
}

world_for() {  # track seed: prints world:=<sdf>, or nothing if one is committed
    # Without a committed <track>_seed<N>.sdf the launch refuses to start,
    # so generate the one the seed asks for.
    local track=$1 seed=$2
    [ -f "$ROS2/src/lhr_gazebo/worlds/${track}_seed${seed}.sdf" ] && return 0
    local sdf="$OUT/worlds/${track}_seed${seed}.sdf"
    if [ ! -f "$sdf" ]; then
        mkdir -p "$OUT/worlds"
        python3 "$ROS2/src/lhr_gazebo/scripts/generate_world.py" \
            --style "$track" --seed "$seed" --output "$sdf" > /dev/null || return 1
    fi
    echo "world:=$sdf"
}

one_run() {  # id kind track seed v_max seconds [launch args...]
    local id=$1 kind=$2 track=$3 seed=$4 vmax=$5 secs=$6
    shift 6
    local bag="$OUT/bags/$id"
    local metrics=false keep_lapping=true
    local watch_args=()
    if [ "$kind" = clean ]; then
        metrics=true
        keep_lapping=false
        watch_args=(--settle 2)
    fi
    local world
    if ! world=$(world_for "$track" "$seed"); then
        echo "no world for $track seed $seed, skipping" >&2
        failed="$failed $id"
        return
    fi
    rm -rf "$bag"
    if ! new_phone "$bag." "$@"; then
        failed="$failed $id"
        return
    fi
    ros2 bag record -s mcap -o "$bag" --qos-profile-overrides-path "$RECORD_QOS" \
        --topics $TOPICS > "$OUT/bags/$id.record.log" 2>&1 &
    local rec=$!
    # Only clean runs need metrics. A fault trial keeps lapping: the mission
    # ends itself after one lap, and a delayed fault would find the car stopped
    # and safety disarmed.
    local launch_args=(
        gui:=false track_style:="$track" seed:="$seed" \
        v_max:="$vmax" ${world:+"$world"} $EXTRA "$@" enable_metrics:="$metrics" \
        keep_lapping:="$keep_lapping" output_csv:="$bag.metrics.csv"
        "${PHONE_ARGS[@]}")
    printf '%s\n' "${launch_args[@]}" > "$bag.args.txt"
    setsid ros2 launch lhr_gazebo gazebo_demo.launch.py "${launch_args[@]}" \
        > "$bag.launch.log" 2>&1 &
    local launch=$!
    start_phone
    # Fault trials run to the sim-time cap. Clean runs settle after the
    # mission ends, or after metrics ends the run without a lap. A stopped
    # /clock is a hung run.
    local code=0
    python3 "$HERE/../gate/watch_run.py" --cap "$secs" --hang "$HANG_S" "${watch_args[@]}" \
        --pid "$launch" --out "$OUT/bags/$id.end.txt" || code=$?
    # A background job ignores SIGINT in a non-interactive shell; TERM is
    # what makes the recorder close the bag.
    stop_launch "$launch"
    kill -TERM "$rec"
    wait "$rec" 2>/dev/null
    stop_phone
    cleanup
    if [ "$code" = 130 ]; then
        echo "interrupted during $id" >&2
        exit 130
    fi
    python3 "$HERE/analyze_run.py" "$bag" --id "$id" --case "$kind" \
        --track "$track" --seed "$seed" --v-max "$vmax" --fence "$FENCE" \
        --end "$bag.end.txt" --launch-args "$bag.args.txt" --extra="$EXTRA" \
        --csv "$OUT/results.csv" || failed="$failed $id"
}

plan() {  # one line per run: id kind track seed v_max seconds, then launch arguments
    local kind fault v r s args gate
    for kind in $CASES; do
        fault=${kind%_corner}
        for v in $SPEEDS; do
            # The fault also waits for the car to be at its tier's speed:
            # on the oval a time alone landed the 8 m/s tier in a corner (#207).
            gate="fault_min_speed_mps:=$(awk -v v="$v" -v f="$AT_SPEED" 'BEGIN { print v * f }')"
            if [ "$fault" != "$kind" ]; then
                awk -v v="$v" -v c="$CORNER_V" 'BEGIN { exit !(v <= c) }' || continue
                gate="$gate fault_min_curvature:=$CORNER"
            fi
            for r in $(seq 1 "$REPEATS"); do
                case $kind in
                    # Not an injection: the car trips where it crosses the fence.
                    geofence) args="safety_geofence_radius_m:=$FENCE" ;;
                    controller_pause)
                        args="fault:=$kind fault_after_s:=$AFTER $gate fault_duration_s:=3" ;;
                    # The relay closes again, and the car must stay where it is.
                    remote_stop)
                        args="fault:=$kind fault_after_s:=$AFTER $gate fault_duration_s:=1" ;;
                    # The phone gives the go too: it can only stop a car that it holds.
                    phone_*)
                        args="fault:=$kind fault_after_s:=$AFTER $gate auto_go:=false phone_estop:=true phone_estop_max_age_ms:=1000" ;;
                    *) args="fault:=$fault fault_after_s:=$AFTER $gate" ;;
                esac
                echo "${kind}_v${v}_r${r} $kind $TRACK 1 $v $RUN_S $STACK $args"
            done
        done
    done
    for s in $CLEAN_SEEDS; do
        echo "clean_s$s clean $CLEAN_TRACK $s 5 $CLEAN_S $STACK"
    done
}

# The campaign. Tests load the functions above without running it.
PLAN=$(checked_plan) || exit 2
printf '%s\n' "$PLAN" | cut -d' ' -f1 > "$OUT/expected.txt"
first_run=1
n=0 total=$(wc -l <<< "$PLAN")
while read -r id kind track seed v secs args <&3; do
    reserve_run_domain || exit 2
    if [ "$first_run" = 1 ]; then
        cleanup
        first_run=0
    fi
    # lhr shows these lines as the progress of a job. The summary says if a run passed.
    n=$((n + 1))
    echo "=== [$n/$total] $id"
    # $args is split on purpose: one launch argument per word.
    one_run "$id" "$kind" "$track" "$seed" "$v" "$secs" $args
    [[ " $failed " != *" $id "* ]]  # it ran, and its bag was analyzed
    echo "=== [$n/$total] $id exit $?"
    release_run_domain
done 3<<< "$PLAN"
status=0
python3 "$HERE/summarize.py" "$OUT/results.csv" --expected "$OUT/expected.txt" \
    > "$OUT/summary.md" || status=1
if [ -n "$failed" ]; then
    status=1
    printf '\nRuns with no world or a failed analysis:%s\n' "$failed" \
        >> "$OUT/summary.md"
fi
cat "$OUT/summary.md"
exit "$status"
