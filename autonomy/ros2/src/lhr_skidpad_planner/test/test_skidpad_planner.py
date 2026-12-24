"""The skidpad planner core: acquire from staging, follow the route, escalate faults."""

from itertools import pairwise
import json
import math

from lhr_skidpad_planner.defaults import PLANNER_DEFAULTS
from lhr_skidpad_planner.parity import nose_m
from lhr_skidpad_planner_core import SkidpadCore
from lhr_trackgen.skidpad_geometry import (
    from_layout, route_points, skidpad_cones, staging_y)
from lhr_vehicle import load_vehicle
import numpy as np
import pytest

LAYOUT = (30.0, -12.0, 0.6)
# Staged where the world stages Orion, from autonomy.yml's body box.
NOSE = nose_m(load_vehicle())
START_Y = staging_y(NOSE)


def _cones(shift=0.0, kinds=None):
    """Return the cones of these kinds, or of every kind, in the map frame."""
    geometry = skidpad_cones()
    return np.array([from_layout(x + shift, y, LAYOUT)
                     for kind in kinds or geometry for x, y in geometry[kind]])


def _odom(core, x, y, yaw, now=0.0):
    """Pass one layout-frame pose to the core in map coordinates."""
    core.odom((*from_layout(x, y, LAYOUT), yaw + LAYOUT[2]), now)


def _tick(core, now=0.0):
    """Return the path, the emergency flag and the decoded status."""
    path, emergency, status = core.tick(now)
    return path, emergency, json.loads(status)


@pytest.fixture
def staged():
    """Return a core whose car is parked at the staging spot."""
    core = SkidpadCore({'nose_m': NOSE})
    _odom(core, 0.0, START_Y, math.pi / 2)
    return core


def _acquire(core, frames=PLANNER_DEFAULTS['fit_stable_frames']):
    """Feed cone maps, by default enough for a steady fit, and return the last layout."""
    for _ in range(frames):
        layout = core.cones(_cones())
        _tick(core)
    return layout


def test_no_path_until_the_fit_is_steady_then_the_route_from_staging(staged):
    for _ in range(PLANNER_DEFAULTS['fit_stable_frames'] - 1):
        assert staged.cones(_cones()) is None
        assert _tick(staged)[0] == []  # the mission manager stays OFF
    assert staged.cones(_cones()) == pytest.approx(LAYOUT, abs=1e-6)
    path, emergency, status = _tick(staged)
    # The path starts at the parked car and runs up the entry lane.
    assert math.dist(path[0], from_layout(0.0, START_Y, LAYOUT)) < 0.6
    assert len(path) > 40 and not emergency
    assert status['phase'] == 'ENTRY'


def test_contradicting_camera_colors_stop_acquisition(staged):
    colored = _cones(kinds=('blue', 'yellow'))
    staged.colors(colored, [1] * 30 + [0] * 30)
    assert _acquire(staged, 2 * PLANNER_DEFAULTS['fit_stable_frames']) is None
    assert _tick(staged)[2]['phase'] == 'ACQUIRE'
    staged.colors(colored, [0] * 30 + [1] * 30)
    assert _acquire(staged) == pytest.approx(LAYOUT, abs=1e-6)
    status = _tick(staged)[2]
    assert status['phase'] == 'ENTRY' and status['colors_disagree'] == 0


def test_the_path_follows_the_car_round_the_route(staged):
    assert _acquire(staged) is not None
    points, _ = route_points(START_Y, PLANNER_DEFAULTS['exit_distance_m'], spacing=0.4)
    phases = ['ENTRY']
    for i, (a, b) in enumerate(pairwise(points), start=1):
        now = i * 0.05
        _odom(staged, *b, math.atan2(b[1] - a[1], b[0] - a[0]), now)
        path, emergency, status = _tick(staged, now)
        assert not emergency and 'fault' not in status, status
        if phases[-1] != status['phase']:
            phases.append(status['phase'])
    assert phases == ['ENTRY', 'RIGHT_1', 'RIGHT_2', 'LEFT_1', 'LEFT_2', 'EXIT', 'DONE']
    assert status['laps'] == ['right', 'right', 'left', 'left']
    assert path  # still there, so pursuit stops at its end


def test_a_fault_escalates_as_an_emergency_every_tick(staged):
    assert _acquire(staged) is not None
    _odom(staged, 2.0, START_Y + 0.5, math.pi / 2)
    for now in (0.0, 0.05):
        path, emergency, status = _tick(staged, now)
        assert path == [] and emergency
        assert 'off the route' in status['fault']


def test_stale_odometry_withholds_the_path_without_a_fault(staged):
    assert _acquire(staged) is not None
    timeout = PLANNER_DEFAULTS['odom_timeout_s']
    assert _tick(staged, timeout)[0]
    for now in (timeout + 0.05, timeout + 0.5):
        path, emergency, status = _tick(staged, now)
        assert path == [] and not emergency
        assert status['phase'] == 'ENTRY' and 'fault' not in status


def test_refits_move_the_layout_in_small_steps(staged):
    before = _acquire(staged)
    after = staged.cones(_cones(shift=0.1))
    assert _tick(staged)[2]['refits'] == 1
    assert math.dist(before[:2], after[:2]) == pytest.approx(
        PLANNER_DEFAULTS['refit_gain'] * 0.1, abs=0.005)
    # A jump bigger than a refit step is not followed.
    assert staged.cones(_cones(shift=1.0)) is None
    assert _tick(staged)[2]['refits'] == 1


@pytest.mark.parametrize('limits', [{'refit_gain': 1.5}, {'max_cte_m': 0.0},
                                    {'fit_min_cones_per_circle': 2}])
def test_bad_limits_refuse_to_start(limits):
    with pytest.raises(ValueError):
        SkidpadCore(limits)
