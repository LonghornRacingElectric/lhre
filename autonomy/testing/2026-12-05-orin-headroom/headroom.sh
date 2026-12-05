#!/usr/bin/env bash
# One measured replay of the car-side stack on the Orin (#363). Run from any
# directory on the Jetson after ../../ros2/scripts/build.sh.
#
#   headroom.sh LABEL BAG [gazebo_demo argument:=value ...]
#
# Launches car_stack.launch.py (only the nodes that run on Orion, wall clock)
# with the given arguments, plays BAG into it with player.py, and records:
# every Python callback's wall and CPU time (cbtime/), each process's CPU
# and RSS every second (procsample.py), tegrastats every 500 ms, and the
# stack's outputs (probe.py). report.py turns a set of runs into tables.
#
# Environment:
#   OUT_ROOT     results go to $OUT_ROOT/LABEL (default ~/hr-data/runs)
#   CAP_MHZ      cap every CPU cluster at this clock for the run, then put
#                the old limit back: the headroom sweep (README)
#   STACK        car (default) or detector: only lidar_cone_detector, at its
#                node defaults, for the real Mid-360 recordings
#   PLAYER_ARGS  extra player.py arguments
#   SETTLE_S     seconds between launch and the first message (default 10)
#
# Holds /home/car/jetson-bench.lock for the whole run, so a teammate's timing
# run and this one never overlap; waits if someone else holds it.
LABEL=${1:?label}
BAG=${2:?bag}
shift 2
HERE=$(cd "$(dirname "$0")" && pwd)
WS=$(cd "$HERE/../../ros2" && pwd)
OUT=${OUT_ROOT:-$HOME/hr-data/runs}/$LABEL
STACK=${STACK:-car}
SETTLE_S=${SETTLE_S:-10}
LOCK=/home/car/jetson-bench.lock
if [ -e "$OUT/player.json" ]; then echo "$OUT already has a run" >&2; exit 2; fi
mkdir -p "$OUT/cb"
cd "$WS" || exit 2
source scripts/_ros_env.sh
source install/setup.bash
set -u  # after the ROS setup, which reads unset variables
# Off any other graph on the box (a teammate's test, a stray container), and
# off the network: on the car every node is on this one computer.
export ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export PYTHONPATH=$HERE/cbtime${PYTHONPATH:+:$PYTHONPATH} LHR_CBTIME_DIR=$OUT/cb

exec 9>> "$LOCK"
if ! flock -n 9; then echo "waiting for $LOCK"; flock 9; fi

pids=''
capped=''
cleanup() {
    # shellcheck disable=SC2086  # pids is a list
    kill $pids 2>/dev/null
    for policy in $capped; do
        sudo tee "$policy/scaling_max_freq" < "$OUT/$(basename "$policy").max_khz" > /dev/null
    done
}
trap cleanup EXIT

if [ -n "${CAP_MHZ:-}" ]; then
    for policy in /sys/devices/system/cpu/cpufreq/policy*; do
        cp "$policy/scaling_max_freq" "$OUT/$(basename "$policy").max_khz" || continue
        capped="$capped $policy"
        echo $((CAP_MHZ * 1000)) | sudo tee "$policy/scaling_max_freq" > /dev/null
    done
fi

{
    echo "label=$LABEL"
    echo "bag=$BAG"
    echo "stack=$STACK"
    echo "args=$*"
    echo "player_args=${PLAYER_ARGS:-}"
    echo "commit=$(cat "$WS/../COMMIT" 2>/dev/null || git -C "$WS" rev-parse HEAD 2>/dev/null)"
    echo "host=$(hostname)"
    echo "l4t=$(head -1 /etc/nv_tegra_release)"
    echo "nvpmodel=$(nvpmodel -q 2>/dev/null | tr '\n' ' ')"
    echo "cpus_online=$(cat /sys/devices/system/cpu/online)"
    echo "cap_mhz=${CAP_MHZ:-}"
    for policy in /sys/devices/system/cpu/cpufreq/policy*; do
        echo "$(basename "$policy")_max_khz=$(cat "$policy/scaling_max_freq")"
    done
    echo "clocks=$(jetperf status 2>&1 | tr '\n' ' ')"
    echo "other_ros=$(pgrep -af 'ros2 launch|gz sim|_node|component_container' | grep -v "$OUT" | tr '\n' ';')"
    echo "start=$(date -Is)"
} > "$OUT/machine.txt"

tegrastats --interval 500 --logfile "$OUT/tegrastats.log" &
pids="$pids $!"
python3 "$HERE/../2026-12-02-jetson-orin-benchmark/procsample.py" "$OUT/proc.csv" 1 &
pids="$pids $!"

if [ "$STACK" = detector ]; then
    # The node itself, not `ros2 run`: a background job here ignores SIGINT,
    # and ros2 run would not pass it on. rclpy installs its own handler.
    "$WS/install/lhr_perception/lib/lhr_perception/lidar_cone_detector" \
        --ros-args -r __node:=lidar_cone_detector > "$OUT/launch.log" 2>&1 &
else
    ros2 launch "$HERE/car_stack.launch.py" "$@" > "$OUT/launch.log" 2>&1 &
fi
launch=$!
pids="$pids $launch"
sleep "$SETTLE_S"
python3 "$HERE/probe.py" "$OUT/probe.json" > "$OUT/probe.log" 2>&1 &
probe=$!
pids="$pids $probe"
sleep 2

# shellcheck disable=SC2086  # PLAYER_ARGS is a list of arguments
python3 "$HERE/player.py" "$BAG" "$OUT/player.json" ${PLAYER_ARGS:-} > "$OUT/player.log" 2>&1
echo "player_exit=$?" >> "$OUT/machine.txt"
sleep 2
for policy in /sys/devices/system/cpu/cpufreq/policy*; do
    echo "$(basename "$policy")_cur_khz_end=$(cat "$policy/scaling_cur_freq")" >> "$OUT/machine.txt"
done
kill -INT "$probe"
kill -INT "$launch"
for _ in $(seq 40); do
    kill -0 "$launch" 2>/dev/null || kill -0 "$probe" 2>/dev/null || break
    sleep 0.5
done
kill -0 "$launch" 2>/dev/null && echo "launch_killed=1" >> "$OUT/machine.txt"
echo "end=$(date -Is)" >> "$OUT/machine.txt"
grep -h 'process has died' "$OUT/launch.log" | sed 's/^/died: /' >> "$OUT/machine.txt"
echo "run $LABEL done: $(ls "$OUT/cb" | wc -l) callback logs"
