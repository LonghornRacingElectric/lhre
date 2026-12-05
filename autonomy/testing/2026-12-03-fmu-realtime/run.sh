#!/usr/bin/env bash
# FMU real-time test. Needs Docker, the simulation image (make -C simulation
# build) and the FMU from make -C simulation fmu, nothing else: every Python
# step runs in an image. From the repo root:
#   autonomy/testing/2026-12-03-fmu-realtime/run.sh lab
#       patch the FMU's runtime sources with lab_patch.py and rebuild it with
#       ../2026-12-02-fmu-solver-cost/rebuild_fmu.sh, in the simulation image
#   autonomy/testing/2026-12-03-fmu-realtime/run.sh exporter BOBLIB_TESTS
#       the same rebuild with the source edits that the BobLib exporter in
#       BOBLIB_TESTS adds (exporter_patch.py), as $DATA/fmu/$LAB
#   autonomy/testing/2026-12-03-fmu-realtime/run.sh bench LABEL FEED TOL [VAR=VALUE ...]
#       one realtime_bench.py run on the lab FMU, alone on CPU $CPU, with the
#       lab switches given as VAR=VALUE, written to $DATA/LABEL_r<N>.csv.
#       set:NAME=VALUE sets an FMU parameter before initialization
#   autonomy/testing/2026-12-03-fmu-realtime/run.sh replay LABEL FMU COMMANDS.csv
#       stack_replay.py: COMMANDS.csv's commands into FMU, alone on CPU $CPU,
#       written to $DATA/replay/LABEL_r<N>.csv. FMU and COMMANDS.csv must be
#       under the repo or $DATA
#   autonomy/testing/2026-12-03-fmu-realtime/run.sh shipped LABEL FEED TOL
#       the same run on the FMU as built, with no lab switches
#   autonomy/testing/2026-12-03-fmu-realtime/run.sh tool SCRIPT [ARGS ...]
#       one of this folder's report scripts in the bench image, from $DATA,
#       for example: run.sh tool report.py . --csv > results.csv
# Every run writes CVODE counters to $DATA/LABEL_r<N>.stats.csv when the lab
# FMU runs it. Set SECONDS_SIM, PROFILE, CPU and DATA to change the defaults.
# LAB names the lab build (default lab): a second build can go beside the
# first while runs use the first. BUILD_CPUS pins the rebuild (default: all).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
COST=$HERE/../2026-12-02-fmu-solver-cost
SRC=${SRC:-$REPO/simulation/out/fmu}
DATA=${DATA:-$REPO/simulation/out/fmu-realtime}
SIM_IMAGE=${SIM_IMAGE:-lhre-simulation:local}
BENCH_IMAGE=${BENCH_IMAGE:-lhre-fmu-bench:local}
SECONDS_SIM=${SECONDS_SIM:-30}
PROFILE=${PROFILE:-slalom}
CPU=${CPU:-1}
LAB=${LAB:-lab}
mkdir -p "$DATA/fmu"

# Python in the simulation image, as the calling user, with the repo at /lhre
# (read-only), $DATA at /data and the extra mounts given before --.
py() {
    local mounts=()
    while [ "$1" != -- ]; do mounts+=(-v "$1"); shift; done
    shift
    docker run --rm -i --network none --user "$(id -u):$(id -g)" -v "$REPO":/lhre:ro \
        -v "$DATA":/data "${mounts[@]}" -w /data "$SIM_IMAGE" python3 "$@"
}

provenance() {  # $1 dir under $DATA holding a rebuilt OrionFMI.fmu
    py "$SRC":/src:ro -- - "/data/${1#"$DATA"/}" /src/provenance.json <<'EOF'
import hashlib, json, sys
from pathlib import Path
out, src = Path(sys.argv[1]), Path(sys.argv[2])
m = json.loads(src.read_text())
m['fmu_sha256'] = hashlib.sha256((out / 'OrionFMI.fmu').read_bytes()).hexdigest()
(out / 'provenance.json').write_text(json.dumps(m, indent=2) + '\n')
EOF
}

case $1 in
lab|exporter)
    W=$(mktemp -d)
    trap 'rm -rf "$W"' EXIT
    T=/lhre/autonomy/testing/2026-12-03-fmu-realtime
    py "$SRC":/src:ro "$W":/w -- -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' \
        /src/OrionFMI.fmu /w/fmu
    if [ "$1" = lab ]; then
        py "$W":/w -- "$T/lab_patch.py" /w/fmu/sources
    else
        py "$W":/w "$(realpath "$2")":/tests:ro -- "$T/exporter_patch.py" /tests /w/fmu/sources
    fi
    py "$W":/w -- - /w/fmu /w/lab-sources.fmu <<'EOF'
import os, sys, zipfile
src, dst = sys.argv[1:]
with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as z:
    for root, _, files in os.walk(src):
        for f in files:
            p = os.path.join(root, f)
            z.write(p, os.path.relpath(p, src))
EOF
    start=$(date +%s)
    pin=()
    jobs=$(nproc)
    if [ -n "${BUILD_CPUS:-}" ]; then
        pin=(--cpuset-cpus "$BUILD_CPUS")
        jobs=$(( $(tr ',' '\n' <<< "$BUILD_CPUS" | wc -l) ))
    fi
    docker run --rm --network none "${pin[@]}" -e OWNER="$(id -u):$(id -g)" -e JOBS="$jobs" \
        -v "$COST":/work:ro -v "$DATA/fmu":/out -v "$W/lab-sources.fmu":/in.fmu:ro \
        "$SIM_IMAGE" bash /work/rebuild_fmu.sh /in.fmu /out "$LAB" plain
    echo "$LAB rebuild took $(( $(date +%s) - start )) s"
    provenance "$DATA/fmu/$LAB"
    ;;
bench|shipped)
    MODE=$1 LABEL=$2 FEED=$3 TOL=$4
    shift 4
    if [ "$MODE" = shipped ]; then FMU=/fmu/shipped.fmu; else FMU=/data/fmu/$LAB/OrionFMI.fmu; fi
    n=1
    while [ -e "$DATA/${LABEL}_r$n.csv" ]; do n=$((n + 1)); done
    envs=(-e "LHR_CVODE_STATS=/data/${LABEL}_r$n.stats.csv")
    sets=()
    for kv in "$@"; do
        case $kv in
        set:*) sets+=(--set "${kv#set:}") ;;
        LHR_ERRDOM=*) envs+=(-e "LHR_ERRDOM=/data/${LABEL}_r$n.errdom.csv") ;;
        LHR_LS_TRACE=*) envs+=(-e "LHR_LS_TRACE=/data/${LABEL}_r$n.ls.csv") ;;
        *) envs+=(-e "$kv") ;;
        esac
    done
    mkdir -p "$DATA/shipped"
    cmp -s "$SRC/OrionFMI.fmu" "$DATA/shipped/shipped.fmu" || cp "$SRC/OrionFMI.fmu" "$DATA/shipped/shipped.fmu"
    cmp -s "$SRC/provenance.json" "$DATA/shipped/provenance.json" || cp "$SRC/provenance.json" "$DATA/shipped/"
    docker run --rm --network none --cpuset-cpus "$CPU" -v "$REPO":/lhre:ro -v "$DATA":/data \
        -v "$DATA/shipped":/fmu:ro "${envs[@]}" \
        -e PYTHONPATH=/lhre/autonomy/ros2/src/lhr_sim_fmu:/lhre/autonomy/ros2/src/lhr_vehicle:/lhre/autonomy/ros2/src/lhr_sim_bobsim \
        -e BOBSIM_ROOT=/lhre/simulation/bobsim -e BOBSIM_VEHICLE=/lhre/vehicle/vehicle.yml \
        -w /tmp "$BENCH_IMAGE" python /lhre/autonomy/testing/2026-12-03-fmu-realtime/realtime_bench.py \
        "$FEED" --fmu "$FMU" --out "/data/${LABEL}_r$n.csv" --tolerance "$TOL" \
        --seconds "$SECONDS_SIM" --profile "$PROFILE" "${sets[@]}"
    ;;
replay)
    LABEL=$2 FMU=$(realpath "$3") COMMANDS=$(realpath "$4")
    mkdir -p "$DATA/replay"
    n=1
    while [ -e "$DATA/replay/${LABEL}_r$n.csv" ]; do n=$((n + 1)); done
    inside() { case $1 in "$DATA"/*) echo "/data/${1#"$DATA"/}" ;; "$REPO"/*) echo "/lhre/${1#"$REPO"/}" ;; *) exit 1 ;; esac; }
    docker run --rm --network none --cpuset-cpus "$CPU" -v "$REPO":/lhre:ro -v "$DATA":/data \
        -w /tmp "$BENCH_IMAGE" python /lhre/autonomy/testing/2026-12-03-fmu-realtime/stack_replay.py \
        "$(inside "$COMMANDS")" "$(inside "$FMU")" "/data/replay/${LABEL}_r$n.csv" --seconds "$SECONDS_SIM"
    ;;
tool)
    shift
    tool=$1; shift
    py -- "/lhre/autonomy/testing/2026-12-03-fmu-realtime/$tool" "$@"
    ;;
*)
    echo "usage: $0 lab | exporter BOBLIB_TESTS | bench LABEL FEED TOL [VAR=VALUE ...]" \
        "| shipped LABEL FEED TOL | replay LABEL FMU COMMANDS.csv | tool SCRIPT [ARGS ...]" >&2
    exit 2
    ;;
esac
