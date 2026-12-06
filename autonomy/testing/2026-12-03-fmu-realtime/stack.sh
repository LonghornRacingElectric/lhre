#!/usr/bin/env bash
# The BobLib #79, #80 and #81 check. Exports BobLib's default VehicleFMI at
# each PR head with BobLib's own exporter, then replays one bench run's
# commands into each, interleaved, twice. From the repo root:
#   autonomy/testing/2026-12-03-fmu-realtime/stack.sh export BOBLIB_CLONE
#   autonomy/testing/2026-12-03-fmu-realtime/stack.sh replay COMMANDS.csv
#   autonomy/testing/2026-12-03-fmu-realtime/stack.sh events COMMANDS.csv
# export makes a worktree per PR head under $DATA/stack/src and writes
# $DATA/stack/pr<N>.fmu. events counts each FMU's state events on the drive
# (stack_events.py). Set EXPORT_CPU (default 3) and CPU (default 2). PRS
# picks the heads (default "79 80 81"). EDITS="65ee0f3 60f9437" applies
# those BobLib commits (BobDyn/BobLib#89) to each head before the export, and
# the FMUs are then pr<N>-edits. The commits must be in BOBLIB_CLONE.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
DATA=${DATA:-$REPO/simulation/out/fmu-realtime}
SIM_IMAGE=${SIM_IMAGE:-lhre-simulation:local}
declare -A BRANCH=([79]=checkpoint/bearing-compliance
                   [80]=checkpoint/differential-dae-events
                   [81]=checkpoint/joint-dae-conditioning)
read -ra PRS <<< "${PRS:-79 80 81}"
read -ra EDITS <<< "${EDITS:-}"
suffix=${EDITS[0]:+-edits}
mkdir -p "$DATA/stack"

case $1 in
export)
    for pr in "${PRS[@]}"; do
        name=pr$pr$suffix
        src=$DATA/stack/src/$name
        git -C "$2" fetch -q origin "+${BRANCH[$pr]}:refs/stack/pr$pr"
        if [ ! -d "$src" ]; then
            git -C "$2" worktree add -q --detach "$src" "refs/stack/pr$pr"
            [ ${#EDITS[@]} -eq 0 ] || git -C "$src" cherry-pick -n "${EDITS[@]}"
        fi
        echo "$name $(git -C "$src" rev-parse HEAD) ${EDITS[*]} export start $(date -Is)"
        start=$(date +%s)
        docker run --rm --network none --cpuset-cpus "${EXPORT_CPU:-3}" -v "$src":/boblib \
            -v "$DATA/stack":/out -w /boblib "$SIM_IMAGE" python Tests/modelica_fmu_export.py \
            --package-root BobLib --output-dir "/out/$name" > "$DATA/stack/$name.log" 2>&1
        cp "$DATA/stack/$name/VehicleFMI.fmu" "$DATA/stack/$name.fmu"
        echo "$name export took $(( $(date +%s) - start )) s"
    done
    ;;
replay)
    for _ in 1 2; do
        for pr in "${PRS[@]}"; do
            "$HERE/run.sh" replay "pr$pr$suffix" "$DATA/stack/pr$pr$suffix.fmu" "$2"
        done
    done
    ;;
events)
    for pr in "${PRS[@]}"; do
        docker run --rm --network none --cpuset-cpus "${CPU:-2}" -v "$REPO":/lhre:ro \
            -v "$DATA":/data:ro -w /tmp "${BENCH_IMAGE:-lhre-fmu-bench:local}" python \
            /lhre/autonomy/testing/2026-12-03-fmu-realtime/stack_events.py "/data/stack/pr$pr$suffix.fmu" \
            "/data/$(realpath --relative-to="$DATA" "$2")"
    done
    ;;
*)
    echo "usage: $0 export BOBLIB_CLONE | replay COMMANDS.csv | events COMMANDS.csv" >&2
    exit 2
    ;;
esac
