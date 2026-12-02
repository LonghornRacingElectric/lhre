#!/usr/bin/env bash
# Start or resume the gate benchmark for the power mode the Jetson is in now.
#   [TRACK_STYLE=rules_autocross] ./run_pending.sh [gazebo|fmu]   (default gazebo)
# BENCH defaults to ~/bench. MAXN -> $BENCH/jet-maxn-<plant>, MODE_30W -> jet-30w-<plant>, MODE_50W ->
# jet-50w-<plant>. Same gate set every time; only the power mode differs.
# Safe to rerun after a reboot: run_gate.sh skips finished runs and redoes a
# cut-short one. A lock stops two copies running at once (run_gate.sh's
# cleanup pkills every gz sim it can see, so two campaigns kill each other).
# Run it detached so an SSH drop does not stop it:
#   setsid nohup ./run_pending.sh > /dev/null 2>&1 < /dev/null &
PLANT=${1:-gazebo}
HERE=$(cd "$(dirname "$0")" && pwd)
BENCH=${BENCH:-$HOME/bench}
mkdir -p "$BENCH"
mode=$(nvpmodel -q 2>/dev/null | sed -n 's/^NV Power Mode: //p')
case "$mode" in
    MAXN) tag=maxn ;;
    MODE_30W) tag=30w ;;
    MODE_50W) tag=50w ;;
    MODE_15W) tag=15w ;;
    *) echo "unknown power mode: $mode" >&2; exit 2 ;;
esac
# TRACK_STYLE=rules_autocross (passed through to run_gate.sh) gets its own label.
label=jet-$tag-$PLANT${TRACK_STYLE:+-$TRACK_STYLE}
exec 9> "$BENCH/.bench.lock"
flock -n 9 || { echo "another benchmark is running" >&2; exit 1; }
echo "$(date -Is) starting $label (mode $mode)" >> "$BENCH/pending.log"
BENCH=$BENCH PLANT=$PLANT "$HERE/jet_bench.sh" "$label" >> "$BENCH/pending.log" 2>&1
echo "$(date -Is) finished $label" >> "$BENCH/pending.log"
