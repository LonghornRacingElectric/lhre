"""READY waits for a steady safety heartbeat, so safety never arms on a late sensor."""

from lhr_mission_manager_core import (
    HEARTBEAT_GAP_S, MissionConfig, MissionCore, PLANNER_CHANGE_S)

S = 1_000_000_000  # nanoseconds per second


def make(require):
    core = MissionCore(MissionConfig(require_safety_heartbeat=require, safety_settle_s=2.0))
    return core, [100 * S]  # the clock, driven by hand


def _beat(core, clock, until_s, step_ns=50_000_000):
    while clock[0] < round(until_s * S):
        clock[0] += step_ns
        core.on_heartbeat(clock[0])


def test_without_safety_ready_follows_the_path():
    mm, _ = make(False)
    mm.on_centerline(1)
    mm.tick(0)
    assert mm.state == 'READY'


def test_no_heartbeat_keeps_the_car_off():
    # A safety check that never passes must hold OFF, never arm and trip.
    mm, clock = make(True)
    mm.on_centerline(1)
    for _ in range(50):
        clock[0] += S // 10
        mm.tick(clock[0])
    assert mm.state == 'OFF'


def test_ready_only_after_the_settle_time():
    mm, clock = make(True)
    mm.on_centerline(1)
    _beat(mm, clock, 101.5)
    mm.tick(clock[0])
    assert mm.state == 'OFF'
    _beat(mm, clock, 102.1)
    mm.tick(clock[0])
    assert mm.state == 'READY'


def test_a_gap_restarts_the_settle_time():
    # A sensor that drops out during startup stops the heartbeat; the wait
    # starts over rather than arming into the next dropout.
    mm, clock = make(True)
    mm.on_centerline(1)
    _beat(mm, clock, 101.9)
    clock[0] += round((HEARTBEAT_GAP_S + 0.1) * S)
    mm.on_heartbeat(clock[0])
    _beat(mm, clock, clock[0] / S + 1.5)
    mm.tick(clock[0])
    assert mm.state == 'OFF'
    _beat(mm, clock, clock[0] / S + 0.6)
    mm.tick(clock[0])
    assert mm.state == 'READY'


def test_a_stale_heartbeat_does_not_count():
    # Settled once, then silent: the check is live, not a memory.
    mm, clock = make(True)
    mm.on_centerline(1)
    _beat(mm, clock, 102.5)
    clock[0] += round((HEARTBEAT_GAP_S + 0.1) * S)
    mm.tick(clock[0])
    assert mm.state == 'OFF'


def test_waiting_is_logged_once():
    mm, clock = make(True)
    mm.on_centerline(1)
    notes = []
    for _ in range(5):
        clock[0] += S // 10
        notes += [(n.level, n.text) for n in mm.tick(clock[0]).notes]
    assert notes == [('info', 'Waiting for a steady safety heartbeat before READY')]


def test_the_gap_and_settle_limits_are_inclusive():
    # A beat exactly the gap after the last one keeps the run going, and the
    # run counts from exactly the settle time.
    mm, _ = make(True)
    mm.on_heartbeat(0)
    mm.on_heartbeat(S // 4)
    assert not mm.safety_settled(S // 4)
    for t in range(S // 2, 2 * S + 1, S // 4):
        mm.on_heartbeat(t)
    assert mm.safety_settled(2 * S)
    assert mm.safety_settled(2 * S + S // 4)
    assert not mm.safety_settled(2 * S + S // 4 + 1)


def test_waiting_is_logged_again_after_a_reset():
    mm, clock = make(True)
    mm.on_centerline(1)
    assert len(mm.tick(clock[0]).notes) == 1
    _beat(mm, clock, 103.0)
    mm.tick(clock[0])
    assert mm.state == 'READY'
    mm.on_emergency(True)
    mm.tick(clock[0])
    mm.on_reset(True)
    mm.tick(clock[0])
    assert mm.state == 'OFF'
    # Silent since: the next wait is logged again.
    clock[0] += S
    mm.on_select('autocross', clock[0] - int(PLANNER_CHANGE_S * S))
    mm.on_centerline(1)
    assert [(n.level, n.text) for n in mm.tick(clock[0]).notes] == [
        ('info', 'Waiting for a steady safety heartbeat before READY')]


def test_settled_without_a_path_stays_off():
    mm, clock = make(True)
    _beat(mm, clock, 103.0)
    mm.tick(clock[0])
    assert mm.state == 'OFF'
    mm.on_centerline(1)
    mm.tick(clock[0])
    assert mm.state == 'READY'
