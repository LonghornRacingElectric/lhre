"""Parallel batches from fmupar.sh against the solo runs from fmuspeed.sh.

    python3 fmupar_report.py <data dir>          # markdown table per batch
    python3 fmupar_report.py <data dir> --csv    # parallel.csv, one row per run

The data dir holds fmuspeed/ (solo runs; base and base2 are the stock ones)
and fmupar/n<N>/ (one folder per container plus host.csv from the sampler).
"""
import csv
import statistics
import sys
from pathlib import Path

ROW = ('batch', 'run', 'passed', 'sim_s', 'wall_s', 'sim_speed', 'lap_time_s', 'max_cte',
       'max_pos_error', 'emergency', 'tripped')


def runs(root):
    """Yield (batch size, run name, gate results row), solo runs as batch 1."""
    for name in ('base', 'base2'):
        yield 1, name, next(csv.DictReader(open(root / 'fmuspeed' / name / 'gate' / 'results.csv')))
    for d in sorted((root / 'fmupar').glob('n*'), key=lambda p: int(p.name[1:])):
        for f in sorted(d.glob('c*/results.csv'), key=lambda p: int(p.parent.name[1:])):
            yield int(d.name[1:]), f.parent.name, next(csv.DictReader(open(f)))


def host(root, n):
    rows = list(csv.DictReader(open(root / 'fmupar' / f'n{n}' / 'host.csv')))

    def col(k):
        return [float(r[k]) for r in rows]
    return (f"{statistics.mean(col('cpu_busy_pct')):.0f}% / {max(col('cpu_busy_pct')):.0f}%",
            f"{max(col('mem_used_mb')) / 1024:.0f} GB", f"{max(col('load1')):.0f}",
            f"{max(col('gpu_util_pct')):.0f}% / {max(col('gpu_mem_mb')) / 1024:.1f} GB")


def main():
    root = Path(sys.argv[1])
    data = list(runs(root))
    if '--csv' in sys.argv:
        w = csv.writer(sys.stdout, lineterminator='\n')
        w.writerow(ROW)
        for n, name, r in data:
            w.writerow([n, name, r['passed'], r['sim_s'], r['wall_s'],
                        f"{float(r['sim_s']) / float(r['wall_s']):.3f}", r['lap_time_s'],
                        r['max_cte'], r['max_pos_error'], r['emergency'], r['tripped']])
        return
    print('| Runs at once | Pass | Per-run sim speed | Runs per hour | Laps | Max CTE '
          '| Max EKF error | CPU mean / peak | RAM peak | Load peak | GPU util peak / memory |')
    print('| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |')
    for n in sorted({n for n, _, _ in data}):
        rows = [r for m, _, r in data if m == n]
        walls = [float(r['wall_s']) for r in rows]
        speed = statistics.mean(float(r['sim_s']) / float(r['wall_s']) for r in rows)
        # Solo runs ran one after another; a batch ends with its slowest run.
        per_hour = 3600 / statistics.mean(walls) if n == 1 else n * 3600 / max(walls)
        laps = [float(r['lap_time_s']) for r in rows]
        ctes = [float(r['max_cte']) for r in rows]
        ekfs = [float(r['max_pos_error']) for r in rows]
        h = ('-',) * 4 if n == 1 else host(root, n)
        print(f"| {n} | {sum(r['passed'] == 'True' for r in rows)}/{len(rows)} | {speed:.3f}x | "
              f'{per_hour:.1f} | {min(laps):.3f}-{max(laps):.3f} s | {min(ctes):.3f}-{max(ctes):.3f} m | '
              f'{min(ekfs):.3f}-{max(ekfs):.3f} m | {h[0]} | {h[1]} | {h[2]} | {h[3]} |')


if __name__ == '__main__':
    main()
