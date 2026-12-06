#!/usr/bin/env python3
"""
Run safety_node's parity harness over every bag of gate and fault campaigns.

Each run's safety parameters come from its launch arguments (args.txt), the
way gazebo_demo.launch.py builds them: the cone topic follows the planner,
and every safety_<threshold> argument becomes that node parameter. Writes
one CSV row per run and prints a summary.

    python3 safety_parity.py --out parity.csv <campaign dir>...

A campaign dir is a run_gate.sh OUT (runs/<id>/bag) or a run_faults.sh OUT
(bags/<id>). Needs lhr_safety built with its binding (source the install).
"""

import argparse
import csv
from pathlib import Path
import sys

from lhr_cpp import parity
from lhr_safety.parity import SafetyAdapter
from lhr_safety.safety_core import PARAMETERS

# Launch arguments that are not node thresholds.
NOT_THRESHOLDS = {'safety', 'safety_impl', 'safety_settle_s'}


def launch_args(path):
    """Return a run's launch arguments as a dict, later values winning like ros2 launch."""
    args = {}
    for line in Path(path).read_text().split():
        if ':=' in line:
            name, value = line.split(':=', 1)
            args[name] = value
    return args


def node_params(args):
    """Return the safety node's parameters for a run with these launch arguments."""
    params = {}
    if args.get('track_style') == 'skidpad':
        params['cone_topic'] = args.get('skidpad_cone_topic', '/lhr/sensor/cones_detected')
    elif (args.get('perception') == 'lidar'
          and args.get('enable_camera_lidar_fusion') == 'true'):
        params['cone_topic'] = '/lhr/perception/cones_classified'
    params['monitor_lidar'] = params['monitor_perception'] = args.get('perception') == 'lidar'
    params['monitor_imu'] = params['monitor_wheels'] = args.get('estimator') == 'ekf'
    for name, value in args.items():
        if name.startswith('safety_') and name not in NOT_THRESHOLDS:
            param = name[len('safety_'):]
            if param not in PARAMETERS:
                raise ValueError(f'{name} is not a safety_node threshold')
            params[param] = float(value)
    return params


def runs(campaign):
    """Yield (id, bag, args.txt) for every finished run in a gate or fault campaign folder."""
    campaign = Path(campaign)
    for run in sorted(p for p in (campaign / 'runs').glob('*') if p.is_dir()):
        if (run / 'bag').is_dir() and (run / 'end.txt').exists():
            yield run.name, run / 'bag', run / 'args.txt'
    for bag in sorted(p for p in (campaign / 'bags').glob('*') if p.is_dir()):
        if (bag.parent / f'{bag.name}.end.txt').exists():
            yield bag.name, bag, bag.parent / f'{bag.name}.args.txt'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('campaigns', nargs='+')
    parser.add_argument('--out', required=True, help='CSV to write')
    args = parser.parse_args(argv)
    rows = []
    for campaign in args.campaigns:
        for run_id, bag, args_txt in runs(campaign):
            row = {'campaign': Path(campaign).name, 'run': run_id}
            try:
                adapter = SafetyAdapter(node_params(launch_args(args_txt)))
                report = parity.run(adapter, [bag], sim_time=True)
            except (ValueError, OSError, RuntimeError) as error:
                row.update(verdict='error', detail=str(error))
            else:
                row.update(verdict='match' if report.passed else 'differ',
                           ticks=report.ticks, outputs=report.outputs,
                           mismatched=report.mismatched, skipped=report.skipped,
                           detail=report.summary().splitlines()[0])
            rows.append(row)
            print(f"{row['campaign']}/{run_id}: {row['verdict']} {row.get('detail', '')}",
                  flush=True)
    fields = ['campaign', 'run', 'verdict', 'ticks', 'outputs', 'mismatched', 'skipped',
              'detail']
    with open(args.out, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    matched = sum(r['verdict'] == 'match' for r in rows)
    ticks = sum(int(r.get('ticks') or 0) for r in rows)
    print(f'{matched} of {len(rows)} runs match, {ticks} ticks compared')
    return 0 if rows and matched == len(rows) else 1


if __name__ == '__main__':
    sys.exit(main())
