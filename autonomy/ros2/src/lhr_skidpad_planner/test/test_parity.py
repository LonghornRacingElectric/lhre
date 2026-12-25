"""The skidpad planner's parity adapter on simulated recordings of its inputs."""

import dataclasses
from itertools import groupby
import math
from pathlib import Path
import random

from lhr_cpp import bags, parity
from lhr_skidpad_planner import parity as skidpad_parity
from lhr_skidpad_planner.parity import nose_m, SkidpadAdapter
from lhr_skidpad_planner_core import SEGMENTS
from lhr_trackgen.skidpad_geometry import (
    CENTER_SEPARATION, MID_RADIUS, route_points, skidpad_cones, staging_y)
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import numpy as np
import pytest
from rosgraph_msgs.msg import Clock
from std_msgs.msg import String
from visualization_msgs.msg import Marker, MarkerArray

# Closer than tolerances.yaml, which allows for the rounding in a bag's status.
TOLERANCES = parity.Tolerances(parity.Tolerance(absolute=1e-7))
STEP_NS = 50_000_000
PARAMS = {'color_topic': '/test/colors'}
# What the Python planner gave on these runs before its removal (#382).
GOLDEN = Path(__file__).with_name('parity_golden.json')
# The numbers of vehicle/ on 2026-12-23. They are fixed here, so an edit of
# the vehicle does not change the golden.
VEHICLE = dataclasses.replace(
    load_vehicle(), wheelbase_m=1.5494, wheel_radius_m=0.2045, body_length_m=2.9208,
    body_center_x_m=1.0940)


@pytest.fixture(autouse=True)
def _fixed_vehicle(monkeypatch):
    monkeypatch.setattr(skidpad_parity, 'load_vehicle', lambda: VEHICLE)


def _cones(noisy):
    rng = random.Random(378)
    cones = MarkerArray()
    for kind, points in skidpad_cones().items():
        for x, y in points:
            marker = Marker(ns=f'{kind}_cones', id=len(cones.markers), action=Marker.ADD)
            marker.header.frame_id = 'map'
            if noisy:
                x += rng.uniform(-0.015, 0.015)
                y += rng.uniform(-0.015, 0.015)
            marker.pose.position.x, marker.pose.position.y = x, y
            cones.markers.append(marker)
    return cones


def _odom(pose):
    x, y, yaw = pose
    odom = Odometry()
    odom.header.frame_id = 'map'
    odom.pose.pose.position.x = x
    odom.pose.pose.position.y = y
    odom.pose.pose.orientation.z = math.sin(yaw / 2)
    odom.pose.pose.orientation.w = math.cos(yaw / 2)
    return odom


def _clock(stamp):
    clock = Clock()
    clock.clock.sec, clock.clock.nanosec = divmod(stamp, 1_000_000_000)
    return clock


def _write(bag, staging, poses=(), noisy=False):
    """
    Write a bag of seven cone maps at the staging pose, then odometry through the poses.

    A pose can also be a mission state.
    """
    inputs = SkidpadAdapter(PARAMS).inputs
    cones = _cones(noisy)
    start = 1_000_000_000
    messages = [('/clock', _clock(start), start),
                (inputs['colors'], cones, start + 1)]
    for index in range(7):
        stamp = start + STEP_NS * (index + 1)
        messages.extend([('/clock', _clock(stamp), stamp),
                         (inputs['odom'], _odom(staging), stamp + 1),
                         (inputs['cones'], cones, stamp + 2)])
    for pose in poses:
        stamp += STEP_NS
        messages.append(('/clock', _clock(stamp), stamp))
        messages.append((inputs['mission'], String(data=pose), stamp + 1)
                        if isinstance(pose, str) else (inputs['odom'], _odom(pose), stamp + 1))
    stamp += STEP_NS
    messages.append(('/clock', _clock(stamp), stamp))
    bags.write_messages(bag, messages)
    return bag


def _run(bag, **params):
    """Return a run's outputs and those of its ticks."""
    adapter = SkidpadAdapter({**PARAMS, **params})
    outputs = parity.record(adapter, [bag], sim_time=True).outputs()
    return outputs, [output for output in outputs if 'status' in output]


def _phases(ticks):
    """Return the phases in the order that the planner went through them."""
    return [phase for phase, _ in groupby(tick['status']['phase'] for tick in ticks)]


@pytest.fixture
def staging():
    """Return the odometry pose with the car staged before the timing line."""
    return (0.0, staging_y(nose_m(VEHICLE)), math.pi / 2)


def test_recorded_staging_and_acquisition(tmp_path, staging):
    """Require the recorded layout, path and status from the parked car's messages."""
    outputs, ticks = _run(_write(tmp_path / 'staging', staging))
    assert not parity.check_golden(GOLDEN, 'staging', outputs, TOLERANCES)
    assert _phases(ticks) == ['WAIT', 'ACQUIRE', 'ENTRY']
    assert ticks[-1]['path']


def _drive(tmp_path, staging):
    """Run a drive through all four laps and the exit."""
    points, _ = route_points(staging[1], 15.0, spacing=0.5)
    poses = [(x, y, math.atan2(y - a[1], x - a[0]))
             for a, (x, y) in zip(points, points[1:])]
    return _run(_write(tmp_path / 'drive', staging, poses, noisy=True))


def test_recorded_noisy_drive_visits_every_segment(tmp_path, staging):
    """Require the recorded outputs through all four laps and the exit."""
    outputs, ticks = _drive(tmp_path, staging)
    assert not parity.check_golden(GOLDEN, 'drive', outputs, TOLERANCES)
    assert _phases(ticks) == ['WAIT', 'ACQUIRE', *SEGMENTS, 'DONE']
    assert ticks[-1]['status']['laps'] == ['right', 'right', 'left', 'left']
    assert not ticks[-1]['emergency']


def test_recorded_route_fault_stays_latched(tmp_path, staging):
    """Require the recorded fault, empty path and emergency after the car returns."""
    off_route = (2.0, staging[1] + 0.5, staging[2])
    outputs, ticks = _run(_write(tmp_path / 'fault', staging, [off_route, staging], noisy=True))
    assert not parity.check_golden(GOLDEN, 'fault', outputs, TOLERANCES)
    assert _phases(ticks) == ['WAIT', 'ACQUIRE', 'ENTRY', 'FAULT']
    assert 'off the route' in ticks[-1]['status']['fault']
    assert ticks[-1]['path'] == []
    assert ticks[-1]['emergency']


def test_a_recorded_reset_clears_the_fault(tmp_path, staging):
    """Pass the mission state to the core, which starts again on the step to OFF."""
    off_route = (2.0, staging[1] + 0.5, staging[2])
    _, ticks = _run(_write(
        tmp_path / 'reset', staging, ['DRIVING', off_route, staging, 'EMERGENCY', 'OFF']))
    assert _phases(ticks) == ['WAIT', 'ACQUIRE', 'ENTRY', 'FAULT', 'ACQUIRE']
    assert not ticks[-1]['emergency']


def test_recorded_comparison_detects_drift(tmp_path, staging, monkeypatch):
    """Reject a core whose route window differs from the recorded one."""
    # This run must never become the recorded one.
    monkeypatch.delenv(parity.RECORD_GOLDEN, raising=False)
    outputs, _ = _run(_write(tmp_path / 'drift', staging), route_ahead_m=11.0)
    problems = parity.check_golden(GOLDEN, 'staging', outputs, TOLERANCES)
    assert any(problem[0].startswith('path') for problem in problems), problems


def _draw_wider(by_m):
    """Move each path point on a circle away from the circle's center."""
    def change(paths):
        for path in paths:
            from_center = path - [CENTER_SEPARATION / 2.0, 0.0] * np.sign(path[:, :1])
            radius = np.linalg.norm(from_center, axis=1, keepdims=True)
            path += np.where(abs(radius - MID_RADIUS) < 0.1, from_center * by_m / radius, 0.0)
    return change


def _move_one_point(paths):
    paths[400][20, 1] += 0.001


def _swap_two_ticks(paths):
    # The paths have the same number of points, so that only the sums can show the swap.
    tick = next(i for i in range(400, len(paths)) if len(paths[i]) == len(paths[i + 1]))
    paths[tick], paths[tick + 1] = paths[tick + 1], paths[tick]


@pytest.mark.parametrize('change', [
    _draw_wider(0.5), _draw_wider(0.001), _move_one_point, _swap_two_ticks],
    ids=['0.5 m too wide', '1 mm too wide', 'one point 1 mm off', 'two ticks swapped'])
def test_recorded_comparison_detects_a_wrong_path(tmp_path, staging, monkeypatch, change):
    """Reject a path that is wrong on every circle, or on one tick only."""
    monkeypatch.delenv(parity.RECORD_GOLDEN, raising=False)
    outputs, ticks = _drive(tmp_path, staging)
    paths = [np.array(tick['path'], dtype=float).reshape(-1, 2) for tick in ticks]
    change(paths)
    for tick, path in zip(ticks, paths):
        tick['path'] = path
    problems = parity.check_golden(GOLDEN, 'drive', outputs, TOLERANCES)
    assert [problem[0] for problem in problems] == ['path[*][*].sums']


def test_one_topic_for_cones_and_colors_is_one_input():
    """Feed both handlers from one message, because a bag topic can be only one input."""
    topic = '/lhr/perception/cones_fused'
    adapter = SkidpadAdapter({'cone_topic': topic, 'color_topic': topic})
    assert adapter.inputs == {'odom': '/lhr/vehicle/odom', 'cones_colors': topic,
                              'mission': '/lhr/mission/status'}
    cones, (colored, colors) = adapter.decode('cones_colors', _cones(noisy=False))
    geometry = skidpad_cones()
    assert len(cones) == sum(map(len, geometry.values()))
    assert len(colored) == len(colors) == len(geometry['blue']) + len(geometry['yellow'])
    assert colors.count(0) == len(geometry['blue'])
