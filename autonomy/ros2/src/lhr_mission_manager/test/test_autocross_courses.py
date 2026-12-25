"""
The autocross finish on every generated course, from many start places.

test_autocross_lap.cpp has the limits of the finish on courses drawn for each
limit. This test asks the other question: does any course that the sim can
drive end a lap early, or never? Each course is driven both ways and from many
places, because the start may be anywhere on a course that people set out.
"""

import math

from lhr_mission_manager_core import MissionConfig, MissionCore
from lhr_trackgen.extreme_autocross import generate_extreme_track, SCENARIOS
from lhr_trackgen.publish_cones import generate_autocross_track
from lhr_trackgen.rules_autocross import generate_rules_autocross_track
import pytest

STEP_M = 0.5
SPEED_MPS = 5.0
# base_link goes 6 m until the front wheels are on the line that they were
# staged behind (DD.4.4.3), and then at least 4 m more until the car stands.
EARLIEST_M = 6.0 - 4.0
# 30 m to stop in after the line, and 16 m to stop from 8 m/s at 2 m/s^2.
LATEST_M = 6.0 + 30.0 - 16.0
STRAIGHT_M = 12.0  # what a start needs ahead of it
START_EVERY_M = 10.0

COURSES = {
    **{f'autocross_seed{seed}': (generate_autocross_track, {'seed': seed})
       for seed in range(1, 6)},
    **{f'rules_autocross_seed{seed}': (generate_rules_autocross_track, {'seed': seed})
       for seed in range(1, 6)},
    **{name: (generate_extreme_track, {'name': name}) for name in SCENARIOS},
}


def _wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


def _headings(center):
    """Return the lap as (x, y, yaw) every STEP_M, each heading for the next."""
    points = []
    for a, b in zip(center, center[1:] + center[:1]):
        steps = max(1, round(math.dist(a, b) / STEP_M))
        points += [(a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps)
                   for i in range(steps)]
    return [(*a, math.atan2(b[1] - a[1], b[0] - a[0]))
            for a, b in zip(points, points[1:] + points[:1])]


def _starts(lap):
    """Yield the places with a straight ahead that a start needs."""
    ahead = round(STRAIGHT_M / STEP_M)
    for i in range(0, len(lap), round(START_EVERY_M / STEP_M)):
        turned = [abs(_wrap(lap[(i + k) % len(lap)][2] - lap[i][2])) for k in range(ahead)]
        if max(turned) < math.radians(15.0):
            yield i


def _finish(lap, start, bias):
    """
    Drive from start and return how far past the end of the lap the run ends.

    The core gets what dead reckoning with this gyro bias (rad/s) makes of
    the lap, as the EKF would. None is a run with no end in two laps.
    """
    core = MissionCore(MissionConfig(auto_go=True, ready_hold_sec=0.0))
    core.on_centerline(1)
    core.tick(0)
    core.tick(0)
    x, y, yaw = lap[start]
    driven, last = 0.0, lap[start]
    length = sum(math.dist(a[:2], b[:2]) for a, b in zip(lap, lap[1:] + lap[:1]))
    for i in range(2 * len(lap)):
        here = lap[(start + i) % len(lap)]
        step = math.dist(here[:2], last[:2])
        # Each step was driven at the last heading.
        x, y = x + step * math.cos(yaw), y + step * math.sin(yaw)
        yaw += _wrap(here[2] - last[2]) + bias * step / SPEED_MPS
        driven, last = driven + step, here
        core.on_odom(x, y, 0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2), SPEED_MPS, 0.0)
        if core.tick(0).complete:
            return driven - length
    return None


@pytest.mark.parametrize('backwards', [False, True], ids=['forwards', 'backwards'])
@pytest.mark.parametrize('course', sorted(COURSES))
def test_every_course_ends_after_one_lap(course, backwards):
    generate, arguments = COURSES[course]
    left, right = generate(**arguments)
    center = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(left, right)]
    lap = _headings(center[::-1] if backwards else center)
    starts = list(_starts(lap))
    assert starts
    # 1 mrad/s is about 0.06 deg/s: what is left after a bias taken out at
    # standstill, with room to spare.
    for bias in (0.0, 0.001, -0.001):
        for start in starts:
            past = _finish(lap, start, bias)
            assert past is not None and EARLIEST_M <= past <= LATEST_M, (
                f'start at {start * STEP_M} m, bias {bias}: ended {past} m past the lap')
