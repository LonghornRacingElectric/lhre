"""Which CVODE states limit the step size, from a LHR_ERRDOM run.

    python3 errdom_report.py RUN.errdom.csv FMU [--tolerance 1e-6]

RUN.errdom.csv has one row per CVODE internal step: the step's time, size,
order and the state with the largest weighted local error (the error
estimate divided by the error weight, CVodeGetEstLocalErrors times
CVodeGetErrWeights). That state is the one that sets the next step size.
FMU gives the state names and nominal values. OpenModelica sets each
state's absolute tolerance to the tolerance times its nominal value
(nominal 1 when the model gives none).

The tables count the steps each state and each group of states limits, over
the whole drive and in the first 2 ms after each 20 ms command step, where
the input jumps land.
"""

import argparse
import collections
import csv
import statistics
import xml.etree.ElementTree as ET
import zipfile

DT = 0.02
EARLY = 0.002

# Name fragments to groups, first match wins.
GROUPS = [
    ('driverEnvironment.steeringPosition', 'Steering filter'),
    ('motor.motor.tau_act', 'Motor torque lag'),
    ('rrAxleDW.leftWishboneUprightLoop', 'Rear upright joints'),
    ('rrAxleDW.rightWishboneUprightLoop', 'Rear upright joints'),
    ('frAxleDW.leftWishboneUprightLoop', 'Front upright joints'),
    ('frAxleDW.rightWishboneUprightLoop', 'Front upright joints'),
    ('slipModel', 'Tire slip'),
    ('hubAxis', 'Wheel spin'),
    ('cgFreeMotion', 'Chassis body'),
    ('spaceFrame', 'Frame twist'),
    ('driveline', 'Differential and halfshafts'),
    ('motor.rotor', 'Motor rotor'),
    ('battery', 'Battery'),
]


def states(fmu):
    """Value reference to (name, nominal) for the continuous states."""
    with zipfile.ZipFile(fmu) as z:
        root = ET.fromstring(z.read('modelDescription.xml'))
    variables = root.find('ModelVariables')
    n = len(root.find('ModelStructure').find('Derivatives'))
    out = {}
    # OpenModelica gives states value references 0 to n - 1. Aliases share
    # them and come later, so the first name is the state's own.
    for sv in variables:
        real = sv.find('Real')
        if real is None:
            continue
        vr = int(sv.get('valueReference'))
        if vr < n and vr not in out:
            out[vr] = (sv.get('name'), float(real.get('nominal', 1)))
    return out


def group(name):
    for fragment, label in GROUPS:
        if fragment in name:
            return label
    return 'Other'


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('errdom')
    ap.add_argument('fmu')
    ap.add_argument('--tolerance', type=float, default=1e-6)
    ap.add_argument('--top', type=int, default=12)
    a = ap.parse_args()
    names = states(a.fmu)
    with open(a.errdom) as f:
        rows = list(csv.DictReader(f))
    total = collections.Counter()
    early = collections.Counter()
    sizes = collections.defaultdict(list)
    for r in rows:
        s = int(r['state'])
        total[s] += 1
        # The step from t - h to t starts within EARLY of a command step.
        start = float(r['t']) - float(r['h'])
        if (start + 1e-12) % DT < EARLY:
            early[s] += 1
        sizes[s].append(float(r['h']))
    n, n_early = len(rows), sum(early.values())
    print(f'{n} CVODE steps, {n / (float(rows[-1]["t"]) / DT):.1f} per 20 ms step; '
          f'{n_early} ({100 * n_early / n:.0f}%) start in the first 2 ms of a command step.\n')
    by_group = collections.Counter()
    by_group_early = collections.Counter()
    for s, c in total.items():
        g = group(names[s][0])
        by_group[g] += c
        by_group_early[g] += early[s]
    print('| Group | Steps it limits | Share | Share in the first 2 ms |')
    print('| --- | --- | --- | --- |')
    for g, c in by_group.most_common():
        print(f'| {g} | {c} | {100 * c / n:.0f}% | {100 * by_group_early[g] / max(n_early, 1):.0f}% |')
    print()
    print('| State | Nominal | Absolute tolerance | Steps it limits | Share | Median step size |')
    print('| --- | --- | --- | --- | --- | --- |')
    for s, c in total.most_common(a.top):
        name, nominal = names[s]
        print(f'| `{name}` | {nominal:g} | {nominal * a.tolerance:.0e} | {c} | {100 * c / n:.1f}% '
              f'| {statistics.median(sizes[s]):.1e} s |')


if __name__ == '__main__':
    main()
