"""The pursuit core commands speed only while DRIVING and not yet complete."""

import math

from lhr_control_core import PursuitConfig, PursuitCore
from lhr_vehicle import load_vehicle


def make(**overrides):
    """Build a core on the car's geometry, at the origin facing +x."""
    vehicle = load_vehicle()
    core = PursuitCore(PursuitConfig(**{
        'max_steer': vehicle.max_steer_rad, 'wheelbase': vehicle.wheelbase_m, **overrides}))
    # A straight path ahead of the car.
    core.centerline([(float(x), 0.0) for x in range(40)], 0)
    core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    return core


def start_driving(core):
    """Send DRIVING, and stand still for the first 3 s of it. They end at time 0."""
    core.mission_status('DRIVING')
    assert core.tick(-3_000_000_000).speed == 0.0


def driving_at_five():
    core = make()
    start_driving(core)
    core.previous_speed = 5.0
    return core


def command(core):
    out = core.tick(0)
    assert out is not None
    return out


def test_drives_while_driving():
    pp = driving_at_five()
    assert command(pp).speed > 0.0


def test_brakes_once_the_mission_is_complete():
    pp = driving_at_five()
    pp.mission_complete(True)
    assert command(pp).speed == 0.0
    assert pp.previous_speed == 0.0


def test_keeps_steering_while_braking():
    # A left-hand arc: braking must still follow it, not straighten out.
    pp = driving_at_five()
    pp.centerline([(20.0 * math.sin(a / 20.0), 20.0 * (1.0 - math.cos(a / 20.0)))
                   for a in range(40)], 0)
    pp.mission_complete(True)
    cmd = command(pp)
    assert cmd.speed == 0.0
    assert cmd.steering_angle > 0.05


def test_braking_without_a_path_still_commands_a_stop():
    pp = driving_at_five()
    pp.centerline([], 0)
    pp.mission_complete(True)
    assert command(pp).speed == 0.0


def test_stopped_outside_driving():
    pp = driving_at_five()
    pp.mission_status('READY')
    assert command(pp).speed == 0.0


def test_waits_for_the_mission_manager_before_moving():
    # A path and odometry before the manager's first status must not move
    # the car when a launch says a manager is coming.
    waiting = make(wait_for_mission=True)
    assert command(waiting).speed == 0.0
    start_driving(waiting)
    assert command(waiting).speed > 0.0


def test_stands_still_for_the_first_three_seconds_of_driving():
    # DD.3.2.3. The other cases are in test_start_hold.cpp.
    pp = make()
    pp.mission_status('DRIVING')
    assert [pp.tick(ns).speed > 0.0 for ns in (0, 2_999_999_999, 3_000_000_000)] == [
        False, False, True]


def test_without_a_manager_it_still_runs_freely():
    pp = make()
    assert command(pp).speed > 0.0
