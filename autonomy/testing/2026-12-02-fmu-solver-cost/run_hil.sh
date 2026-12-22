#!/usr/bin/env bash
# FMU solver-cost test on hil. Rebuilds the FMU from its own sources four
# ways in the simulation image, then runs solver_bench.py in the autonomy dev
# image (no GPU, no network):
#   counts  all six input variants at once on the stats build, 30 s each,
#           with CVODE's counters (load-independent; same load for all)
#   timing  zoh alone, 10 s, one build at a time: the FMU as shipped, rebuilt
#           as is (rel), the stats build, -O2, and -O3 -march=native
# Then: python3 report.py $DATA. Run detached; progress in $LOG:
#   setsid nohup ./run_hil.sh > /dev/null 2>&1 < /dev/null &
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
SRC_FMU=${SRC_FMU:-$HOME/fmu-artifacts/2026-11-29-335/OrionFMI.fmu}
WT=${WT:-$HOME/fmuspeed}  # built 1bda4219 workspace, BobSim at its pin
SIM_IMAGE=${SIM_IMAGE:-lhre-simulation:hil-999dc84}
DEV_IMAGE=${DEV_IMAGE:-lhr-autonomy-dev}
DATA=${DATA:-$HOME/fmucost-data}
LOG=${LOG:-$HOME/fmucost.log}
C=fmucost
say() { echo "$(date -Is) $*" | tee -a "$LOG"; }

if pgrep -af '[g]z sim|[r]os2 launch|[r]un_gate|[r]un_faults|[f]mupar|[f]muspeed'; then
    say "busy, not starting"; exit 1
fi
cleanup() { docker rm -f $C > /dev/null 2>&1 || true; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir -p "$DATA/fmu" "$DATA/counts" "$DATA/timing"
chmod a+rwx "$DATA" "$DATA/counts" "$DATA/timing"

provenance() {  # $1 dir holding a rebuilt OrionFMI.fmu
    python3 - "$1" "$(dirname "$SRC_FMU")/provenance.json" <<'EOF'
import hashlib, json, sys
from pathlib import Path
out, src = Path(sys.argv[1]), Path(sys.argv[2])
m = json.loads(src.read_text())
m['fmu_sha256'] = hashlib.sha256((out / 'OrionFMI.fmu').read_bytes()).hexdigest()
(out / 'provenance.json').write_text(json.dumps(m, indent=2) + '\n')
EOF
}

say "builds start (source FMU $(sha256sum "$SRC_FMU" | cut -c1-12))"
mkdir -p "$DATA/fmu/shipped"
cp "$SRC_FMU" "$(dirname "$SRC_FMU")/provenance.json" "$DATA/fmu/shipped/"
build() {  # name patch flags
    docker run --rm --network none -e OWNER="$(id -u):$(id -g)" -e JOBS=12 \
        -v "$HERE":/work:ro -v "$DATA/fmu":/out -v "$SRC_FMU":/in.fmu:ro \
        "$SIM_IMAGE" bash /work/rebuild_fmu.sh /in.fmu /out "$1" "$2" "$3" >> "$LOG" 2>&1
    provenance "$DATA/fmu/$1"
}
build rel plain "" &
build stats stats "" &
build o2 plain "-O2 -DNDEBUG" &
build native plain "-O3 -march=native -DNDEBUG" &
wait
for b in rel stats o2 native; do
    [ -f "$DATA/fmu/$b/provenance.json" ] || { say "build $b failed; see $DATA/fmu/$b/build.log"; exit 1; }
done
say "builds done"

docker rm -f $C > /dev/null 2>&1 || true
docker run -d --name $C --network none -v "$WT/autonomy":/home/ubuntu/autonomy \
    -v "$WT":/opt/lhr:ro -v "$HERE":/work:ro -v "$DATA":/data "$DEV_IMAGE" sleep infinity > /dev/null
bench() {  # args for solver_bench.py; stats path (or "")
    docker exec -u ubuntu ${2:+-e LHR_CVODE_STATS=$2} $C bash -lc \
        "cd ~/autonomy/ros2 && source scripts/_ros_env.sh && source install/setup.bash && python3 /work/solver_bench.py $1" >> "$LOG" 2>&1
}

say "counts start"
for v in zoh zoh_lag foh hold5 hold25 const; do
    bench "$v --fmu /data/fmu/stats/OrionFMI.fmu --out /data/counts/$v.csv --seconds 30" \
        "/data/counts/$v.stats.csv" &
done
wait
say "counts done"

say "timing start"
for b in shipped rel stats o2 native; do
    bench "zoh --fmu /data/fmu/$b/OrionFMI.fmu --out /data/timing/$b.csv --seconds 10" ""
done
say "timing done"
python3 "$HERE/report.py" "$DATA" > "$DATA/report.md" 2>> "$LOG"
python3 "$HERE/report.py" "$DATA" --csv > "$DATA/results.csv" 2>> "$LOG"
say "FMUCOST-DONE"
