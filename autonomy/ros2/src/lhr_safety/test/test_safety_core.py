"""
safety_core's glue: mission state, arming, the geofence anchor, reset, status.

The checks and the latch have their own tests; these cover what the core
adds between them. test_safety_core.cpp runs the same cases in C++ under the
same names.
"""

from lhr_safety_core import Fault, SafetyConfig, SafetyCore, status_fields
import pytest

WHEELBASE = 1.5494
# Each mission state, whether it arms the checks, and whether it is DRIVING.
STATES = [
    ('OFF', False, False),
    ('READY', True, False),
    ('DRIVING', True, True),
    ('FINISHED', False, False),
    ('EMERGENCY', False, False),
]


def _config():
    """Return the default thresholds."""
    return SafetyConfig(wheelbase_m=WHEELBASE, max_speed_mps=15.0)


def _core():
    """Start a core on the default thresholds at t = 0."""
    return SafetyCore(_config(), 0.0)


def _feed(core, t, x=0.0, y=0.0, cone_map=True):
    """Feed every stream fresh at (x, y), the cone map too unless cone_map is off."""
    m = core.monitor
    m.on_lidar(t)
    if cone_map:
        m.on_cone_map(t, t)
    m.on_command(t, 0.0)
    m.on_path(t)
    m.on_steering(t, 0.0)
    m.on_odom(t, x, y, 5.0, 0.0, 0.0, 0.01, 0.01)
    m.on_imu(t, 0.0)
    m.on_wheels(t)


def _step(core, t, state, x=0.0, y=0.0):
    """Feed every stream and the mission status, then tick once."""
    _feed(core, t, x, y)
    core.on_mission_status(t, state)
    return core.tick(t)


def _trip(core):
    """Arm in DRIVING, then trip on one diverged odometry sample; return the time."""
    t = 0.0
    for _ in range(3):
        t += 0.05
        _step(core, t, 'DRIVING')
    t += 0.05
    _feed(core, t)
    core.monitor.on_odom(t, 0.0, 0.0, 400.0, 0.0, 0.0, 0.01, 0.01)
    core.on_mission_status(t, 'DRIVING')
    tick = core.tick(t)
    assert tick.decision.newly_tripped and tick.live == Fault.EKF_DIVERGED
    return t


def test_the_mission_state_is_what_the_manager_last_said():
    core = _core()
    assert core.mission_state == ''
    t = 0.0
    for state, _, _ in STATES:
        t += 0.05
        tick = _step(core, t, state)
        assert core.mission_state == state
        assert tick.mission_state == state


@pytest.mark.parametrize('state, armed', [(s, a) for s, a, _ in STATES])
def test_only_ready_and_driving_arm_the_checks(state, armed):
    # One status, then silence: only an armed state makes the silence a
    # fault, and only an armed state lets that fault trip the latch.
    core = _core()
    _feed(core, 0.0)
    core.on_mission_status(0.0, state)
    t = 0.0
    while t < 1.0:
        t += 0.05
        _feed(core, t)
        tick = core.tick(t)
    expected = Fault.MISSION_STALE if armed else Fault.NONE
    assert tick.live == expected
    assert core.latch.tripped == expected
    assert tick.decision.emergency == armed


@pytest.mark.parametrize('state, driving', [(s, d) for s, _, d in STATES])
def test_a_course_with_no_cones_is_a_fault_only_while_driving(state, driving):
    # No cone map ever and the status fresh: only DRIVING follows a path,
    # so only DRIVING needs a map.
    core = _core()
    t = 0.0
    while t < 2.0:
        t += 0.05
        _feed(core, t, cone_map=False)
        core.on_mission_status(t, state)
        tick = core.tick(t)
    assert tick.live == (Fault.PERCEPTION_STALE if driving else Fault.NONE)


def test_a_finished_car_stands_for_minutes_and_nothing_trips():
    # #650: the car stops hard at the finish, and then the crew stops the
    # sensors one by one. Its emergency brake is on, so nothing here is new.
    core = _core()
    t = 0.0
    for _ in range(40):
        t += 0.05
        assert not _step(core, t, 'DRIVING').decision.emergency
    for i in range(20 * 600):
        t += 0.05
        if i < 20 * 60:
            core.on_mission_status(t, 'FINISHED')
        tick = core.tick(t)
        assert not tick.decision.emergency
    assert core.latch.tripped == Fault.NONE
    # The missing streams show in the status and hold the heartbeat back.
    assert tick.live != Fault.NONE and tick.decision.heartbeat is None


def test_a_trip_from_the_end_of_driving_goes_on_in_finished():
    # The fault and the FINISHED status cross on the way. The mission manager
    # has to hear about the trip, so the run does not end as a good one.
    core = _core()
    t = _trip(core)
    for _ in range(100):
        t += 0.05
        tick = _step(core, t, 'FINISHED')
        assert tick.decision.emergency and tick.decision.heartbeat is None
    assert core.latch.tripped == Fault.EKF_DIVERGED


@pytest.mark.parametrize('arming_state', ['READY', 'DRIVING'])
def test_the_geofence_is_anchored_where_the_car_arms(arming_state):
    # Booted at the origin and moved 700 m before arming: no fence yet, so
    # nothing trips, and the first armed tick centres it where the car is.
    core = _core()
    radius = _config().geofence_radius_m
    assert _step(core, 0.05, 'OFF', x=0.0, y=0.0).live == Fault.NONE
    assert _step(core, 0.1, 'OFF', x=500.0, y=500.0).live == Fault.NONE
    tick = _step(core, 0.15, arming_state, x=500.0, y=500.0)
    assert tick.decision.newly_armed and tick.live == Fault.NONE
    # Staying armed is no new edge, so the fence stays where it was set.
    tick = _step(core, 0.2, 'DRIVING', x=500.0 + radius - 1.0, y=500.0)
    assert not tick.decision.newly_armed and tick.live == Fault.NONE
    tick = _step(core, 0.25, 'DRIVING', x=500.0 + radius + 1.0, y=500.0)
    assert tick.live == Fault.GEOFENCE
    assert tick.decision.newly_tripped and core.latch.tripped == Fault.GEOFENCE


def test_the_fence_comes_back_when_the_car_arms_again_between_two_ticks():
    # #614: no tick sees the OFF, so the latch sees no new arming. The fence
    # of the first arming is gone, and the second one must bring its own.
    core = _core()
    radius = _config().geofence_radius_m
    assert _step(core, 0.05, 'DRIVING').decision.newly_armed
    core.on_mission_status(0.06, 'OFF')
    tick = _step(core, 0.1, 'DRIVING', x=10.0)
    assert not tick.decision.newly_armed and tick.live == Fault.NONE
    assert _step(core, 0.15, 'DRIVING', x=9.0 + radius).live == Fault.NONE
    assert _step(core, 0.2, 'DRIVING', x=11.0 + radius).live == Fault.GEOFENCE


def test_a_car_that_is_armed_before_its_first_pose_gets_a_fence():
    # #614: safety_node starts while the mission is DRIVING, and its first
    # tick comes before the first odometry.
    core = _core()
    radius = _config().geofence_radius_m
    core.on_mission_status(0.01, 'DRIVING')
    assert core.tick(0.05).decision.newly_armed
    assert _step(core, 0.1, 'DRIVING', x=500.0).live == Fault.NONE
    assert _step(core, 0.15, 'DRIVING', x=499.0 + radius).live == Fault.NONE
    assert _step(core, 0.2, 'DRIVING', x=501.0 + radius).live == Fault.GEOFENCE


@pytest.mark.parametrize('tripped', [False, True])
def test_after_an_e_stop_a_tow_and_a_reset_the_car_arms_where_it_stands(tripped):
    # #395: armed at the origin, e-stopped (from the pit, or by a trip
    # here), towed 400 m in EMERGENCY, then reset. The fence went with the
    # arming, so the heartbeat that mission_manager waits for in OFF comes
    # back, and the arming tick centres a new fence where the car stands.
    core = _core()
    radius = _config().geofence_radius_m
    t = _trip(core) if tripped else 0.05
    if not tripped:
        assert _step(core, t, 'DRIVING').decision.newly_armed
    for x in (0.0, 100.0, 200.0, 300.0, 400.0):
        t += 0.05
        tick = _step(core, t, 'EMERGENCY', x=x)
        assert tick.live == Fault.NONE
        assert tick.decision.emergency == tripped
    assert core.on_reset(True) == (Fault.EKF_DIVERGED if tripped else Fault.NONE)
    t += 0.05
    tick = _step(core, t, 'OFF', x=400.0)
    assert tick.live == Fault.NONE and not tick.decision.emergency
    assert tick.decision.heartbeat is not None
    # The status that arms the car centres the fence where it stands.
    t += 0.05
    tick = _step(core, t, 'READY', x=400.0)
    assert tick.decision.newly_armed and tick.live == Fault.NONE
    assert not tick.decision.newly_tripped and tick.decision.heartbeat is not None
    t += 0.05
    tick = _step(core, t, 'DRIVING', x=400.0 + radius - 1.0)
    assert tick.live == Fault.NONE
    t += 0.05
    tick = _step(core, t, 'DRIVING', x=400.0 + radius + 1.0)
    assert tick.live == Fault.GEOFENCE and tick.decision.newly_tripped


def test_a_geofence_trip_stays_latched_and_a_reset_arms_where_the_car_stopped():
    # The fence trip latches until a reset, like any trip. Once disarmed the
    # fence is gone, so after the reset the car can arm where it stopped,
    # outside the old fence, with a new fence centred there.
    core = _core()
    radius = _config().geofence_radius_m
    assert _step(core, 0.05, 'DRIVING').decision.newly_armed
    tick = _step(core, 0.1, 'DRIVING', x=radius + 1.0)
    assert tick.live == Fault.GEOFENCE and tick.decision.newly_tripped
    tick = _step(core, 0.15, 'EMERGENCY', x=radius + 5.0)
    assert tick.live == Fault.NONE and tick.decision.shown == Fault.GEOFENCE
    assert tick.decision.emergency and tick.decision.heartbeat is None
    assert core.on_reset(True) == Fault.GEOFENCE
    tick = _step(core, 0.2, 'OFF', x=radius + 5.0)
    assert not tick.decision.emergency and tick.decision.heartbeat is not None
    tick = _step(core, 0.25, 'READY', x=radius + 5.0)
    assert tick.decision.newly_armed and tick.live == Fault.NONE
    tick = _step(core, 0.3, 'DRIVING', x=2.0 * radius + 4.0)
    assert tick.live == Fault.NONE
    tick = _step(core, 0.35, 'DRIVING', x=2.0 * radius + 6.0)
    assert tick.live == Fault.GEOFENCE


def test_a_reset_of_false_clears_nothing():
    core = _core()
    assert core.on_reset(False) == Fault.NONE
    t = _trip(core)
    assert core.on_reset(False) == Fault.NONE
    assert core.latch.tripped == Fault.EKF_DIVERGED
    tick = _step(core, t + 0.05, 'DRIVING')
    assert tick.decision.emergency and tick.decision.heartbeat is None


def test_a_reset_returns_what_was_latched_and_the_heartbeat_resumes():
    core = _core()
    t = _trip(core)
    beats = core.latch.counter
    assert core.on_reset(True) == Fault.EKF_DIVERGED
    assert core.latch.tripped == Fault.NONE
    tick = _step(core, t + 0.05, 'DRIVING')
    assert not tick.decision.emergency and tick.decision.shown == Fault.NONE
    assert tick.decision.heartbeat == beats + 1
    # Nothing is left to clear.
    assert core.on_reset(True) == Fault.NONE


def test_while_latched_live_is_what_the_checks_see_and_shown_is_what_tripped():
    core = _core()
    t = _trip(core)
    tick = _step(core, t + 0.05, 'DRIVING')
    assert tick.live == Fault.NONE
    assert tick.decision.shown == Fault.EKF_DIVERGED
    assert tick.decision.emergency and not tick.decision.newly_tripped
    assert tick.decision.heartbeat is None


def test_the_counter_counts_heartbeats():
    # It stands still while a fault holds the heartbeat back, armed or not,
    # and picks up where it was.
    core = _core()
    for i in (1, 2, 3):
        tick = _step(core, 0.05 * i, 'OFF')
        assert tick.decision.heartbeat == i and tick.counter == i
    _feed(core, 0.2)
    core.monitor.on_odom(0.2, 0.0, 0.0, 400.0, 0.0, 0.0, 0.01, 0.01)
    tick = core.tick(0.2)
    assert tick.live == Fault.EKF_DIVERGED and not tick.decision.emergency
    assert tick.decision.heartbeat is None and tick.counter == 3
    tick = _step(core, 0.25, 'OFF')
    assert tick.decision.heartbeat == 4 and tick.counter == 4
    assert core.latch.counter == 4


def test_a_step_of_the_stamp_clock_trips():
    core = _core()
    _step(core, 0.05, 'DRIVING')
    assert core.tick(0.1, stamp=1000.1).live == Fault.CLOCK_STEP
    # One clock for both cannot step against itself.
    core = _core()
    _step(core, 0.05, 'DRIVING')
    assert core.tick(0.1).live == Fault.NONE


def test_status_fields_when_healthy():
    core = _core()
    level, message, values = status_fields(_step(core, 0.05, 'READY'))
    assert (level, message) == ('OK', 'NONE')
    assert values == [('code', '0'), ('latched', 'False'), ('live', 'NONE'),
                      ('heartbeat', '1'), ('mission_state', 'READY')]


def test_status_fields_for_a_fault_before_arming():
    # The manager has said nothing yet and the odometry never came.
    core = _core()
    level, message, values = status_fields(core.tick(0.3))
    assert (level, message) == ('ERROR', 'ODOM_STALE')
    assert values == [('code', '1'), ('latched', 'False'), ('live', 'ODOM_STALE'),
                      ('heartbeat', '0'), ('mission_state', '')]


def test_status_fields_while_latched():
    # The message and the code say what tripped; live, what the checks see now.
    core = _core()
    t = _trip(core)
    level, message, values = status_fields(_step(core, t + 0.05, 'DRIVING'))
    assert (level, message) == ('ERROR', 'EKF_DIVERGED')
    assert values == [('code', '2'), ('latched', 'True'), ('live', 'NONE'),
                      ('heartbeat', '3'), ('mission_state', 'DRIVING')]
