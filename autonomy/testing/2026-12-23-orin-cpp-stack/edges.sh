#!/usr/bin/env bash
# The live Mid-360 to detector and ZED 2i to fusion hand-offs (#381).
#
#   ROOT=<built checkout> LIVOX_WS=~/livox_ws ZED_WS=~/zed_ws edges.sh MAXN|30W OUT
#
# Four paths for each driver and its C++ consumer:
#   intra     one container, intra-process communication on
#   inter     the same container, intra-process communication off. Fast DDS then gives the message
#             to the subscriber in the same process, so the shared memory segment has no effect
#   apart     two processes, with the default Fast DDS segment (0.5 MB)
#   apart32   two processes, with a segment of 32 MB
# The edge "both" runs the two containers and the two sensors together, as on the car, with the
# paths intra and inter. REPEATS, EDGES and PATHS cut the campaign down. The sensors do not move, so static transforms
# are enough. handoff.py reports each capture.
source "$(dirname "$0")/common.sh"
mode=${1:?MAXN or 30W} out=${2:?output folder}
bench=$ROOT/autonomy/testing/2026-12-06-bench-session
events=ros2:rcl_node_init,ros2:rcl_publisher_init,ros2:rcl_subscription_init
events=$events,ros2:rclcpp_subscription_init,ros2:rclcpp_subscription_callback_added
events=$events,ros2:rcl_publish,ros2:rclcpp_intra_publish,ros2:rmw_take,ros2:callback_start
nvpmodel -q | grep -qFx "NV Power Mode: ${POWER[$mode]}" || { echo "not in $mode" >&2; exit 2; }
mkdir -p "$out"
source /opt/ros/jazzy/setup.bash
source "$ROOT/autonomy/ros2/install/local_setup.bash"
source "${ZED_WS:-$HOME/zed_ws}/install/local_setup.bash"
source "${LIVOX_WS:-$HOME/livox_ws}/install/local_setup.bash"
source "$HEADROOM/lock.sh"
take_bench_locks
export ROS_DOMAIN_ID=136 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ROS_LOG_DIR=$out/roslog

python3 - "$bench" "$out" <<'PY'
from pathlib import Path
import sys
import yaml
bench, out = map(Path, sys.argv[1:])
zed = yaml.safe_load((bench / 'zed_params.yaml').read_text())
zed['/**']['ros__parameters']['general']['camera_model'] = 'zed2i'
(out / 'zed.yaml').write_text(yaml.safe_dump(zed))
livox = dict(xfer_format=0, multi_topic=0, data_src=0, publish_freq=10.0, output_data_type=0,
             frame_id='livox_frame', user_config_path=str(bench / 'mid360_config.json'),
             cmdline_input_bd_code='livox0000000001', lvx_file_path='')
(out / 'livox.yaml').write_text(yaml.safe_dump({'livox_lidar_publisher': {'ros__parameters': livox}}))
PY
declare -A driver=(
    [lidar]="livox_package:=livox_ros_driver2 livox_plugin:=livox_ros::DriverNode
        livox_name:=livox_lidar_publisher livox_params:=$out/livox.yaml livox_points_source:=/livox/lidar"
    [camera]="zed_package:=zed_components zed_plugin:=stereolabs::ZedCamera zed_name:=zed_node
        zed_namespace:=zed zed_params:=$out/zed.yaml
        zed_image_source:=/zed/zed_node/left/color/rect/image
        zed_info_source:=/zed/zed_node/left/color/rect/camera_info")
declare -A component=(
    [lidar]="lidar_impl:=cpp lidar_package:=lhr_lidar_cone_detector
        lidar_plugin:=lhr_lidar_cone_detector::DetectorShell fusion_impl:=off"
    [camera]="lidar_impl:=off fusion_impl:=cpp fusion_package:=lhr_camera_lidar_fusion
        fusion_plugin:=lhr_camera_lidar_fusion::FusionShell")
driver[both]="${driver[lidar]} ${driver[camera]}"
component[both]="${component[lidar]/fusion_impl:=off/} ${component[camera]/lidar_impl:=off/}"
declare -A standalone=(
    [lidar]="lhr_lidar_cone_detector/lib/lhr_lidar_cone_detector/lidar_cone_detector_cpp lidar_cone_detector"
    [camera]="lhr_camera_lidar_fusion/lib/lhr_camera_lidar_fusion/camera_lidar_fusion_cpp camera_lidar_fusion")

state > "$out/$mode-before.txt" 2>&1
for repeat in ${REPEATS:-1 2 3}; do
    for edge in ${EDGES:-lidar camera both}; do
        for path in ${PATHS:-intra inter apart apart32}; do
            [[ $edge == both && $path == apart* ]] && continue
            dir=$out/$mode-$edge-$path-r$repeat
            if ! idle; then echo "$(date -Is) $dir: the machine is busy, stop" | tee -a "$out/campaign.log"; exit 3; fi
            mkdir "$dir"
            seg=default ipc=false
            [ "$path" = apart32 ] && seg=32mb
            [ "$path" = intra ] && ipc=true
            segment "$seg"
            trace_start "$(basename "$dir")" "$dir/trace" "$events"
            tf=/opt/ros/jazzy/lib/tf2_ros/static_transform_publisher
            "$tf" --frame-id map --child-frame-id base_link > "$dir/tf.log" 2>&1 & pids=$!
            "$tf" --z 0.58 --frame-id base_link --child-frame-id livox_frame >> "$dir/tf.log" 2>&1 & pids="$pids $!"
            python3 "$HEADROOM/procsample.py" "$dir/proc.csv" 0.5 & pids="$pids $!"
            consumer=${component[$edge]}
            if [[ $path == apart* ]]; then
                consumer="lidar_impl:=off fusion_impl:=off"
                read -r exe name <<< "${standalone[$edge]}"
                "$ROOT/autonomy/ros2/install/$exe" --ros-args -r "__node:=$name" > "$dir/consumer.log" 2>&1 &
                pids="$pids $!"
            fi
            # shellcheck disable=SC2086  # lists of launch arguments
            timeout --signal=INT --kill-after=15s 48s ros2 launch lhr_perception \
                perception_components.launch.py "intra_process:=$ipc" \
                container_executable:=component_container_mt $consumer ${driver[$edge]} \
                > "$dir/launch.log" 2>&1 &
            launch=$!
            sleep 14
            segments > "$dir/shm.txt"
            date +%s%N > "$dir/start_ns"
            sleep 30
            date +%s%N > "$dir/end_ns"
            wait "$launch"
            rc=$?
            trace_stop "$(basename "$dir")"
            # shellcheck disable=SC2086  # a list of process IDs
            kill $pids 2> /dev/null
            # shellcheck disable=SC2086
            wait $pids 2> /dev/null
            echo "$(date -Is) $(basename "$dir") launch rc=$rc" | tee -a "$out/campaign.log"
            sleep 3
        done
    done
done
state > "$out/$mode-after.txt" 2>&1
echo "$(date -Is) $mode edges done" | tee -a "$out/campaign.log"
