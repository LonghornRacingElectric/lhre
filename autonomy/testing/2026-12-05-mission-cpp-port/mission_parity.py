#!/usr/bin/env python3
"""
Run mission_manager's parity harness over every bag of gate and fault campaigns.

Each run's mission_manager parameters come from its launch arguments
(args.txt), the way gazebo_demo.launch.py builds them: the track forces the
acceleration and skidpad missions, safety:=true sets
require_safety_heartbeat, and auto_go, ready_hold_sec and safety_settle_s
pass through. Writes one CSV row per run and prints a summary.

    python3 mission_parity.py --out parity.csv <campaign dir>...

A campaign dir is a run_gate.sh OUT (runs/<id>/bag) or a run_faults.sh OUT
(bags/<id>). The bags need the node's inputs, recorded with
RECORD_TOPICS="/lhr/mission/emergency /lhr/safety/heartbeat
/lhr/skidpad/layout" (lhr_mission_manager's README). Needs
lhr_mission_manager built with its binding (source the install).
"""

import argparse
import csv
from pathlib import Path
import sys

from lhr_cpp import parity
from lhr_mission_manager.parity import MissionAdapter


def launch_args(path):
    """Return a run's launch arguments as a dict, later values winning like ros2 launch."""
    args = {}
    for line in Path(path).read_text().split():
        if ':=' in line:
            name, value = line.split(':=', 1)
            args[name] = value
    return args


def _bool(text):
    return text.lower() in ('true', '1')


def node_params(args):
    """Return mission_manager's parameters for a run with these launch arguments."""
    mission = args.get('mission', 'autocross')
    if args.get('track_style') in ('acceleration', 'skidpad'):
        mission = args['track_style']
    return {
        'mission': mission,
        'auto_go': _bool(args.get('auto_go', 'true')),
        'ready_hold_sec': float(args.get('ready_hold_sec', '5.0')),
        'require_safety_heartbeat': _bool(args.get('safety', 'false')),
        'safety_settle_s': float(args.get('safety_settle_s', '2.0')),
    }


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
                launch = launch_args(args_txt)
                params = node_params(launch)
                row['mission'] = params['mission']
                adapter = MissionAdapter(params)
                if not _bool(launch.get('enable_metrics', 'true')):
                    # Fault runs launch without metrics, so nothing publishes
                    # the lap flag the node subscribes to; the node received
                    # none and the bag has no topic to refuse on.
                    del adapter.inputs['lap_complete']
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
    fields = ['campaign', 'run', 'mission', 'verdict', 'ticks', 'outputs', 'mismatched',
              'skipped', 'detail']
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
