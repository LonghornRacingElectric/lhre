"""Mission completion: brake in DRIVING, FINISHED only once the emergency brake holds the car."""

import math

from lhr_mission_manager_core import (
    ACCEL_FINISH_M, FINISH_STILL_S, HELD_MPS, HELD_S, MissionConfig, MissionCore,
    PLANNER_CHANGE_S)
import pytest

S = 1_000_000_000


def make(mission):
    return MissionCore(MissionConfig(mission=mission, auto_go=True, ready_hold_sec=0.0))


def _odom(core, x, y, yaw=0.0, speed=0.0):
    core.on_odom(x, y, 0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0), speed, 0.0)


def _lap(core, speed=5.0):
    """Drive one lap of a 15 m circle from the origin, to just past the finish."""
    for i in range(int((2 * math.pi + 0.8) / 0.02) + 1):
        a = 0.02 * i
        _odom(core, 15.0 * math.sin(a), 15.0 * (1.0 - math.cos(a)), a, speed)


def _drive(core):
    core.on_centerline(1)
    core.tick(0)
    core.tick(0)
    assert core.state == 'DRIVING'


def _wait_for_the_end(core, now=0):
    """Tick at 10 Hz with no new odometry until DRIVING ends; return the time."""
    while core.tick(now).state == 'DRIVING' and now < 100 * S:
        now += S // 10
    return now


def test_acceleration_brakes_at_the_finish_then_finishes_stopped():
    mm = make('acceleration')
    _odom(mm, -2.0, 0.0)
    _drive(mm)
    _odom(mm, -2.0 + ACCEL_FINISH_M - 0.1, 0.3, speed=20.0)
    mm.tick(0)
    assert not mm.complete
    _odom(mm, -2.0 + ACCEL_FINISH_M + 0.1, -0.3, speed=20.0)
    mm.tick(0)
    assert mm.complete
    assert mm.state == 'DRIVING'  # still moving, so not FINISHED yet
    _odom(mm, -2.0 + ACCEL_FINISH_M + 30.0, 0.0, speed=0.05)
    _wait_for_the_end(mm)
    assert mm.state == 'FINISHED'


def test_acceleration_distance_is_along_the_start_heading():
    mm = make('acceleration')
    _odom(mm, 10.0, 5.0, yaw=math.pi / 2)
    _drive(mm)
    _odom(mm, 10.0 + ACCEL_FINISH_M, 5.0, yaw=math.pi / 2, speed=20.0)
    mm.tick(0)
    assert not mm.complete  # sideways is not down the course
    _odom(mm, 10.0, 5.0 + ACCEL_FINISH_M, yaw=math.pi / 2, speed=20.0)
    mm.tick(0)
    assert mm.complete


def test_acceleration_with_odometry_after_the_go():
    mm = make('acceleration')
    _drive(mm)
    _odom(mm, 3.0, 0.0)
    mm.tick(0)
    _odom(mm, 3.0 + ACCEL_FINISH_M, 0.0, speed=20.0)
    mm.tick(0)
    assert mm.complete


def test_autocross_lap_brakes_before_finished():
    mm = make('autocross')
    _drive(mm)
    _lap(mm)
    mm.tick(0)
    assert mm.complete and mm.state == 'DRIVING'
    _odom(mm, 1.0, 0.0, speed=0.0)
    _wait_for_the_end(mm)
    assert mm.state == 'FINISHED'


NAN, INF = math.nan, math.inf


@pytest.mark.parametrize('value', [NAN, INF, -INF])
@pytest.mark.parametrize('field', range(8))
def test_a_non_finite_field_spoils_only_its_half_of_the_sample(field, value):
    mm = make('autocross')
    assert mm.odom_finite
    mm.on_odom(1.0, 2.0, 0.0, 0.0, 0.0, 1.0, 5.0, 0.0)
    assert mm.odom_finite
    sample = [3.0, 4.0, 0.0, 0.0, 0.0, 1.0, 6.0, 0.0]  # x, y, quaternion, vx, vy
    sample[field] = value
    mm.on_odom(*sample)
    assert not mm.odom_finite
    if field < 6:
        assert mm.pose == (1.0, 2.0, 0.0) and mm.current_speed == 6.0
    else:
        assert mm.pose == (3.0, 4.0, 0.0) and mm.current_speed == 5.0
    mm.on_odom(1.0, 2.0, 0.0, 0.0, 0.0, 1.0, 5.0, 0.0)
    assert mm.odom_finite


def test_a_nan_velocity_does_not_hide_the_finish_line():
    """Pursuit drives on the pose alone, so the car would go on past the line."""
    mm = make('acceleration')
    _odom(mm, 0.0, 0.0, speed=NAN)
    _drive(mm)
    _odom(mm, ACCEL_FINISH_M + 0.1, 0.0, speed=NAN)
    mm.tick(0)
    assert mm.complete and mm.state == 'DRIVING'


def test_a_bad_pose_does_not_hide_that_the_car_stopped():
    mm = make('autocross')
    _drive(mm)
    _lap(mm)
    mm.tick(0)
    assert mm.complete and mm.state == 'DRIVING'
    _odom(mm, NAN, 0.0, speed=0.0)
    _wait_for_the_end(mm)
    assert mm.state == 'FINISHED'


def test_a_low_speed_from_before_the_finish_does_not_end_the_run():
    """The car can be fast by then. FINISHED would drop the steering too."""
    mm = make('autocross')
    _drive(mm)
    _odom(mm, 0.0, 0.0, speed=0.0)
    _lap(mm, speed=NAN)
    for t in range(3):
        mm.tick(5 * t * S)
        assert mm.complete and mm.state == 'DRIVING' and not mm.hold_brake
        _odom(mm, 5.0, 0.0, speed=NAN)
    _odom(mm, 5.0, 0.0, speed=0.0)
    _wait_for_the_end(mm, 10 * S)
    assert mm.state == 'FINISHED'


def test_a_nan_speed_at_the_finish_keeps_the_last_finite_one():
    mm = make('autocross')
    _drive(mm)
    _lap(mm)
    _odom(mm, 0.0, 0.0, speed=NAN)
    mm.tick(0)
    # Still at 5 m/s as far as anything finite says.
    assert mm.complete and mm.state == 'DRIVING'
    _odom(mm, 1.0, 0.0, speed=0.05)
    _odom(mm, 1.0, 0.0, speed=NAN)
    _wait_for_the_end(mm)
    assert mm.state == 'FINISHED'


def test_non_finite_odometry_alone_never_finishes():
    mm = make('acceleration')
    _odom(mm, 0.0, 0.0, speed=NAN)
    _drive(mm)
    _odom(mm, ACCEL_FINISH_M, 0.0, speed=NAN)
    _odom(mm, NAN, NAN, speed=NAN)
    mm.tick(0)
    assert mm.complete and mm.state == 'DRIVING'
    assert not mm.tick(10 * S).hold_brake
    _odom(mm, ACCEL_FINISH_M, 0.0, speed=0.0)
    _wait_for_the_end(mm, 10 * S)
    assert mm.state == 'FINISHED'


def test_acceleration_starts_from_the_first_finite_pose():
    """A NaN start pose made the distance NaN, so the run never completed."""
    mm = make('acceleration')
    _odom(mm, NAN, 0.0)
    _drive(mm)
    mm.tick(0)
    assert mm.start_pose is None
    _odom(mm, -2.0, 0.0, speed=1.0)
    mm.tick(0)
    _odom(mm, -2.0 + ACCEL_FINISH_M + 0.1, 0.0, speed=20.0)
    _odom(mm, NAN, 0.0, speed=20.0)
    mm.tick(0)
    assert mm.complete


def test_acceleration_after_a_trip_has_its_finish_from_the_new_start():
    mm = make('acceleration')
    _odom(mm, -2.0, 0.0)
    _drive(mm)
    _odom(mm, 40.0, 0.0, speed=10.0)
    mm.on_emergency(True)
    mm.tick(0)
    mm.on_reset(True)
    mm.tick(0)
    assert mm.state == 'OFF'
    # The crew takes the car back to the start. The odometry drifts on the way.
    _odom(mm, 1.0, 0.5)
    mm.on_select('acceleration', -int(PLANNER_CHANGE_S * S))
    _drive(mm)
    _odom(mm, 1.0 + ACCEL_FINISH_M - 0.1, 0.5, speed=10.0)
    mm.tick(0)
    assert not mm.complete
    _odom(mm, 1.0 + ACCEL_FINISH_M + 0.1, 0.5, speed=10.0)
    mm.tick(0)
    assert mm.complete


def test_reset_clears_completion():
    mm = make('autocross')
    _drive(mm)
    _lap(mm)
    mm.tick(0)
    mm.on_emergency(True)
    mm.tick(0)
    mm.on_reset(True)
    mm.tick(0)
    assert mm.state == 'OFF' and not mm.complete


def test_ebs_test_manual_and_inspection_never_drive_or_complete():
    for mission in ('ebs_test', 'manual', 'inspection'):
        mm = make(mission)
        mm.on_centerline(1)
        mm.tick(0)
        mm.on_go(True)
        _lap(mm)
        _odom(mm, ACCEL_FINISH_M + 1.0, 0.0)
        mm.tick(100_000_000_000)
        assert not mm.complete and mm.state == 'OFF'


def _finished():
    mm = make('autocross')
    _drive(mm)
    _lap(mm, speed=0.0)
    end = _wait_for_the_end(mm)
    assert mm.state == 'FINISHED' and mm.hold_brake
    return mm, end


def test_finished_waits_for_an_emergency_or_a_reset():
    mm, end = _finished()
    mm.on_select('skidpad', end)
    mm.on_go(True)
    tick = mm.tick(end + 600 * S)
    assert (tick.state, tick.complete, tick.hold_brake) == ('FINISHED', True, True)
    mm.on_emergency(True)
    tick = mm.tick(end + 601 * S)
    # The brake stays on. Only the reset releases it.
    assert (tick.state, tick.complete, tick.hold_brake) == ('EMERGENCY', True, True)
    assert mm.tick(end + 700 * S).state == 'EMERGENCY'
    mm.on_reset(True)
    tick = mm.tick(end + 701 * S)
    assert (tick.state, tick.complete, tick.hold_brake) == ('OFF', False, False)
    mm, end = _finished()
    mm.on_reset(True)
    tick = mm.tick(end + 600 * S)
    assert (tick.state, tick.complete, tick.hold_brake) == ('OFF', False, False)
    assert mm.mission == ''


def test_the_brake_comes_on_before_finished():
    """3 s below 0.5 m/s, then the brake, then 0.5 s below 0.1 m/s."""
    assert (FINISH_STILL_S, HELD_MPS, HELD_S) == (3.0, 0.1, 0.5)
    mm = make('autocross')
    _drive(mm)
    _lap(mm)
    _odom(mm, 0.0, 0.0, speed=0.5)
    ticks = [mm.tick(0)]
    _odom(mm, 0.0, 0.0, speed=-0.2)  # it rolls back slowly
    ticks += [mm.tick(t) for t in (3 * S - 1, 3 * S, 4 * S)]
    _odom(mm, 0.0, 0.0, speed=0.0)
    ticks += [mm.tick(t) for t in (45 * S // 10 - 1, 45 * S // 10)]
    assert [(tick.state, tick.hold_brake) for tick in ticks] == [
        ('DRIVING', False), ('DRIVING', False), ('DRIVING', True), ('DRIVING', True),
        ('DRIVING', True), ('FINISHED', True)]


def test_a_nan_speed_never_finishes():
    mm = make('autocross')
    _drive(mm)
    _lap(mm)
    _odom(mm, 0.0, 0.0, speed=math.nan)
    mm.tick(0)
    assert mm.complete and mm.state == 'DRIVING'


def test_acceleration_backwards_is_negative_distance():
    mm = make('acceleration')
    _odom(mm, 0.0, 0.0)
    _drive(mm)
    _odom(mm, -2.0 * ACCEL_FINISH_M, 0.0, speed=5.0)
    mm.tick(0)
    assert mm.distance_driven() < 0.0 and not mm.complete


def test_speed_counts_both_components():
    mm = make('autocross')
    _drive(mm)
    _lap(mm)
    mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.4, 0.4)  # 0.57 m/s, though each is 0.4
    mm.tick(0)
    assert mm.complete and mm.state == 'DRIVING'
    mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.3, 0.3)
    assert mm.tick(3 * S).hold_brake
    mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.08, 0.08)  # 0.11 m/s, though each is 0.08
    assert mm.tick(5 * S).state == 'DRIVING'
    mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.06, 0.06)
    assert mm.tick(6 * S).state == 'FINISHED'
