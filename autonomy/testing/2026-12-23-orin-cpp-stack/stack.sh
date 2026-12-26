#!/usr/bin/env bash
# The car-side stack in Python and in C++ on the same recordings (#381).
#
#   ROOT=<built checkout> RUNS=<folder with the recordings> stack.sh MAXN|30W OUT
#
# Three repeats of each recording, each with the default Fast DDS segment and with 32 MB.
# whole_stack.py replays each pair. LTTng records each message that a node takes (takes.py).
# REPEATS, SEGMENTS and BAGS cut the campaign down. CLASSIFIER=true adds camera_color_classifier.
source "$(dirname "$0")/common.sh"
mode=${1:?MAXN or 30W} out=${2:?output folder}
RUNS=${RUNS:?folder with autocross_s1_r1 and skidpad_r1}
tool=$ROOT/autonomy/testing/tools/perception_zero_copy/whole_stack.py
events=ros2:rcl_node_init,ros2:rcl_publisher_init,ros2:rcl_subscription_init
events=$events,ros2:rcl_publish,ros2:rmw_take
nvpmodel -q | grep -qFx "NV Power Mode: ${POWER[$mode]}" || { echo "not in $mode" >&2; exit 2; }
mkdir -p "$out"

args=(--expect-executable "lidar_cone_detector,lidar_cone_detector_cpp"
      --expect-executable "camera_lidar_fusion,camera_lidar_fusion_cpp"
      --expect-executable "ekf_node,ekf_node_cpp"
      --expect-executable "mission_manager,mission_manager_cpp"
      --expect-executable "safety_node,safety_node_cpp"
      --expect-executable "pursuit_node,pursuit_node_cpp"
      --cpp-arg trace_replay_lineage:=true)
ports=(detector fusion ekf mission safety skidpad_planner track_builder pursuit)
if [ "${CLASSIFIER:-false}" = true ]; then
    ports+=(color_classifier)
    args+=(--expect-executable "camera_color_classifier,camera_color_classifier_cpp"
           --python-arg enable_camera_color_classifier:=true
           --cpp-arg enable_camera_color_classifier:=true)
fi
for port in "${ports[@]}"; do
    args+=(--python-arg "${port}_impl:=python" --cpp-arg "${port}_impl:=cpp")
done

state > "$out/$mode-before.txt" 2>&1
sha256sum "$RUNS"/*/bag/*.mcap > "$out/bags.sha256"
for repeat in ${REPEATS:-1 2 3}; do
    for seg in ${SEGMENTS:-default 32mb}; do
        for bag in ${BAGS:-autocross_s1_r1 skidpad_r1}; do
            planner=track_builder,track_builder_cpp
            [ "$bag" = skidpad_r1 ] && planner=skidpad_planner,skidpad_planner_cpp
            name=$mode-$seg-${bag%_r1}-r$repeat
            if ! idle; then echo "$(date -Is) $name: the machine is busy, stop" | tee -a "$out/campaign.log"; exit 3; fi
            segment "$seg"
            trace_start "$name" "$out/$name.trace" "$events"
            # The size of the segments, once the first stack is up.
            (sleep 30; segments > "$out/$name.shm.txt") &
            python3 "$tool" --run-dir "$RUNS/$bag" --out "$out/$name" --mode "$mode" \
                "${args[@]}" --expect-executable "$planner" --execute > "$out/$name.log" 2>&1
            rc=$?
            trace_stop "$name"
            wait
            echo "$(date -Is) $name rc=$rc $(tail -n 1 "$out/$name.log" | cut -c1-200)" | tee -a "$out/campaign.log"
        done
    done
done
state > "$out/$mode-after.txt" 2>&1
echo "$(date -Is) $mode stack done" | tee -a "$out/campaign.log"
