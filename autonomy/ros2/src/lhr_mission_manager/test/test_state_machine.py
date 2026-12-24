"""State machine transitions around emergency and reset."""

import math

from lhr_mission_manager_core import MissionConfig, MissionCore


def _core():
    # No hold in READY, so auto-go happens on the next tick, whatever the time.
    return MissionCore(MissionConfig(ready_hold_sec=0.0))


def _drive(core):
    """Run OFF -> READY -> DRIVING."""
    core.on_centerline(1)
    core.tick(0)
    assert core.state == 'READY'
    core.tick(0)
    assert core.state == 'DRIVING'


def test_emergency_in_driving():
    mm = _core()
    _drive(mm)
    mm.on_emergency(True)
    mm.tick(0)
    assert mm.state == 'EMERGENCY'


def test_run_after_reset_is_not_stopped_by_the_old_emergency():
    mm = _core()
    # safety_node repeats the emergency every tick until it is reset too,
    # so some of those land after the mission has already gone to OFF.
    _drive(mm)
    mm.on_emergency(True)
    mm.tick(0)
    mm.on_emergency(True)
    mm.on_reset(True)
    mm.tick(0)
    assert mm.state == 'OFF'
    mm.on_emergency(True)
    _drive(mm)
    mm.tick(0)
    assert mm.state == 'DRIVING'


def test_emergency_in_ready_skips_driving():
    mm = _core()
    mm.on_centerline(1)
    mm.tick(0)
    assert mm.state == 'READY'
    mm.on_emergency(True)
    mm.tick(0)
    assert mm.state == 'EMERGENCY'


def test_supervisor_still_tripped_after_reset_trips_ready_again():
    mm = _core()
    _drive(mm)
    mm.on_emergency(True)
    mm.tick(0)
    mm.on_reset(True)
    mm.tick(0)
    mm.on_centerline(1)
    mm.tick(0)
    assert mm.state == 'READY'
    mm.on_emergency(True)
    mm.tick(0)
    assert mm.state == 'EMERGENCY'


def test_reset_outside_emergency_is_ignored():
    mm = _core()
    _drive(mm)
    mm.on_reset(True)
    mm.tick(0)
    mm.on_emergency(True)
    mm.tick(0)
    assert mm.state == 'EMERGENCY'
    mm.tick(0)
    assert mm.state == 'EMERGENCY'


def test_false_messages_change_nothing():
    mm = _core()
    mm.on_go(False)
    mm.on_emergency(False)
    mm.on_centerline(0)
    mm.tick(0)
    assert mm.state == 'OFF'
    _drive(mm)
    mm.on_emergency(False)
    mm.tick(0)
    assert mm.state == 'DRIVING'


def test_an_empty_centerline_takes_the_path_away_again():
    mm = _core()
    mm.on_centerline(3)
    assert mm.path_available
    mm.on_centerline(0)
    mm.tick(0)
    assert mm.state == 'OFF'


def test_go_skips_the_hold():
    mm = MissionCore(MissionConfig(ready_hold_sec=5.0))
    mm.on_centerline(1)
    mm.tick(0)
    mm.on_go(True)
    mm.tick(1)
    assert mm.state == 'DRIVING'


def _wait_for_go(core):
    """Run OFF -> READY and show that the car then waits there."""
    core.on_centerline(1)
    core.tick(0)
    assert core.state == 'READY'
    core.tick(0)
    assert core.state == 'READY'


def test_a_go_before_ready_does_not_start_the_car():
    mm = MissionCore(MissionConfig(auto_go=False))
    mm.on_go(True)
    _wait_for_go(mm)
    # The operator sends it again, now that the car is ready.
    mm.on_go(True)
    mm.tick(0)
    assert mm.state == 'DRIVING'


def test_a_second_go_does_not_start_the_car_after_a_reset():
    mm = MissionCore(MissionConfig(auto_go=False))
    _wait_for_go(mm)
    mm.on_go(True)
    mm.tick(0)
    mm.on_go(True)
    mm.tick(0)
    assert mm.state == 'DRIVING'
    mm.on_emergency(True)
    mm.tick(0)
    assert mm.state == 'EMERGENCY'
    mm.on_go(True)
    mm.on_reset(True)
    mm.tick(0)
    assert mm.state == 'OFF'
    _wait_for_go(mm)


def test_a_go_that_meets_an_emergency_does_not_start_the_car_after_a_reset():
    mm = MissionCore(MissionConfig(auto_go=False))
    _wait_for_go(mm)
    mm.on_go(True)
    mm.on_emergency(True)
    mm.tick(0)
    assert mm.state == 'EMERGENCY'
    mm.on_reset(True)
    mm.tick(0)
    assert mm.state == 'OFF'
    _wait_for_go(mm)


def test_a_clock_that_goes_back_holds_ready():
    # Sim time restarting reads as a negative wait, never as the hold passed.
    mm = MissionCore(MissionConfig(ready_hold_sec=5.0))
    mm.on_centerline(1)
    mm.tick(100_000_000_000)
    mm.tick(0)
    assert mm.state == 'READY'


def test_ready_waits_for_go_without_auto_go():
    mm = MissionCore(MissionConfig(auto_go=False, ready_hold_sec=0.0))
    mm.on_centerline(1)
    mm.tick(0)
    for t in range(1, 50):
        mm.tick(t * 100_000_000)
    assert mm.state == 'READY'
    mm.on_go(True)
    mm.tick(5_000_000_000)
    assert mm.state == 'DRIVING'


def test_auto_go_holds_ready_for_the_hold_time():
    mm = MissionCore(MissionConfig(ready_hold_sec=5.0))
    mm.on_centerline(1)
    mm.tick(1_000_000_000)
    assert mm.state == 'READY'
    mm.tick(5_999_999_999)
    assert mm.state == 'READY'
    mm.tick(6_000_000_000)
    assert mm.state == 'DRIVING'


def test_ticks_report_state_completion_and_notes():
    mm = _core()
    tick = mm.tick(0)
    assert (tick.state, tick.complete, tick.state_num, tuple(tick.notes)) == (
        'OFF', False, 0.0, ())
    mm.on_centerline(1)
    tick = mm.tick(0)
    assert (tick.state, tick.state_num) == ('READY', 1.0)
    assert [(n.level, n.text) for n in tick.notes] == [('info', 'State: OFF -> READY')]
    mm.on_emergency(True)
    tick = mm.tick(0)
    assert (tick.state, tick.state_num) == ('EMERGENCY', 4.0)


def test_unknown_mission_never_drives():
    # The node refuses the name at startup. The core alone stays in OFF.
    mm = MissionCore(MissionConfig(mission='rally', ready_hold_sec=0.0))
    assert not mm.known_mission and not mm.driven_mission
    mm.on_centerline(1)
    mm.on_go(True)
    for i in range(356):  # one lap of a 15 m circle, which would finish autocross
        a = 0.02 * i
        mm.on_odom(15.0 * math.sin(a), 15.0 * (1.0 - math.cos(a)),
                   0.0, 0.0, math.sin(a / 2), math.cos(a / 2), 0.0, 0.0)
    for t in range(10):
        mm.tick(t * 100_000_000)
        assert mm.state == 'OFF' and not mm.complete
