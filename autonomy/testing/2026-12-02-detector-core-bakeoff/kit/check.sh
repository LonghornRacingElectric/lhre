#!/usr/bin/env bash
# The ONLY way to build and test in the bake-off. Run inside the container:
#   bash /kit/check.sh
# Builds with /work/build.sh, runs /work/run.sh on every dataset, compares to
# the expected output, and logs one line per attempt to /attempts/attempts.log.
set -u
cd /work || exit 2
log=/attempts/attempts.log
now() { date +%s.%N; }
t0=$(now)
if [ ! -x ./build.sh ] || [ ! -x ./run.sh ]; then
    echo "need executable /work/build.sh and /work/run.sh"; exit 2
fi
./build.sh > /tmp/build.log 2>&1
code=$?
t1=$(now)
build_s=$(awk "BEGIN{printf \"%.1f\", $t1-$t0}")
if [ $code -ne 0 ]; then
    echo "$(date -Is) BUILD_FAIL build_s=$build_s" >> "$log"
    echo "BUILD FAILED (exit $code, ${build_s}s). Last 60 lines:"
    tail -60 /tmp/build.log
    exit 1
fi
summary="" ; allpass=1 ; total_ns=0
for ds in /data/d1_real /data/d2_moving_edges; do
    name=$(basename "$ds")
    timeout 900 ./run.sh "$ds" /data/params.txt "/tmp/out_$name.txt" 2> "/tmp/err_$name.txt" > /dev/null
    rc=$?
    ns=$(grep -o 'PROCESS_NS [0-9]*' "/tmp/err_$name.txt" | tail -1 | awk '{print $2}')
    ns=${ns:-0}
    total_ns=$((total_ns + ns))
    if [ $rc -ne 0 ]; then
        res="RUN_FAIL(rc=$rc)"; allpass=0
        echo "== $name: run failed (rc=$rc). stderr tail:"; tail -20 "/tmp/err_$name.txt"
    else
        out=$(python3 /kit/compare.py "/data/expected/$name.txt" "/tmp/out_$name.txt")
        echo "== $name: $out (process $(awk "BEGIN{printf \"%.1f\", $ns/1e6}") ms)"
        case "$out" in PASS*) res=PASS ;; *) res=FAIL; allpass=0 ;; esac
    fi
    summary="$summary $name=$res"
done
status=$([ $allpass -eq 1 ] && echo ALL_PASS || echo TEST_FAIL)
echo "$(date -Is) $status build_s=$build_s$summary process_ms=$(awk "BEGIN{printf \"%.1f\", $total_ns/1e6}")" >> "$log"
echo "$status"
[ $allpass -eq 1 ]
