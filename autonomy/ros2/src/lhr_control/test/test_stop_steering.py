"""
Every stop holds the last commanded steering angle (#606).

Before the fix a stop set the wheels straight. In a corner the car then ran
over the outside cones while it still rolled.
"""

import math

from lhr_control_core import PursuitConfig, PursuitCore
from lhr_vehicle import load_vehicle
import pytest

RADIUS_M = 8.0
CONTROL_HZ = 20.0
MAX_ACCEL = 2.0


def corner(side):
    """Return a path from the origin that turns left (side 1) or right (side -1)."""
    return [(RADIUS_M * math.sin(a / 10.0), side * RADIUS_M * (1.0 - math.cos(a / 10.0)))
            for a in range(13)]


def start_driving(core):
    """Send DRIVING, and stand still for the first 3 s of it. They end at time 0."""
    core.mission_status('DRIVING')
    core.tick(-3_000_000_000)


def in_corner(side, **overrides):
    """Return a core that is DRIVING at the start of a corner, on an open path."""
    vehicle = load_vehicle()
    core = PursuitCore(PursuitConfig(**{
        'max_steer': vehicle.max_steer_rad, 'wheelbase': vehicle.wheelbase_m,
        'closed_path': False, 'control_hz': CONTROL_HZ, 'max_accel': MAX_ACCEL, **overrides}))
    start_driving(core)
    core.centerline(corner(side), 0)
    core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    return core


def fields(command):
    target = command.target
    return (command.speed, command.steering_angle, target.x, target.y, target.curvature)


CAUSES = {
    'off': lambda core: core.mission_status('OFF'),
    'ready': lambda core: core.mission_status('READY'),
    'finished': lambda core: core.mission_status('FINISHED'),
    'emergency': lambda core: core.mission_status('EMERGENCY'),
    'empty_path': lambda core: core.centerline([], 0),
    'old_path': lambda core: core.centerline(corner(1), -2_000_000_000),
    # The car faces away from the path.
    'no_point_ahead': lambda core: core.odom(0.0, 0.0, 0.0, 0.0, 1.0, 0.0),
}


@pytest.mark.parametrize('side', [1, -1], ids=['left', 'right'])
@pytest.mark.parametrize('cause', CAUSES.values(), ids=CAUSES.keys())
def test_every_stop_in_a_corner_holds_the_last_angle(cause, side):
    core = in_corner(side)
    drive = core.tick(0)
    assert drive.target is not None
    assert side * drive.steering_angle > 0.1
    cause(core)
    for _ in range(3):
        stop = core.tick(0)
        assert (stop.speed, stop.steering_angle) == (0.0, drive.steering_angle)
        assert stop.target is None
        assert core.previous_speed == 0.0


@pytest.mark.parametrize('cause', CAUSES.values(), ids=CAUSES.keys())
def test_before_the_first_drive_command_the_angle_is_zero(cause):
    core = in_corner(1)
    cause(core)
    stop = core.tick(0)
    assert (stop.speed, stop.steering_angle) == (0.0, 0.0)
    assert stop.target is None


# On a closed path, only a car that brakes after the finish stops for these.
# One point at the car gives a goal at no distance.
@pytest.mark.parametrize('path', [[], [(0.0, -0.3)]], ids=['empty_path', 'goal_at_the_car'])
def test_a_stop_after_the_finish_holds_the_last_brake_angle(path):
    core = in_corner(1, closed_path=True)
    drive = core.tick(0)
    core.mission_complete(True)
    core.odom(0.0, -0.3, 0.0, 0.0, 0.0, 1.0)
    brake = core.tick(0)
    assert brake.target is not None
    assert brake.steering_angle != drive.steering_angle
    core.centerline(path, 0)
    stop = core.tick(0)
    assert stop.target is None
    assert (stop.speed, stop.steering_angle) == (0.0, brake.steering_angle)


def test_a_reset_holds_the_angle_until_the_next_drive_command():
    core = in_corner(1)
    drive = core.tick(0)
    for status in ('EMERGENCY', 'OFF', 'READY'):
        core.mission_status(status)
        assert core.tick(0).steering_angle == drive.steering_angle, status
    # The next run starts in a right corner, with nothing left of the last one.
    start_driving(core)
    core.centerline(corner(-1), 0)
    got = core.tick(0)
    assert got.steering_angle < -0.1
    assert fields(got) == fields(in_corner(-1).tick(0))
    assert got.speed == pytest.approx(MAX_ACCEL / CONTROL_HZ)


@pytest.mark.parametrize('end', ['EMERGENCY', 'FINISHED'])
def test_a_car_that_stands_still_in_off_gets_straight_wheels_for_its_next_run(end):
    core = in_corner(1)
    held = core.tick(0).steering_angle

    def angle(status, speed):
        core.mission_status(status)
        core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, speed)
        return core.tick(0).steering_angle

    assert angle(end, 0.0) == held
    # A mission manager that starts again in a drive also says OFF, and then the car still rolls.
    for speed in (3.0, 0.1, -0.1, None):
        assert angle('OFF', speed) == held, speed
    assert angle('OFF', -0.099) == 0.0
    # It stays straight, also when the crew pushes the car.
    assert angle('OFF', 1.0) == angle('READY', 0.0) == 0.0


def test_a_path_that_comes_back_steers_again():
    core = in_corner(1)
    drive = core.tick(0)
    core.centerline([], 0)
    assert core.tick(0).steering_angle == drive.steering_angle
    core.centerline(corner(-1), 0)
    assert fields(core.tick(0)) == fields(in_corner(-1).tick(0))


def test_a_tick_that_sends_nothing_keeps_the_held_angle():
    core = in_corner(1)
    drive = core.tick(0)
    core.odom(math.nan, math.nan, 0.0, 0.0, 0.0, 1.0)
    assert core.tick(0) is None
    core.mission_status('EMERGENCY')
    assert core.tick(0).steering_angle == drive.steering_angle
