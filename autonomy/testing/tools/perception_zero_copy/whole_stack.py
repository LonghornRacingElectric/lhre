#!/usr/bin/env python3
"""Plan or run matched Orin replays with the existing car-side stack harness."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys


HEADROOM = Path(__file__).resolve().parents[2] / '2026-12-05-orin-headroom'
LAUNCH = ['ros2', 'launch', 'lhr_gazebo', 'gazebo_demo.launch.py']
POWER_MODES = {'MAXN': 'MAXN', '30W': 'MODE_30W'}
INPUTS = (
    '/lhr/lidar/points',
    '/lhr/imu/data',
    '/lhr/sensor/wheel_speeds',
    '/lhr/vehicle/steering_measured',
    '/lhr/vehicle/odom_truth',
    '/lhr/sensor/zed2i/left/image_rect',
    '/lhr/sensor/zed2i/left/camera_info',
)


def launch_args(values):
    """Check ROS launch argument spelling without changing token boundaries."""
    for value in values:
        name, sep, data = value.partition(':=')
        if not sep or not re.fullmatch(r'[a-zA-Z_][a-zA-Z_0-9]*', name) or not data:
            raise ValueError(f'Expected a ROS launch argument NAME:=VALUE: {value!r}')
    return values


def plan(run_dir, mode, py_args, cpp_args):
    """Use one bag and one recorded launch configuration for both versions."""
    bag = run_dir / 'bag'
    if not (bag / 'metadata.yaml').is_file():
        raise ValueError(f'No ROS 2 bag metadata at {bag / "metadata.yaml"}.')
    args = (run_dir / 'args.txt').read_text().splitlines()
    if args[:len(LAUNCH)] != LAUNCH:
        raise ValueError('args.txt must start with the four Gazebo launch command tokens.')
    base = launch_args([arg for arg in args[len(LAUNCH):] if not arg.startswith('output_csv:=')])
    variants = {label: dict(arg.split(':=', 1) for arg in base + launch_args(extra))
                for label, extra in [('python', py_args), ('cpp', cpp_args)]}
    if variants['python'] == variants['cpp']:
        raise ValueError('Select different Python and C++ launch settings.')
    return [
        [str(HEADROOM / 'headroom.sh'), f'{mode}-{label}', str(bag),
         *(f'{name}:={value}' for name, value in parameters.items())]
        for label, parameters in variants.items()
    ]


def check_run(path, mode):
    """Reject a failed run or a run with incomplete sensor inputs."""
    machine = (path / 'machine.txt').read_text().splitlines()
    if 'player_exit=0' not in machine or any(line.startswith('died: ') for line in machine):
        raise ValueError(f'Replay or stack failed in {path}. Inspect the run logs.')
    mode_record = f'nvpmodel=NV Power Mode: {POWER_MODES[mode]}'
    if not any(line == mode_record or line.startswith(mode_record + ' ') for line in machine):
        raise ValueError(f'Unexpected power mode in {path}.')
    player = json.loads((path / 'player.json').read_text())
    sent = player['sent']
    missing = [topic for topic in INPUTS if sent.get(topic, 0) <= 0]
    if missing:
        raise ValueError(f'Missing replay inputs in {path}: {", ".join(missing)}')
    if player['end_ns'] <= player['start_ns']:
        raise ValueError(f'Invalid replay window in {path}.')
    for name in ('probe.json', 'proc.csv'):
        if not (path / name).is_file():
            raise ValueError(f'Missing {name} in {path}.')
    return sent


def main():
    """Print the plan or run and report both variants."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--mode', choices=POWER_MODES, required=True)
    parser.add_argument('--python-arg', action='append', default=[])
    parser.add_argument('--cpp-arg', action='append', default=[])
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    out = args.out.resolve()
    try:
        commands = plan(args.run_dir.resolve(), args.mode, args.python_arg, args.cpp_arg)
        env = dict(os.environ, OUT_ROOT=str(out), STACK='car', CAR_STACK_ONLY='',
                   CAP_KHZ='', PLAYER_ARGS='')
        runs = [out / command[1] for command in commands]
        report = [sys.executable, str(HEADROOM / 'report.py'), *(str(run) for run in runs),
                  '--csv', str(out / 'headroom.csv')]
        for command in commands:
            print(shlex.join(['env', f'OUT_ROOT={out}', 'STACK=car', 'CAR_STACK_ONLY=',
                              'CAP_KHZ=', 'PLAYER_ARGS=', *command]), flush=True)
        print(shlex.join(report), flush=True)
        if not args.execute:
            return 0
        power_mode = subprocess.check_output(['nvpmodel', '-q'], text=True)
        if f'NV Power Mode: {POWER_MODES[args.mode]}' not in power_mode.splitlines():
            raise ValueError(f'Set the Orin to {args.mode} before starting this replay.')
        out.mkdir(parents=True)
        counts = []
        for command, run in zip(commands, runs, strict=True):
            subprocess.run(command, env=env, check=True)
            counts.append(check_run(run, args.mode))
        if counts[0] != counts[1]:
            raise ValueError('The Python and C++ runs sent different input counts.')
        with (out / 'headroom.md').open('w') as summary:
            subprocess.run(report, stdout=summary, check=True)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(2, f'{exc}\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
