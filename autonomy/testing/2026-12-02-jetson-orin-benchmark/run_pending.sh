#!/usr/bin/env bash
# Start or resume the gate benchmark for the power mode the Jetson is in now.
#   [CLOCKS=stock|full|gpu] [TRACK_STYLE=rules_autocross] ./run_pending.sh [gazebo|fmu]
# BENCH defaults to ~/bench. MAXN -> $BENCH/jet-maxn-<plant>, MODE_30W -> jet-30w-<plant>, MODE_50W ->
# jet-50w-<plant>. Same gate set every time; only the power mode and clocks differ.
# CLOCKS (default stock) holds the clocks through jetperf for the whole
# campaign and adds -clocks-<CLOCKS> to the label: full is jetson_clocks,
# gpu is the GPU floor only (ros2/src/lhr_jetson). A stock campaign refuses
# to start while someone else holds the clocks up.
# Safe to rerun after a reboot: run_gate.sh skips finished runs and redoes a
# cut-short one, and the rerun takes the clock hold again. A lock stops two
# copies running at once (run_gate.sh's cleanup pkills every gz sim it can
# see, so two campaigns kill each other).
# Run it detached so an SSH drop does not stop it:
#   setsid nohup ./run_pending.sh > /dev/null 2>&1 < /dev/null &
PLANT=${1:-gazebo}
CLOCKS=${CLOCKS:-stock}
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
case "$CLOCKS" in
    stock) wrap=() ;;
    full) wrap=(jetperf run --) ;;
    gpu) wrap=(jetperf run --gpu-only --) ;;
    *) echo "CLOCKS must be stock, full or gpu" >&2; exit 2 ;;
esac
if command -v jetperf > /dev/null; then
    # Start only from stock, whatever CLOCKS asks for: a teammate's stronger
    # hold or a hand-run jetson_clocks would run the campaign at clocks its
    # label does not name.
    st=$(jetperf status 2>&1)
    held=$(sed -n 's/^clocks: \([a-z]*\).*/\1/p' <<< "$st")
    if [ "$held" != stock ] || grep -q 'pinned outside jetperf' <<< "$st"; then
        echo "clocks are not at stock ($held); a CLOCKS=$CLOCKS campaign would be mislabelled" >&2
        echo "$st" >&2
        exit 1
    fi
elif [ "$CLOCKS" != stock ]; then
    echo "CLOCKS=$CLOCKS needs jetperf (autonomy/ros2/src/lhr_jetson)" >&2; exit 2
fi
# TRACK_STYLE=rules_autocross (passed through to run_gate.sh) gets its own label.
label=jet-$tag-$PLANT${TRACK_STYLE:+-$TRACK_STYLE}
[ "$CLOCKS" != stock ] && label=$label-clocks-$CLOCKS
exec 9> "$BENCH/.bench.lock"
flock -n 9 || { echo "another benchmark is running" >&2; exit 1; }
echo "$(date -Is) starting $label (mode $mode, clocks $CLOCKS)" >> "$BENCH/pending.log"
BENCH=$BENCH PLANT=$PLANT "${wrap[@]}" "$HERE/jet_bench.sh" "$label" >> "$BENCH/pending.log" 2>&1
echo "$(date -Is) finished $label" >> "$BENCH/pending.log"
