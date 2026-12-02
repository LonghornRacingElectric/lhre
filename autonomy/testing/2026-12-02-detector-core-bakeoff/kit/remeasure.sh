#!/usr/bin/env bash
# Organizer re-measurement: run each final build alternately on one core.
#   remeasure.sh REPS [python]   (inside a container with /rust /cpp /data /kit mounted)
# Prints CSV: lang,dataset,rep,process_ns,check
REPS=${1:-7}
langs="rust cpp"
[ "${2:-}" = python ] && langs="$langs python"
echo "lang,dataset,rep,process_ns,check"
for rep in $(seq 1 "$REPS"); do
    for ds in d1_real d2_moving_edges; do
        for lang in $langs; do
            if [ "$lang" = python ]; then
                [ "$rep" -gt 1 ] && continue
                python3 /kit/reference.py "/data/$ds" /data/params.txt /tmp/out.txt 2> /tmp/err.txt
            else
                "/$lang/run.sh" "/data/$ds" /data/params.txt /tmp/out.txt 2> /tmp/err.txt > /dev/null
            fi
            ns=$(grep -o 'PROCESS_NS [0-9]*' /tmp/err.txt | tail -1 | cut -d' ' -f2)
            ok=$(python3 /kit/compare.py "/data/expected/$ds.txt" /tmp/out.txt | tail -1 | cut -d' ' -f1)
            echo "$lang,$ds,$rep,$ns,$ok"
        done
    done
done
