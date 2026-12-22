#!/usr/bin/env bash
# Jetson gate benchmark: the 11/16 bench.sh protocol (machine.txt, vmstat every
# 5 s, run_gate.sh defaults) plus tegrastats every 1 s, per-process CPU every
# 5 s and the soctherm over-current counters before and after.
#   PLANT=gazebo|fmu jet_bench.sh <label>
# PLANT=gazebo strips plant:=fmu from a copy of stack.args (GATE_STACK_FILE)
# and passes plant:=gazebo: a diagnostic campaign, not acceptance.
# Outputs go to $BENCH/<label> (default ~/bench), outside git.
# Rerunning with the same label resumes: run_gate.sh skips finished runs and
# moves cut-short ones to incomplete/. Samplers get a fresh log per start.
LABEL=${1:?label}
PLANT=${PLANT:-gazebo}
HERE=$(cd "$(dirname "$0")" && pwd)
WS=$(cd "$HERE/../../ros2" && pwd)
BENCH=${BENCH:-$HOME/bench}
OUT=${OUT:-$BENCH/$LABEL}
mkdir -p "$OUT"
cd "$WS" || exit 2
source scripts/_ros_env.sh
source install/setup.bash
source "$HERE/env.sh"

EXTRA=${EXTRA:-}
if [ "$PLANT" = gazebo ]; then
    grep -v '^plant:=' ../testing/tools/gate/stack.args > "$OUT/stack.args"
    export GATE_STACK_FILE=$OUT/stack.args
    EXTRA="plant:=gazebo $EXTRA"
elif [ "$PLANT" != fmu ]; then
    echo "PLANT must be gazebo or fmu" >&2; exit 2
fi

# The soctherm hwmon index changes between boots, so glob every hwmon.
oc() { for f in /sys/class/hwmon/hwmon*/oc*_event_cnt; do [ -r "$f" ] && printf '%s=%s ' "$(basename "$f")" "$(cat "$f")"; done; }
# Pinned and stock clocks are different measurements, and anyone on the box
# can pin them (jetperf), so record what they were at both ends.
clocks() { if command -v jetperf > /dev/null; then jetperf status 2>&1 | tr '\n' ' '; else echo 'unknown (no jetperf)'; fi; }
n=1; while [ -e "$OUT/machine-$n.txt" ]; do n=$((n + 1)); done
{
    echo "label=$LABEL"
    echo "start_no=$n"
    echo "host=$(hostname)"
    echo "commit=$(git -C .. rev-parse HEAD)"
    echo "dirty=$(git -C .. status --porcelain --untracked-files=no | wc -l)"
    echo "bobsim=$(git -C ../../simulation/bobsim rev-parse HEAD 2>/dev/null)"
    echo "kernel=$(uname -r)"
    echo "l4t=$(head -1 /etc/nv_tegra_release)"
    echo "nvpmodel=$(nvpmodel -q 2>/dev/null | tr '\n' ' ')"
    echo "cpus_online=$(cat /sys/devices/system/cpu/online)"
    echo "cpu_max_khz=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq)"
    echo "gpu_max_hz=$(cat /sys/class/devfreq/*gpu*/max_freq 2>/dev/null | head -1)"
    lscpu | grep -E '^(Model name|CPU\(s\)|Thread\(s\) per core)' | sed 's/  */ /g'
    echo "mem_total_mb=$(free -m | awk '/Mem/{print $2}')"
    EGL_PLATFORM=surfaceless timeout 10 eglinfo -B 2>/dev/null | grep -m1 'core profile renderer' | sed 's/^ *OpenGL core profile renderer: /OpenGL renderer string: /'
    echo "PLANT=$PLANT"
    echo "EXTRA=$EXTRA"
    echo "GATE_STACK_FILE=${GATE_STACK_FILE:-}"
    echo "oc_start=$(oc)"
    echo "clocks_start=$(clocks)"
    echo "start=$(date -Is)"
} > "$OUT/machine-$n.txt"
cp "$OUT/machine-$n.txt" "$OUT/machine.txt"

vmstat -n -t 5 > "$OUT/vmstat-$n.log" 2>&1 &
pids=$!
tegrastats --interval 1000 --logfile "$BENCH/tegrastats-$LABEL-$n.log" &
pids="$pids $!"
python3 "$HERE/procsample.py" "$OUT/proc-$n.csv" 5 &
pids="$pids $!"
trap 'kill $pids 2>/dev/null' EXIT

t0=$(date +%s)
OUT="$OUT/gate" EXTRA="$EXTRA" ../testing/tools/gate/run_gate.sh > "$OUT/gate-$n.log" 2>&1
code=$?
t1=$(date +%s)
{ echo "end=$(date -Is)"; echo "gate_exit=$code"; echo "wall_s=$((t1 - t0))"; echo "oc_end=$(oc)"; echo "clocks_end=$(clocks)"; } >> "$OUT/machine-$n.txt"
echo "bench $LABEL done: exit $code in $((t1 - t0)) s"
