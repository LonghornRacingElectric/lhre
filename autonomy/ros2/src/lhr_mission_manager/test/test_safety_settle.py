"""READY waits for a steady safety heartbeat, so safety never arms on a late sensor."""

from lhr_mission_manager.mission_core import HEARTBEAT_GAP_S, MissionConfig, MissionCore
import pytest

S = 1_000_000_000  # nanoseconds per second


@pytest.fixture
def make():
    def build(require):
        core = MissionCore(MissionConfig(require_safety_heartbeat=require,
                                         safety_settle_s=2.0))
        return core, [100 * S]  # the clock, driven by hand
    return build


def _beat(core, clock, until_s, step_ns=50_000_000):
    while clock[0] < round(until_s * S):
        clock[0] += step_ns
        core.on_heartbeat(clock[0])


def test_without_safety_ready_follows_the_path(make):
    mm, _ = make(False)
    mm.on_centerline(1)
    mm.tick(0)
    assert mm.state == 'READY'


def test_no_heartbeat_keeps_the_car_off(make):
    # A safety check that never passes must hold OFF, never arm and trip.
    mm, clock = make(True)
    mm.on_centerline(1)
    for _ in range(50):
        clock[0] += S // 10
        mm.tick(clock[0])
    assert mm.state == 'OFF'


def test_ready_only_after_the_settle_time(make):
    mm, clock = make(True)
    mm.on_centerline(1)
    _beat(mm, clock, 101.5)
    mm.tick(clock[0])
    assert mm.state == 'OFF'
    _beat(mm, clock, 102.1)
    mm.tick(clock[0])
    assert mm.state == 'READY'


def test_a_gap_restarts_the_settle_time(make):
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


def test_a_stale_heartbeat_does_not_count(make):
    # Settled once, then silent: the check is live, not a memory.
    mm, clock = make(True)
    mm.on_centerline(1)
    _beat(mm, clock, 102.5)
    clock[0] += round((HEARTBEAT_GAP_S + 0.1) * S)
    mm.tick(clock[0])
    assert mm.state == 'OFF'


def test_waiting_is_logged_once(make):
    mm, clock = make(True)
    mm.on_centerline(1)
    notes = []
    for _ in range(5):
        clock[0] += S // 10
        notes += [(n.level, n.text) for n in mm.tick(clock[0]).notes]
    assert notes == [('info', 'Waiting for a steady safety heartbeat before READY')]


def test_settled_without_a_path_stays_off(make):
    mm, clock = make(True)
    _beat(mm, clock, 103.0)
    mm.tick(clock[0])
    assert mm.state == 'OFF'
    mm.on_centerline(1)
    mm.tick(clock[0])
    assert mm.state == 'READY'
