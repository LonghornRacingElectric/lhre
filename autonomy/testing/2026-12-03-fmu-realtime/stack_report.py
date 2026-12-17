"""Compare stack_replay.py runs: time per step and output differences.

    python3 stack_report.py BASE.csv OTHER.csv [OTHER.csv ...]

Each file is one stack_replay.py run. The table gives the mean wall and CPU
time of fmi2DoStep per 20 ms step (the first step left out), the ratio to
BASE, and the largest difference from BASE over the drive in rear-axle
position, yaw, speed and yaw rate. Repeats of one FMU go in as separate files.
Position and yaw show '-' for an FMU without the rear-axle outputs.
"""

import csv
import math
import statistics
import sys


def rows(path):
    with open(path) as f:
        return list(csv.DictReader(f))


def summary(path, base):
    run = rows(path)
    wall = statistics.mean(float(r['fmu_ms']) for r in run[1:])
    cpu = statistics.mean(float(r['fmu_cpu_ms']) for r in run[1:])
    pos = yaw = None
    speed = rate = 0.
    for a, b in zip(run, base, strict=False):
        if 'rearX' in a and 'rearX' in b:
            pos = max(pos or 0., math.hypot(float(a['rearX']) - float(b['rearX']),
                                            float(a['rearY']) - float(b['rearY'])))
            yaw = max(yaw or 0., abs(float(a['rearYaw']) - float(b['rearYaw'])))
        speed = max(speed, abs(float(a['vehicleSpeed']) - float(b['vehicleSpeed'])))
        rate = max(rate, abs(float(a['yawVel']) - float(b['yawVel'])))
    return wall, cpu, pos, yaw, speed, rate, len(run)


def main(paths):
    base = rows(paths[0])
    base_wall, base_cpu = summary(paths[0], base)[:2]
    print('| Run | Steps | Wall ms per step | CPU ms per step | CPU ratio | Pose diff '
          '| Yaw diff | Speed diff | Yaw rate diff |')
    print('|' + ' --- |' * 9)
    for p in paths:
        wall, cpu, pos, yaw, speed, rate, n = summary(p, base)
        # BobLib's own VehicleFMI has no rear-axle pose outputs.
        pose = '-' if pos is None else f'{pos * 1e3:.3g} mm'
        heading = '-' if yaw is None else f'{yaw:.2g} rad'
        print(f'| {p} | {n} | {wall:.1f} | {cpu:.1f} | {cpu / base_cpu:.2f}x | {pose} '
              f'| {heading} | {speed:.2g} m/s | {rate:.2g} rad/s |')


if __name__ == '__main__':
    main(sys.argv[1:])
