#!/usr/bin/env bash
# FMU solver-cost test on jet-sone (the car's Jetson AGX Orin, aarch64 FMU),
# native, clocks at stock:
#   counts   zoh, 30 s, on a stats build of the aarch64 FMU, to compare
#            CVODE's work with hil's x86 run
#   timing   zoh, 10 s, the aarch64 FMU as built
#   profile  perf on zoh, 5 s, the aarch64 FMU as built: where the CPU goes
# Progress in $LOG. Needs passwordless sudo for perf (jet-sone has it).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=${REPO:-$HOME/lhre}  # built 1bda4219 checkout with the aarch64 FMU
SRC_FMU=${SRC_FMU:-$REPO/simulation/out/fmu/OrionFMI.fmu}
SIM_IMAGE=${SIM_IMAGE:-lhre-simulation:local}
DATA=${DATA:-$HOME/fmucost-data}
LOG=${LOG:-$HOME/fmucost.log}
say() { echo "$(date -Is) $*" | tee -a "$LOG"; }

if pgrep -af '[g]z sim|[r]os2 launch|[r]un_gate|[c]olcon'; then say "busy, not starting"; exit 1; fi
jetperf status | grep -q '^clocks: stock' || { say "clocks not at stock"; jetperf status | tee -a "$LOG"; exit 1; }
mkdir -p "$DATA/fmu/shipped" "$DATA/counts" "$DATA/timing" "$DATA/profile"
cp "$SRC_FMU" "$(dirname "$SRC_FMU")/provenance.json" "$DATA/fmu/shipped/"

say "stats build start (source FMU $(sha256sum "$SRC_FMU" | cut -c1-12))"
docker run --rm --network none -e OWNER="$(id -u):$(id -g)" -e JOBS=12 \
    -v "$HERE":/work:ro -v "$DATA/fmu":/out -v "$SRC_FMU":/in.fmu:ro \
    "$SIM_IMAGE" bash /work/rebuild_fmu.sh /in.fmu /out stats stats "" >> "$LOG" 2>&1
python3 - "$DATA/fmu/stats" "$(dirname "$SRC_FMU")/provenance.json" <<'EOF'
import hashlib, json, sys
from pathlib import Path
out, src = Path(sys.argv[1]), Path(sys.argv[2])
m = json.loads(src.read_text())
m['fmu_sha256'] = hashlib.sha256((out / 'OrionFMI.fmu').read_bytes()).hexdigest()
(out / 'provenance.json').write_text(json.dumps(m, indent=2) + '\n')
EOF
say "stats build done"

set +u
source /opt/ros/jazzy/setup.bash
source "$REPO/autonomy/ros2/install/setup.bash"
set -u
export BOBSIM_ROOT=$REPO/simulation/bobsim BOBSIM_VEHICLE=$REPO/vehicle/vehicle.yml
bench() { python3 "$HERE/solver_bench.py" "$@" >> "$LOG" 2>&1; }

say "counts start"
LHR_CVODE_STATS=$DATA/counts/zoh.stats.csv bench zoh --fmu "$DATA/fmu/stats/OrionFMI.fmu" \
    --out "$DATA/counts/zoh.csv" --seconds 30
say "timing start"
bench zoh --fmu "$DATA/fmu/shipped/OrionFMI.fmu" --out "$DATA/timing/shipped.csv" --seconds 10

say "profile start"
PERF=$(command -v perf || true)
if [ -z "$PERF" ] || ! "$PERF" --version > /dev/null 2>&1; then
    sudo -n apt-get install -y -q linux-tools-generic >> "$LOG" 2>&1
    PERF=$(ls /usr/lib/linux-tools/*/perf | sort -V | tail -1)
fi
say "perf: $PERF ($("$PERF" --version))"
P=$DATA/profile
# sudo drops the user's site-packages, where fmpy lives on jet-sone.
USER_SITE=$(python3 -m site --user-site)
sudo -n "$PERF" record -F 999 -g -o "$P/perf.data" -- \
    env PATH="$PATH" PYTHONPATH="$USER_SITE:$PYTHONPATH" LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}" \
    AMENT_PREFIX_PATH="$AMENT_PREFIX_PATH" BOBSIM_ROOT="$BOBSIM_ROOT" BOBSIM_VEHICLE="$BOBSIM_VEHICLE" \
    python3 "$HERE/solver_bench.py" zoh --fmu "$DATA/fmu/shipped/OrionFMI.fmu" \
    --out "$P/zoh.csv" --seconds 5 --keep-extracted >> "$LOG" 2>&1
sudo -n chown "$(id -u):$(id -g)" "$P/perf.data"
"$PERF" report -i "$P/perf.data" --no-children --sort dso --stdio 2> /dev/null | grep -v '^#' | grep -v '^$' | head -15 > "$P/by_dso.txt"
"$PERF" report -i "$P/perf.data" --no-children --sort symbol --stdio 2> /dev/null | grep -v '^#' | grep -v '^$' | grep '%' | head -50 > "$P/self.txt"
"$PERF" report -i "$P/perf.data" --children --sort symbol --stdio -g none 2> /dev/null | grep -v '^#' | grep -v '^$' | grep '%' | head -80 > "$P/children.txt"
kept=$(sed -n 's/^unpacked FMU kept at //p' "$LOG" | tail -1)
[ -n "$kept" ] && rm -rf "$kept"
say "FMUCOST-JET-DONE"
