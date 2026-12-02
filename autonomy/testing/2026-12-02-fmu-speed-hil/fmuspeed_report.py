"""Results from fmuspeed.sh: one row per setting, as a table or a CSV.

    python3 fmuspeed_report.py <data dir>          # markdown table
    python3 fmuspeed_report.py <data dir> --csv    # results.csv

The data dir holds one folder per setting, each with gate/results.csv (the
scored gate run) and timing.json (lhr_sim_fmu's timing_report for that run).
Per-step wall time comes from the timing report's observed real-time factor,
which covers stepping only; sim_speed (from the gate) includes startup.
"""
import csv
import json
import statistics
import sys
from pathlib import Path

SETTINGS = (('base', 1.0, 1e-6), ('rtf0', 0.0, 1e-6), ('tol5', 1.0, 1e-5),
            ('both', 0.0, 1e-5), ('base2', 1.0, 1e-6))
STEP_MS = 20.0
COLUMNS = ('setting', 'real_time_factor', 'tolerance', 'passed', 'sim_s', 'wall_s', 'sim_speed',
           'observed_rtf', 'step_wall_ms', 'plant_mean_ms', 'plant_p95_ms', 'other_ms',
           'plant_steps', 'lap_time_s', 'max_cte', 'max_pos_error', 'max_pose_lag_s')


def rows(root):
    for name, rtf, tol in SETTINGS:
        d = Path(root) / name
        gate = next(csv.DictReader(open(d / 'gate' / 'results.csv')))
        timing = json.loads((d / 'timing.json').read_text())
        walls = sorted(s['wall_sec'] * 1000 for s in timing['step_samples'])
        observed = timing['observed_real_time_factor']
        step_wall = STEP_MS / observed
        plant = statistics.mean(walls)
        yield {
            'setting': name, 'real_time_factor': rtf, 'tolerance': tol,
            'passed': gate['passed'], 'sim_s': gate['sim_s'], 'wall_s': gate['wall_s'],
            'sim_speed': f"{float(gate['sim_s']) / float(gate['wall_s']):.3f}",
            'observed_rtf': f'{observed:.3f}', 'step_wall_ms': f'{step_wall:.0f}',
            'plant_mean_ms': f'{plant:.0f}', 'plant_p95_ms': f'{walls[int(0.95 * (len(walls) - 1))]:.0f}',
            'other_ms': f'{step_wall - plant:.0f}', 'plant_steps': len(walls),
            'lap_time_s': gate['lap_time_s'], 'max_cte': gate['max_cte'],
            'max_pos_error': gate['max_pos_error'], 'max_pose_lag_s': gate['max_pose_lag_s'],
        }


def main():
    data = list(rows(sys.argv[1]))
    if '--csv' in sys.argv:
        w = csv.DictWriter(sys.stdout, COLUMNS, lineterminator='\n')
        w.writeheader()
        w.writerows(data)
        return
    print('| Setting | Pass | Sim speed | Wall s | Step ms | Plant mean / p95 ms | Other ms | Lap s | Max CTE |')
    print('| --- | --- | --- | --- | --- | --- | --- | --- | --- |')
    for r in data:
        print(f"| {r['setting']} | {r['passed']} | {r['sim_speed']}x | {r['wall_s']} | {r['step_wall_ms']} | "
              f"{r['plant_mean_ms']} / {r['plant_p95_ms']} | {r['other_ms']} | {r['lap_time_s']} | {r['max_cte']} |")


if __name__ == '__main__':
    main()
