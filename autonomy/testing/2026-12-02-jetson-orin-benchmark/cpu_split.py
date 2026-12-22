"""Per-process CPU from procsample.py CSVs, scaled to cores needed at 1x real time.

    python3 cpu_split.py PROC.csv SIM_SECONDS
A node's CPU-seconds per simulated second is the load it would put on the
machine if the world ran at real time, since it does a fixed amount of work
per message and messages arrive per simulated second.
"""
import collections
import csv
import sys

path, sim_s = sys.argv[1], float(sys.argv[2])
first, last, rss = {}, {}, collections.defaultdict(float)
for row in csv.DictReader(open(path)):
    key = (row['name'], row['pid'])
    cpu = float(row['cpu_s'])
    first.setdefault(key, cpu)
    last[key] = cpu
    rss[row['name']] = max(rss[row['name']], float(row['rss_mb']))
total = collections.defaultdict(float)
for key, cpu in last.items():
    total[key[0]] += cpu - first[key]
grand = sum(total.values())
print(f'sim_s={sim_s:.0f} total_cpu_s={grand:.0f} ({grand / sim_s:.2f} cores at 1x)')
print(f'{"process":60s} {"cpu_s":>8s} {"cores@1x":>8s} {"max_rss_mb":>10s}')
for name, cpu in sorted(total.items(), key=lambda kv: -kv[1]):
    if cpu < 1:
        continue
    print(f'{name[:60]:60s} {cpu:8.0f} {cpu / sim_s:8.2f} {rss[name]:10.0f}')
