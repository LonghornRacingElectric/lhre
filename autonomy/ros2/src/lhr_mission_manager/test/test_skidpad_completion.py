"""Skidpad: the manager counts 2 right then 2 left laps, completes on the line, then stops."""

import math

from lhr_mission_manager_core import (
    MissionConfig, MissionCore, STATE_DRIVING, STATE_EMERGENCY, STATE_FINISHED, STATE_OFF)
from lhr_trackgen.skidpad_geometry import (
    CENTER_SEPARATION, from_layout, MID_RADIUS, SkidpadLaps, to_layout)
import pytest

LAYOUT = (12.0, -40.0, 2.2)


def _mission():
    return MissionCore(MissionConfig(mission='skidpad', auto_go=True, ready_hold_sec=0.0))


def _layout(core, layout=LAYOUT):
    core.on_layout(layout[0], layout[1], 0.0, 0.0,
                   math.sin(layout[2] / 2), math.cos(layout[2] / 2))


def _odom(core, x, y, yaw, speed=5.0, route=None):
    """Report a layout-frame pose, as the EKF would in the map frame."""
    mx, my = from_layout(x, y, LAYOUT)
    heading = yaw + LAYOUT[2]
    if route is not None:
        # The planner's route counts the same pose with SkidpadLaps.
        route.update(*to_layout(mx, my, heading, LAYOUT))
    return core.on_odom(mx, my, 0.0, 0.0, math.sin(heading / 2), math.cos(heading / 2),
                        speed, 0.0)


def _drive(core):
    core.on_centerline(1)
    core.tick(0)
    core.tick(0)
    assert core.state == STATE_DRIVING


def _entry(core, route=None):
    for y in (-3.0, -1.0, -0.1, 0.1, 1.0):
        _odom(core, 0.0, y, math.pi / 2, route=route)
        core.tick(0)


def _lap(core, side, first=1, last=120, speed=5.0, route=None):
    """One circle from the line back over it, or steps first to last of it, ticking as it goes."""
    sign = 1 if side == 'right' else -1
    for i in range(first, last + 1):
        a = 2 * math.pi * i / 120 + 0.02
        x = sign * (CENTER_SEPARATION / 2 - MID_RADIUS * math.cos(a))
        y = MID_RADIUS * math.sin(a)
        heading = math.pi / 2 - sign * a
        _odom(core, x, y, heading, speed, route)
        core.tick(0)


def test_completes_on_the_crossing_that_ends_the_fourth_lap():
    mission = _mission()
    _layout(mission)
    _drive(mission)
    _entry(mission)
    for lap, side in enumerate(('right', 'right', 'left', 'left'), 1):
        assert not mission.complete, f'complete before lap {lap}'
        _lap(mission, side)
    assert mission.complete
    assert mission.state == STATE_DRIVING  # still moving: brake, then FINISHED
    _odom(mission, 0.0, 3.0, math.pi / 2, speed=0.2)
    mission.tick(0)
    assert mission.state == STATE_FINISHED


def test_non_finite_odometry_during_the_laps_changes_no_lap():
    """A bad pose in every lap, a NaN yaw in a right one: the count holds (#406)."""
    mission = _mission()
    _layout(mission)
    _drive(mission)
    _entry(mission)
    nan, inf = math.nan, math.inf
    bad = ((0.0, 0.0, 0.0, 0.0, nan, 1.0), (nan, 0.0, 0.0, 0.0, 0.0, 1.0),
           (0.0, inf, 0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0, 0.0, inf, 1.0))
    for side, sample in zip(('right', 'right', 'left', 'left'), bad):
        assert not mission.complete
        _lap(mission, side, last=60)
        for _ in range(10):
            assert list(mission.on_odom(*sample, 5.0, 0.0)) == []
            mission.tick(0)
        _lap(mission, side, first=61)
    assert list(mission.skidpad_laps.laps) == ['right', 'right', 'left', 'left']
    assert mission.complete and not mission.skidpad_laps.failed


def test_wrong_order_never_completes():
    mission = _mission()
    _layout(mission)
    _drive(mission)
    _entry(mission)
    for side in ('right', 'left', 'right', 'left', 'left', 'left'):
        _lap(mission, side)
    assert mission.skidpad_laps.failed and not mission.complete
    _odom(mission, 0.0, 3.0, math.pi / 2, speed=0.0)
    mission.tick(0)
    assert mission.state == STATE_DRIVING


def test_no_count_without_a_layout_or_before_driving():
    mission = _mission()
    # Laps driven before the planner has a layout, or before DRIVING, count for nothing.
    _entry(mission)
    _lap(mission, 'right')
    assert not mission.skidpad_laps.started
    _layout(mission)
    _entry(mission)
    assert not mission.skidpad_laps.started
    _drive(mission)
    _entry(mission)
    assert mission.skidpad_laps.started and list(mission.skidpad_laps.laps) == []


def test_an_autocross_lap_does_not_finish_skidpad():
    mission = _mission()
    _layout(mission)
    _drive(mission)
    for i in range(356):  # one lap of a 15 m circle
        a = 0.02 * i
        mission.on_odom(15.0 * math.sin(a), 15.0 * (1.0 - math.cos(a)),
                        0.0, 0.0, math.sin(a / 2), math.cos(a / 2), 5.0, 0.0)
    mission.tick(0)
    assert not mission.autocross_lap.started
    assert not mission.complete


def test_reset_after_an_emergency_keeps_the_count():
    mission = _mission()
    # The planner keeps its place on the route across a reset, so the count does too.
    _layout(mission)
    _drive(mission)
    _entry(mission)
    _lap(mission, 'right')
    assert list(mission.skidpad_laps.laps) == ['right']
    mission.on_emergency(True)
    mission.tick(0)
    assert mission.state == STATE_EMERGENCY
    mission.on_reset(True)
    mission.tick(0)
    assert mission.state == STATE_OFF
    assert list(mission.skidpad_laps.laps) == ['right'] and mission.skidpad_laps.started


def test_a_trip_and_reset_mid_sequence_finishes_with_the_planner_route():
    mission = _mission()
    # The planner's route counts every pose with SkidpadLaps; stand one in for it.
    route = SkidpadLaps()
    _layout(mission)
    _drive(mission)
    _entry(mission, route)
    _lap(mission, 'right', route=route)
    _lap(mission, 'right', last=50, route=route)
    # Safety trips half way round the second right lap; the car brakes on round.
    mission.on_emergency(True)
    mission.tick(0)
    assert mission.state == STATE_EMERGENCY
    _lap(mission, 'right', first=51, last=60, speed=1.0, route=route)
    _lap(mission, 'right', first=60, last=60, speed=0.0, route=route)
    mission.on_reset(True)
    mission.tick(0)
    assert mission.state == STATE_OFF
    _drive(mission)
    # The car drives on along the route from where it stopped.
    _lap(mission, 'right', first=61, route=route)
    assert list(mission.skidpad_laps.laps) == route.laps == ['right', 'right']
    for side in ('left', 'left'):
        assert not mission.complete
        _lap(mission, side, route=route)
    assert route.complete and mission.complete
    _odom(mission, 0.0, 3.0, math.pi / 2, speed=0.2)
    mission.tick(0)
    assert mission.state == STATE_FINISHED


def test_skidpad_notes_name_the_start_each_lap_and_a_failure():
    mission = _mission()
    _layout(mission)
    _drive(mission)
    notes = []
    for y in (-1.0, 1.0):
        notes += _odom(mission, 0.0, y, math.pi / 2)
    for side in ('right', 'left'):
        sign = 1 if side == 'right' else -1
        for i in range(1, 121):
            a = 2 * math.pi * i / 120 + 0.02
            notes += _odom(mission, sign * (CENTER_SEPARATION / 2 - MID_RADIUS * math.cos(a)),
                           MID_RADIUS * math.sin(a), math.pi / 2 - sign * a)
    assert [(n.level, n.text) for n in notes] == [
        ('info', 'Skidpad: crossed the timing line, laps start'),
        ('info', 'Skidpad: lap 1 done, right'),
        ('info', 'Skidpad: lap 2 done, left'),
        ('error', 'Skidpad: lap 2 went left, the sequence needs right; this run cannot complete'),
    ]


def test_only_skidpad_counts():
    # The same crossing under autocross leaves the counter untouched.
    mm = MissionCore(MissionConfig(mission='autocross', auto_go=True, ready_hold_sec=0.0))
    mm.on_layout(0.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    _drive(mm)
    q = (0.0, 0.0, math.sin(math.pi / 4), math.cos(math.pi / 4))
    assert list(mm.on_odom(0.0, -1.0, *q, 5.0, 0.0)) == []
    assert list(mm.on_odom(0.0, 1.0, *q, 5.0, 0.0)) == []
    assert not mm.skidpad_laps.started


def test_layout_reads_the_quaternion_yaw():
    mission = _mission()
    _layout(mission)
    x, y, yaw = mission.skidpad_layout
    assert (x, y) == (LAYOUT[0], LAYOUT[1])
    assert yaw == pytest.approx(LAYOUT[2], abs=1e-12)
