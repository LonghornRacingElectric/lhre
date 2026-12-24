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
#   CAP_KHZ      pin every CPU core at this clock (one of a cluster's
#                scaling_available_frequencies) for the run, then put the
#                old limits back: the headroom sweep (README). Writes the
#                cpufreq limits with sudo, so it needs passwordless sudo
#                (jet-sone has it). Without CAP_KHZ the run refuses to start
#                unless the clocks are stock
#   STACK        car (default): car_stack.launch.py, which CAR_STACK_ONLY
#                can cut down to some nodes; or detector-defaults: the bare
#                lidar_cone_detector at its node defaults, as the 12/2 replay
#                ran it. It also logs each scan (trace_replay_lineage), which
#                changes no output
#   PLAYER_ARGS  extra player.py arguments
#   SETTLE_S     seconds between launch and the first message (default 10)
#   BENCH_LOCK   lock files held for the whole run, colon-separated
#                (lock.sh). The default covers the 12/2 benchmark's lock and
#                the C++ port timing runs', so no two timed runs overlap.
#                Waits up to LOCK_WAIT_S (3600) for each, then exits 2
# Exits 1 if the stack is not running after SETTLE_S.
LABEL=${1:?label}
BAG=${2:?bag}
shift 2
HERE=$(cd "$(dirname "$0")" && pwd)
WS=$(cd "$HERE/../../ros2" && pwd)
OUT=${OUT_ROOT:-$HOME/hr-data/runs}/$LABEL
STACK=${STACK:-car}
SETTLE_S=${SETTLE_S:-10}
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

# shellcheck source=lock.sh
source "$HERE/lock.sh"
take_bench_locks
# Unpinned runs are the stock numbers, so a pin left by a killed sweep or by
# jetson_clocks would quietly change them. jetperf (12/2 benchmark) says
# whether the clocks are stock; without it, refuse any policy pinned at
# min = max.
if [ -z "${CAP_KHZ:-}" ]; then
    if command -v jetperf > /dev/null; then
        clocks=$(jetperf status 2>&1 | tr '\n' ' ')
        case $clocks in
            *'clocks: stock'*warning*) stock=no ;;
            *'clocks: stock'*) stock=yes ;;
            *) stock=no ;;
        esac
    else
        clocks='' stock=yes
        for policy in /sys/devices/system/cpu/cpufreq/policy*; do
            lo=$(cat "$policy/scaling_min_freq") hi=$(cat "$policy/scaling_max_freq")
            [ "$lo" = "$hi" ] && stock=no
            clocks="$clocks $(basename "$policy")=$lo-$hi"
        done
    fi
    if [ "$stock" != yes ]; then
        echo "clocks are not stock, refusing an unpinned run: $clocks" >&2
        echo "(jetperf off, or put each policy's scaling limits back)" >&2
        exit 2
    fi
fi

pids=''
capped=''
cleanup() {
    # shellcheck disable=SC2086  # pids is a list
    kill $pids 2>/dev/null
    for policy in $capped; do  # max first: the old max is at or above the pin
        sudo tee "$policy/scaling_max_freq" < "$OUT/$(basename "$policy").max_khz" > /dev/null
        sudo tee "$policy/scaling_min_freq" < "$OUT/$(basename "$policy").min_khz" > /dev/null
    done
}
trap cleanup EXIT

# Pin, not just cap: the stock governor parks lightly loaded clusters at its
# 729.6 MHz floor, so a cap alone would leave some cores below it and others
# at it. Pinned, every core runs at CAP_KHZ and a tick's time scales with it.
if [ -n "${CAP_KHZ:-}" ]; then
    for policy in /sys/devices/system/cpu/cpufreq/policy*; do
        cp "$policy/scaling_max_freq" "$OUT/$(basename "$policy").max_khz" || continue
        cp "$policy/scaling_min_freq" "$OUT/$(basename "$policy").min_khz" || continue
        capped="$capped $policy"
        echo "$CAP_KHZ" | sudo tee "$policy/scaling_max_freq" > /dev/null
        echo "$CAP_KHZ" | sudo tee "$policy/scaling_min_freq" > /dev/null
    done
fi

{
    echo "label=$LABEL"
    echo "bag=$BAG"
    echo "stack=$STACK"
    echo "only=${CAR_STACK_ONLY:-}"
    echo "args=$*"
    echo "player_args=${PLAYER_ARGS:-}"
    echo "commit=$(cat "$WS/../COMMIT" 2>/dev/null || git -C "$WS" rev-parse HEAD 2>/dev/null)"
    echo "host=$(hostname)"
    echo "l4t=$(head -1 /etc/nv_tegra_release)"
    echo "nvpmodel=$(nvpmodel -q 2>/dev/null | tr '\n' ' ')"
    echo "cpus_online=$(cat /sys/devices/system/cpu/online)"
    echo "cap_khz=${CAP_KHZ:-}"
    for policy in /sys/devices/system/cpu/cpufreq/policy*; do
        echo "$(basename "$policy")_khz=$(cat "$policy/scaling_min_freq")-$(cat "$policy/scaling_max_freq")"
    done
    echo "clocks=$(jetperf status 2>&1 | tr '\n' ' ')"
    echo "other_ros=$(pgrep -af 'ros2 launch|gz sim|_node|component_container' | grep -v "$OUT" | tr '\n' ';')"
    echo "start=$(date -Is)"
} > "$OUT/machine.txt"

# Job control: without it a script's background jobs ignore SIGINT, and the
# nodes (C++ included) keep ignoring it, so the launch cannot stop them and
# they outlive the run. Each job also gets its own process group, which the
# fallback below kills whole. nolock closes the lock fds before exec, so a
# straggler can never hold a lock after the run.
set -m
nolock() {
    local fd
    for fd in $BENCH_LOCK_FDS; do eval "exec $fd>&-"; done
    exec "$@"
}
(nolock tegrastats --interval 500 --logfile "$OUT/tegrastats.log") &
pids="$pids $!"
(nolock python3 "$HERE/procsample.py" "$OUT/proc.csv" 1) &
pids="$pids $!"

if [ "$STACK" = detector-defaults ]; then
    # The callback logs cover Python nodes only, so report.py counts the scans
    # of this C++ node from its trace lines.
    (nolock "$WS/install/lhr_lidar_cone_detector/lib/lhr_lidar_cone_detector/lidar_cone_detector_cpp" \
        --ros-args -r __node:=lidar_cone_detector -p trace_replay_lineage:=true \
        > "$OUT/launch.log" 2>&1) &
else
    (nolock ros2 launch "$HERE/car_stack.launch.py" "$@" > "$OUT/launch.log" 2>&1) &
fi
launch=$!
pids="$pids $launch"
sleep "$SETTLE_S"
if ! kill -0 "$launch" 2>/dev/null; then
    echo "the stack stopped in its first $SETTLE_S s, no run. The end of $OUT/launch.log:" >&2
    tail -n 5 "$OUT/launch.log" >&2
    exit 1
fi
(nolock python3 "$HERE/probe.py" "$OUT/probe.json" > "$OUT/probe.log" 2>&1) &
probe=$!
pids="$pids $probe"
sleep 2

# shellcheck disable=SC2086  # PLAYER_ARGS is a list of arguments
(nolock python3 "$HERE/player.py" "$BAG" "$OUT/player.json" ${PLAYER_ARGS:-} \
    > "$OUT/player.log" 2>&1)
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
if kill -0 -- "-$launch" 2>/dev/null; then
    echo "launch_killed=1" >> "$OUT/machine.txt"
    kill -TERM -- "-$launch" 2>/dev/null
    sleep 3
    kill -KILL -- "-$launch" 2>/dev/null
fi
echo "end=$(date -Is)" >> "$OUT/machine.txt"
grep -h 'process has died' "$OUT/launch.log" | sed 's/^/died: /' >> "$OUT/machine.txt"
echo "run $LABEL done: $(ls "$OUT/cb" | wc -l) callback logs"
