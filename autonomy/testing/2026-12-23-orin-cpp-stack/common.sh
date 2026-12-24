# shellcheck shell=bash
# shellcheck disable=SC2034  # stack.sh and edges.sh use the variables
# Sourced by stack.sh and edges.sh: paths, the idle check, the segment profile and the trace session.

# A background job of a non-interactive shell ignores SIGINT, and its children inherit that.
# Then no launch stops when the harness interrupts it. So start again with the default action.
if [ -z "${SIGINT_RESET:-}" ]; then SIGINT_RESET=1 exec env --default-signal=INT "$0" "$@"; fi

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=${ROOT:-$(cd "$HERE/../../.." && pwd)}  # a built checkout
HEADROOM=$ROOT/autonomy/testing/2026-12-05-orin-headroom
declare -A POWER=([MAXN]=MAXN [30W]=MODE_30W)

# Print each job that can disturb a timed run. Fail if there is one.
idle() {
    ! pgrep -af 'gz sim|ros2 launch|run_gate|colcon|component_container|[p]layer\.py|ros2 bag'
}

# The machine state, for the record.
state() {
    date -Is
    git -C "$ROOT" log -1 --format=%H
    nvpmodel -q
    nvpmodel -q --verbose 2>&1 | grep -E 'CPU|EMC|GPU'
    jetperf status
    uptime
    who
    ps -eo pid,user,pcpu,args --sort=-pcpu | head -8
}

# Use the default Fast DDS segment (0.5 MB) or the 32 MB one, in this shell and its children.
segment() {
    unset FASTRTPS_DEFAULT_PROFILES_FILE FASTDDS_DEFAULT_PROFILES_FILE
    if [ "$1" = 32mb ]; then
        export FASTRTPS_DEFAULT_PROFILES_FILE=$HERE/shm_32mb.xml
        export FASTDDS_DEFAULT_PROFILES_FILE=$HERE/shm_32mb.xml
    fi
}

# The size in bytes of each Fast DDS shared memory segment on the machine.
segments() {
    stat -c '%s %n' /dev/shm/fastrtps_*
}

# Trace the named ros2 events of every process of this user into a folder.
trace_start() {
    local session=$1 out=$2 events=$3
    lttng create "$session" --output="$out" > /dev/null
    lttng enable-event --session="$session" --userspace "$events" > /dev/null
    lttng add-context --session="$session" --userspace --type=vpid > /dev/null
    lttng start "$session" > /dev/null
}

trace_stop() {
    lttng stop "$1" > /dev/null 2>&1
    lttng destroy "$1" > /dev/null 2>&1
}
