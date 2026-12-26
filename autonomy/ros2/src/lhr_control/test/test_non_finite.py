"""
A NaN or an infinity in the pose, the path or the speed state gives no command (#554).

Before the fix, the min() and max() clamps turned the NaN steering angle of
a NaN pose into full left lock at v_min.
"""

import math

from lhr_control_core import PursuitConfig, PursuitCore
from lhr_vehicle import load_vehicle
import pytest

NAN = math.nan
INF = math.inf
# A 30 m straight along +x. The car is on it at x = 2 m and faces +x.
STRAIGHT = [(float(x), 0.0) for x in range(31)]
GOOD_POSE = (2.0, 0.0, 0.0, 0.0, 0.0, 1.0)
BAD_POSES = {
    'nan': (NAN, NAN, 0.0, 0.0, 0.0, 1.0),
    'nan_x_only': (NAN, 0.0, 0.0, 0.0, 0.0, 1.0),
    'inf_y': (2.0, INF, 0.0, 0.0, 0.0, 1.0),
    'minus_inf_x': (-INF, 0.0, 0.0, 0.0, 0.0, 1.0),
    'nan_quaternion': (2.0, 0.0, 0.0, 0.0, NAN, 1.0),
    # atan2(inf, -inf) is finite, so a check of the yaw alone misses this one.
    'inf_quaternion': (2.0, 0.0, 0.0, 0.0, INF, 1.0),
    # The measured speed.
    'nan_speed': (*GOOD_POSE, NAN),
    'inf_speed': (*GOOD_POSE, INF),
    'minus_inf_speed': (*GOOD_POSE, -INF),
}
BAD_POINTS = {
    'nan': (NAN, NAN),
    'nan_x_only': (NAN, 0.0),
    'inf_y': (6.0, INF),
    'minus_inf_x': (-INF, 0.0),
}
PATHS = {'closed': {}, 'open': {'closed_path': False}}


def on_straight(**overrides):
    """Return a core on the car's geometry, with the car on the straight."""
    vehicle = load_vehicle()
    core = PursuitCore(PursuitConfig(**{
        'max_steer': vehicle.max_steer_rad, 'wheelbase': vehicle.wheelbase_m, **overrides}))
    core.centerline(STRAIGHT, 0)
    core.odom(*GOOD_POSE)
    return core


def drive(command):
    return command.speed, command.steering_angle


def target(command):
    return command.target.x, command.target.y, command.target.curvature


@pytest.mark.parametrize('braking', [False, True], ids=['driving', 'braking'])
@pytest.mark.parametrize('settings', PATHS.values(), ids=PATHS.keys())
@pytest.mark.parametrize('pose', BAD_POSES.values(), ids=BAD_POSES.keys())
def test_a_non_finite_pose_sends_no_command(pose, settings, braking):
    core = on_straight(**settings)
    core.mission_complete(braking)
    assert core.tick(0) is not None
    core.odom(*pose)
    assert core.tick(0) is None
    assert core.non_finite_input == 'odom'


@pytest.mark.parametrize('settings', PATHS.values(), ids=PATHS.keys())
@pytest.mark.parametrize('index', [0, 6, 30], ids=['first', 'goal', 'last'])
@pytest.mark.parametrize('point', BAD_POINTS.values(), ids=BAD_POINTS.keys())
def test_a_non_finite_path_point_sends_no_command(point, index, settings):
    core = on_straight(**settings)
    path = list(STRAIGHT)
    path[index] = point
    core.centerline(path, 0)
    assert core.tick(0) is None
    assert core.non_finite_input == 'centerline'


@pytest.mark.parametrize('speed', [NAN, INF, -INF])
def test_a_non_finite_previous_speed_sends_no_command(speed):
    core = on_straight()
    core.previous_speed = speed
    assert core.tick(0) is None
    assert core.non_finite_input == 'previous_speed'


@pytest.mark.parametrize('settings', PATHS.values(), ids=PATHS.keys())
def test_finite_inputs_give_the_command_again(settings):
    """A refused tick changes nothing, so the next finite tick is as if it never came."""
    want = on_straight(**settings).tick(0)
    core = on_straight(**settings)
    core.odom(*BAD_POSES['nan'])
    assert core.tick(0) is None
    core.odom(*GOOD_POSE)
    path = list(STRAIGHT)
    path[6] = BAD_POINTS['nan_x_only']
    core.centerline(path, 0)
    assert core.tick(0) is None
    assert core.non_finite_input == 'centerline'
    core.centerline(STRAIGHT, 0)
    got = core.tick(0)
    assert core.non_finite_input == ''
    assert drive(got) == drive(want)
    assert target(got) == target(want)
    assert core.previous_speed == want.speed


def test_the_mission_gate_still_stops_the_car():
    """The gate's stop reads no pose, so a bad pose does not hide it."""
    core = on_straight(wait_for_mission=True)
    core.odom(*BAD_POSES['nan'])
    stop = core.tick(0)
    assert drive(stop) == (0.0, 0.0)
    assert stop.target is None
    assert core.non_finite_input == ''
    core.mission_status('DRIVING')
    # The stop of the first 3 s in DRIVING reads no pose either.
    assert drive(core.tick(-3_000_000_000)) == (0.0, 0.0)
    assert core.tick(0) is None
    assert core.non_finite_input == 'odom'


def test_a_stale_open_path_still_stops_the_car():
    core = on_straight(closed_path=False, path_timeout_sec=1.0)
    core.odom(*BAD_POSES['nan'])
    stop = core.tick(2_000_000_000)
    assert drive(stop) == (0.0, 0.0)
    assert core.non_finite_input == ''
