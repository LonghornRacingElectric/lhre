#!/usr/bin/env python3
"""
Put the replays of stack.sh in one table: one row for each run.

    summary.py OUT.csv STACK_DIR...

Reads headroom.csv (report.py) and takes.csv (takes.py) of each pair, and
the logs of the player and of tegrastats. Prints the median and the range of
the repeats as Markdown.
"""
import calendar
from collections import defaultdict
import csv
import json
from pathlib import Path
import re
from statistics import mean, median
import sys
import time

NODES = ['lidar_cone_detector', 'camera_lidar_fusion', 'camera_color_classifier', 'ekf_node',
         'track_builder', 'skidpad_planner', 'pure_pursuit', 'mission_manager', 'safety_node']
IMAGE = '/lhr/sensor/zed2i/left/image_rect'
SETTING = ['part', 'mode', 'segment', 'recording', 'impl']
MEASURED = ['scans_pct', 'age_p50_ms', 'age_p95_ms', 'age_max_ms', 'stack_cores', 'watts_mean',
            'fusion_images_pct', 'classifier_images_pct', 'other_taken_pct',
            *(f'cpu_{node}' for node in NODES), 'rss_mb', 'core_ghz', 'tj_max_c', 'late_max_ms']


def rows(path):
    """Read one CSV file."""
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def share(taken):
    """Return the percentage of the messages that arrived, or an empty cell."""
    sent = sum(int(row['sent']) for row in taken)
    return f'{100 * sum(int(row["taken"]) for row in taken) / sent:.2f}' if sent else ''


def machine(run):
    """
    Return the load and the heat of the whole machine, and the worst delay of the player.

    core_ghz is the sum over the cores of load times clock. The governor lowers the clock of a
    core with little work, so the CPU time of two runs compares only at the same clock.
    """
    player = json.loads((run / 'player.json').read_text())
    work, heat = [], []
    for line in (run / 'tegrastats.log').read_text().splitlines():
        # The Orin keeps UTC.
        stamp = calendar.timegm(time.strptime(line[:19], '%m-%d-%Y %H:%M:%S'))
        if player['start_ns'] / 1e9 <= stamp <= player['end_ns'] / 1e9:
            cores = re.findall(r'(\d+)%@(\d+)', line.partition('CPU [')[2].partition(']')[0])
            work.append(sum(int(load) * int(mhz) for load, mhz in cores))
            heat.append(float(re.search(r'tj@([\d.]+)C', line)[1]))
    return {'core_ghz': f'{mean(work) / 1e5:.2f}', 'tj_max_c': f'{max(heat):.1f}',
            'late_max_ms': f'{max(late["max"] or 0 for late in player["late_ms"].values()):.0f}'}


def pair(path):
    """Return the Python and the C++ row of one pair of replays."""
    mode, segment, recording, repeat = path.name.split('-')
    nodes, takes = defaultdict(list), defaultdict(list)
    for row in rows(path / 'headroom.csv'):
        nodes[row['run']].append(row)
    for row in rows(path.with_name(path.name + '.takes.csv')):
        # The EKF needs only one seed. The probe is part of the harness.
        if row['node'] != 'headroom_probe' and row['topic'] != '/lhr/vehicle/odom_truth':
            takes[row['run']].append(row)
    for run, group in nodes.items():
        first = group[0]
        images = {node: [row for row in takes[run] if row['node'] == node
                         and row['topic'] == IMAGE] for node in NODES}
        cells = {
            'part': path.parent.name, 'mode': mode, 'segment': segment, 'recording': recording,
            'repeat': repeat[1:], 'impl': run.partition('-')[2],
            'scans_pct': f'{100 * float(first["scans_processed"]):.1f}',
            'fusion_images_pct': share(images['camera_lidar_fusion']),
            'classifier_images_pct': share(images['camera_color_classifier']),
            'other_taken_pct': share([row for row in takes[run] if row['topic'] != IMAGE]),
            'rss_mb': f'{sum(float(row["rss_mb"]) for row in group if row["node"] in NODES):.0f}'}
        cells |= {name: first[name] for name in ('age_p50_ms', 'age_p95_ms', 'age_max_ms',
                                                 'stack_cores', 'watts_mean')}
        cells |= {f'cpu_{row["node"]}': row['cpu_cores'] for row in group if row['node'] in NODES}
        cells |= machine(path / run)
        yield cells


def main():
    """Write the runs and print the medians."""
    out, *folders = map(Path, sys.argv[1:])
    runs = [row for folder in folders for path in sorted(folder.glob('*/headroom.csv'))
            for row in pair(path.parent)]
    with out.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, [*SETTING, 'repeat', *MEASURED], lineterminator='\n')
        writer.writeheader()
        writer.writerows(runs)
    groups = defaultdict(list)
    for run in runs:
        groups[tuple(run[name] for name in SETTING)].append(run)
    print('| ' + ' | '.join([*SETTING, 'n', *MEASURED]) + ' |')
    print('| ' + ' | '.join(['---'] * (len(SETTING) + 1 + len(MEASURED))) + ' |')
    for key, group in groups.items():
        cells = []
        for name in MEASURED:
            values = [float(run[name]) for run in group if run.get(name)]
            cells.append(f'{median(values):.4g} ({min(values):.4g}-{max(values):.4g})'
                         if values else '')
        print('| ' + ' | '.join([*key, str(len(group)), *cells]) + ' |')


if __name__ == '__main__':
    main()
