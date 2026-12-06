"""Summarize Jetson gate benchmark campaigns against the 11/16 machines.

    python3 jet_report.py ~/bench/jet-maxn-gazebo [~/bench/jet-30w-gazebo ...] > campaigns.md
Each campaign dir holds machine-N.txt, vmstat-N.log, proc-N.csv and gate/,
with tegrastats logs at $BENCH/tegrastats-<label>-N.log (jet_bench.sh; BENCH
defaults to ~/bench).
"""
import csv
import glob
import os
import re
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

BENCH = Path(os.environ.get('BENCH', Path.home()/'bench'))
REF = Path(__file__).resolve().parent.parent/'2026-11-16-machine-benchmark'/'results.csv'
# Sim-only on the car: Gazebo, its bridges, the Mid-360/IMU models, the gate
# runner and recorder, scoring, the Gazebo actuator adapter, and static TF
# publishers (whose only load is /clock).
SIM = ('gz sim', 'parameter_bridge', 'lidar_sim', 'inertial_sim', 'watch_run', 'ros2 ',
       'metrics_node', 'joint_cmd_adapter', 'static_transform')


def kv(path):
    out = {}
    for line in Path(path).read_text().splitlines():
        if '=' in line:
            k, v = line.split('=', 1)
            out[k.strip()] = v.strip()
    return out


def vmstat_busy(path):
    busy, header = [], None
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if 'id' in parts and 'us' in parts:
            header = parts
            continue
        if header and parts and parts[0].isdigit():
            try:
                busy.append(100 - int(dict(zip(header, parts))['id']))
            except (KeyError, ValueError):
                pass
    return busy[1:]


def tegra(paths):
    rows = defaultdict(list)
    for path in paths:
        for line in Path(path).read_text().splitlines():
            m = re.search(r'GR3D_FREQ (\d+)%', line)
            if m:
                rows['gr3d'].append(int(m.group(1)))
            c = re.search(r'CPU \[([^\]]*)\]', line)
            if c:
                cores = [x for x in c.group(1).split(',') if '%' in x]
                loads = [int(x.split('%')[0]) for x in cores]
                rows['cpu'].append(sum(loads)/len(loads))
                rows['busy_cores'].append(sum(loads)/100)
                rows['top_core'].append(max(loads))
                rows['ncores'].append(len(loads))
                rows['freq'].append(max(int(x.split('@')[1]) for x in cores))
            total = 0
            for k in ('VDD_GPU_SOC', 'VDD_CPU_CV', 'VIN_SYS_5V0'):
                m = re.search(k + r' (\d+)mW', line)
                if m:
                    rows[k].append(int(m.group(1))/1000)
                    total += int(m.group(1))/1000
            rows['sum_w'].append(total)
            temps = [float(t) for t in re.findall(r'@(-?[\d.]+)C', line)]
            m = re.search(r'tj@([\d.]+)C', line)
            if m:
                rows['tj'].append(float(m.group(1)))
            if temps:
                rows['tmax'].append(max(temps))
            m = re.search(r'RAM (\d+)/', line)
            if m:
                rows['ram'].append(int(m.group(1)))
    return rows


def proc_load(paths):
    """Average cores used per process name over the campaign."""
    first, last = {}, {}
    t0, t1 = None, None
    for path in paths:
        with open(path) as f:
            for row in csv.DictReader(f):
                t = float(row['t'])
                t0 = t if t0 is None else min(t0, t)
                t1 = t if t1 is None else max(t1, t)
                key = (path, row['pid'], row['name'])
                cpu = float(row['cpu_s'])
                first.setdefault(key, cpu)
                last[key] = cpu
    by_name = defaultdict(float)
    for key, cpu in last.items():
        by_name[key[2]] += cpu - first[key]
    span = (t1 - t0) if t0 is not None else 0
    return span, by_name


def short(name):
    if '.sdf' in name:
        return 'gz sim (server)'
    name = re.sub(r'\[.*\]', '', name)
    return name[:48]


def main(dirs):
    ref = defaultdict(list)
    if REF.exists():
        with open(REF) as f:
            for r in csv.DictReader(f):
                if r['lap_time_s']:
                    ref[r['id'].rsplit('_r', 1)[0]].append(float(r['lap_time_s']))
    print('| Campaign | Mode | Gate | Speed (x RT) mean (min-max) | Gate wall | CPU busy (vmstat) |'
          ' Busy cores mean / top core | GR3D mean / max | Rails W mean (GPU_SOC+CPU_CV+SYS_5V0) |'
          ' Sum W mean / max | Max tj / any | OC start -> end | Max EKF / CTE |')
    print('|' + ' --- |'*13)
    details = []
    for d in map(Path, dirs):
        label = d.name
        starts = sorted(d.glob('machine-*.txt'))
        m1, mz = kv(starts[0]), kv(starts[-1])
        res = list(csv.DictReader(open(d/'gate/results.csv'))) if (d/'gate/results.csv').exists() else []
        passed = sum(r['passed'] == 'True' for r in res)
        speeds = [float(r['sim_s'])/float(r['wall_s']) for r in res if r['sim_s'] and r['wall_s']]
        busy = [b for p in sorted(d.glob('vmstat-*.log')) for b in vmstat_busy(p)]
        tg = tegra(sorted(glob.glob(str(BENCH/f'tegrastats-{label}-[0-9]*.log'))))
        wall = sum(int(kv(p).get('wall_s', 0) or 0) for p in starts)
        mode = m1.get('nvpmodel', '').replace('NV Power Mode: ', '').split()[0:1]
        ekf = max((float(r['max_pos_error']) for r in res if r['max_pos_error']), default=float('nan'))
        cte = max((float(r['max_cte']) for r in res if r['max_cte']), default=float('nan'))

        def mean(k):
            return st.mean(tg[k]) if tg[k] else float('nan')
        print(f"| {label} | {' '.join(mode)} | {passed}/{len(res)} | "
              f"{st.mean(speeds):.2f} ({min(speeds):.2f}-{max(speeds):.2f}) | {wall/60:.0f} min | "
              f"{st.mean(busy):.0f}% | {mean('busy_cores'):.1f} / {mean('top_core'):.0f}% | "
              f"{mean('gr3d'):.0f}% / {max(tg['gr3d'], default=0)}% | "
              f"{mean('VDD_GPU_SOC'):.1f}+{mean('VDD_CPU_CV'):.1f}+{mean('VIN_SYS_5V0'):.1f} | "
              f"{mean('sum_w'):.1f} / {max(tg['sum_w'], default=0):.1f} | "
              f"{max(tg['tj'], default=0):.1f} / {max(tg['tmax'], default=0):.1f} C | "
              f"{m1.get('oc_start', '?').strip()} -> {mz.get('oc_end', 'running').strip()} | "
              f"{ekf:.3f} / {cte:.3f} m |")
        details.append((label, res, d))
    for label, res, d in details:
        print(f'\n### {label}: runs\n')
        print('| Run | Pass | Outcome | Speed | Lap (s) | 11/16 lap mean (n) | Delta (s) | Lap/ref | Max EKF | Max CTE |')
        print('|' + ' --- |'*10)
        for r in res:
            sp = float(r['sim_s'])/float(r['wall_s']) if r['wall_s'] else float('nan')
            key = r['id'].rsplit('_r', 1)[0]
            lap = r['lap_time_s']
            refs = ref.get(key, [])
            rm = f'{st.mean(refs):.4f} ({len(refs)})' if refs else ''
            delta = f'{float(lap)-st.mean(refs):+.4f}' if lap and refs else ''
            fails = [c for c in ('completes', 'stops', 'off_course', 'cones', 'cte', 'ekf', 'lap_time', 'health')
                     if r.get(c) not in ('pass', '')]
            print(f"| {r['id']} | {'yes' if r['passed'] == 'True' else 'NO ' + ','.join(fails)} | {r['outcome']} | "
                  f"{sp:.2f} | {lap} | {rm} | {delta} | {r['lap_ratio']} | {r['max_pos_error']} | {r['max_cte']} |")
        span, by_name = proc_load(sorted(d.glob('proc-*.csv')))
        # Average over the time runs are live, not the gaps between them.
        live = sum(float(r['wall_s']) for r in res if r['wall_s'])
        span = live or span
        if span:
            print(f'\n### {label}: average cores per process while runs are live ({span/60:.0f} min)\n')
            agg = defaultdict(float)
            for name, cpu in by_name.items():
                agg[short(name)] += cpu
            total = sum(agg.values())
            sim = sum(v for k, v in agg.items() if any(s in k for s in SIM))
            print(f'Total {total/span:.2f} cores; sim-only (gz, bridges, sensor models, runner, '
                  'recorder, metrics, actuator adapter, static TF) '
                  f'{sim/span:.2f}; stack {(total-sim)/span:.2f}.\n')
            print('| Process | Avg cores |')
            print('| --- | --- |')
            for k, v in sorted(agg.items(), key=lambda kv: -kv[1])[:18]:
                print(f'| {k} | {v/span:.2f} |')


if __name__ == '__main__':
    main(sys.argv[1:])
