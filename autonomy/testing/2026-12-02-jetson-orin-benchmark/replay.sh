#!/usr/bin/env bash
# Real Mid-360 data (10/4 acceptance bags, written by
# testing/tools/livox/ros2_bag.py) through the production lidar_cone_detector
# at its own defaults (the stack_3 setting), played at increasing rates to
# find where the Orin stops keeping up. Stationary recordings: this loads
# perception only; EKF and planning have nothing to do on them.
#   ./replay.sh [label]        (label defaults to the power mode)
# Bags from $BAGS (default $BENCH/replay/bags), results to $BENCH/replay/<label>;
# BENCH defaults to $HOME/bench.
LABEL=${1:-$(nvpmodel -q | sed -n 's/^NV Power Mode: //p')}
HERE=$(cd "$(dirname "$0")" && pwd)
BENCH=${BENCH:-$HOME/bench}
BAGS=${BAGS:-$BENCH/replay/bags}
OUT=$BENCH/replay/$LABEL
mkdir -p "$OUT"
# Pinned and stock clocks are different measurements (jetperf, lhr_jetson).
if command -v jetperf > /dev/null; then jetperf status > "$OUT/clocks.txt" 2>&1; fi
cd "$HERE/../../ros2" || exit 2
source scripts/_ros_env.sh; source install/setup.bash; source "$HERE/env.sh"
export ROS_DOMAIN_ID=71   # keep replay traffic off any other ROS graph
# The bags store /tf_static as volatile; tf2 listens transient-local.
cat > "$OUT/qos.yaml" <<'EOF'
/tf_static:
  depth: 1
  reliability: reliable
  durability: transient_local
  history: keep_last
EOF
DET=$PWD/install/lhr_perception/lib/lhr_perception/lidar_cone_detector
cpu_of() { awk '{print $14+$15}' "/proc/$1/stat"; }
echo "bag,rate,wall_s,scans_in,processed,kept_ticks,cpu_s,cpu_pct,cpu_ms_per_tick,p50_gap_ms,p95_gap_ms,max_rss_mb" > "$OUT/replay.csv"
for bag in "$BAGS"/*.mcap; do
  for rate in 1 2 4 8 16; do
    tag=$(basename "$bag" .mcap)_x$rate
    python3 "$DET" --ros-args -p use_sim_time:=true > "$OUT/det_$tag.log" 2>&1 &
    dpid=$!
    python3 "$HERE/replay_probe.py" "$OUT/probe_$tag.json" > "$OUT/probe_$tag.log" 2>&1 &
    probe=$!
    sleep 4
    c0=$(cpu_of $dpid)
    t0=$(date +%s.%N)
    ros2 bag play -s mcap --clock 100 -r "$rate" --qos-profile-overrides-path "$OUT/qos.yaml" "$bag" > "$OUT/play_$tag.log" 2>&1
    sleep 1
    t1=$(date +%s.%N)
    c1=$(cpu_of $dpid)
    rss=$(awk '/VmHWM/{print int($2/1024)}' "/proc/$dpid/status")
    kill -INT $probe $dpid
    for _ in $(seq 20); do kill -0 $probe 2>/dev/null || kill -0 $dpid 2>/dev/null || break; sleep 0.5; done
    kill -KILL $probe $dpid 2>/dev/null; wait $probe $dpid 2>/dev/null
    python3 - "$OUT/probe_$tag.json" "$bag" "$rate" "$t0" "$t1" "$c0" "$c1" "$rss" >> "$OUT/replay.csv" <<'PY'
import json, sys, os
p = json.load(open(sys.argv[1]))
bag, rate, t0, t1, c0, c1, rss = sys.argv[2:]
tick = os.sysconf('SC_CLK_TCK')
wall = float(t1) - float(t0)
cpu = (float(c1) - float(c0)) / tick
gaps = sorted(p['lag_ms'])
n = p['processed']
q = lambda f: gaps[min(len(gaps) - 1, int(f * len(gaps)))] if gaps else float('nan')
kept = n / (10 * p['sim_span_s']) if p['sim_span_s'] else float('nan')
print(f"{os.path.basename(bag)},{rate},{wall:.1f},{p['scans']},{n},{kept:.2f},{cpu:.1f},{100*cpu/wall:.0f},"
      f"{1000*cpu/n if n else float('nan'):.1f},{q(.5):.0f},{q(.95):.0f},{rss}")
PY
    tail -1 "$OUT/replay.csv"
  done
done
