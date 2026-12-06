"""Table from garage_idle.sh: mean rail power per setting.

    python3 garage_report.py ~/garage-idle
"""
import re
import statistics
import sys
from pathlib import Path

RAILS = ('VDD_GPU_SOC', 'VDD_CPU_CV', 'VIN_SYS_5V0')
ORDER = ('base', 'emc665', 'emc204', 'headless', 'cores4', 'combo', 'base_end')


def tegra(path):
    rails = {r: [] for r in RAILS}
    emc = []
    for line in open(path):
        for r in RAILS:
            m = re.search(rf'{r} (\d+)mW', line)
            if m:
                rails[r].append(int(m.group(1)))
        m = re.search(r'EMC_FREQ \d+%@(\d+)', line)
        if m:
            emc.append(int(m.group(1)))
    mean = {r: statistics.mean(v) / 1000 for r, v in rails.items() if v}
    return mean, sum(mean.values()), statistics.median(emc) if emc else 0, len(rails[RAILS[0]])


def main():
    out = Path(sys.argv[1])
    base = None
    print('| Setting | Total W | GPU_SOC | CPU_CV | SYS_5V0 | EMC MHz | vs base | samples |')
    print('| --- | --- | --- | --- | --- | --- | --- | --- |')
    for cfg in ORDER:
        f = out / f'tegra_{cfg}.log'
        if not f.exists():
            continue
        rails, total, emc, n = tegra(f)
        base = total if base is None else base
        print(f'| {cfg} | {total:.2f} | {rails["VDD_GPU_SOC"]:.2f} | {rails["VDD_CPU_CV"]:.2f} | '
              f'{rails["VIN_SYS_5V0"]:.2f} | {emc} | {total - base:+.2f} | {n} |')


if __name__ == '__main__':
    main()
