#!/usr/bin/env bash
# Follow-up on hil after run_hil.sh: is the solve front-end bound enough that
# a smaller binary (-Os) runs faster? Builds the -Os variant, then times zoh
# (10 s, solo) on shipped, os, shipped, os so drift shows up.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
SRC_FMU=${SRC_FMU:-$HOME/fmu-artifacts/2026-11-29-335/OrionFMI.fmu}
WT=${WT:-$HOME/fmuspeed}
SIM_IMAGE=${SIM_IMAGE:-lhre-simulation:hil-999dc84}
DEV_IMAGE=${DEV_IMAGE:-lhr-autonomy-dev}
DATA=${DATA:-$HOME/fmucost-data}
LOG=${LOG:-$HOME/fmucost.log}
C=fmucost
say() { echo "$(date -Is) $*" | tee -a "$LOG"; }
if pgrep -af '[g]z sim|[r]os2 launch|[r]un_gate|[r]un_faults'; then say "busy, not starting"; exit 1; fi
cleanup() { docker rm -f $C > /dev/null 2>&1 || true; }
trap cleanup EXIT
mkdir -p "$DATA/timing-os" && chmod a+rwx "$DATA/timing-os"
say "os build start"
docker run --rm --network none -e OWNER="$(id -u):$(id -g)" -e JOBS=24 \
    -v "$HERE":/work:ro -v "$DATA/fmu":/out -v "$SRC_FMU":/in.fmu:ro \
    "$SIM_IMAGE" bash /work/rebuild_fmu.sh /in.fmu /out os plain "-Os -DNDEBUG" >> "$LOG" 2>&1
python3 - "$DATA/fmu/os" "$(dirname "$SRC_FMU")/provenance.json" <<'EOF'
import hashlib, json, sys
from pathlib import Path
out, src = Path(sys.argv[1]), Path(sys.argv[2])
m = json.loads(src.read_text())
m['fmu_sha256'] = hashlib.sha256((out / 'OrionFMI.fmu').read_bytes()).hexdigest()
(out / 'provenance.json').write_text(json.dumps(m, indent=2) + '\n')
EOF
for b in shipped os; do
    unzip -p "$DATA/fmu/$b/OrionFMI.fmu" binaries/linux64/OrionFMI.so > "$DATA/timing-os/$b.so"
    size "$DATA/timing-os/$b.so" | tail -1 | awk -v b="$b" '{print b, "text bytes", $1}' | tee -a "$LOG"
    rm "$DATA/timing-os/$b.so"
done
say "os build done"
docker rm -f $C > /dev/null 2>&1 || true
docker run -d --name $C --network none -v "$WT/autonomy":/home/ubuntu/autonomy \
    -v "$WT":/opt/lhr:ro -v "$HERE":/work:ro -v "$DATA":/data "$DEV_IMAGE" sleep infinity > /dev/null
for run in shipped-1 os-1 shipped-2 os-2; do
    b=${run%-*}
    docker exec -u ubuntu $C bash -lc "cd ~/autonomy/ros2 && source scripts/_ros_env.sh && source install/setup.bash && python3 /work/solver_bench.py zoh --fmu /data/fmu/$b/OrionFMI.fmu --out /data/timing-os/$run.csv --seconds 10" >> "$LOG" 2>&1
done
say "FMUCOST-OS-DONE"
