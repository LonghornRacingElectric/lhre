"""The ordered route: repeated circles, the timing line, and losing the route."""

import math

from lhr_mission_manager_core import SkidpadLaps
from lhr_skidpad_planner_core import SEGMENTS, SkidpadRoute
from lhr_trackgen.skidpad_geometry import CENTER_SEPARATION, MID_RADIUS, route_points
import numpy as np
import pytest


def _poses(points):
    for a, b in zip(points, points[1:]):
        yield b[0], b[1], math.atan2(b[1] - a[1], b[0] - a[0])


def _route():
    return SkidpadRoute(-17.0, 15.0, max_cte=1.0)


def test_route_walks_every_segment_in_order_and_ends_at_the_exit():
    route = _route()
    points, _ = route_points(-16.5, 15.0, spacing=0.25)
    # Ride 0.3 m outside the line, as a car would.
    labels = []
    for x, y, yaw in _poses(points):
        route.update(x + 0.3 * math.cos(yaw - math.pi / 2), y + 0.3 * math.sin(yaw - math.pi / 2),
                     yaw)
        assert not route.fault, route.fault
        if not labels or labels[-1] != route.label:
            labels.append(route.label)
        assert route.cte == pytest.approx(0.3, abs=0.02)
    assert labels == list(SEGMENTS)
    assert route.laps.complete and route.done


def test_window_is_one_traversal_ahead_never_the_repeated_lap():
    route = _route()
    points, ends = route_points(-17.0, 15.0)
    for x, y, yaw in _poses(points[:400]):
        route.update(x, y, yaw)
    window = route.window(10.0)
    # The window is contiguous and about 10.5 m long, with no jump back to
    # the start of the circle the car is on.
    steps = np.linalg.norm(np.diff(window, axis=0), axis=1)
    assert steps.max() < 0.25
    assert steps.sum() == pytest.approx(10.5, abs=0.3)


def test_the_next_circle_starts_only_at_the_timing_line():
    route = _route()
    points, _ = route_points(-17.0, 15.0)
    poses = list(_poses(points))
    crossing = next(i for i, (x, y, _) in enumerate(poses) if y >= 0.0)
    for pose in poses[:crossing]:
        route.update(*pose)
    assert route.label == 'ENTRY'
    route.update(*poses[crossing])
    assert route.label == 'RIGHT_1'
    # Back at the line after one lap, the second lap begins, not a jump to
    # the exit or the left circle.
    lap = next(i for i, (x, y, _) in enumerate(poses) if i > crossing + 50 and y >= 0.0
               and abs(x) < 0.3)
    for pose in poses[crossing + 1:lap + 1]:
        route.update(*pose)
    assert route.label == 'RIGHT_2' and route.laps.laps == ['right']


def test_leaving_the_route_or_skipping_the_line_faults():
    route = _route()
    route.update(0.0, -16.0, math.pi / 2)
    route.update(1.2, -15.0, math.pi / 2)
    assert 'off the route' in route.fault
    # A car that rides the line past the crossing but misses the gate (it
    # crosses sideways) has not lapped.
    route = _route()
    points, _ = route_points(-17.0, 15.0)
    for x, y, yaw in _poses(points[:90]):
        route.update(x, y, yaw)
    assert route.label == 'RIGHT_1'
    circle = [(CENTER_SEPARATION / 2 - MID_RADIUS * math.cos(a), MID_RADIUS * math.sin(-a))
              for a in np.linspace(0.05, 2 * math.pi + 0.4, 400)]
    for x, y, yaw in _poses(circle):
        route.update(x, y, yaw + 1.2)
    assert route.fault


def test_wrong_lap_order_faults():
    route = _route()
    points, _ = route_points(-17.0, 15.0)
    entry = list(points[:90])
    left = [(-CENTER_SEPARATION / 2 + MID_RADIUS * math.cos(a), MID_RADIUS * math.sin(a))
            for a in np.linspace(0.0, 2 * math.pi, 300)[1:]]
    for x, y, yaw in _poses(entry + left):
        route.update(x, y, yaw)
        if route.fault:
            break
    # Turning left off the line is off the right circle's route first.
    assert route.fault


def test_the_route_counts_laps_with_the_mission_managers_counter():
    # One lap counter, so the planner and the mission manager cannot disagree.
    assert isinstance(_route().laps, SkidpadLaps)
