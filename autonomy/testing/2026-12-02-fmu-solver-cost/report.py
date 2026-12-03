"""Tables for the FMU solver-cost test from solver_bench.py and CVODE counter CSVs.

    python3 report.py DATA_DIR [--csv]

DATA_DIR/counts/<variant>.csv and DATA_DIR/counts/<variant>.stats.csv come
from one batch run with the stats build (same load for every variant).
DATA_DIR/timing/<build>.csv come from solo zoh runs, one build at a time.
--csv prints one row per counts variant instead (results.csv).
"""

import csv
import math
from pathlib import Path
import statistics
import sys

DT = 0.02
ORDER = ('zoh', 'zoh_lag', 'foh', 'hold5', 'hold25', 'const')
BUILDS = ('shipped', 'rel', 'stats', 'o2', 'native')


def rows(path):
    with open(path) as f:
        return list(csv.DictReader(f))


def steps_with_counts(run, stats):
    """Per-step rows, each with the CVODE counters of the calls inside it."""
    by_step = {}
    for r in stats:
        k = math.ceil(float(r['t_end']) / DT - 1e-6)
        acc = by_step.setdefault(k, dict.fromkeys(
            ('calls', 'reinit', 'steps', 'rhs', 'jac', 'rhs_jac', 'err_fails', 'nl_fails'), 0))
        acc['calls'] += 1
        for key in ('reinit', 'steps', 'rhs', 'jac', 'rhs_jac', 'err_fails', 'nl_fails'):
            acc[key] += int(r[key])
    out = []
    for r in run:
        k = round(float(r['t']) / DT)
        c = by_step.get(k, {})
        out.append({**r, **c, 'evals': c.get('rhs', 0) + c.get('rhs_jac', 0)})
    return out


def mean(xs):
    return statistics.mean(xs) if xs else float('nan')


def counts_table(data, as_csv):
    variants = [v for v in ORDER if (data / 'counts' / f'{v}.stats.csv').exists()]
    table = {}
    for v in variants:
        s = steps_with_counts(rows(data / 'counts' / f'{v}.csv'),
                              rows(data / 'counts' / f'{v}.stats.csv'))
        s = s[1:]  # the first step pays for initialization
        jump = [r for r in s if r['jumped'] == '1']
        held = [r for r in s if r['jumped'] == '0']
        table[v] = (s, jump, held)
    if as_csv:
        w = csv.writer(sys.stdout, lineterminator='\n')
        w.writerow(['variant', 'steps', 'jump_steps', 'wall_ms', 'cvode_steps', 'model_evals',
                    'jacobians', 'err_fails', 'nl_fails', 'reinits', 'evals_jump',
                    'evals_held', 'wall_ms_jump', 'wall_ms_held'])
        for v, (s, jump, held) in table.items():
            w.writerow([v, len(s), len(jump), f"{mean([float(r['wall_ms']) for r in s]):.1f}",
                        f"{mean([r['steps'] for r in s]):.2f}",
                        f"{mean([r['evals'] for r in s]):.1f}",
                        f"{mean([r['jac'] for r in s]):.3f}",
                        sum(r['err_fails'] for r in s), sum(r['nl_fails'] for r in s),
                        sum(r['reinit'] for r in s),
                        f"{mean([r['evals'] for r in jump]):.1f}",
                        f"{mean([r['evals'] for r in held]):.1f}",
                        f"{mean([float(r['wall_ms']) for r in jump]):.1f}",
                        f"{mean([float(r['wall_ms']) for r in held]):.1f}"])
        return
    print('| Variant | Steps with a jump | Wall ms per step | CVODE steps per step | '
          'Model evaluations per step | Jacobians per step | Error-test fails | Reinits |')
    print('| --- | --- | --- | --- | --- | --- | --- | --- |')
    for v, (s, jump, _) in table.items():
        print(f"| {v} | {len(jump)}/{len(s)} | {mean([float(r['wall_ms']) for r in s]):.1f} | "
              f"{mean([r['steps'] for r in s]):.2f} | {mean([r['evals'] for r in s]):.1f} | "
              f"{mean([r['jac'] for r in s]):.3f} | {sum(r['err_fails'] for r in s)} | "
              f"{sum(r['reinit'] for r in s)} |")
    print()
    print('| Variant | Evaluations, steps with a jump | Evaluations, held steps | '
          'Wall ms, jump | Wall ms, held |')
    print('| --- | --- | --- | --- | --- |')
    for v, (_, jump, held) in table.items():
        if jump and held:
            print(f"| {v} | {mean([r['evals'] for r in jump]):.1f} | "
                  f"{mean([r['evals'] for r in held]):.1f} | "
                  f"{mean([float(r['wall_ms']) for r in jump]):.1f} | "
                  f"{mean([float(r['wall_ms']) for r in held]):.1f} |")
    print()
    base = {r['t']: r for r in rows(data / 'counts' / 'zoh_lag.csv')} \
        if 'zoh_lag' in table else None
    zoh = {r['t']: r for r in rows(data / 'counts' / 'zoh.csv')} if 'zoh' in table else None
    if 'foh' in table and base and zoh:
        print('| foh against | Max position difference | Max yaw difference | '
              'Max wheel speed difference |')
        print('| --- | --- | --- | --- |')
        foh = rows(data / 'counts' / 'foh.csv')
        for name, other in (('zoh_lag', base), ('zoh', zoh)):
            dp = dy = dw = 0.
            for r in foh:
                o = other[r['t']]
                dp = max(dp, math.hypot(float(r['x']) - float(o['x']),
                                        float(r['y']) - float(o['y'])))
                dy = max(dy, abs(float(r['yaw']) - float(o['yaw'])))
                dw = max(dw, *(abs(float(r[k]) - float(o[k]))
                               for k in ('ws_fl', 'ws_fr', 'ws_rl', 'ws_rr')))
            print(f'| {name} | {dp * 1000:.3f} mm | {dy:.2e} rad | {dw:.3f} rad/s |')
        print()


def timing_table(data):
    builds = [b for b in BUILDS if (data / 'timing' / f'{b}.csv').exists()]
    if not builds:
        return
    ref = None
    print('| Build | Wall ms per step, mean | p50 | p95 | Against shipped |')
    print('| --- | --- | --- | --- | --- |')
    for b in builds:
        walls = [float(r['wall_ms']) for r in rows(data / 'timing' / f'{b}.csv')][1:]
        m = mean(walls)
        ref = ref or (m if b == 'shipped' else None)
        q = statistics.quantiles(walls, n=20)
        rel = f'{ref / m:.2f}x' if ref else '-'
        print(f'| {b} | {m:.1f} | {statistics.median(walls):.1f} | {q[18]:.1f} | {rel} |')


def main():
    data = Path(sys.argv[1])
    counts_table(data, '--csv' in sys.argv)
    if '--csv' not in sys.argv:
        timing_table(data)


if __name__ == '__main__':
    main()
