"""Summarize remeasure.sh CSV output: median/min/max ms per language and dataset."""
import csv
import statistics
import sys

rows = list(csv.DictReader(open(sys.argv[1])))
print('all outputs PASS:', all(r['check'] == 'PASS' for r in rows))
scans = {'d1_real': 503, 'd2_moving_edges': 244}
for lang in ('rust', 'cpp', 'python'):
    for ds in scans:
        v = [int(r['process_ns']) / 1e6 for r in rows if r['lang'] == lang and r['dataset'] == ds]
        if v:
            med = statistics.median(v)
            print(f'{lang:6s} {ds:16s} n={len(v)} median {med:9.1f} ms  min {min(v):9.1f}  '
                  f'max {max(v):9.1f}  per-scan {med / scans[ds]:.3f} ms')
