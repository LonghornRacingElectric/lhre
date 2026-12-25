"""What ends or prevents a drive besides an emergency: heartbeat, standstill and mission."""

import math

from lhr_mission_manager_core import (
    ACCEL_FINISH_M, FINISH_STILL_S, HEARTBEAT_GAP_S, HELD_S, MissionConfig, MissionCore,
    PLANNER_CHANGE_S, STANDSTILL_S, STOPPED_MPS)

S = 1_000_000_000  # nanoseconds per second
BEAT = S // 20
TICK = S // 10
GAP = round(HEARTBEAT_GAP_S * S)
READY_AT = 2 * S
STAND = round(STANDSTILL_S * S)
PLANNER_CHANGE = round(PLANNER_CHANGE_S * S)


def _speed(core, speed, x=0.0):
    core.on_odom(x, 0.0, 0.0, 0.0, 0.0, 1.0, speed, 0.0)


def _run(core, start, end, speed=None):
    """Beat at 20 Hz and tick at 10 Hz, from after ``start`` to ``end``."""
    for t in range(start + BEAT, end + 1, BEAT):
        core.on_heartbeat(t)
        if speed is not None:
            _speed(core, speed)
        if (t - start) % TICK == 0:
            core.tick(t)


def _ready(**config):
    """Return a core that became READY at READY_AT, with a heartbeat at that instant."""
    core = MissionCore(MissionConfig(**{
        'ready_hold_sec': 0.0, 'require_safety_heartbeat': True, 'safety_settle_s': 2.0,
        **config}))
    core.on_centerline(1)
    core.on_heartbeat(0)
    _run(core, 0, READY_AT)
    assert core.state == 'READY'
    return core


def _driving(**config):
    """Return a core that began DRIVING at READY_AT, with a heartbeat at that instant."""
    core = _ready(**config)
    core.on_go(True)
    core.tick(READY_AT)
    assert core.state == 'DRIVING'
    return core


def _still(config):
    """Return a core that began DRIVING at 0 with the car at a standstill."""
    mm = MissionCore(config)
    mm.on_centerline(1)
    mm.tick(0)
    mm.on_go(True)
    assert mm.tick(0).state == 'DRIVING'
    return mm


def _notes(tick):
    return [(n.level, n.text) for n in tick.notes]


def test_a_go_with_a_heartbeat_exactly_at_the_limit_starts_the_drive():
    mm = _ready()
    mm.on_go(True)
    assert mm.tick(READY_AT + GAP).state == 'DRIVING'


def test_a_go_just_over_the_limit_goes_back_to_off():
    # The go and the lost heartbeat meet on one tick: the heartbeat wins.
    mm = _ready()
    mm.on_go(True)
    tick = mm.tick(READY_AT + GAP + 1)
    assert _notes(tick) == [('info', 'Safety heartbeat lost in READY'),
                            ('info', 'State: READY -> OFF')]
    assert (tick.state, tick.state_num) == ('OFF', 0.0)


def test_the_go_that_met_a_lost_heartbeat_is_not_used_later():
    mm = _ready()
    mm.on_go(True)
    lost = READY_AT + 3 * TICK
    assert mm.tick(lost).state == 'OFF'
    # READY needs the whole settle time again, and then a new go.
    _run(mm, lost, lost + 2 * S)
    assert mm.state == 'OFF'
    _run(mm, lost + 2 * S, lost + 5 * S)
    assert mm.state == 'READY'
    mm.on_go(True)
    assert mm.tick(lost + 5 * S).state == 'DRIVING'


def test_auto_go_does_not_start_the_drive_without_a_heartbeat():
    mm = _ready(auto_go=True, ready_hold_sec=5.0)
    hold_ends = READY_AT + 5 * S
    _run(mm, READY_AT, hold_ends - 3 * TICK)
    assert mm.state == 'READY'
    assert mm.tick(hold_ends).state == 'OFF'
    # The hold starts again at the next READY.
    _run(mm, hold_ends, hold_ends + 3 * S)
    assert mm.state == 'READY'
    _run(mm, hold_ends + 3 * S, hold_ends + 6 * S)
    assert mm.state == 'READY'
    _run(mm, hold_ends + 6 * S, hold_ends + 8 * S)
    assert mm.state == 'DRIVING'


def test_a_waiting_car_goes_back_to_off_without_a_go():
    # OFF releases the brake that the simulated plants hold after a gap.
    mm = _ready()
    assert mm.tick(READY_AT + GAP).state == 'READY'
    assert mm.tick(READY_AT + GAP + 1).state == 'OFF'
    # The path is still known, so only the heartbeat holds the car there.
    assert mm.path_available
    assert _notes(mm.tick(READY_AT + GAP + TICK)) == [
        ('info', 'Waiting for a steady safety heartbeat before READY')]


def test_driving_goes_on_at_the_limit_and_ends_just_over_it():
    mm = _driving()
    assert mm.tick(READY_AT + GAP).state == 'DRIVING'
    tick = mm.tick(READY_AT + GAP + 1)
    assert _notes(tick) == [('error', 'Safety heartbeat lost in DRIVING'),
                            ('info', 'State: DRIVING -> EMERGENCY')]
    assert (tick.state, tick.state_num) == ('EMERGENCY', 4.0)


def test_a_gap_that_ends_before_the_tick_still_counts():
    # The plants fire their brake on this gap, and hold it until OFF.
    late = READY_AT + GAP + 1
    mm = _driving()
    mm.on_heartbeat(late)
    assert mm.safety_lost(late)
    assert mm.tick(late).state == 'EMERGENCY'
    mm = _ready()
    mm.on_go(True)
    mm.on_heartbeat(late)
    assert mm.tick(late).state == 'OFF'


def test_a_gap_of_exactly_the_limit_between_two_heartbeats_does_not_count():
    mm = _driving()
    for k in range(1, 5):
        mm.on_heartbeat(READY_AT + k * GAP)
        assert mm.tick(READY_AT + k * GAP).state == 'DRIVING'


def test_a_heartbeat_that_comes_back_does_not_start_the_car_again():
    mm = _driving(auto_go=True, ready_hold_sec=0.0)
    lost = READY_AT + 3 * TICK
    assert mm.tick(lost).state == 'EMERGENCY'
    mm.on_go(True)
    _run(mm, lost, lost + 10 * S)
    assert mm.state == 'EMERGENCY'


def test_a_reset_after_a_lost_heartbeat_waits_for_a_steady_one():
    mm = _driving()
    lost = READY_AT + 3 * TICK
    mm.tick(lost)
    mm.on_reset(True)
    assert mm.tick(lost + TICK).state == 'OFF'
    mm.on_select('autocross', lost + TICK - PLANNER_CHANGE)
    mm.on_centerline(1)
    # Still silent.
    assert mm.tick(lost + 2 * TICK).state == 'OFF'
    start = lost + 2 * TICK
    _run(mm, start, start + 2 * S)
    assert mm.state == 'OFF'
    _run(mm, start + 2 * S, start + 3 * S)
    assert mm.state == 'READY'
    # The old gap does not end the new drive.
    mm.on_go(True)
    _run(mm, start + 3 * S, start + 4 * S)
    assert mm.state == 'DRIVING'


def test_an_emergency_and_a_lost_heartbeat_are_one_trip():
    # What safety_node does on a fault: it sends the emergency and stops the
    # heartbeat. The emergency wins, also in READY.
    lost = READY_AT + 3 * TICK
    for mm, state in ((_ready(), 'READY'), (_driving(), 'DRIVING')):
        mm.on_emergency(True)
        assert _notes(mm.tick(lost)) == [('info', f'State: {state} -> EMERGENCY')]
        assert _notes(mm.tick(lost + TICK)) == []
        assert mm.state == 'EMERGENCY'


def test_a_clock_that_goes_back_ends_the_drive():
    # A restart of sim time. The age of the last heartbeat is unknown then,
    # and the old clock would hide a dead safety_node until it passed again.
    mm = _driving()
    assert mm.tick(READY_AT - 1).state == 'EMERGENCY'
    mm = _ready()
    mm.on_go(True)
    assert mm.tick(0).state == 'OFF'


def test_a_heartbeat_after_the_clock_went_back_does_not_hide_it():
    mm = _driving()
    mm.on_heartbeat(BEAT)
    assert mm.tick(BEAT).state == 'EMERGENCY'
    # The settle time then runs on the new clock, not from the old one.
    mm.on_reset(True)
    mm.tick(BEAT)
    assert mm.state == 'OFF'
    mm.on_select('autocross', BEAT - PLANNER_CHANGE)
    mm.on_centerline(1)
    _run(mm, BEAT, BEAT + 2 * S - TICK)
    assert mm.state == 'OFF'
    _run(mm, BEAT + 2 * S - TICK, BEAT + 3 * S)
    assert mm.state == 'READY'


def test_a_lost_heartbeat_wins_over_the_finish():
    # Braking after the finish line is still DRIVING, and so is the tick
    # that would report FINISHED.
    mm = _driving(mission='acceleration')
    mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 20.0, 0.0)
    mm.tick(READY_AT)
    mm.on_odom(ACCEL_FINISH_M, 0.0, 0.0, 0.0, 0.0, 1.0, 20.0, 0.0)
    tick = mm.tick(READY_AT + TICK)
    assert (tick.state, tick.complete) == ('DRIVING', True)
    mm.on_odom(ACCEL_FINISH_M + 20.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    assert mm.tick(READY_AT + 3 * TICK).state == 'EMERGENCY'


def test_a_lost_heartbeat_ends_a_finish_that_waits_for_a_finite_speed():
    # A NaN speed at the finish holds DRIVING, so the heartbeat still counts.
    mm = _driving(mission='acceleration')
    mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    mm.tick(READY_AT)
    mm.on_odom(ACCEL_FINISH_M, 0.0, 0.0, 0.0, 0.0, 1.0, float('nan'), 0.0)
    tick = mm.tick(READY_AT + GAP)
    assert (tick.state, tick.complete) == ('DRIVING', True)
    assert mm.tick(READY_AT + GAP + 1).state == 'EMERGENCY'


def test_finished_does_not_need_the_heartbeat():
    mm = _driving(mission='acceleration')
    mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    mm.tick(READY_AT)
    mm.on_odom(ACCEL_FINISH_M, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    finished = READY_AT + round((FINISH_STILL_S + HELD_S) * S)
    _run(mm, READY_AT, finished - TICK)
    assert mm.state == 'DRIVING'
    _run(mm, finished - TICK, finished)
    assert mm.state == 'FINISHED'
    # The crew switches the stack off. The brake already holds the car.
    tick = mm.tick(finished + 600 * S)
    assert (tick.state, tick.hold_brake) == ('FINISHED', True)


def test_a_steady_heartbeat_drives_on():
    mm = _driving()
    _run(mm, READY_AT, 100 * S, speed=5.0)
    assert mm.state == 'DRIVING'


def test_without_the_parameter_the_heartbeat_changes_nothing():
    mm = MissionCore(MissionConfig())
    mm.on_centerline(1)
    assert mm.tick(0).state == 'READY'
    assert mm.tick(10 * S).state == 'READY'
    mm.on_go(True)
    assert mm.tick(10 * S).state == 'DRIVING'
    # One heartbeat, silence, one more, and a clock that goes back.
    mm.on_heartbeat(10 * S)
    assert mm.tick(20 * S).state == 'DRIVING'
    mm.on_heartbeat(20 * S)
    assert mm.tick(20 * S).state == 'DRIVING'
    assert mm.tick(0).state == 'DRIVING'
    assert not mm.safety_lost(0)


def test_a_standstill_of_30_s_ends_the_drive():
    # The rules give the car 30 s to start after the go (DD.3.2.4) and to
    # continue after a stop (DD.3.3.1). After that it must not start by itself.
    assert STANDSTILL_S == 30.0
    mm = _still(MissionConfig(ready_hold_sec=0.0))
    assert mm.tick(STAND - 1).state == 'DRIVING'
    tick = mm.tick(STAND)
    assert _notes(tick) == [('error', 'No motion for 30 s in DRIVING'),
                            ('info', 'State: DRIVING -> EMERGENCY')]
    assert (tick.state, tick.complete) == ('EMERGENCY', False)
    # The path comes back, and somebody sends a go.
    for k in range(1, 101):
        mm.on_centerline(5)
        mm.on_go(True)
        assert mm.tick(STAND + k * TICK).state == 'EMERGENCY'
    mm.on_reset(True)
    assert mm.tick(STAND + 101 * TICK).state == 'OFF'


def test_a_short_stop_does_not_end_the_drive():
    # The limit counts one stop, not the sum of several.
    mm = _still(MissionConfig(ready_hold_sec=0.0))
    start = 0
    for _ in range(4):
        for t in range(start + TICK, start + STAND, TICK):
            _speed(mm, 0.0)
            assert mm.tick(t).state == 'DRIVING'
        start += STAND - TICK
        _speed(mm, 5.0)
        assert mm.tick(start).state == 'DRIVING'
    assert mm.tick(start + STAND - 1).state == 'DRIVING'
    assert mm.tick(start + STAND).state == 'EMERGENCY'


def test_a_slow_car_does_not_stand_still():
    # The limit of the finish too: at 0.5 m/s the car moves, and below it stands.
    for speed, state in ((STOPPED_MPS, 'DRIVING'), (STOPPED_MPS - 1e-9, 'EMERGENCY')):
        mm = _still(MissionConfig(ready_hold_sec=0.0))
        for t in range(TICK, STAND + 1, TICK):
            _speed(mm, speed)
            mm.tick(t)
        assert mm.state == state


def test_motion_between_two_ticks_counts():
    mm = _still(MissionConfig(ready_hold_sec=0.0))
    _speed(mm, 5.0)
    _speed(mm, 0.0)
    mm.tick(STAND - TICK)
    assert mm.tick(STAND).state == 'DRIVING'
    assert mm.tick(2 * STAND - TICK).state == 'EMERGENCY'


def test_motion_before_driving_does_not_count():
    # Someone pushes the car to its place in READY.
    mm = MissionCore(MissionConfig(ready_hold_sec=0.0))
    mm.on_centerline(1)
    mm.tick(0)
    _speed(mm, 1.0)
    mm.on_go(True)
    mm.tick(0)
    assert mm.tick(STAND - 1).state == 'DRIVING'
    assert mm.tick(STAND).state == 'EMERGENCY'


def test_silent_odometry_is_no_motion():
    # The last speed was 5 m/s. Nothing shows that the car still moves, and
    # pure_pursuit would drive on when the odometry comes back.
    mm = _still(MissionConfig(ready_hold_sec=0.0))
    _speed(mm, 5.0)
    mm.tick(TICK)
    assert mm.tick(TICK + STAND - 1).state == 'DRIVING'
    assert mm.tick(TICK + STAND).state == 'EMERGENCY'


def test_an_unknown_speed_counts_as_motion_only_with_a_good_pose():
    # pure_pursuit drives on the pose alone, so this car can be on its way.
    for x, state in ((0.0, 'DRIVING'), (math.nan, 'EMERGENCY')):
        mm = _still(MissionConfig(ready_hold_sec=0.0))
        for t in range(TICK, STAND + 1, TICK):
            _speed(mm, math.nan, x)
            mm.tick(t)
        assert mm.state == state


def test_a_finished_mission_wins_over_the_standstill():
    mm = _still(MissionConfig(mission='acceleration', ready_hold_sec=0.0))
    _speed(mm, 0.0)
    mm.tick(0)
    _speed(mm, 0.0, x=ACCEL_FINISH_M)
    # The car stood for 30 s, and the last pose is over the line: no emergency.
    tick = mm.tick(STAND)
    assert (tick.state, tick.hold_brake) == ('DRIVING', True)
    assert mm.tick(STAND + round(HELD_S * S)).state == 'FINISHED'


def test_a_finish_that_never_sees_the_stop_ends_after_30_s():
    # The odometry died while the car braked, so FINISHED has no proof.
    mm = _still(MissionConfig(mission='acceleration', ready_hold_sec=0.0))
    _speed(mm, 0.0)
    mm.tick(0)
    _speed(mm, 20.0, x=ACCEL_FINISH_M)
    tick = mm.tick(TICK)
    assert (tick.state, tick.complete) == ('DRIVING', True)
    assert mm.tick(TICK + STAND - 1).state == 'DRIVING'
    assert mm.tick(TICK + STAND).state == 'EMERGENCY'


def test_an_emergency_and_a_standstill_are_one_trip():
    mm = _still(MissionConfig(ready_hold_sec=0.0))
    mm.on_emergency(True)
    assert _notes(mm.tick(STAND)) == [('info', 'State: DRIVING -> EMERGENCY')]


def test_the_next_drive_has_its_own_30_s():
    mm = _still(MissionConfig(ready_hold_sec=0.0))
    assert mm.tick(STAND).state == 'EMERGENCY'
    mm.on_reset(True)
    mm.tick(STAND)
    mm.on_select('autocross', STAND - PLANNER_CHANGE)
    mm.on_centerline(1)
    mm.tick(STAND)
    mm.on_go(True)
    assert mm.tick(2 * STAND).state == 'DRIVING'
    assert mm.tick(3 * STAND - 1).state == 'DRIVING'
    assert mm.tick(3 * STAND).state == 'EMERGENCY'


def test_ready_may_last_longer_than_30_s():
    mm = MissionCore(MissionConfig())
    mm.on_centerline(1)
    mm.tick(0)
    assert mm.tick(10 * STAND).state == 'READY'


def test_the_missions_without_a_drive_stay_off_and_say_so_once():
    for mission in ('manual', 'ebs_test', 'inspection'):
        mm = MissionCore(MissionConfig(mission=mission, auto_go=True, ready_hold_sec=0.0))
        assert mm.known_mission and not mm.driven_mission
        # The line comes at once, not only when a path is there.
        assert _notes(mm.tick(0)) == [
            ('info', f'The {mission} mission commands no motion: staying in OFF')]
        mm.on_centerline(1)
        for t in range(TICK, 20 * S, TICK):
            mm.on_go(True)
            tick = mm.tick(t)
            assert (tick.state, tick.complete, _notes(tick)) == ('OFF', False, [])


def test_manual_ignores_an_emergency_and_a_heartbeat():
    mm = MissionCore(MissionConfig(
        mission='manual', require_safety_heartbeat=True, safety_settle_s=0.0))
    mm.on_centerline(1)
    mm.on_heartbeat(0)
    mm.on_emergency(True)
    assert mm.tick(0).state == 'OFF'


def test_every_other_mission_drives():
    for mission in ('acceleration', 'skidpad', 'autocross'):
        mm = MissionCore(MissionConfig(mission=mission, auto_go=True, ready_hold_sec=0.0))
        assert mm.known_mission and mm.driven_mission
        mm.on_centerline(1)
        assert mm.tick(0).state == 'READY'
        assert mm.tick(0).state == 'DRIVING'
