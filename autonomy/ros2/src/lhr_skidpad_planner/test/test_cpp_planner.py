"""Exercise the Python planner scenarios through the C++ binding."""

from itertools import pairwise
import json
import math

from lhr_skidpad_planner_core import SkidpadCore
from lhr_trackgen.skidpad_geometry import from_layout, route_points, skidpad_cones, staging_y
import numpy as np
import pytest

LAYOUT = (30.0, -12.0, 0.6)
NOSE = 1.8747
START_Y = staging_y(NOSE)
ACQUISITION_FRAMES = 5


def _points(kinds, shift=0.0):
    """Return the selected skidpad cones in the map frame."""
    geometry = skidpad_cones()
    return np.asarray([from_layout(x + shift, y, LAYOUT)
                       for kind in kinds for x, y in geometry[kind]])


def _odom(core, x, y, yaw, now=0.0):
    """Pass one layout-frame pose to the planner in map coordinates."""
    core.odom((*from_layout(x, y, LAYOUT), yaw + LAYOUT[2]), now)


def _tick(core, now=0.0):
    """Return the path, emergency flag, and decoded planner status."""
    path, emergency, status = core.tick(now)
    return path, emergency, json.loads(status)


@pytest.fixture
def staged():
    """Return the staged C++ planner and the known skidpad cone map."""
    core = SkidpadCore({'nose_m': NOSE})
    _odom(core, 0.0, START_Y, math.pi / 2)
    return core, _points(skidpad_cones())


def _acquire(core, points):
    """Feed enough cone maps for the default fit to become steady."""
    for _ in range(ACQUISITION_FRAMES):
        layout = core.cones(points)
        _tick(core)
    return layout


def test_path_waits_for_a_steady_fit(staged):
    """Publish a path from staging when the first fit becomes steady."""
    core, points = staged
    for _ in range(ACQUISITION_FRAMES - 1):
        assert core.cones(points) is None
        assert _tick(core)[0] == []
    assert core.cones(points) == pytest.approx(LAYOUT, abs=1e-6)
    path, emergency, status = _tick(core)
    assert len(path) > 40
    assert math.dist(path[0], from_layout(0.0, START_Y, LAYOUT)) < 0.6
    assert not emergency
    assert status['phase'] == 'ENTRY'


def test_camera_disagreement_prevents_acquisition(staged):
    """Wait when camera colors disagree with the fit."""
    core, points = staged
    colored = _points(('blue', 'yellow'))
    core.colors(colored, [1] * 30 + [0] * 30)
    for _ in range(2):
        assert _acquire(core, points) is None
    assert _tick(core)[2]['phase'] == 'ACQUIRE'
    core.colors(colored, [0] * 30 + [1] * 30)
    assert _acquire(core, points) == pytest.approx(LAYOUT, abs=1e-6)
    assert _tick(core)[2]['colors_disagree'] == 0


def test_path_follows_each_segment_to_the_exit(staged):
    """Retain the final route window so the controller can stop."""
    core, cones = staged
    assert _acquire(core, cones) is not None
    points, _ = route_points(START_Y, 15.0, spacing=0.4)
    phases = ['ENTRY']
    for i, (a, b) in enumerate(pairwise(points), start=1):
        stamp = i * 0.05
        _odom(core, *b, math.atan2(b[1] - a[1], b[0] - a[0]), stamp)
        path, emergency, status = _tick(core, stamp)
        assert not emergency, status
        if phases[-1] != status['phase']:
            phases.append(status['phase'])
    assert phases == ['ENTRY', 'RIGHT_1', 'RIGHT_2', 'LEFT_1', 'LEFT_2', 'EXIT', 'DONE']
    assert status['laps'] == ['right', 'right', 'left', 'left']
    assert path


def test_off_route_fault_latches_the_emergency(staged):
    """Publish an emergency and withhold the path on successive ticks."""
    core, points = staged
    assert _acquire(core, points) is not None
    _odom(core, 2.0, START_Y + 0.5, math.pi / 2)
    for stamp in (0.0, 0.05):
        path, emergency, status = _tick(core, stamp)
        assert not path and emergency
        assert 'off the route' in status['fault']


def test_stale_odometry_withholds_path(staged):
    """Wait for fresh odometry without reporting a fault."""
    core, points = staged
    assert _acquire(core, points) is not None
    assert _tick(core, 0.5)[0]
    path, emergency, status = _tick(core, 0.55)
    assert not path and not emergency
    assert status['phase'] == 'ENTRY'
    assert 'fault' not in status


def test_refit_accepts_small_moves_only(staged):
    """Apply the refit gain to a small move and reject a larger move."""
    core, points = staged
    before = _acquire(core, points)
    after = core.cones(_points(skidpad_cones(), shift=0.1))
    assert math.dist(before[:2], after[:2]) == pytest.approx(0.03, abs=0.005)
    assert _tick(core)[2]['refits'] == 1
    assert core.cones(_points(skidpad_cones(), shift=1.0)) is None
    assert _tick(core)[2]['refits'] == 1


@pytest.mark.parametrize('limits', [
    {'refit_gain': 1.5}, {'max_cte_m': 0.0}, {'fit_min_cones_per_circle': 2},
])
def test_invalid_limits_prevent_start(limits):
    """Reject limits that the Python planner refuses."""
    with pytest.raises(ValueError):
        SkidpadCore(limits)
