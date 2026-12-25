#!/usr/bin/env bash
# Run the 10/28 Software MVP gate (#109) in Gazebo and score it.
#
# Run from autonomy/ros2 after ./scripts/build.sh, on Ubuntu or inside the
# Docker container. Every gate run launches with the gate stack in
# stack.args, which run_faults.sh shares (#237): the FMU plant,
# perception:=lidar estimator:=ekf with safety on, the Mid-360 caster and
# stereo camera fusion. The FMU needs its artifact, BobSim and fmpy (README).
# Lap time is scored against a reference lap computed from the course (#232).
# BASELINE=1 adds one truth-stack run per seed (perception:=sim
# estimator:=truth) for comparison only, and names its own arguments. A run
# ends SETTLE_S sim seconds after the mission reaches FINISHED or EMERGENCY,
# or after metrics ends the run without a lap (the mission does not know of an
# invalid lap), or at RUN_S sim seconds. So a slow machine runs the same
# campaign, only longer. The mission finds the end of its own lap, as on the
# car, and metrics only judges it (#607). Wall time only catches a hung sim:
# /clock stopped for HANG_S (#227). score_gate.py then writes
# $OUT/results.csv and $OUT/summary.md.
#
#   ../testing/tools/gate/run_gate.sh
#   SEEDS=1 REPEATS=1 ACCEL_REPEATS=1 SKIDPAD_REPEATS=1 ../testing/tools/gate/run_gate.sh
#   EXTRA="safety_lidar_timeout_s:=1.5" ...   # CPU-rendered machines (see the gate README)
#   PHONE_REPEATS=0 ...                      # without the run that the phone starts
#   RECORD_TOPICS="/lhr/imu/data /lhr/mission/reset" ...  # more topics in every bag
set -u
HERE=$(cd "$(dirname "$0")" && pwd)

SEEDS=${SEEDS-"1 2 3 4 5"}
REPEATS=${REPEATS:-3}
ACCEL_REPEATS=${ACCEL_REPEATS-3}   # empty or 0 skips acceleration
SKIDPAD_REPEATS=${SKIDPAD_REPEATS-3}  # empty or 0 skips skidpad
PHONE_REPEATS=${PHONE_REPEATS-1}   # runs of the first seed with the phone's go. Empty or 0 skips them
BASELINE=${BASELINE:-0}            # 1 adds the truth-stack runs, for comparison
IMU_SEED=${IMU_SEED:-1}            # first Gazebo draw; each gated run increments it
if ! [[ $IMU_SEED =~ ^[0-9]+$ ]] || [ "${#IMU_SEED}" -gt 10 ]; then
    echo "IMU_SEED must be an unsigned 32-bit integer" >&2
    exit 2
fi
IMU_SEED=$((10#$IMU_SEED))
if [ "$IMU_SEED" -gt 4294967295 ]; then
    echo "IMU_SEED must be an unsigned 32-bit integer" >&2
    exit 2
fi
RUN_S=${RUN_S:-180}                # sim-second cap per run
SETTLE_S=${SETTLE_S:-5}            # sim seconds recorded after the run's end (watch_run.py)
HANG_S=${HANG_S:-60}               # wall seconds of a stopped /clock: hung
OUT=${OUT:-$HOME/lhr-test-data/$(date +%F)-mid360-fusion-gate}
EXTRA=${EXTRA:-}
TRACK_STYLE=${TRACK_STYLE:-autocross}
REAL_TRACKS=${REAL_TRACKS:-}       # opt-in fixed imported layouts, seed 1
REAL_REPEATS=${REAL_REPEATS-1}     # Sim v2 runs each imported layout once
EXTREMES=${EXTREMES-}
EXTREME_REPEATS=${EXTREME_REPEATS-1}
ALLOW_NONCOMPLIANT=${ALLOW_NONCOMPLIANT:-0}
PLAN_ONLY=${PLAN_ONLY:-0}         # print the audited matrix, do not launch or clean up
if [[ ! "$REAL_REPEATS" =~ ^[0-9]+$ ]]; then
    echo 'REAL_REPEATS must be a nonnegative integer' >&2
    exit 2
fi
if [[ ! "$EXTREME_REPEATS" =~ ^[0-9]+$ ]]; then
    echo 'EXTREME_REPEATS must be a nonnegative integer' >&2
    exit 2
fi
case "$TRACK_STYLE" in
    autocross|rules_autocross) ;;
    *) echo "unsupported gate TRACK_STYLE=$TRACK_STYLE" >&2; exit 2 ;;
esac
ROS2=$(cd "$HERE/../../../ros2" && pwd)
source "$HERE/stack.sh"
STACK=$(gate_stack) || exit 2
if [ -n "$EXTREMES" ]; then
    NAMED_STYLES=$(python3 -c 'from lhr_trackgen.extreme_autocross import SCENARIOS; print(" ".join(SCENARIOS))') || exit 2
    [ "$EXTREMES" = all ] && EXTREMES=$NAMED_STYLES
    for style in $EXTREMES; do
        case " $NAMED_STYLES " in
            *" $style "*) ;;
            *) echo "unsupported extreme course $style" >&2; exit 2 ;;
        esac
    done
fi

# Validate imported references before creating output or stopping any processes.
AUDIT='{}'
if [ -n "$REAL_TRACKS" ]; then
    audit_args=()
    [ "$ALLOW_NONCOMPLIANT" = 1 ] && audit_args+=(--allow-noncompliant)
    AUDIT=$(python3 -m lhr_gazebo.imported_tracks "${audit_args[@]}" $REAL_TRACKS) || exit 2
fi

TOPICS="/clock /lhr/mission/status /lhr/mission/complete /lhr/metrics/lap_complete
/lhr/vehicle/odom /lhr/vehicle/odom_truth /lhr/safety/status /lhr/sim/ebs
/lhr/sensor/cones_detected /lhr/perception/cones_fused /lhr/perception/cones_classified
/lhr/track/centerline /lhr/track/centerline/cone_map /lhr/mission/hold_brake
/lhr/sim/fmu_pose_lag /lhr/sim/stuck_tilt /tf /lhr/vehicle/joint_states /lhr/vehicle/scene"
TOPICS=$(recorded_topics "$TOPICS") || exit 2
RECORD_QOS=$(record_qos) || exit 2

REC='' LAUNCH='' WATCH='' PHONE='' PHONE_KEYS=''

cleanup() {
    # [x] keeps pkill -f from matching this script's own command line.
    pkill -f '[g]z sim'
    pkill -f '[p]arameter_bridge'
    pkill -f '[-]-params-file /tmp/launch_params'
    for _ in $(seq 15); do
        pgrep -f '[-]-params-file /tmp/launch_params' >/dev/null || break
        sleep 1
    done
    # Whatever is still up is killed outright, so it cannot leak into the
    # next run.
    pkill -KILL -f '[g]z sim'
    pkill -KILL -f '[p]arameter_bridge'
    pkill -KILL -f '[-]-params-file /tmp/launch_params'
    sleep 2
    clean_shm
}

stop_run() {  # the watcher, then the launch, then the recorder, then the phone
    [ -n "$WATCH" ] && kill -TERM "$WATCH" 2>/dev/null && wait "$WATCH" 2>/dev/null
    [ -n "$LAUNCH" ] && kill -TERM "$LAUNCH" 2>/dev/null && wait "$LAUNCH" 2>/dev/null
    [ -n "$REC" ] && kill -TERM "$REC" 2>/dev/null && wait "$REC" 2>/dev/null
    # Last: without the phone, a car that still runs stops with an emergency,
    # and that would be in the bag.
    [ -n "$PHONE" ] && kill -TERM "$PHONE" 2>/dev/null && wait "$PHONE" 2>/dev/null
    [ -n "$PHONE_KEYS" ] && rm -rf "$PHONE_KEYS"
    REC='' LAUNCH='' WATCH='' PHONE='' PHONE_KEYS=''
}

on_signal() {
    echo "interrupted, stopping the current run" >&2
    stop_run
    cleanup
    exit 130
}
trap on_signal INT TERM

one_run() {  # id [launch args...]
    local id=$1
    shift
    local dir="$OUT/runs/$id"
    echo "=== $id $(date +%T)"
    local world=''
    if [[ "$id" == *rules_autocross* ]]; then
        local seed
        for arg in "$@"; do
            case "$arg" in seed:=*) seed=${arg#seed:=} ;; esac
        done
        mkdir -p "$OUT/worlds"
        world="$OUT/worlds/rules_autocross_seed${seed}.sdf"
        python3 "$ROS2/src/lhr_gazebo/scripts/generate_world.py" \
            --style rules_autocross --seed "$seed" --output "$world" || return 1
    fi
    # args.txt is written last, so it marks a run that finished.
    if [ -e "$dir/args.txt" ]; then
        echo "$id is done, skipping (move $dir aside to rerun)" >&2
        return
    fi
    if [ -e "$dir" ]; then
        mkdir -p "$OUT/incomplete"
        mv "$dir" "$OUT/incomplete/$id-$(date +%s)"
        echo "$id was cut short last time, moved aside and rerunning" >&2
    fi
    mkdir -p "$dir"
    local phone_args=()
    if [[ " $* " == *" phone_estop:=true "* ]]; then
        # A key for this run only. Each run on a machine has its own ROS
        # domain, so the domain gives each phone its own port too.
        local port=$((47396 + ${ROS_DOMAIN_ID:-0}))
        PHONE_KEYS=$(mktemp -d) || return 1
        ros2 run lhr_phone_estop phone_estop_sender new-key "$PHONE_KEYS" gate > "$dir/phone.log" 2>&1
        phone_args=("phone_estop_keys:=$PHONE_KEYS/phones.txt" "phone_estop_port:=$port"
            "phone_estop_log:=$dir/phone_estop.jsonl")
    fi
    local launch_cmd=(ros2 launch lhr_gazebo gazebo_demo.launch.py
        gui:=false output_csv:="$dir/metrics.csv"
        ${world:+"world:=$world"} $EXTRA "$@" "${phone_args[@]}")
    ros2 bag record -s mcap -o "$dir/bag" --qos-profile-overrides-path "$RECORD_QOS" \
        --topics $TOPICS > "$dir/record.log" 2>&1 &
    REC=$!
    # A background job ignores SIGINT in a non-interactive shell, so the
    # launch is stopped with TERM, which it handles the same way.
    "${launch_cmd[@]}" > "$dir/launch.log" 2>&1 &
    LAUNCH=$!
    if [ "${#phone_args[@]}" != 0 ]; then
        python3 "$HERE/phone_go.py" "$PHONE_KEYS" gate "$port" >> "$dir/phone.log" 2>&1 &
        PHONE=$!
    fi
    # The watcher ends the run in sim time, once the car has had time to
    # stop on the recording, and writes why to end.txt for the scorer.
    python3 "$HERE/watch_run.py" --cap "$RUN_S" --settle "$SETTLE_S" \
        --hang "$HANG_S" --pid "$LAUNCH" --out "$dir/end.txt" &
    WATCH=$!
    wait "$WATCH"
    WATCH=''
    stop_run
    printf '%s\n' "${launch_cmd[@]}" > "$dir/args.txt"
    cleanup
}

plan() {  # one line per run: the id, then its launch arguments
    # The truth baseline is the one run that opts out of the gate stack.
    local truth='perception:=sim estimator:=truth safety:=true lidar_source:=gazebo enable_stereo_camera:=false enable_camera_lidar_fusion:=false'
    local imu_seed=$IMU_SEED
    for s in $SEEDS; do
        if [ "$BASELINE" != 0 ]; then
            echo "baseline_${TRACK_STYLE}_s$s track_style:=$TRACK_STYLE seed:=$s $truth"
        fi
        for r in $(seq 1 "$REPEATS"); do
            [ "$imu_seed" -le 4294967295 ] || return 2
            echo "${TRACK_STYLE}_s${s}_r$r track_style:=$TRACK_STYLE seed:=$s $STACK imu_seed:=$imu_seed"
            imu_seed=$((imu_seed + 1))
        done
    done
    for style in $EXTREMES $REAL_TRACKS; do
        local acknowledge=''
        local repeats=$EXTREME_REPEATS
        case " $REAL_TRACKS " in
            *" $style "*)
                repeats=$REAL_REPEATS
                [ "$ALLOW_NONCOMPLIANT" = 1 ] && acknowledge='allow_noncompliant_track:=true'
                ;;
        esac
        if [ "$BASELINE" != 0 ]; then
            echo "baseline_${style}_s1 track_style:=$style seed:=1 $truth $acknowledge"
        fi
        for r in $(seq 1 "$repeats"); do
            [ "$imu_seed" -le 4294967295 ] || return 2
            echo "${style}_s1_r$r track_style:=$style seed:=1 $STACK $acknowledge imu_seed:=$imu_seed"
            imu_seed=$((imu_seed + 1))
        done
    done
    for r in $(seq 1 "${ACCEL_REPEATS:-0}"); do
        [ "$imu_seed" -le 4294967295 ] || return 2
        echo "acceleration_r$r track_style:=acceleration $STACK imu_seed:=$imu_seed"
        imu_seed=$((imu_seed + 1))
    done
    if [ -e "$SKIDPAD_WORLD" ]; then
        for r in $(seq 1 "${SKIDPAD_REPEATS:-0}"); do
            [ "$imu_seed" -le 4294967295 ] || return 2
            echo "skidpad_r$r track_style:=skidpad mission:=skidpad $STACK imu_seed:=$imu_seed"
            imu_seed=$((imu_seed + 1))
        done
    fi
    # All other runs start by themselves (auto_go). On the car a person gives
    # the go, so one lap takes it from the phone and drives with its link
    # (#619). It is last, so the draws of the other runs stay the same.
    for s in ${SEEDS%% *}; do
        for r in $(seq 1 "${PHONE_REPEATS:-0}"); do
            [ "$imu_seed" -le 4294967295 ] || return 2
            echo "phone_${TRACK_STYLE}_s${s}_r$r track_style:=$TRACK_STYLE seed:=$s $STACK auto_go:=false phone_estop:=true phone_estop_max_age_ms:=1000 imu_seed:=$imu_seed"
            imu_seed=$((imu_seed + 1))
        done
    done
}

# Skidpad joins the matrix once its world is in the tree. Until then the pass
# criteria record it as a waiver, which the summary states, not as missing
# runs.
SKIDPAD_WORLD=$HERE/../../../ros2/src/lhr_gazebo/worlds/skidpad_seed1.sdf
if [ "$PLAN_ONLY" = 1 ]; then
    checked_plan || exit 2
    exit 0
fi
mkdir -p "$OUT/runs"
printf '%s\n' "$AUDIT" > "$OUT/course_audits.json"
{
    if [ "${SKIDPAD_REPEATS:-0}" != 0 ] && [ ! -e "$SKIDPAD_WORLD" ]; then
        echo "skidpad: no skidpad_seed1.sdf world in this checkout (#114)"
    fi
} > "$OUT/waived.txt"

# The scorer fails every planned run with no result, so a campaign that was
# cut short can never read as a pass. That only holds if the plan itself
# was not cut short, which checked_plan (stack.sh) makes sure of.
PLAN=$(checked_plan) || exit 2
printf '%s\n' "$PLAN" | cut -d' ' -f1 > "$OUT/expected.txt"
first_run=1
while read -r id args <&3; do
    reserve_run_domain || exit 2
    if [ "$first_run" = 1 ]; then
        cleanup
        first_run=0
    fi
    one_run "$id" $args
    release_run_domain
done 3<<< "$PLAN"
python3 "$HERE/score_gate.py" "$OUT"
