"""Tables for the FMU real-time test from realtime_bench.py runs.

    python3 report.py DATA_DIR [--reference zoh-1e-6] [--truth zoh-1e-7]
        [--only PREFIX] [--window FROM TO] [--csv]

DATA_DIR holds <label>_r<N>.csv from realtime_bench.py and, for runs with
LHR_CVODE_STATS set, <label>_r<N>.stats.csv. Labels are free-form; repeats
share a label. Each label gets the mean FMU time per 20 ms step (the first
step, which pays for initialization, left out), the run-to-run spread, the
speedup against the reference label, the solver counters per step, and the
differences from the reference and the truth runs over the whole drive:
largest rear-axle position and yaw difference, and the 99th percentile of
the wheel speed and IMU acceleration differences over every step and
component. --only keeps the labels that start with PREFIX. --window
compares only the steps that end in [FROM, TO) s.
"""

import argparse
import csv
import math
from pathlib import Path
import re
import statistics
import sys

DT = 0.02


def rows(path):
    with open(path) as f:
        return list(csv.DictReader(f))


def p99(xs):
    xs = sorted(xs)
    if not xs:
        return float('nan')
    return xs[min(len(xs) - 1, math.ceil(0.99 * len(xs)) - 1)]


def runs(data):
    out = {}
    for path in sorted(data.glob('*_r[0-9]*.csv')):
        m = re.fullmatch(r'(.+)_r(\d+)\.csv', path.name)
        if m and not path.name.endswith('.stats.csv'):
            out.setdefault(m.group(1), []).append(path)
    return out


def difference(run, ref, window=None):
    n = min(len(run), len(ref))
    pos = yaw = 0.
    wheel, accel = [], []
    for a, b in zip(run[:n], ref[:n], strict=True):
        if window and not window[0] <= float(a['t']) < window[1]:
            continue
        pos = max(pos, math.hypot(float(a['x']) - float(b['x']), float(a['y']) - float(b['y'])))
        yaw = max(yaw, abs(float(a['yaw']) - float(b['yaw'])))
        wheel += [abs(float(a[k]) - float(b[k])) for k in ('ws_fl', 'ws_fr', 'ws_rl', 'ws_rr')]
        accel += [abs(float(a[k]) - float(b[k])) for k in ('ax', 'ay', 'az')]
    return {'pos_mm': pos * 1e3, 'yaw_rad': yaw, 'wheel_p99': p99(wheel),
            'accel_p99': p99(accel), 'steps_compared': n}


def counters(path):
    if not path.exists():
        return {}
    keys = ('steps', 'rhs', 'rhs_jac', 'jac', 'err_fails', 'nl_fails', 'reinit',
            'ls_reuse', 'ls_fresh', 'ls_resid', 'ls_fallback')
    total = dict.fromkeys(keys, 0)
    first = None
    for r in rows(path):
        if first is None:
            first = float(r['t_end'])
        if float(r['t_end']) <= DT + 1e-9:
            continue
        for k in keys:
            if k in r:
                total[k] += int(r[k])
    return total


def summarize(data, reference, truth, only='', window=None):
    table = {}
    found = runs(data)
    ref = rows(found[reference][0]) if reference in found else None
    tru = rows(found[truth][0]) if truth in found else None
    for label, paths in found.items():
        if not label.startswith(only):
            continue
        means, plant, cpu = [], [], []
        for p in paths:
            r = rows(p)[1:]
            means.append(statistics.mean(float(x['fmu_ms']) for x in r))
            cpu.append(statistics.mean(float(x.get('fmu_cpu_ms') or 'nan') for x in r))
            plant.append(statistics.mean(float(x['plant_ms']) for x in r))
        first = rows(paths[0])
        steps = len(first) - 1
        c = counters(paths[0].with_name(paths[0].name[:-4] + '.stats.csv'))
        entry = {
            'label': label, 'runs': len(paths), 'steps': steps,
            'fmu_ms': statistics.mean(means),
            'cpu_ms': statistics.mean(cpu),
            'cpu_spread_pct': 100 * (max(cpu) - min(cpu)) / statistics.mean(cpu),
            'spread_pct': 100 * (max(means) - min(means)) / statistics.mean(means),
            'python_ms': statistics.mean(plant) - statistics.mean(means),
            'p95_ms': sorted(float(x['fmu_ms']) for x in first[1:])[int(0.95 * steps)],
        }
        if c:
            entry.update({k: v / steps for k, v in c.items()})
            entry['evals'] = (c['rhs'] + c['rhs_jac']) / steps
        if ref is not None:
            entry.update({f'ref_{k}': v for k, v in difference(first, ref, window).items()})
        if tru is not None:
            entry.update({f'truth_{k}': v for k, v in difference(first, tru, window).items()})
        table[label] = entry
    if reference in table:
        base, base_cpu = table[reference]['fmu_ms'], table[reference]['cpu_ms']
        for e in table.values():
            e['speedup'] = base / e['fmu_ms']
            e['cpu_speedup'] = base_cpu / e['cpu_ms']
    return table


def cell(entry, key, fmt):
    v = entry.get(key)
    return '' if v is None or (isinstance(v, float) and math.isnan(v)) else format(v, fmt)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('data', type=Path)
    parser.add_argument('--reference', default='zoh-1e-6')
    parser.add_argument('--truth', default='zoh-1e-7')
    parser.add_argument('--only', default='')
    parser.add_argument('--window', type=float, nargs=2, metavar=('FROM', 'TO'))
    parser.add_argument('--csv', action='store_true')
    args = parser.parse_args()
    table = summarize(args.data, args.reference, args.truth, args.only, args.window)
    entries = sorted(table.values(), key=lambda e: -e['fmu_ms'])
    if args.csv:
        keys = sorted({k for e in entries for k in e}, key=lambda k: (k != 'label', k))
        w = csv.DictWriter(sys.stdout, fieldnames=keys, lineterminator='\n')
        w.writeheader()
        for e in entries:
            w.writerow({k: (f'{v:.6g}' if isinstance(v, float) else v) for k, v in e.items()})
        return
    print('| Variant | Runs | FMU ms per step | Spread | Speedup | CPU ms | CPU spread | CPU speedup '
          '| p95 ms | Python ms '
          '| Evaluations per step | CVODE steps | Error-test fails | Jacobians '
          '| Pose vs ref | Yaw vs ref | Wheel p99 vs ref | Accel p99 vs ref '
          '| Pose vs truth | Wheel p99 vs truth | Accel p99 vs truth |')
    print('|' + ' --- |' * 21)
    for e in entries:
        def g(k, fmt, e=e):
            return cell(e, k, fmt)
        print(f"| {e['label']} | {e['runs']} | {e['fmu_ms']:.1f} | {e['spread_pct']:.1f}% "
              f"| {g('speedup', '.2f')}x | {g('cpu_ms', '.1f')} | {g('cpu_spread_pct', '.1f')}% "
              f"| {g('cpu_speedup', '.2f')}x "
              f"| {e['p95_ms']:.1f} | {e['python_ms']:.2f} "
              f"| {g('evals', '.1f')} | {g('steps', '.1f')} | {g('err_fails', '.2f')} "
              f"| {g('jac', '.2f')} | {g('ref_pos_mm', '.3g')} mm | {g('ref_yaw_rad', '.2g')} "
              f"| {g('ref_wheel_p99', '.3g')} | {g('ref_accel_p99', '.3g')} "
              f"| {g('truth_pos_mm', '.3g')} mm | {g('truth_wheel_p99', '.3g')} "
              f"| {g('truth_accel_p99', '.3g')} |")


if __name__ == '__main__':
    main()
