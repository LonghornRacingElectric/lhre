#!/usr/bin/env bash
# Record a bench session to MCAP with a sidecar that says how it was made.
#
#   record.sh <name> <layout.csv> [seconds]    # Ctrl-C stops it early
#
# Run it while bench.launch.py is up. Writes $OUT/<name>/ (default OUT is
# ~/lhr-test-data/2026-12-06-bench-session):
#   bag/            the MCAP recording: cloud, LiDAR IMU, camera image and
#                   info, cone maps, debug markers, ground fit records, /tf,
#                   /tf_static, safety status, /rosout
#   layout.csv      the taped cone layout, copied
#   launch.txt      bench.launch.py's resolved arguments ($BENCH_STATE)
#   detector.yaml   the detector's live parameters (ros2 param dump)
#   machine.txt     commit, host, jetperf status, nvpmodel -q
#   tegrastats.log  CPU, GPU and power every 500 ms, on a Jetson
# Raw recordings never go in git; the folder goes to SharePoint (README).
# CAMERA_IMAGE and CAMERA_INFO override the camera topics, as
# camera_image_topic and camera_info_topic do in bench.launch.py.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
name=${1:?usage: record.sh <name> <layout.csv> [seconds]}
layout=${2:?usage: record.sh <name> <layout.csv> [seconds]}
seconds=${3:-}
[ -f "$layout" ] || { echo "no layout file $layout" >&2; exit 2; }
OUT=${OUT:-$HOME/lhr-test-data/2026-12-06-bench-session}
dir=$OUT/$name
[ -e "$dir" ] && { echo "$dir exists; pick another name" >&2; exit 2; }
mkdir -p "$dir"
cp "$layout" "$dir/layout.csv"
state=${BENCH_STATE:-/tmp/lhr-bench-launch.txt}
if [ -f "$state" ]; then cp "$state" "$dir/launch.txt"
else echo "warning: no $state; is bench.launch.py running?" >&2; fi

{
  echo "recorded: $(date '+%Y-%m-%d %H:%M:%S %Z')"
  echo "host: $(hostname)"
  echo "commit: $(git -C "$HERE" rev-parse HEAD 2>/dev/null)$(
    git -C "$HERE" diff --quiet HEAD 2>/dev/null || echo ' (dirty)')"
  echo "branch: $(git -C "$HERE" rev-parse --abbrev-ref HEAD 2>/dev/null)"
  for cmd in 'jetperf status' 'nvpmodel -q'; do
    echo "--- $cmd"
    if command -v "${cmd%% *}" > /dev/null; then $cmd 2>&1; else echo 'n/a (not a Jetson)'; fi
  done
  echo "--- ros2 node list"; timeout 10 ros2 node list --no-daemon --spin-time 2 2>&1
} > "$dir/machine.txt"
# --no-daemon: a daemon that started just now may not see the nodes yet.
timeout 20 ros2 param dump --no-daemon --timeout 10 /lidar_cone_detector \
  > "$dir/detector.yaml" 2>&1 || echo "warning: could not dump the detector's parameters" >&2

topics=(
  /lhr/lidar/points /livox/imu
  "${CAMERA_IMAGE:-/lhr/sensor/zed2i/left/image_rect}"
  "${CAMERA_INFO:-/lhr/sensor/zed2i/left/camera_info}"
  /lhr/sensor/cones_detected /lhr/sensor/cones_detected/scan_received
  /lhr/perception/debug /lhr/perception/ground_plane
  /lhr/perception/cones_fused /lhr/perception/cones_classified
  /tf /tf_static /lhr/safety/status /rosout
)
tegra=
if command -v tegrastats > /dev/null; then
  tegrastats --interval 500 --logfile "$dir/tegrastats.log" & tegra=$!
fi
echo "recording ${seconds:+$seconds s }to $dir/bag (Ctrl-C stops)"
# Ctrl-C stops the recorder; this script carries on to stop tegrastats.
trap true INT
if [ -n "$seconds" ]; then
  timeout -s INT "$seconds" ros2 bag record -s mcap -o "$dir/bag" "${topics[@]}"
else
  ros2 bag record -s mcap -o "$dir/bag" "${topics[@]}"
fi
[ -n "$tegra" ] && kill "$tegra" 2> /dev/null
echo "done: python3 $HERE/measure.py $dir"
