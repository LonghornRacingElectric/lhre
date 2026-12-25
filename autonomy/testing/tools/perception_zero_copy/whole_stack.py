#!/usr/bin/env python3
"""Plan or run matched Orin replays with the existing car-side stack harness."""

import argparse
import csv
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
STARTED = re.compile(r'^\[INFO\] \[([^\]]+)-\d+\]: process started with pid \[(\d+)\]$')
# headroom.sh stops the launch with an interrupt after the replay.
STOP = 'user interrupted with ctrl-c'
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


def executable_pair(value):
    """Parse the expected standalone executables for one port."""
    names = value.split(',')
    if (len(names) != 2 or names[0] == names[1]
            or any(not re.fullmatch(r'[\w.-]+', name, re.ASCII) for name in names)):
        raise argparse.ArgumentTypeError('Use two distinct executable names: PYTHON,CPP.')
    return tuple(names)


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
    for parameters in variants.values():
        parameters['lidar_ground_model'] = 'band'
    if variants['python'] == variants['cpp']:
        raise ValueError('Select different Python and C++ launch settings.')
    return [
        [str(HEADROOM / 'headroom.sh'), f'{mode}-{label}', str(bag),
         *(f'{name}:={value}' for name, value in parameters.items())]
        for label, parameters in variants.items()
    ]


def died_in_replay(path):
    """
    Tell a node that died during the replay from one that the stop ended.

    A Python node exits with an error code when the interrupt lands in its
    executor, so nearly every Python run records a death after the stop.
    """
    return 'process has died' in (path / 'launch.log').read_text().partition(STOP)[0]


def check_run(path, mode):
    """Reject a failed run or a run with incomplete sensor inputs."""
    machine = (path / 'machine.txt').read_text().splitlines()
    died = any(line.startswith('died: ') for line in machine)
    if 'player_exit=0' not in machine or died and died_in_replay(path):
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


def check_executables(path, expected, excluded):
    """Verify executable names against the sampler and this launch's process IDs."""
    launched = {match[2]: match[1] for line in (path / 'launch.log').read_text().splitlines()
                if (match := STARTED.fullmatch(line))}
    with (path / 'proc.csv').open(newline='') as stream:
        sampled = {name for row in csv.DictReader(stream)
                   if (name := row['name'].partition('[')[0]) == launched.get(row['pid'])}
    missing = expected - sampled
    unexpected = excluded & sampled
    if missing or unexpected:
        raise ValueError(f'Cannot verify implementation in {path}. '
                         f'Missing executables: {sorted(missing)}. '
                         f'Unexpected executables: {sorted(unexpected)}.')


def main():
    """Print the plan or run and report both variants."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--mode', choices=POWER_MODES, required=True)
    parser.add_argument('--python-arg', action='append', default=[])
    parser.add_argument('--cpp-arg', action='append', default=[])
    parser.add_argument('--expect-executable', action='append', type=executable_pair,
                        required=True, metavar='PYTHON,CPP',
                        help='Expected standalone executables. Repeat for each selected port.')
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    out = args.out.resolve()
    try:
        python_exes, cpp_exes = map(set, zip(*args.expect_executable, strict=True))
        if python_exes & cpp_exes:
            raise ValueError('Python and C++ executable names must be distinct.')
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
        for command, run, expected, excluded in zip(
            commands, runs, (python_exes, cpp_exes), (cpp_exes, python_exes), strict=True,
        ):
            subprocess.run(command, env=env, check=True)
            counts.append(check_run(run, args.mode))
            check_executables(run, expected, excluded)
        if counts[0] != counts[1]:
            raise ValueError('The Python and C++ runs sent different input counts.')
        with (out / 'headroom.md').open('w') as summary:
            subprocess.run(report, stdout=summary, check=True)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(2, f'{exc}\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
