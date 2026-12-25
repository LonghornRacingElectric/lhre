"""Each safety check trips on its fault and stays quiet on a healthy run."""

import math

from lhr_safety_core import Fault, SafetyConfig, SafetyMonitor
import pytest

WHEELBASE = 1.5494
CFG = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0)
# The yaw-rate rule only runs for a plant with no steering measurement.
YAW_CFG = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0, require_steer_measurement=False)


def _sensors(monitor, t, yaw_rate=0.0):
    """Feed the EKF's inputs: one IMU sample (the gyro's yaw rate) and one wheel-speed sample."""
    monitor.on_imu(t, yaw_rate)
    monitor.on_wheels(t)


def _healthy(monitor, t, x=0.0, y=0.0, speed=5.0, steer=0.0):
    """Feed one consistent tick: every stream fresh and a matching command."""
    monitor.on_lidar(t)
    monitor.on_command(t, steer)
    monitor.on_path(t)
    monitor.on_steering(t, steer)
    yaw_rate = speed * math.tan(steer) / WHEELBASE
    monitor.on_odom(t, x, y, speed, 0.0, yaw_rate, 0.01, 0.01)
    _sensors(monitor, t, yaw_rate)


def _drive(monitor, start, end, dt=0.05, **kwargs):
    t = start
    while t <= end + 1e-9:
        _healthy(monitor, t, **kwargs)
        t += dt
    return t - dt


def test_healthy_run_reports_no_fault():
    m = SafetyMonitor(CFG, now=0.0)
    last = _drive(m, 0.0, 10.0, steer=0.1)
    assert m.check(last) == Fault.NONE


def test_odom_that_never_arrives_is_stale():
    m = SafetyMonitor(CFG, now=0.0)
    m.on_lidar(0.2)
    assert m.check(0.2) == Fault.NONE
    m.on_lidar(0.3)
    assert m.check(0.3) == Fault.ODOM_STALE


def test_odom_that_stops_is_stale():
    m = SafetyMonitor(CFG, now=0.0)
    last = _drive(m, 0.0, 1.0)
    before = last + CFG.odom_timeout_s - 0.01
    m.on_lidar(before)
    assert m.check(before) == Fault.NONE
    after = last + CFG.odom_timeout_s + 0.01
    m.on_lidar(after)
    assert m.check(after) == Fault.ODOM_STALE


def test_lidar_that_stops_is_stale():
    m = SafetyMonitor(CFG, now=0.0)
    last = _drive(m, 0.0, 1.0)
    # Odom keeps coming, the cloud does not.
    t = last
    while t < last + 0.5:
        t += 0.05
        m.on_command(t, 0.0)
        m.on_path(t)
        m.on_odom(t, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
        _sensors(m, t)
    assert m.check(t) == Fault.LIDAR_STALE


def test_lidar_check_can_be_off():
    cfg = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0,
                       monitor_lidar=False)
    m = SafetyMonitor(cfg, now=0.0)
    m.on_command(1.0, 0.0)
    m.on_path(1.0)
    m.on_steering(1.0, 0.0)
    m.on_odom(1.0, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
    _sensors(m, 1.0)
    assert m.check(1.0) == Fault.NONE


@pytest.mark.parametrize('sample', [
    {'vx': 410.0},                             # the 10/18 EKF spike
    {'x': math.nan},                           # non-finite pose
    {'yaw_rate': math.inf},                    # non-finite twist
])
def test_ekf_divergence(sample):
    m = SafetyMonitor(CFG, now=0.0)
    _drive(m, 0.0, 1.0)
    odom = {'x': 0.0, 'y': 0.0, 'vx': 5.0, 'vy': 0.0, 'yaw_rate': 0.0,
            'var_x': 0.01, 'var_y': 0.01}
    odom.update(sample)
    m.on_lidar(1.05)
    m.on_odom(1.05, **odom)
    assert m.check(1.05) == Fault.EKF_DIVERGED


def test_uncertainty_bound_is_off_by_default():
    # Dead-reckoning variance only grows without GNSS; 10 m std is normal.
    m = SafetyMonitor(CFG, now=0.0)
    m.on_lidar(0.0)
    m.on_command(0.0, 0.0)
    m.on_odom(0.0, 0.0, 0.0, 5.0, 0.0, 0.0, 100.0, 100.0)
    assert m.check(0.0) == Fault.NONE


def test_uncertainty_bound_when_enabled():
    cfg = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0,
                       max_position_std_m=1.0)
    m = SafetyMonitor(cfg, now=0.0)
    m.on_lidar(0.0)
    m.on_command(0.0, 0.0)
    m.on_odom(0.0, 0.0, 0.0, 5.0, 0.0, 0.0, 0.9 ** 2, 0.01)
    assert m.check(0.0) == Fault.NONE
    m.on_odom(0.05, 0.0, 0.0, 5.0, 0.0, 0.0, 1.1 ** 2, 0.01)
    assert m.check(0.05) == Fault.EKF_DIVERGED


def test_divergence_clears_when_the_estimate_recovers():
    m = SafetyMonitor(CFG, now=0.0)
    m.on_lidar(0.1)
    m.on_odom(0.1, 0.0, 0.0, 400.0, 0.0, 0.0, 0.01, 0.01)
    assert m.check(0.1) == Fault.EKF_DIVERGED
    _healthy(m, 0.15)
    assert m.check(0.15) == Fault.NONE


def test_geofence_anchors_where_the_car_arms():
    m = SafetyMonitor(CFG, now=0.0)
    # Booted far from the start box; no fence until the car arms.
    _healthy(m, 0.0, x=0.0, y=0.0)
    _healthy(m, 0.02, x=500.0, y=500.0)
    assert m.check(0.02) == Fault.NONE
    m.on_mission(0.02, True)
    _healthy(m, 0.05, x=500.0 + CFG.geofence_radius_m - 1.0, y=500.0)
    assert m.check(0.05) == Fault.NONE
    _healthy(m, 0.1, x=500.0 + CFG.geofence_radius_m + 1.0, y=500.0)
    assert m.check(0.1) == Fault.GEOFENCE


@pytest.mark.parametrize('sign_x, sign_y', [(1.0, 1.0), (1.0, -1.0), (-1.0, 1.0), (-1.0, -1.0)])
def test_the_fence_is_a_circle(sign_x, sign_y):
    # On the diagonals, where a square fence or a limit on x + y gives another
    # answer: 0.7 and 0.8 of the radius on each axis are 0.99 and 1.13 of it.
    near = 0.7 * CFG.geofence_radius_m
    far = 0.8 * CFG.geofence_radius_m
    m = SafetyMonitor(CFG, now=0.0)
    _healthy(m, 0.0)
    m.on_mission(0.0, True)
    _healthy(m, 0.05, x=sign_x * near, y=sign_y * near)
    assert m.check(0.05) == Fault.NONE
    _healthy(m, 0.1, x=sign_x * far, y=sign_y * far)
    assert m.check(0.1) == Fault.GEOFENCE


def test_steering_that_does_not_track_trips_after_the_window():
    m = SafetyMonitor(YAW_CFG, now=0.0)
    # Commanding a hard turn while the car drives dead straight.
    t = 0.0
    while t < CFG.steer_window_s - 0.1:
        m.on_lidar(t)
        m.on_command(t, 0.3)
        m.on_path(t)
        m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
        _sensors(m, t)
        assert m.check(t) == Fault.NONE
        t += 0.05
    while t < CFG.steer_window_s + 0.1:
        m.on_lidar(t)
        m.on_command(t, 0.3)
        m.on_path(t)
        m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
        _sensors(m, t)
        t += 0.05
    assert m.check(t - 0.05) == Fault.STEER_TRACKING


def test_brief_steering_lag_does_not_trip():
    m = SafetyMonitor(YAW_CFG, now=0.0)
    m.on_lidar(0.0)
    m.on_command(0.0, 0.3)
    m.on_odom(0.0, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
    # The car catches up well inside the window.
    _drive(m, 0.05, 3.0, steer=0.3)
    assert m.check(3.0) == Fault.NONE


def test_steering_is_ignored_at_low_speed():
    m = SafetyMonitor(YAW_CFG, now=0.0)
    t = 0.0
    while t < 3.0:
        m.on_lidar(t)
        m.on_command(t, 0.5)
        m.on_path(t)
        m.on_odom(t, 0.0, 0.0, 1.0, 0.0, 0.0, 0.01, 0.01)
        _sensors(m, t)
        t += 0.05
    assert m.check(t - 0.05) == Fault.NONE


def test_priority_reports_the_root_cause_first():
    m = SafetyMonitor(CFG, now=0.0)
    m.on_command(0.0, 0.0)
    m.on_odom(0.0, 1000.0, 0.0, 400.0, 0.0, 0.0, 0.01, 0.01)
    # Divergence outranks the command, LiDAR, fence and steering checks: a
    # bad pose explains everything downstream of it.
    assert m.check(0.0) == Fault.EKF_DIVERGED


def test_command_that_never_arrives_is_stale():
    m = SafetyMonitor(CFG, now=0.0)
    t = 0.0
    while t < 0.5:
        m.on_lidar(t)
        m.on_odom(t, 0.0, 0.0, 0.0, 0.0, 0.0, 0.01, 0.01)
        _sensors(m, t)
        t += 0.05
    assert m.check(t - 0.05) == Fault.CMD_STALE


def test_command_that_stops_is_stale():
    # The controller dies; odom and the cloud keep coming.
    m = SafetyMonitor(CFG, now=0.0)
    last = _drive(m, 0.0, 1.0)
    t = last
    while t < last + CFG.cmd_timeout_s - 0.05:
        t += 0.05
        m.on_lidar(t)
        m.on_odom(t, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
        _sensors(m, t)
    assert m.check(t) == Fault.NONE
    t += 0.1
    m.on_lidar(t)
    m.on_odom(t, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
    _sensors(m, t)
    assert m.check(t) == Fault.CMD_STALE


@pytest.mark.parametrize('bad', [
    {'vx': 410.0}, {'x': math.nan}, {'yaw_rate': math.inf}])
def test_one_bad_odom_sample_between_checks_is_caught(bad):
    # Odom runs at 50 Hz and checks at 20 Hz: a good sample right after a
    # bad one must not hide it.
    m = SafetyMonitor(CFG, now=0.0)
    _drive(m, 0.0, 1.0)
    odom = {'x': 0.0, 'y': 0.0, 'vx': 5.0, 'vy': 0.0, 'yaw_rate': 0.0,
            'var_x': 0.01, 'var_y': 0.01}
    odom.update(bad)
    m.on_odom(1.02, **odom)
    _healthy(m, 1.04)
    assert m.check(1.05) == Fault.EKF_DIVERGED
    _healthy(m, 1.1)
    assert m.check(1.1) == Fault.NONE


def test_one_sample_outside_the_fence_is_caught():
    m = SafetyMonitor(CFG, now=0.0)
    _healthy(m, 0.0)
    m.on_mission(0.0, True)
    _healthy(m, 0.02, x=CFG.geofence_radius_m + 1.0)
    _healthy(m, 0.04, x=CFG.geofence_radius_m - 1.0)
    assert m.check(0.05) == Fault.GEOFENCE


def test_the_fence_clears_when_the_mission_disarms():
    # #395: armed at the origin, finished, then moved 400 m. With the old
    # fence kept, the car was outside it whether armed or not, and could
    # never arm again. Arming there centres a new fence.
    m = SafetyMonitor(CFG, now=0.0)
    m.on_mission(0.0, True)
    _healthy(m, 0.0)
    _healthy(m, 0.05, x=CFG.geofence_radius_m - 1.0)
    assert m.check(0.05) == Fault.NONE
    m.on_mission(0.1, False)
    _healthy(m, 0.1, x=400.0)
    assert m.check(0.1) == Fault.NONE
    # Armed again 400 m away: a new fence there.
    m.on_mission(0.15, True)
    _healthy(m, 0.15, x=400.0)
    assert m.check(0.15) == Fault.NONE
    _healthy(m, 0.2, x=400.0 + CFG.geofence_radius_m - 1.0)
    assert m.check(0.2) == Fault.NONE
    _healthy(m, 0.25, x=400.0 + CFG.geofence_radius_m + 1.0)
    assert m.check(0.25) == Fault.GEOFENCE


def test_a_status_that_stays_armed_keeps_the_fence():
    # READY, then DRIVING, is one arming: only a disarm drops the fence.
    m = SafetyMonitor(CFG, now=0.0)
    m.on_mission(0.0, True)
    _healthy(m, 0.0)
    m.on_mission(0.05, True, driving=True)
    _healthy(m, 0.05, x=CFG.geofence_radius_m + 1.0)
    m.on_mission(0.1, True, driving=True)
    assert m.check(0.1) == Fault.GEOFENCE


def test_a_car_that_armed_before_the_first_pose_has_a_fence():
    # #614: the node started while the car was armed, before any odometry. The
    # fence had no centre then, and it never got one.
    m = SafetyMonitor(CFG, now=0.0)
    m.on_mission(0.0, True, driving=True)
    m.on_mission(0.1, True, driving=True)
    _healthy(m, 0.15, x=500.0)
    _healthy(m, 0.2, x=500.0 + CFG.geofence_radius_m - 1.0)
    m.on_cone_map(0.2, 0.2)
    assert m.check(0.2) == Fault.NONE
    _healthy(m, 0.25, x=500.0 + CFG.geofence_radius_m + 1.0)
    assert m.check(0.25) == Fault.GEOFENCE


def test_a_disarm_and_an_arming_between_two_checks_centre_a_new_fence():
    # #614: OFF and DRIVING both arrived between two ticks. OFF dropped the
    # fence, and the tick saw no new arming, so the fence stayed off.
    m = SafetyMonitor(CFG, now=0.0)
    m.on_mission(0.0, True)
    _healthy(m, 0.0)
    assert m.check(0.0) == Fault.NONE
    _healthy(m, 0.05, x=200.0)
    m.on_mission(0.06, False)
    m.on_mission(0.07, True)
    assert m.check(0.1) == Fault.NONE
    _healthy(m, 0.15, x=200.0 + CFG.geofence_radius_m - 1.0)
    assert m.check(0.15) == Fault.NONE
    _healthy(m, 0.2, x=200.0 + CFG.geofence_radius_m + 1.0)
    assert m.check(0.2) == Fault.GEOFENCE


def test_the_fence_ignores_a_pose_that_is_not_finite():
    m = SafetyMonitor(CFG, now=0.0)
    m.on_mission(0.0, True)
    m.on_odom(0.0, math.nan, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
    assert m.check(0.0) == Fault.EKF_DIVERGED
    _healthy(m, 0.05, x=500.0)
    assert m.check(0.05) == Fault.NONE
    _healthy(m, 0.1, x=500.0 + CFG.geofence_radius_m + 1.0)
    assert m.check(0.1) == Fault.GEOFENCE


def test_a_disarm_drops_a_sample_outside_the_fence_held_for_the_check():
    # The fence does not exist once disarmed, so a sample it held for the
    # next check goes with it. A disarmed fault cannot trip the latch.
    m = SafetyMonitor(CFG, now=0.0)
    m.on_mission(0.0, True)
    _healthy(m, 0.0)
    _healthy(m, 0.02, x=CFG.geofence_radius_m + 1.0)
    _healthy(m, 0.04, x=CFG.geofence_radius_m - 1.0)
    m.on_mission(0.045, False)
    assert m.check(0.05) == Fault.NONE


def test_reversing_does_not_trip_steering():
    m = SafetyMonitor(YAW_CFG, now=0.0)
    t = 0.0
    while t < 3.0:
        m.on_lidar(t)
        m.on_command(t, 0.2)
        m.on_path(t)
        # Backing up: negative forward speed flips the yaw rate's sign.
        yaw_rate = -3.0 * math.tan(0.2) / WHEELBASE
        m.on_odom(t, 0.0, 0.0, -3.0, 0.0, yaw_rate, 0.01, 0.01)
        _sensors(m, t, yaw_rate)
        t += 0.05
    assert m.check(t - 0.05) == Fault.NONE


def test_clock_jumping_backwards_counts_as_stale():
    # A Gazebo world reset rewinds sim time below every stored timestamp.
    m = SafetyMonitor(CFG, now=0.0)
    last = _drive(m, 0.0, 10.0)
    assert m.check(last) == Fault.NONE
    assert m.check(1.0) == Fault.ODOM_STALE


def test_non_finite_command_is_a_fault():
    m = SafetyMonitor(CFG, now=0.0)
    _drive(m, 0.0, 1.0)
    m.on_command(1.02, math.nan)
    m.on_command(1.04, 0.0)
    assert m.check(1.05) == Fault.CMD_INVALID
    _healthy(m, 1.1)
    assert m.check(1.1) == Fault.NONE


def test_fault_codes_are_stable():
    # These go on the CAN heartbeat; renumbering breaks the receiver.
    assert [f.value for f in Fault] == [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]
    assert [f.name for f in Fault] == [
        'NONE', 'ODOM_STALE', 'EKF_DIVERGED', 'LIDAR_STALE', 'GEOFENCE',
        'STEER_TRACKING', 'CMD_STALE', 'CMD_INVALID', 'IMU_STALE', 'WHEEL_STALE',
        'MISSION_STALE', 'PERCEPTION_STALE', 'CLOCK_STEP', 'PATH_STALE', 'LIDAR_BLIND',
        'TELEOP_SPEED']


# --- Measured steering angle (#208) ---

RATE_CFG = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0, max_steer_rate_rad_s=1.0)


def _steer_run(monitor, commands, measured, end, dt=0.02):
    """Drive straight with fresh streams; commands(t) and measured(t) give the angles."""
    t, first_trip = 0.0, None
    while t <= end + 1e-9:
        monitor.on_lidar(t)
        monitor.on_command(t, commands(t))
        monitor.on_path(t)
        # A car that does not turn: the yaw-rate rule would trip, the angle rule must decide.
        monitor.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
        _sensors(monitor, t)
        monitor.on_steering(t, measured(t))
        if first_trip is None and monitor.check(t) == Fault.STEER_TRACKING:
            first_trip = t
        t += dt
    return first_trip


def test_measured_steering_that_follows_never_trips():
    # A sweep the actuator follows exactly: the yaw rate disagrees, but the
    # measured angle owns the check once it arrives.
    m = SafetyMonitor(CFG, now=0.0)
    assert _steer_run(m, lambda t: 0.3 * math.sin(t), lambda t: 0.3 * math.sin(t), 10.0) is None


def test_rate_limited_step_is_not_a_fault():
    # A 0.5 rad step that the wheels follow at their 1 rad/s limit.
    m = SafetyMonitor(RATE_CFG, now=0.0)
    trip = _steer_run(m, lambda t: 0.5 if t >= 1.0 else 0.0,
                      lambda t: min(0.5, max(0.0, t - 1.0)), 4.0)
    assert trip is None


def test_command_past_the_lock_is_not_a_fault():
    # The adapter clamps 0.7 rad to the 0.55 rad lock; wheels held there are right.
    lock_cfg = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0, max_steer_rad=0.55)
    m = SafetyMonitor(lock_cfg, now=0.0)
    assert _steer_run(m, lambda t: 0.7, lambda t: 0.55, 3.0) is None


def test_actuator_slower_than_its_limit_trips():
    m = SafetyMonitor(RATE_CFG, now=0.0)
    trip = _steer_run(m, lambda t: 0.5 if t >= 1.0 else 0.0,
                      lambda t: min(0.5, max(0.0, 0.5 * (t - 1.0))), 4.0)
    assert trip is not None


def test_frozen_steering_trips_one_window_after_it_shows():
    # Frozen at 0.1 rad while the command ramps away at 0.1 rad/s: the gap
    # passes the tolerance at 0.35 s. It counts when the actuator had its time to
    # follow, and then the window runs.
    m = SafetyMonitor(CFG, now=0.0)
    trip = _steer_run(m, lambda t: 0.1 + 0.1 * t, lambda t: 0.1, 3.0)
    visible = CFG.steer_angle_tol_rad / 0.1 + CFG.steer_lag_s
    assert trip == pytest.approx(visible + CFG.steer_angle_window_s, abs=0.05)


def test_losing_the_measured_angle_trips():
    m = SafetyMonitor(CFG, now=0.0)
    assert _steer_run(m, lambda t: 0.0, lambda t: 0.0, 1.0) is None
    t = 1.0
    while t < 1.0 + CFG.steer_angle_timeout_s + 0.1:
        t += 0.02
        m.on_lidar(t)
        m.on_command(t, 0.0)
        m.on_path(t)
        m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
        _sensors(m, t)
    assert m.check(t) == Fault.STEER_TRACKING


def test_non_finite_measured_angle_trips():
    m = SafetyMonitor(CFG, now=0.0)
    trip = _steer_run(m, lambda t: 0.0, lambda t: math.nan if t >= 1.0 else 0.0, 2.0)
    assert trip == pytest.approx(1.0 + CFG.steer_angle_window_s, abs=0.05)


def test_a_measured_angle_that_never_arrives_trips_by_default():
    # A wrong topic or a dead encoder at boot must not fall back to the yaw rate.
    m = SafetyMonitor(CFG, now=0.0)
    t = 0.0
    while t < CFG.steer_angle_timeout_s + 0.1:
        m.on_lidar(t)
        m.on_command(t, 0.0)
        m.on_path(t)
        m.on_odom(t, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
        _sensors(m, t)
        t += 0.02
    assert m.check(t) == Fault.STEER_TRACKING


@pytest.mark.parametrize('turning, expected', [(True, Fault.NONE), (False, Fault.STEER_TRACKING)])
def test_without_a_requirement_the_yaw_rate_rule_takes_over(turning, expected):
    # No measured angle at all: a missing measurement is not a fault here,
    # and the yaw rate alone decides whether a 0.3 rad command is followed.
    m = SafetyMonitor(YAW_CFG, now=0.0)
    yaw_rate = 5.0 * math.tan(0.3) / WHEELBASE if turning else 0.0
    t = 0.0
    while t < 3.0:
        m.on_lidar(t)
        m.on_command(t, 0.3)
        m.on_path(t)
        m.on_odom(t, 0.0, 0.0, 5.0, 0.0, yaw_rate, 0.01, 0.01)
        _sensors(m, t, yaw_rate)
        t += 0.05
    assert m.check(t - 0.05) == expected


# --- The EKF's inputs (#126) ---

def _without(monitor, start, end, imu=True, wheels=True, dt=0.02):
    """Drive with every stream fresh except the ones switched off; return the last time."""
    t = start
    while t <= end + 1e-9:
        monitor.on_lidar(t)
        monitor.on_command(t, 0.0)
        monitor.on_path(t)
        monitor.on_steering(t, 0.0)
        # The EKF predicts on its own timer: odometry stays fresh and finite.
        monitor.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
        if imu:
            monitor.on_imu(t, 0.0)
        if wheels:
            monitor.on_wheels(t)
        t += dt
    return t - dt


@pytest.mark.parametrize('lost, fault, timeout', [
    ('imu', Fault.IMU_STALE, CFG.imu_timeout_s),
    ('wheels', Fault.WHEEL_STALE, CFG.wheel_timeout_s),
])
def test_sensor_that_stops_is_stale_although_odom_stays_fresh(lost, fault, timeout):
    m = SafetyMonitor(CFG, now=0.0)
    last = _drive(m, 0.0, 1.0)
    keep = {'imu': lost != 'imu', 'wheels': lost != 'wheels'}
    t = _without(m, last + 0.02, last + timeout - 0.02, **keep)
    assert m.check(t) == Fault.NONE
    t = _without(m, t + 0.02, last + timeout + 0.04, **keep)
    assert m.check(t) == fault


@pytest.mark.parametrize('lost, fault', [('imu', Fault.IMU_STALE), ('wheels', Fault.WHEEL_STALE)])
def test_sensor_that_never_arrives_is_stale(lost, fault):
    m = SafetyMonitor(CFG, now=0.0)
    t = _without(m, 0.0, 0.5, imu=lost != 'imu', wheels=lost != 'wheels')
    assert m.check(t) == fault


def test_sensor_checks_can_be_off():
    # A stack that does not read the IMU or wheel speeds (estimator:=truth).
    cfg = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0,
                       monitor_imu=False, monitor_wheels=False)
    m = SafetyMonitor(cfg, now=0.0)
    t = _without(m, 0.0, 2.0, imu=False, wheels=False)
    assert m.check(t) == Fault.NONE


def test_dead_sensor_ranks_below_the_pose_and_above_everything_else():
    m = SafetyMonitor(CFG, now=0.0)
    last = _drive(m, 0.0, 1.0)
    # The IMU, the wheels, the command and the cloud all stop; odom keeps coming.
    t = last
    while t < last + 0.5:
        t += 0.02
        m.on_steering(t, 0.0)
        m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
    assert m.check(t) == Fault.IMU_STALE
    m.on_imu(t, 0.0)
    assert m.check(t) == Fault.WHEEL_STALE
    m.on_odom(t, 0.0, 0.0, 400.0, 0.0, 0.0, 0.01, 0.01)
    assert m.check(t) == Fault.EKF_DIVERGED


@pytest.mark.parametrize('gyro_turning, expected',
                         [(True, Fault.NONE), (False, Fault.STEER_TRACKING)])
def test_yaw_rate_rule_reads_the_gyro_not_the_estimate(gyro_turning, expected):
    # The estimate says the car turns as commanded; only the gyro knows
    # whether it does, so a frozen or wrong estimate cannot hide a stuck
    # actuator.
    m = SafetyMonitor(YAW_CFG, now=0.0)
    turning = 5.0 * math.tan(0.3) / WHEELBASE
    t = 0.0
    while t < 3.0:
        m.on_lidar(t)
        m.on_command(t, 0.3)
        m.on_path(t)
        m.on_odom(t, 0.0, 0.0, 5.0, 0.0, turning, 0.01, 0.01)
        _sensors(m, t, turning if gyro_turning else 0.0)
        t += 0.05
    assert m.check(t - 0.05) == expected


@pytest.mark.parametrize('turning, expected', [(True, Fault.NONE), (False, Fault.STEER_TRACKING)])
def test_without_an_imu_the_yaw_rate_rule_reads_the_odometry(turning, expected):
    cfg = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0,
                       require_steer_measurement=False, monitor_imu=False)
    m = SafetyMonitor(cfg, now=0.0)
    yaw_rate = 5.0 * math.tan(0.3) / WHEELBASE if turning else 0.0
    t = 0.0
    while t < 3.0:
        m.on_lidar(t)
        m.on_command(t, 0.3)
        m.on_path(t)
        m.on_odom(t, 0.0, 0.0, 5.0, 0.0, yaw_rate, 0.01, 0.01)
        m.on_wheels(t)
        t += 0.05
    assert m.check(t - 0.05) == expected


def test_non_finite_gyro_is_not_read_as_a_steering_fault():
    # The node drops a NaN gyro and trips IMU_STALE. If one comes here all the
    # same, the yaw-rate rule must not blame the steering for it.
    m = SafetyMonitor(YAW_CFG, now=0.0)
    turning = 5.0 * math.tan(0.3) / WHEELBASE
    t = 0.0
    while t < 3.0:
        m.on_lidar(t)
        m.on_command(t, 0.3)
        m.on_path(t)
        m.on_odom(t, 0.0, 0.0, 5.0, 0.0, turning, 0.01, 0.01)
        m.on_imu(t, math.nan)
        m.on_wheels(t)
        t += 0.05
    assert m.check(t - 0.05) == Fault.NONE


# --- A dead mission_manager (#127) ---

def _mission(monitor, start, end, state_armed, status=True, dt=0.05):
    """Drive healthy; mission status at 10 Hz while status is on."""
    t, next_status = start, start
    while t <= end + 1e-9:
        _healthy(monitor, t)
        if status and t >= next_status - 1e-9:
            monitor.on_mission(t, state_armed)
            next_status += 0.1
        t += dt
    return t - dt


def test_mission_status_that_stops_while_armed_is_stale():
    m = SafetyMonitor(CFG, now=0.0)
    last = _mission(m, 0.0, 2.0, state_armed=True)
    m.on_mission(last, True)   # the last status DRIVING sent before dying
    t = _mission(m, last + 0.05, last + CFG.mission_timeout_s - 0.05, True, status=False)
    assert m.check(t) == Fault.NONE
    t = _mission(m, t + 0.05, last + CFG.mission_timeout_s + 0.1, True, status=False)
    assert m.check(t) == Fault.MISSION_STALE


def test_mission_status_that_stops_while_not_armed_is_not_a_fault():
    # OFF, FINISHED and EMERGENCY: the car is not driving, or already stopped.
    m = SafetyMonitor(CFG, now=0.0)
    last = _mission(m, 0.0, 2.0, state_armed=False)
    t = _mission(m, last + 0.05, last + 3.0, False, status=False)
    assert m.check(t) == Fault.NONE


def test_mission_status_that_never_arrives_is_not_a_fault():
    # The manager is still coming up; nothing has armed.
    m = SafetyMonitor(CFG, now=0.0)
    t = _mission(m, 0.0, 3.0, state_armed=True, status=False)
    assert m.check(t) == Fault.NONE


def test_a_status_that_leaves_the_armed_states_clears_the_check():
    m = SafetyMonitor(CFG, now=0.0)
    last = _mission(m, 0.0, 1.0, state_armed=True)
    m.on_mission(last + 0.1, False)   # FINISHED, then the manager exits
    t = _mission(m, last + 0.15, last + 2.0, False, status=False)
    assert m.check(t) == Fault.NONE


def test_dead_mission_manager_ranks_above_the_command():
    m = SafetyMonitor(CFG, now=0.0)
    last = _mission(m, 0.0, 1.0, state_armed=True)
    # pure_pursuit dies too: the command and the status both stop.
    t = last
    while t < last + 1.0:
        t += 0.02
        m.on_lidar(t)
        m.on_steering(t, 0.0)
        m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
        _sensors(m, t)
    assert m.check(t) == Fault.MISSION_STALE


def _yaw_tick(m, t, gyro):
    """Command 0.3 rad on the yaw-rate rule; the gyro says how much the car turns."""
    m.on_lidar(t)
    m.on_command(t, 0.3)
    m.on_path(t)
    m.on_odom(t, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
    m.on_imu(t, gyro)
    m.on_wheels(t)


def test_a_gap_in_the_gyro_restarts_the_mismatch_window():
    # 0.85 s of mismatch, a 4 s gap of NaN gyro samples, then one more
    # mismatching sample: the gap does not count as mismatch.
    m = SafetyMonitor(YAW_CFG, now=0.0)
    t = 0.0
    while t < 0.9:
        _yaw_tick(m, t, 0.0)
        t += 0.05
    while t < 4.9:
        _yaw_tick(m, t, math.nan)
        t += 0.05
    _yaw_tick(m, t, 0.0)
    assert m.check(t) == Fault.NONE
    end = t + YAW_CFG.steer_window_s + 0.1
    while t < end:
        t += 0.05
        _yaw_tick(m, t, 0.0)
    assert m.check(t) == Fault.STEER_TRACKING


# --- The planner's cone map (Sim v2's frozen-map stop) ---

NO_LIDAR_CFG = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0, monitor_lidar=False)


def _perceive(m, start, end, cloud=lambda t: True, stamp=lambda t: t, driving=True,
              dt=0.05):
    """
    Tick at 20 Hz with every other stream fresh; return the first fault seen.

    A cloud arrives when cloud(t), and a cone map stamped stamp(t) (None: no
    map). Each tick also carries the mission status, DRIVING when driving.
    """
    for i in range(round((end - start) / dt) + 1):
        t = round(start + i * dt, 9)
        m.on_mission(t, True, driving)
        m.on_command(t, 0.0)
        m.on_path(t)
        m.on_steering(t, 0.0)
        m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
        _sensors(m, t)
        if cloud(t):
            m.on_lidar(t)
        m.on_cone_map(t, stamp(t))
        fault = m.check(t)
        if fault != Fault.NONE:
            return t, fault
    return None


def test_cone_map_that_advances_with_the_lidar_never_trips():
    m = SafetyMonitor(CFG, now=0.0)
    assert _perceive(m, 0.0, 30.0) is None


@pytest.mark.parametrize('frozen', ['republished', 'silent'])
def test_cone_map_that_stops_while_clouds_arrive_trips(frozen):
    # odom_nan_v8_r2: the detector kept mapping, the planner's map did not
    # move. Fusion's timer republishing the old map is no fresher than silence.
    m = SafetyMonitor(CFG, now=0.0)
    if frozen == 'republished':
        def stamp(t):
            return min(t, 5.0)
    else:
        def stamp(t):
            return t if t <= 5.0 else None
    t, fault = _perceive(m, 0.0, 10.0, stamp=stamp)
    assert fault == Fault.PERCEPTION_STALE
    assert t == pytest.approx(5.0 + CFG.perception_timeout_s + 0.05)


@pytest.mark.parametrize('cfg, gap', [
    (CFG, 0.25),
    # A CPU-rendered machine's LiDAR (#123): a long gap under its timeout.
    (SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0, lidar_timeout_s=1.5), 1.4),
])
def test_a_lidar_gap_under_its_timeout_never_trips_the_map(cfg, gap):
    # The map stands still with the LiDAR, for longer than the map timeout
    # on a CPU-rendered machine, and catches up with the next cloud.
    m = SafetyMonitor(cfg, now=0.0)

    def cloud(t):
        return not any(s < t < s + gap for s in (5.0, 10.0, 15.0))
    assert _perceive(m, 0.0, 20.0, cloud=cloud,
                     stamp=lambda t: t if cloud(t) else None) is None


def test_a_dead_lidar_is_lidar_stale_not_perception_stale():
    m = SafetyMonitor(CFG, now=0.0)
    t, fault = _perceive(m, 0.0, 10.0, cloud=lambda t: t < 5.0,
                         stamp=lambda t: t if t < 5.0 else None)
    assert fault == Fault.LIDAR_STALE


def test_no_map_is_a_fault_only_while_driving():
    # A course with no cones in view must not withhold the heartbeat READY waits
    # for. The car then has no path, so it does not get to READY anyway.
    m = SafetyMonitor(CFG, now=0.0)
    assert _perceive(m, 0.0, 10.0, stamp=lambda t: None, driving=False) is None
    # DRIVING with no map ever: driving blind.
    t, fault = _perceive(m, 10.05, 11.0, stamp=lambda t: None)
    assert (t, fault) == (pytest.approx(10.05), Fault.PERCEPTION_STALE)


def test_a_map_that_stops_is_a_fault_before_driving_too():
    # #684: the detector died in front of the course. The planner still sends its
    # path from the old map, so only the age of the map shows it.
    m = SafetyMonitor(CFG, now=0.0)
    t, fault = _perceive(m, 0.0, 10.0, stamp=lambda t: min(t, 5.0), driving=False)
    assert fault == Fault.PERCEPTION_STALE
    assert t == pytest.approx(5.0 + CFG.perception_timeout_s + 0.05)


@pytest.mark.parametrize('empty', [None, 0.0])
def test_an_empty_map_ends_the_fault_only_before_driving(empty):
    # The detector clears its map after a reset. It is alive, and sees no cone yet.
    m = SafetyMonitor(CFG, now=0.0)

    def cleared(t):
        return t if t <= 5.0 else empty
    assert _perceive(m, 0.0, 10.0, stamp=cleared, driving=False) is None
    t, fault = _perceive(m, 10.05, 11.0, stamp=cleared)
    assert (t, fault) == (pytest.approx(10.05), Fault.PERCEPTION_STALE)


def test_a_map_from_before_driving_still_counts():
    m = SafetyMonitor(CFG, now=0.0)
    assert _perceive(m, 0.0, 5.0, driving=False) is None
    assert _perceive(m, 5.05, 6.0, stamp=lambda t: 5.0) is None
    t, fault = _perceive(m, 6.05, 7.0, stamp=lambda t: 5.0)
    assert (t, fault) == (pytest.approx(6.05), Fault.PERCEPTION_STALE)


def test_a_restarted_map_with_older_stamps_still_advances():
    m = SafetyMonitor(CFG, now=0.0)
    assert _perceive(m, 0.0, 20.0, stamp=lambda t: t if t < 5.0 else t - 4.9) is None


@pytest.mark.parametrize('stamp', [None, 0.0, math.nan])
def test_a_map_without_cones_or_a_stamp_is_not_fresh(stamp):
    m = SafetyMonitor(CFG, now=0.0)
    m.on_cone_map(1.0, 1.0)
    m.on_cone_map(2.0, stamp)
    assert m._last_cone_map == 1.0


def test_without_the_lidar_check_the_map_age_itself_counts():
    m = SafetyMonitor(NO_LIDAR_CFG, now=0.0)
    t, fault = _perceive(m, 0.0, 10.0, cloud=lambda t: False, stamp=lambda t: min(t, 5.0))
    assert fault == Fault.PERCEPTION_STALE
    assert t == pytest.approx(5.0 + CFG.perception_timeout_s + 0.05)
    # A clock that jumped backwards leaves the map in the future: stale.
    m = SafetyMonitor(NO_LIDAR_CFG, now=0.0)
    assert _perceive(m, 0.0, 5.0, cloud=lambda t: False) is None
    assert _perceive(m, 1.0, 1.0, cloud=lambda t: False,
                     stamp=lambda t: None)[1] == Fault.PERCEPTION_STALE


def test_perception_check_can_be_off():
    cfg = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0, monitor_perception=False)
    m = SafetyMonitor(cfg, now=0.0)
    assert _perceive(m, 0.0, 10.0, stamp=lambda t: None) is None


def test_stale_pose_ranks_above_a_stale_map():
    # The detector registers clouds on the pose, so a dead EKF explains the map.
    m = SafetyMonitor(CFG, now=0.0)
    assert _perceive(m, 0.0, 5.0) is None
    t = 5.0
    while t < 6.5:
        t += 0.05
        m.on_mission(t, True, True)
        m.on_lidar(t)
        m.on_command(t, 0.0)
        m.on_path(t)
        m.on_steering(t, 0.0)
        _sensors(m, t)
    assert m.check(t) == Fault.ODOM_STALE


# --- The path, a LiDAR that sees nothing, and limits that are no limits (#614) ---

def _tick(monitor, t, state='DRIVING', path=True, **lidar):
    """Feed every stream but the ones that a case stops, and check."""
    monitor.on_mission(t, state in ('READY', 'DRIVING'), state == 'DRIVING')
    monitor.on_lidar(t, **lidar)
    monitor.on_cone_map(t, t)
    monitor.on_command(t, 0.0)
    if path:
        monitor.on_path(t)
    monitor.on_steering(t, 0.0)
    monitor.on_odom(t, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01)
    _sensors(monitor, t)
    return monitor.check(t)


@pytest.mark.parametrize('state', ['OFF', 'READY', 'DRIVING', 'FINISHED'])
def test_a_planner_that_stops_trips(state):
    m = SafetyMonitor(CFG, now=0.0)
    for i in range(101):
        assert _tick(m, 0.05 * i, state) == Fault.NONE
    # The last path came at 5.0 s. 0.6 s is two paths missed at 5 Hz.
    assert _tick(m, 5.59, state, path=False) == Fault.NONE
    assert _tick(m, 5.61, state, path=False) == Fault.PATH_STALE
    assert _tick(m, 5.66, state) == Fault.NONE


def test_a_path_that_never_arrives_is_stale():
    m = SafetyMonitor(CFG, now=0.0)
    assert _tick(m, 0.59, 'OFF', path=False) == Fault.NONE
    assert _tick(m, 0.61, 'OFF', path=False) == Fault.PATH_STALE


def test_a_path_at_the_rate_of_the_planner_with_one_lost_never_trips():
    m = SafetyMonitor(CFG, now=0.0)
    for i in range(400):
        # 5 Hz, and every tenth path is lost.
        assert _tick(m, 0.05 * i, path=i % 4 == 0 and i % 40 != 20) == Fault.NONE


@pytest.mark.parametrize('state', ['OFF', 'READY', 'DRIVING', 'FINISHED'])
def test_a_lidar_that_sees_nothing_trips_although_its_clouds_arrive(state):
    # The detector sends its old map with a new stamp for such a cloud, so the
    # map is fresh here too.
    m = SafetyMonitor(CFG, now=0.0)
    for i in range(101):
        assert _tick(m, 0.05 * i, state) == Fault.NONE
    assert _tick(m, 5.29, state, sees=False) == Fault.NONE
    assert _tick(m, 5.31, state, sees=False) == Fault.LIDAR_BLIND
    assert _tick(m, 5.36, state) == Fault.NONE


def test_a_lidar_that_never_sees_anything_trips():
    m = SafetyMonitor(CFG, now=0.0)
    assert _tick(m, 0.29, 'OFF', sees=False) == Fault.NONE
    assert _tick(m, 0.31, 'OFF', sees=False) == Fault.LIDAR_BLIND


def test_two_clouds_without_a_view_do_not_trip():
    m = SafetyMonitor(CFG, now=0.0)
    for i in range(300):
        assert _tick(m, 0.1 * i, sees=i % 10 not in (4, 5)) == Fault.NONE


def test_a_blind_lidar_is_ignored_with_its_check_off():
    m = SafetyMonitor(NO_LIDAR_CFG, now=0.0)
    for i in range(20):
        assert _tick(m, 0.1 * i, sees=False) == Fault.NONE


@pytest.mark.parametrize('delay, fresh', [
    (0.0, True), (0.499, True), (0.501, False), (2.0, False), (9.0, False),
    (-0.499, True), (-0.501, False), (math.nan, False), (math.inf, False)])
def test_a_cloud_far_from_its_stamp_is_not_fresh(delay, fresh):
    m = SafetyMonitor(CFG, now=0.0)
    assert _tick(m, 0.0) == Fault.NONE
    faults = [_tick(m, 0.1 * i, delay=delay) for i in range(1, 6)]
    if fresh:
        assert faults == [Fault.NONE] * 5
    else:
        assert faults[1] == Fault.NONE
        assert faults[3:] == [Fault.LIDAR_STALE] * 2


NOT_NEGATIVE = ('max_position_std_m', 'steer_lag_s', 'steer_angle_tol_rad',
                'steer_angle_window_s', 'steer_min_speed_mps', 'steer_yaw_rate_tol',
                'steer_rel_tol', 'steer_window_s')
NO_LIMIT_IS_INFINITE = ('max_steer_rate_rad_s', 'max_steer_rad')
LIMITS = tuple(name for name in vars(SafetyConfig)
               if not name.startswith('_') and isinstance(getattr(CFG, name), float))


def test_the_limits_below_are_all_the_limits():
    assert len(LIMITS) == 24
    assert set(NOT_NEGATIVE + NO_LIMIT_IS_INFINITE) < set(LIMITS)


@pytest.mark.parametrize('name', LIMITS)
def test_a_limit_that_would_turn_its_check_off_is_refused(name):
    # Every comparison with NaN is false, so such a check never trips.
    def monitor(value):
        numbers = {'wheelbase_m': WHEELBASE, 'max_speed_mps': 15.0, name: value}
        return SafetyMonitor(SafetyConfig(**numbers), now=0.0)
    refused = [math.nan, -math.inf, -0.1]
    allowed = [0.1, 1e6]
    (allowed if name in NO_LIMIT_IS_INFINITE else refused).append(math.inf)
    (allowed if name in NOT_NEGATIVE else refused).append(0.0)
    for value in refused:
        with pytest.raises(ValueError, match=f'^{name} must be'):
            monitor(value)
    for value in allowed:
        monitor(value)


# --- Priority, limits and the steering windows ---

def _feed_odom(monitor, t, **fields):
    """Feed one odometry sample: healthy, but for the fields given."""
    odom = {'x': 0.0, 'y': 0.0, 'vx': 5.0, 'vy': 0.0, 'yaw_rate': 0.0,
            'var_x': 0.01, 'var_y': 0.01}
    odom.update(fields)
    monitor.on_odom(t, **odom)


def test_the_checks_rank_in_one_fixed_order():
    # Every check has a fault. The checks then recover one by one from the top
    # of the list, and each recovery shows the next fault. Each step checks
    # twice, because a fault without a new sample is still a fault.
    m = SafetyMonitor(CFG, now=0.0)

    def expect(fault):
        assert [m.check(10.0), m.check(10.0)] == [fault, fault]
    outside = CFG.geofence_radius_m + 1.0
    m.on_mission(0.0, True, True)
    _feed_odom(m, 0.0)
    _feed_odom(m, 0.1, x=outside)
    _feed_odom(m, 0.1, x=math.nan)
    m.on_command(0.1, math.inf)
    expect(Fault.ODOM_STALE)
    _feed_odom(m, 10.0, x=math.nan)
    expect(Fault.EKF_DIVERGED)
    _feed_odom(m, 10.0, x=outside)
    expect(Fault.IMU_STALE)
    m.on_imu(10.0, 0.0)
    expect(Fault.WHEEL_STALE)
    m.on_wheels(10.0)
    expect(Fault.MISSION_STALE)
    m.on_mission(10.0, True, True)
    expect(Fault.CMD_STALE)
    m.on_command(10.0, math.inf)
    expect(Fault.CMD_INVALID)
    m.on_command(10.0, 0.0)
    expect(Fault.LIDAR_STALE)
    m.on_lidar(10.0, sees=False)
    expect(Fault.LIDAR_BLIND)
    m.on_lidar(10.0)
    expect(Fault.PATH_STALE)
    m.on_path(10.0)
    expect(Fault.PERCEPTION_STALE)
    # Without a map, the map check ends with DRIVING and comes back with it.
    m.on_mission(10.0, True, False)
    expect(Fault.GEOFENCE)
    m.on_mission(10.0, True, True)
    expect(Fault.PERCEPTION_STALE)
    m.on_cone_map(10.0, 10.0)
    expect(Fault.GEOFENCE)
    _feed_odom(m, 10.0)
    expect(Fault.STEER_TRACKING)
    m.on_steering(10.0, 0.0)
    expect(Fault.NONE)


@pytest.mark.parametrize('odom, expected', [
    ({'vx': 19.0}, Fault.NONE),
    ({'vx': 21.0}, Fault.EKF_DIVERGED),
    ({'vx': -21.0}, Fault.EKF_DIVERGED),
    ({'vx': 15.0, 'vy': 15.0}, Fault.EKF_DIVERGED),
    ({'var_x': 1.9 ** 2}, Fault.NONE),
    ({'var_x': 2.1 ** 2}, Fault.EKF_DIVERGED),
    ({'var_y': 2.1 ** 2}, Fault.EKF_DIVERGED),
])
def test_the_speed_and_the_uncertainty_have_their_own_limits(odom, expected):
    # The limits are 2 x 10 m/s in any direction and a 2 m standard deviation
    # on either axis. The estimate reports a variance.
    cfg = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=10.0,
                       max_position_std_m=2.0, max_speed_factor=2.0)
    m = SafetyMonitor(cfg, now=0.0)
    _feed_odom(m, 0.0, **odom)
    assert m.check(0.0) == expected


def test_steering_to_the_right_is_checked_like_the_left():
    # The cases above turn left. These are the same turns to the right.
    m = SafetyMonitor(RATE_CFG, now=0.0)
    assert _steer_run(m, lambda t: -0.5 if t >= 1.0 else 0.0,
                      lambda t: -min(0.5, max(0.0, t - 1.0)), 4.0) is None
    lock_cfg = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0, max_steer_rad=0.55)
    m = SafetyMonitor(lock_cfg, now=0.0)
    assert _steer_run(m, lambda t: -0.7, lambda t: -0.55, 3.0) is None
    m = SafetyMonitor(CFG, now=0.0)
    trip = _steer_run(m, lambda t: -0.1 - 0.1 * t, lambda t: -0.1, 3.0)
    visible = CFG.steer_angle_tol_rad / 0.1 + CFG.steer_lag_s
    assert trip == pytest.approx(visible + CFG.steer_angle_window_s, abs=0.05)


def test_the_reference_starts_where_the_wheels_are():
    # At 1 rad/s a reference that starts 0.5 rad away from the wheels needs
    # 0.5 s to arrive, and the rule trips after 0.2 s. The wheels are at 0.5 rad
    # at the first sample, and at 0 when a bad command ends.
    m = SafetyMonitor(RATE_CFG, now=0.0)

    def commands(t):
        if t < 1.0:
            return 0.5
        return math.nan if t < 2.0 else 0.0
    assert _steer_run(m, commands, lambda t: 0.5 if t < 1.0 else 0.0, 3.0) is None
    # A sim reset starts the clock at 0 again, with the wheels at -0.5 rad.
    assert _steer_run(m, lambda t: -0.5, lambda t: -0.5, 1.0) is None


# The rules that can find a steering fault: the measured angle, required or
# not, and the yaw rate when no angle ever arrives. Each has its own window.
STEERING_RULES = pytest.mark.parametrize('cfg, measured, window', [
    pytest.param(CFG, True, CFG.steer_angle_window_s, id='required angle'),
    pytest.param(YAW_CFG, True, YAW_CFG.steer_angle_window_s, id='optional angle'),
    pytest.param(YAW_CFG, False, YAW_CFG.steer_window_s, id='yaw rate'),
])


def _steer_ticks(monitor, measured, window, start, ticks, follows):
    """
    Command 0.3 rad for some ticks of a tenth of the window; return the end and the last fault.

    The car follows, or the rule's own sensor shows a mismatch. A NaN angle is
    a mismatch at any reference.
    """
    turning = 5.0 * math.tan(0.3) / WHEELBASE
    t, fault = start, Fault.NONE
    for _ in range(ticks):
        t += window / 10.0
        monitor.on_lidar(t)
        monitor.on_command(t, 0.3)
        monitor.on_path(t)
        _feed_odom(monitor, t)
        monitor.on_wheels(t)
        monitor.on_imu(t, turning if follows or measured else 0.0)
        if measured:
            monitor.on_steering(t, 0.3 if follows else math.nan)
        fault = monitor.check(t)
    return t, fault


@STEERING_RULES
def test_a_steering_mismatch_counts_only_while_it_lasts(cfg, measured, window):
    m = SafetyMonitor(cfg, now=0.0)
    t, fault = _steer_ticks(m, measured, window, 0.0, 5, follows=True)
    assert fault == Fault.NONE
    # Two mismatches of 0.7 windows do not add up to one of 1.4.
    t, fault = _steer_ticks(m, measured, window, t, 7, follows=False)
    assert fault == Fault.NONE
    t, fault = _steer_ticks(m, measured, window, t, 1, follows=True)
    assert fault == Fault.NONE
    t, fault = _steer_ticks(m, measured, window, t, 7, follows=False)
    assert fault == Fault.NONE
    # The second one goes on past its window, and ends when the car follows.
    t, fault = _steer_ticks(m, measured, window, t, 5, follows=False)
    assert fault == Fault.STEER_TRACKING
    t, fault = _steer_ticks(m, measured, window, t, 1, follows=True)
    assert fault == Fault.NONE


@STEERING_RULES
def test_a_steering_mismatch_counts_again_after_a_clock_reset(cfg, measured, window):
    # A mismatch starts at 100 s, and a sim reset takes the clock back to 0.
    # The window must not wait until the clock reaches 100 s again.
    m = SafetyMonitor(cfg, now=0.0)
    _, fault = _steer_ticks(m, measured, window, 100.0, 3, follows=False)
    assert fault == Fault.NONE
    _, fault = _steer_ticks(m, measured, window, 0.0, 12, follows=False)
    assert fault == Fault.STEER_TRACKING


@pytest.mark.parametrize('speed, command, error, expected', [
    (5.0, 0.3, 0.4, Fault.NONE),
    (5.0, 0.3, 0.6, Fault.STEER_TRACKING),
    (5.0, 0.03, 0.1, Fault.NONE),
    (5.0, 0.03, 0.2, Fault.STEER_TRACKING),
    (-5.0, 0.3, 0.4, Fault.NONE),
    (-5.0, 0.3, 0.6, Fault.STEER_TRACKING),
])
def test_the_yaw_rate_band_is_the_wider_of_its_two_tolerances(speed, command, error, expected):
    # At 5 m/s, 0.3 rad gives 1.0 rad/s and a relative band of 0.5 rad/s.
    # 0.03 rad gives 0.1 rad/s, where the absolute band of 0.15 rad/s is wider.
    cfg = SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0,
                       require_steer_measurement=False, steer_yaw_rate_tol=0.15,
                       steer_rel_tol=0.5)
    m = SafetyMonitor(cfg, now=0.0)
    yaw_rate = speed * math.tan(command) / WHEELBASE + error
    t = 0.0
    while t < cfg.steer_window_s + 0.2:
        t += 0.05
        m.on_lidar(t)
        m.on_command(t, command)
        m.on_path(t)
        _feed_odom(m, t, vx=speed)
        _sensors(m, t, yaw_rate)
    assert m.check(t) == expected
