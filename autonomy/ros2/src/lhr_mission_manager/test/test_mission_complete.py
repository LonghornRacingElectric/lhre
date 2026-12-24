"""Mission completion: brake in DRIVING, FINISHED only once stopped."""

import math

from lhr_mission_manager.mission_core import (
    ACCEL_FINISH_M, MissionConfig, MissionCore)


def make(mission):
    return MissionCore(MissionConfig(mission=mission, ready_hold_sec=0.0))


def _odom(core, x, y, yaw=0.0, speed=0.0):
    core.on_odom(x, y, 0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0), speed, 0.0)


def _drive(core):
    core.on_centerline(1)
    core.tick(0)
    core.tick(0)
    assert core.state == 'DRIVING'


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
    _odom(mm, -2.0 + ACCEL_FINISH_M + 30.0, 0.0, speed=0.2)
    mm.tick(0)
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
    _odom(mm, 0.0, 0.0, speed=5.0)
    mm.on_lap_complete(True)
    mm.tick(0)
    assert mm.complete and mm.state == 'DRIVING'
    _odom(mm, 1.0, 0.0, speed=0.0)
    mm.tick(0)
    assert mm.state == 'FINISHED'


def test_acceleration_finish_stays_put_after_an_emergency_restart():
    mm = make('acceleration')
    _odom(mm, -2.0, 0.0)
    _drive(mm)
    _odom(mm, 40.0, 0.0, speed=10.0)
    mm.on_emergency(True)
    mm.tick(0)
    mm.on_reset(True)
    mm.tick(0)
    assert mm.state == 'OFF'
    _drive(mm)  # re-armed with the car stopped mid-course
    _odom(mm, -2.0 + ACCEL_FINISH_M - 0.1, 0.0, speed=10.0)
    mm.tick(0)
    assert not mm.complete
    _odom(mm, -2.0 + ACCEL_FINISH_M + 0.1, 0.0, speed=10.0)
    mm.tick(0)
    assert mm.complete  # the physical finish, not 75 m past x = 40


def test_reset_clears_completion():
    mm = make('autocross')
    _drive(mm)
    _odom(mm, 0.0, 0.0, speed=5.0)
    mm.on_lap_complete(True)
    mm.tick(0)
    mm.on_emergency(True)
    mm.tick(0)
    mm.on_reset(True)
    mm.tick(0)
    assert mm.state == 'OFF' and not mm.complete


def test_inspection_completes_after_28_s():
    mm = make('inspection')
    mm.on_centerline(1)
    mm.tick(1_000_000_000)
    mm.tick(2_000_000_000)
    assert mm.state == 'DRIVING'
    mm.tick(29_999_999_999)
    assert not mm.complete
    mm.tick(30_000_000_000)
    assert mm.complete and mm.state == 'FINISHED'  # standing still all along


def test_ebs_test_and_manual_never_drive_or_complete():
    for mission in ('ebs_test', 'manual'):
        mm = make(mission)
        mm.on_centerline(1)
        mm.tick(0)
        mm.on_go(True)
        mm.on_lap_complete(True)
        _odom(mm, ACCEL_FINISH_M + 1.0, 0.0)
        mm.tick(100_000_000_000)
        assert not mm.complete and mm.state == 'OFF'


def test_finished_is_terminal():
    mm = make('autocross')
    _drive(mm)
    mm.on_lap_complete(True)
    mm.tick(0)
    assert mm.state == 'FINISHED'
    mm.on_emergency(True)
    mm.on_reset(True)
    mm.on_go(True)
    mm.tick(0)
    assert mm.state == 'FINISHED'


def test_stopped_means_below_half_a_metre_per_second():
    mm = make('autocross')
    _drive(mm)
    mm.on_lap_complete(True)
    _odom(mm, 0.0, 0.0, speed=0.5)
    mm.tick(0)
    assert mm.state == 'DRIVING'
    _odom(mm, 0.0, 0.0, speed=-0.2)  # reversing slowly is stopped enough
    mm.tick(0)
    assert mm.state == 'FINISHED'


def test_a_nan_speed_never_finishes():
    mm = make('autocross')
    _drive(mm)
    mm.on_lap_complete(True)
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
    mm.on_lap_complete(True)
    mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.4, 0.4)  # 0.57 m/s, though each is 0.4
    mm.tick(0)
    assert mm.complete and mm.state == 'DRIVING'
    mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.3, 0.3)
    mm.tick(0)
    assert mm.state == 'FINISHED'
