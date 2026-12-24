"""
The C++ lap counter against lhr_trackgen's, pose by pose.

The mission manager and the skidpad planner link the C++ SkidpadLaps and
to_layout, while lhr_trackgen keeps the Python ones that define the course.
Both must count the same laps from the same poses, exactly, or the mission
completes on a different crossing from the route that lhr_trackgen draws.
"""

import math
import random

from lhr_mission_manager_core import SkidpadLaps as CppLaps, to_layout as cpp_to_layout
from lhr_trackgen.skidpad_geometry import (
    LANE_HALF_WIDTH, route_points, SkidpadLaps, to_layout)
import pytest


def _state(laps):
    return (laps.started, list(laps.laps), laps.failed, laps.complete)


def _feed_both(poses, **limits):
    python, cpp = SkidpadLaps(**limits), CppLaps(**limits)
    for i, pose in enumerate(poses):
        assert cpp.update(*pose) == python.update(*pose), f'pose {i}: {pose}'
        assert _state(cpp) == _state(python), f'pose {i}: {pose}'
    return python


def _headed(points):
    return [(b[0], b[1], math.atan2(b[1] - a[1], b[0] - a[0]))
            for a, b in zip(points, points[1:])]


def test_the_rules_route_counts_the_same():
    points, _ = route_points(-16.0, 12.0)
    assert _feed_both(_headed(points)).complete


def test_a_wrong_order_fails_the_same():
    entry = [(0.0, y) for y in (-3.0, -1.0, -0.1)]

    def circle(sign):
        return [(sign * (9.125 - 9.125 * math.cos(2 * math.pi * i / 300)),
                 9.125 * math.sin(2 * math.pi * i / 300)) for i in range(1, 301)]
    python = _feed_both(_headed(entry + circle(1) + circle(-1) + circle(1) + [(0.0, 1.0)]))
    assert python.failed


@pytest.mark.parametrize('seed', range(5))
def test_a_wandering_car_counts_the_same(seed):
    # Laps driven noisily, both ways, with jitter on the line and reversing.
    rng = random.Random(seed)
    poses = []
    for side in rng.choices(['right', 'left'], k=8):
        sign = 1 if side == 'right' else -1
        steps = rng.randint(60, 200)
        for i in range(steps + 1):
            a = 2 * math.pi * i / steps + rng.gauss(0.0, 0.02)
            r = 9.125 + rng.gauss(0.0, 0.8)
            poses.append((sign * (9.125 - r * math.cos(a)), r * math.sin(a),
                          math.pi / 2 - sign * a + rng.gauss(0.0, 0.3)))
        for _ in range(rng.randint(0, 6)):
            poses.append((rng.gauss(0.0, 1.0), rng.gauss(0.0, 0.3), rng.gauss(math.pi / 2, 1.0)))
    _feed_both(poses)


@pytest.mark.parametrize('seed', range(5))
def test_non_finite_poses_count_the_same(seed):
    # The rules route with NaN and infinite fields mixed in: both skip them.
    rng = random.Random(seed)
    points, _ = route_points(-16.0, 12.0)
    poses = []
    for pose in _headed(points):
        poses.append(pose)
        if rng.random() < 0.3:
            bad = list(pose)
            for field in rng.sample(range(3), rng.randint(1, 3)):
                bad[field] = rng.choice([math.nan, math.inf, -math.inf])
            poses.append(tuple(bad))
    assert _feed_both(poses).complete


def test_the_limits_are_passed_through():
    narrow = {'gate_half_width': 0.5, 'max_heading_error': 0.2}
    poses = [(0.4, -1.0, math.pi / 2), (0.4, 1.0, math.pi / 2),
             (0.0, -1.0, math.pi / 2 + 0.3), (0.0, 1.0, math.pi / 2 + 0.3)]
    assert _feed_both(poses, **narrow).started
    assert CppLaps().gate_half_width == LANE_HALF_WIDTH
    assert CppLaps().max_heading_error == math.pi / 3.0


@pytest.mark.parametrize('layout', [(0.0, 0.0, 0.0), (12.0, -40.0, 2.2), (-5.0, 7.0, -2.9)])
def test_to_layout_is_exact(layout):
    rng = random.Random(7)
    for _ in range(200):
        pose = (rng.uniform(-100, 100), rng.uniform(-100, 100), rng.uniform(-10, 10))
        assert cpp_to_layout(*pose, layout) == to_layout(*pose, layout)
