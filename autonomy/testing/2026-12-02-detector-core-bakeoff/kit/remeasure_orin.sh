#!/usr/bin/env bash
# Bake-off re-measurement on the Jetson, natively (no container).
#   remeasure_orin.sh REPS CORE OUT.csv
# Builds both final ports, runs them alternately pinned to one core, runs the
# Python reference once per dataset on the same core, re-checks every output.
set -u
REPS=${1:-7}; CORE=${2:-6}; OUT=${3:?out csv}
B=$HOME/bakeoff-orin; D=$HOME/bakeoff-data
source "$HOME/.cargo/env" 2>/dev/null
for lang in rust cpp; do
    (cd "$B/$lang" && sed -i 's/\r$//' ./*.sh && chmod +x ./*.sh && ./build.sh) > "$B/build_$lang.log" 2>&1 \
        || { echo "BUILD FAILED: $lang"; tail -20 "$B/build_$lang.log"; exit 1; }
done
echo "lang,dataset,rep,process_ns,check" > "$OUT"
run_one() {  # lang ds rep
    if [ "$1" = python ]; then
        taskset -c "$CORE" python3 "$B/kit/reference.py" "$D/$2" "$D/params.txt" /tmp/bo_out.txt 2> /tmp/bo_err.txt
    else
        taskset -c "$CORE" "$B/$1/run.sh" "$D/$2" "$D/params.txt" /tmp/bo_out.txt 2> /tmp/bo_err.txt > /dev/null
    fi
    ns=$(grep -o 'PROCESS_NS [0-9]*' /tmp/bo_err.txt | tail -1 | cut -d' ' -f2)
    ok=$(python3 "$B/kit/compare.py" "$D/expected/$2.txt" /tmp/bo_out.txt | tail -1 | cut -d' ' -f1)
    echo "$1,$2,$3,${ns:-0},$ok" >> "$OUT"
}
for rep in $(seq 1 "$REPS"); do
    for ds in d1_real d2_moving_edges; do
        for lang in rust cpp; do run_one "$lang" "$ds" "$rep"; done
    done
done
for ds in d1_real d2_moving_edges; do run_one python "$ds" 1; done
python3 "$B/kit/summarize.py" "$OUT"
