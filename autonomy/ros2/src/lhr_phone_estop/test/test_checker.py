"""Each row of the state table and each case of the protocol page."""

from estop_bench import Bench, MS
from lhr_phone_estop.checker import Checker, Config
from lhr_phone_estop.packets import (
    Car, FLAG_ACTIVE, FLAG_CAN_ARM, FLAG_STATE_BY_YOU, Kind, Mission, NO_CHALLENGE,
    parse_status, Reason, Refusal, Relay, State, U16_UNKNOWN)
import pytest

READY = Car(mission=Mission.READY)


# ----------------------------------------------------------------------
# Start and arm
# ----------------------------------------------------------------------
def test_it_starts_stopped():
    decision = Bench().poll()
    assert (decision.feed, decision.go) == (False, False)
    assert (decision.state, decision.reason) == (State.STOPPED, Reason.BOOT)


def test_arm_feeds_and_go_starts():
    bench = Bench()
    first = bench.poll().epoch
    status = bench.arm()
    assert (status.state, status.refusal) == (State.ARMED, Refusal.NONE)
    assert status.flags == FLAG_ACTIVE | FLAG_STATE_BY_YOU
    assert (status.state_by, status.stop_count) == ('ana', 0)
    # The other phone sees who has control.
    other = bench.send('ben', Kind.HELLO)
    assert (other.state_by, other.flags) == ('ana', 0)
    decision = bench.poll()
    assert (decision.feed, decision.go, decision.epoch) == (True, False, first + 1)
    bench.ready()
    assert bench.send('ana', Kind.GO).state == State.GO
    decision = bench.poll()
    assert (decision.feed, decision.go, decision.epoch) == (True, True, first + 2)


def test_a_repeat_of_a_command_that_worked_is_not_refused():
    # The first answer can get lost. The app must not take a refusal for its own Arm.
    bench = Bench()
    epoch = bench.arm().epoch - 1
    for _ in range(3):
        assert bench.send('ana', Kind.ARM, epoch=epoch).refusal == Refusal.NONE
    bench.ready()
    for _ in range(3):
        assert bench.send('ana', Kind.GO, epoch=epoch + 1).refusal == Refusal.NONE
    assert bench.poll().epoch == epoch + 2  # each command worked once


def test_heartbeats_never_arm_and_never_give_go():
    bench = Bench()
    bench.checker.car = READY
    bench.settle('ana')
    # Everything else about these heartbeats is correct, the epoch too.
    for _ in range(100):
        bench.now += 50
        bench.send('ana', Kind.HEARTBEAT, epoch=bench.poll().epoch)
        assert bench.poll().state == State.STOPPED
    bench.send('ana', Kind.ARM)
    for _ in range(100):
        bench.now += 50
        bench.send('ana', Kind.HEARTBEAT, epoch=bench.poll().epoch)
        assert bench.poll().state == State.ARMED


def test_an_arm_needs_a_steady_link():
    bench = Bench()
    bench.send('ana', Kind.HELLO, at=1000)
    assert bench.send('ana', Kind.ARM, at=1050).refusal == Refusal.NOT_STEADY
    status = bench.send('ana', Kind.HELLO, at=1249)
    assert not status.flags & FLAG_CAN_ARM
    assert bench.send('ana', Kind.ARM, at=1249).refusal == Refusal.NOT_STEADY
    assert bench.send('ana', Kind.HELLO, at=1250).flags & FLAG_CAN_ARM
    assert bench.send('ana', Kind.ARM, at=1250).state == State.ARMED


def test_a_gap_starts_the_steady_time_again():
    bench = Bench()
    bench.settle('ana')
    challenge = bench.status['ana'].challenge
    bench.now += 301
    # The path held this packet. It carries an answer that is too old.
    assert bench.send('ana', Kind.ARM, challenge=challenge).refusal == Refusal.STALE
    bench.now += 10
    assert bench.send('ana', Kind.ARM).refusal == Refusal.NOT_STEADY
    bench.settle('ana')
    assert bench.send('ana', Kind.ARM).state == State.ARMED


def test_an_arm_needs_the_current_epoch():
    bench = Bench()
    bench.settle('ana')
    epoch = bench.status['ana'].epoch
    for wrong in (epoch - 1, epoch + 1, 0):
        assert bench.send('ana', Kind.ARM, epoch=wrong % 2**32).refusal == Refusal.EPOCH
    assert bench.send('ana', Kind.ARM, epoch=epoch).state == State.ARMED


@pytest.mark.parametrize('challenge', [NO_CHALLENGE, b'12345678'])
def test_an_arm_and_a_go_need_a_known_challenge(challenge):
    bench = Bench()
    bench.settle('ana')
    assert bench.send('ana', Kind.ARM, challenge=challenge).refusal == Refusal.STALE
    bench.send('ana', Kind.ARM)
    bench.ready()
    assert bench.send('ana', Kind.GO, challenge=challenge).refusal == Refusal.STALE
    assert bench.poll().state == State.ARMED


@pytest.mark.parametrize('mission', [
    m for m in Mission if m not in (Mission.READY, Mission.DRIVING)])  # DRIVING latches
def test_go_is_refused_unless_the_car_reports_ready(mission):
    bench = Bench()
    bench.arm()
    bench.checker.car = Car(mission=mission)
    assert bench.send('ana', Kind.GO).refusal == Refusal.NOT_READY
    assert not bench.poll().go
    bench.checker.car = READY  # the refused Go must not wait for this
    assert not bench.poll().go
    bench.send('ana', Kind.HEARTBEAT)
    assert not bench.poll().go


# ----------------------------------------------------------------------
# The time in READY before a Go
# ----------------------------------------------------------------------
READY_MS = 5000  # the default


def _go_at(bench, now_ns):
    """Let Ana send a Go at an exact time. Return the refusal."""
    reply = bench.checker.handle(bench.packet('ana', Kind.GO), 'ana', now_ns)
    bench.status['ana'] = parse_status(reply)
    return bench.status['ana'].refusal


def test_a_go_waits_until_the_car_was_ready_for_long_enough():
    bench = Bench(ready_ms=READY_MS)
    bench.arm()
    # The time starts at the first READY that the checker sees, here at a poll.
    end_ns = int((bench.now + READY_MS) * MS)
    bench.checker.car = READY
    bench.poll()
    assert bench.send('ana', Kind.GO).refusal == Refusal.NOT_READY
    _hold(bench, READY_MS - 1)
    assert _go_at(bench, end_ns - 1) == Refusal.NOT_READY
    # The refused Go must not wait for the end of the time.
    bench.now += 1
    decision = bench.checker.poll(end_ns)
    assert (decision.state, decision.feed, decision.go) == (State.ARMED, True, False)
    assert _go_at(bench, end_ns) == Refusal.NONE
    assert bench.checker.poll(end_ns).go


@pytest.mark.parametrize('between', [
    m for m in Mission if m not in (Mission.READY, Mission.DRIVING)])  # DRIVING latches
def test_the_time_in_ready_starts_again_after_another_mission(between):
    # UNKNOWN too: nobody knows what the car did in the silence.
    bench = Bench(ready_ms=READY_MS)
    bench.arm()
    _hold(bench, READY_MS, Mission.READY)
    bench.checker.car = Car(mission=between)
    bench.poll()  # one report is enough
    end_ns = int((bench.now + READY_MS) * MS)
    _hold(bench, READY_MS - 1, Mission.READY)
    assert _go_at(bench, end_ns - 1) == Refusal.NOT_READY
    assert _go_at(bench, end_ns) == Refusal.NONE


def test_an_arm_does_not_start_the_time_in_ready_again():
    # The rule is about the car. It does not matter who held it.
    bench = Bench(ready_ms=READY_MS)
    _hold(bench, READY_MS, Mission.READY, Kind.HELLO)
    assert bench.send('ana', Kind.ARM).state == State.ARMED
    assert bench.send('ana', Kind.GO).state == State.GO
    bench.send('ben', Kind.STOP, action=1)
    assert bench.send('ana', Kind.ARM, epoch=bench.poll().epoch).state == State.ARMED
    assert bench.send('ana', Kind.GO).state == State.GO


def test_a_drive_ends_the_time_in_ready_also_while_stopped():
    bench = Bench(ready_ms=READY_MS)
    _hold(bench, READY_MS, Mission.READY, Kind.HELLO)
    _hold(bench, 50, Mission.DRIVING, Kind.HELLO)
    _hold(bench, 50, Mission.READY, Kind.HELLO)
    assert bench.send('ana', Kind.ARM).state == State.ARMED
    assert bench.send('ana', Kind.GO).refusal == Refusal.NOT_READY


def test_a_clock_that_goes_back_starts_the_time_in_ready_again():
    bench = Bench(ready_ms=READY_MS)
    _hold(bench, 2 * READY_MS, Mission.READY, Kind.HELLO)
    bench.poll(bench.now - 1)  # the car reports READY all the time
    end_ns = int((bench.now + READY_MS) * MS)
    _hold(bench, READY_MS - 100, kind=Kind.HELLO)
    assert bench.send('ana', Kind.ARM).state == State.ARMED
    _hold(bench, 99)
    assert _go_at(bench, end_ns - 1) == Refusal.NOT_READY
    assert _go_at(bench, end_ns) == Refusal.NONE


def test_a_restart_starts_the_time_in_ready_again():
    # A restarted checker does not know how long the car was READY.
    bench = Bench(ready_ms=READY_MS)
    bench.checker.car = READY
    bench.arm()
    assert bench.send('ana', Kind.GO).refusal == Refusal.NOT_READY
    _hold(bench, READY_MS)
    assert bench.send('ana', Kind.GO).state == State.GO


# ----------------------------------------------------------------------
# A car that drives without a Go
# ----------------------------------------------------------------------
def _stopped_while_driving(mission=Mission.DRIVING):
    """Return a bench after a Stop that the mission manager missed."""
    bench = Bench()
    bench.go()
    bench.checker.car = Car(mission=Mission.DRIVING)
    bench.send('ben', Kind.STOP, action=1)
    bench.checker.car = Car(mission=mission)
    bench.settle('ana', 'ben')
    return bench


# UNKNOWN: the reports ended. The controller can still have the last one.
@pytest.mark.parametrize('mission', [Mission.DRIVING, Mission.UNKNOWN])
def test_an_arm_is_refused_while_the_car_drives(mission):
    bench = _stopped_while_driving(mission)
    assert not bench.status['ana'].flags & FLAG_CAN_ARM
    status = bench.send('ana', Kind.ARM)
    # The Arm would close the relay, and the car would drive on without a new Go.
    assert status.state == State.STOPPED
    assert status.refusal == Refusal.DRIVING
    assert not bench.poll().feed
    bench.checker.car = Car(mission=Mission.EMERGENCY)
    assert bench.send('ana', Kind.HELLO).flags & FLAG_CAN_ARM
    assert bench.send('ana', Kind.ARM).state == State.ARMED


@pytest.mark.parametrize('mission', [m for m in Mission if m != Mission.DRIVING])
def test_no_other_mission_blocks_an_arm(mission):
    # UNKNOWN too: no CAN message for the mission exists yet.
    bench = Bench()
    bench.checker.car = Car(mission=mission)
    bench.arm()


def test_a_drive_that_nobody_started_latches():
    bench = Bench()
    bench.arm()
    bench.checker.car = Car(mission=Mission.DRIVING)
    decision = bench.poll()
    assert (decision.state, decision.feed) == (State.STOPPED, False)
    assert decision.reason == Reason.NO_GO
    status = bench.send('ana', Kind.HEARTBEAT)
    assert (status.state_by, status.stop_count, status.flags) == ('', 0, 0)
    # The car keeps the latch when it stops, and then a person can arm again.
    bench.checker.car = Car(mission=Mission.EMERGENCY)
    assert not bench.poll().feed
    bench.arm()


def test_a_go_that_arrives_after_the_car_started_is_too_late():
    bench = Bench()
    bench.arm()
    bench.checker.car = Car(mission=Mission.DRIVING)
    assert bench.send('ana', Kind.GO).refusal == Refusal.NOT_ARMED
    assert bench.poll().reason == Reason.NO_GO


def test_a_drive_after_a_go_is_correct():
    bench = Bench()
    bench.go()
    epoch = bench.poll().epoch
    for mission in (Mission.READY, Mission.DRIVING, Mission.UNKNOWN, Mission.DRIVING,
                    Mission.FINISHED):
        bench.checker.car = Car(mission=mission)
        bench.now += 50
        bench.send('ana', Kind.HEARTBEAT)
        decision = bench.poll()
        assert (decision.feed, decision.go, decision.epoch) == (True, True, epoch)


def _report(bench, *missions):
    """Let the car report each mission, while Ana holds it. Return the last decision."""
    for mission in missions:
        bench.checker.car = Car(mission=mission)
        bench.now += 50
        bench.send('ana', Kind.HEARTBEAT)
    return bench.poll()


@pytest.mark.parametrize('silence', [(), (Mission.UNKNOWN,)])
@pytest.mark.parametrize('end', [
    (Mission.EMERGENCY,), (Mission.FINISHED,), (Mission.OFF,),
    (Mission.READY,),  # the checker missed the reports between the two
    (Mission.EMERGENCY, Mission.OFF, Mission.READY)])
def test_a_second_drive_needs_a_new_go(end, silence):
    bench = Bench()
    bench.go()
    epoch = bench.poll().epoch
    # READY is still on its way for a moment after the Go.
    decision = _report(bench, Mission.READY, Mission.DRIVING, *silence, *end, *silence)
    assert (decision.state, decision.epoch) == (State.GO, epoch)  # only a drive is wrong
    decision = _report(bench, Mission.DRIVING)
    assert (decision.state, decision.feed, decision.go) == (State.STOPPED, False, False)
    assert (decision.reason, decision.epoch) == (Reason.NO_GO, (epoch + 1) % 2**32)
    status = bench.status['ana']
    assert (status.state_by, status.stop_count, status.flags) == ('', 0, 0)
    # A new Arm waits for the end of that drive. A new Go is good for a new drive.
    assert bench.send('ana', Kind.ARM).refusal == Refusal.DRIVING
    bench.checker.car = Car(mission=Mission.EMERGENCY)
    bench.go()
    assert _report(bench, Mission.READY, Mission.DRIVING, Mission.DRIVING).go


@pytest.mark.parametrize('lost', [Mission.EMERGENCY, Mission.OFF, Mission.FINISHED])
def test_a_go_that_the_orin_lost_starts_no_later_drive(lost):
    # An emergency came with the Go, or mission_manager restarted. So this drive
    # is the first one after the Go, but the Go did not start it.
    bench = Bench()
    bench.go()
    assert _report(bench, Mission.READY, lost, Mission.UNKNOWN, Mission.READY).go
    decision = _report(bench, Mission.DRIVING)
    assert (decision.feed, decision.reason) == (False, Reason.NO_GO)


@pytest.mark.parametrize('cause', ['stop', 'link', 'release'])
def test_a_latch_takes_the_go_back(cause):
    # The car did not start yet, so it reports READY all the time.
    bench = Bench()
    bench.go()
    if cause == 'stop':
        bench.send('ben', Kind.STOP, action=1)
    elif cause == 'release':
        bench.send('ana', Kind.HELLO)
    else:
        bench.now += 301
    bench.settle('ana')
    assert bench.send('ana', Kind.ARM).state == State.ARMED
    decision = _report(bench, Mission.READY, Mission.DRIVING)
    assert (decision.feed, decision.reason) == (False, Reason.NO_GO)


def test_silence_in_a_drive_is_not_a_new_drive():
    bench = Bench()
    bench.go()
    # For example, mission_manager stops for a moment or its CAN messages get lost.
    assert _report(bench, Mission.UNKNOWN, Mission.READY, Mission.UNKNOWN, Mission.DRIVING,
                   *[Mission.UNKNOWN, Mission.DRIVING] * 5).go


def test_a_second_drive_latches_at_the_poll():
    # Nobody sends a packet here. The feed must end before the next one.
    bench = Bench()
    bench.go()
    for mission in (Mission.DRIVING, Mission.EMERGENCY, Mission.DRIVING):
        bench.checker.car = Car(mission=mission)
        decision = bench.poll()
    assert (decision.feed, decision.reason) == (False, Reason.NO_GO)


# ----------------------------------------------------------------------
# A Go that starts no drive
# ----------------------------------------------------------------------
GO_MS = 5000  # the default


def _hold(bench, ms, mission=None, kind=Kind.HEARTBEAT):
    """Let Ana hold the car for ms. Return the last decision."""
    if mission is not None:
        bench.checker.car = Car(mission=mission)
        bench.poll()
    end = bench.now + ms
    while bench.now < end:
        bench.now = min(bench.now + 50, end)
        bench.send('ana', kind, epoch=bench.poll().epoch)
    return bench.poll()


@pytest.mark.parametrize('missions', [
    [Mission.READY],  # the Orin never got the Go
    [Mission.UNKNOWN],  # nobody can see a drive, so nobody can see that it is the right one
    [Mission.READY, Mission.UNKNOWN],
    [Mission.EMERGENCY],  # the Orin lost the Go
    [Mission.READY, Mission.OFF, Mission.UNKNOWN, Mission.READY],
])
def test_a_go_that_starts_no_drive_latches(missions):
    bench = Bench()
    bench.go()
    epoch = bench.poll().epoch
    for mission in missions:
        decision = _hold(bench, GO_MS / len(missions), mission)
    # Exactly go_ms is in time. One nanosecond more is not.
    assert (decision.go, decision.epoch) == (True, epoch)
    decision = bench.checker.poll(int(bench.now * MS) + 1)
    assert (decision.state, decision.feed, decision.go) == (State.STOPPED, False, False)
    assert (decision.reason, decision.epoch) == (Reason.GO_UNUSED, (epoch + 1) % 2**32)
    bench.now += 1
    status = bench.send('ana', Kind.HEARTBEAT)
    assert (status.state_by, status.stop_count, status.flags) == ('', 0, FLAG_CAN_ARM)
    # A new Arm and a new Go get the full time again.
    bench.go()
    assert _hold(bench, GO_MS, Mission.READY).go


@pytest.mark.parametrize('after', [
    Mission.DRIVING, Mission.UNKNOWN, Mission.FINISHED, Mission.EMERGENCY])
def test_a_drive_that_started_in_time_has_no_time_limit(after):
    # The feed goes on after the run too. An open relay is an emergency brake.
    bench = Bench()
    bench.go()
    _hold(bench, GO_MS - 50, Mission.READY)
    assert _hold(bench, 50, Mission.UNKNOWN).go
    bench.checker.car = Car(mission=Mission.DRIVING)
    assert bench.poll().go  # exactly go_ms after the Go
    assert _hold(bench, 3 * GO_MS, after).go


def test_a_drive_that_starts_too_late_latches():
    bench = Bench()
    bench.go()
    _hold(bench, GO_MS, Mission.READY)
    bench.checker.car = Car(mission=Mission.DRIVING)
    decision = bench.checker.poll(int(bench.now * MS) + 1)
    assert (decision.feed, decision.reason) == (False, Reason.GO_UNUSED)


def test_the_time_for_a_drive_starts_at_the_go():
    bench = Bench()
    bench.arm()
    assert _hold(bench, 2 * GO_MS, Mission.READY).state == State.ARMED  # no limit here
    assert bench.send('ana', Kind.GO).state == State.GO
    assert _hold(bench, GO_MS).go
    # A stopped Go leaves no time behind for the next one.
    bench.send('ben', Kind.STOP, action=1)
    bench.go()
    assert _hold(bench, GO_MS - 1000).go
    bench.send('ben', Kind.STOP, action=2)
    bench.arm()
    assert _hold(bench, 2 * GO_MS, Mission.READY).state == State.ARMED


def test_a_repeat_of_the_go_does_not_give_more_time():
    bench = Bench()
    bench.go()
    assert _hold(bench, GO_MS, kind=Kind.GO).go
    assert bench.poll(bench.now + 1).reason == Reason.GO_UNUSED


def test_a_new_run_after_a_stop_does_not_latch():
    # DRIVING stays on its way for a moment after a Stop. It delays the Arm. It
    # must not stop the car again after the Arm.
    bench = _stopped_while_driving()
    for mission in (Mission.EMERGENCY, Mission.OFF, Mission.READY):
        bench.checker.car = Car(mission=mission)
        bench.now += 50
        if bench.poll().state == State.STOPPED:
            bench.send('ana', Kind.HELLO)
            assert bench.send('ana', Kind.ARM).state == State.ARMED
        bench.send('ana', Kind.HEARTBEAT)
        assert bench.poll().feed
    bench.ready()
    assert bench.send('ana', Kind.GO).state == State.GO


# ----------------------------------------------------------------------
# A relay that does not open
# ----------------------------------------------------------------------
@pytest.mark.parametrize('stopped', [True, False])  # False: the checker only started
@pytest.mark.parametrize('mission', [Mission.EMERGENCY, Mission.READY, Mission.UNKNOWN])
def test_an_arm_is_refused_while_the_relay_reads_closed(stopped, mission):
    bench = Bench()
    if stopped:
        bench.go()
        bench.send('ben', Kind.STOP, action=1)
    # No feed, so the relay must be open. It is not, or nobody measured it since.
    bench.checker.car = Car(mission=mission, relay=Relay.CLOSED)
    bench.settle('ana', 'ben')
    assert not bench.status['ana'].flags & FLAG_CAN_ARM
    status = bench.send('ana', Kind.ARM)
    assert (status.state, status.refusal) == (State.STOPPED, Refusal.RELAY_CLOSED)
    assert not bench.poll().feed
    # The relay opens. The refused Arm must not wait for this.
    bench.checker.car = Car(mission=mission, relay=Relay.OPEN)
    assert not bench.poll().feed
    assert bench.send('ana', Kind.HELLO).flags & FLAG_CAN_ARM
    assert bench.send('ana', Kind.ARM).state == State.ARMED


def test_an_unknown_relay_does_not_block_an_arm():
    # The car cannot report the relay yet.
    bench = Bench()
    bench.checker.car = Car(mission=Mission.EMERGENCY, relay=Relay.UNKNOWN)
    bench.arm()


def test_a_car_that_drives_with_a_closed_relay_is_refused_as_a_drive():
    bench = Bench()
    bench.checker.car = Car(mission=Mission.DRIVING, relay=Relay.CLOSED)
    bench.settle('ana')
    assert bench.send('ana', Kind.ARM).refusal == Refusal.DRIVING


def test_a_closed_relay_is_correct_while_bevo_feeds():
    bench = Bench()
    epoch = bench.arm().epoch
    bench.ready(relay=Relay.CLOSED)
    # A repeat of the Arm that worked is not refused now.
    assert bench.send('ana', Kind.ARM, epoch=epoch - 1).refusal == Refusal.NONE
    assert bench.send('ana', Kind.GO).state == State.GO
    bench.send('ana', Kind.HEARTBEAT)
    assert bench.poll().feed


def test_a_go_is_refused_while_the_relay_reads_open():
    # The mission would start with the brakes on. The car would move later, by itself.
    bench = Bench()
    bench.arm()
    bench.ready(relay=Relay.OPEN)
    status = bench.send('ana', Kind.GO)
    assert (status.state, status.refusal) == (State.ARMED, Refusal.RELAY_OPEN)
    decision = bench.poll()
    assert (decision.feed, decision.go) == (True, False)
    # The relay closes. The refused Go must not wait for this.
    bench.checker.car = Car(mission=Mission.READY, relay=Relay.CLOSED)
    bench.send('ana', Kind.HEARTBEAT)
    assert not bench.poll().go
    assert bench.send('ana', Kind.GO).state == State.GO


def test_an_unknown_relay_does_not_block_a_go():
    bench = Bench()
    bench.arm()
    bench.ready(relay=Relay.UNKNOWN)
    assert bench.send('ana', Kind.GO).state == State.GO


@pytest.mark.parametrize('mission', [Mission.OFF, Mission.READY])  # READY: too early
def test_a_go_for_a_car_that_is_not_ready_says_that_first(mission):
    bench = Bench(ready_ms=READY_MS)
    bench.arm()
    bench.checker.car = Car(mission=mission, relay=Relay.OPEN)
    assert bench.send('ana', Kind.GO).refusal == Refusal.NOT_READY


# ----------------------------------------------------------------------
# A relay that opens while BEVO feeds
# ----------------------------------------------------------------------
def _relay(bench, *readings, mission=Mission.READY):
    """Let the car report each reading, while Ana holds it. Return the last decision."""
    for relay in readings:
        bench.checker.car = Car(mission=mission, relay=relay)
        bench.now += 50
        bench.send('ana', Kind.HEARTBEAT)
    return bench.poll()


@pytest.mark.parametrize('silence', [(), (Relay.UNKNOWN,)])
def test_a_relay_that_opens_again_in_armed_latches(silence):
    bench = Bench()
    epoch = bench.arm().epoch
    # OPEN comes first: the relay closes a moment after the Arm.
    decision = _relay(bench, Relay.OPEN, *silence, Relay.OPEN, Relay.CLOSED, *silence)
    assert (decision.state, decision.epoch) == (State.ARMED, epoch)
    decision = _relay(bench, Relay.OPEN)
    assert (decision.state, decision.feed) == (State.STOPPED, False)
    assert (decision.reason, decision.epoch) == (Reason.RELAY_OPENED, (epoch + 1) % 2**32)
    status = bench.status['ana']
    assert (status.state_by, status.stop_count, status.flags) == ('', 0, FLAG_CAN_ARM)
    # A relay that closes by itself does not release the latch. A person does.
    assert not _relay(bench, Relay.CLOSED).feed
    assert not _relay(bench, Relay.OPEN).feed
    assert bench.send('ana', Kind.ARM).state == State.ARMED


@pytest.mark.parametrize('before', [
    (), (Relay.UNKNOWN,), (Relay.CLOSED,), (Relay.CLOSED, Relay.UNKNOWN)])
@pytest.mark.parametrize('mission', [
    Mission.READY, Mission.DRIVING, Mission.FINISHED, Mission.UNKNOWN])
def test_an_open_relay_in_go_latches(mission, before):
    # () and UNKNOWN: the relay was unknown at the Go, and never read closed.
    bench = Bench()
    bench.go()
    if mission != Mission.READY:
        assert _report(bench, Mission.DRIVING).go
    assert _relay(bench, *before, mission=mission).go
    decision = _relay(bench, Relay.OPEN, mission=mission)
    assert (decision.feed, decision.go, decision.reason) == (
        False, False, Reason.RELAY_OPENED)


def test_an_unknown_relay_never_latches():
    bench = Bench()
    bench.arm()
    assert _relay(bench, *[Relay.CLOSED, Relay.UNKNOWN] * 4).state == State.ARMED
    assert bench.send('ana', Kind.GO).state == State.GO
    assert _relay(bench, *[Relay.UNKNOWN, Relay.CLOSED] * 4, Relay.UNKNOWN).go


def test_a_relay_that_opens_latches_at_the_poll():
    # Nobody sends a packet here. The feed must end before the next one.
    bench = Bench()
    bench.arm()
    for relay in (Relay.OPEN, Relay.CLOSED, Relay.OPEN):
        bench.checker.car = Car(relay=relay)
        decision = bench.poll()
    assert (decision.feed, decision.reason) == (False, Reason.RELAY_OPENED)


def test_a_go_that_arrives_after_the_relay_opened_is_too_late():
    bench = Bench()
    bench.arm()
    assert _relay(bench, Relay.CLOSED).feed
    bench.checker.car = Car(mission=Mission.READY, relay=Relay.OPEN)
    assert bench.send('ana', Kind.GO).refusal == Refusal.NOT_ARMED
    assert bench.poll().reason == Reason.RELAY_OPENED


@pytest.mark.parametrize('last', [Relay.OPEN, Relay.UNKNOWN])
@pytest.mark.parametrize('go', [True, False])
def test_a_new_arm_forgets_that_the_relay_was_closed(go, last):
    bench = Bench()
    bench.arm()
    assert _relay(bench, Relay.CLOSED).feed
    if go:
        bench.ready(relay=Relay.CLOSED)
        assert bench.send('ana', Kind.GO).state == State.GO
    bench.send('ben', Kind.STOP, action=1)
    # The timer opens the relay a moment after the Stop. That is not a fault.
    assert _relay(bench, Relay.CLOSED, last).reason == Reason.STOP
    bench.settle('ana')
    assert bench.send('ana', Kind.ARM).state == State.ARMED
    # It still reads open for a moment after the Arm. That is not a new opening.
    assert _relay(bench, Relay.OPEN, Relay.OPEN, Relay.CLOSED).state == State.ARMED


@pytest.mark.parametrize('ms, mission, reason', [
    (-1, Mission.DRIVING, Reason.CLOCK), (301, Mission.DRIVING, Reason.LINK_LOST),
    (0, Mission.DRIVING, Reason.NO_GO), (0, Mission.READY, Reason.RELAY_OPENED)])
def test_two_causes_at_one_moment_give_the_first_reason(ms, mission, reason):
    bench = Bench()
    bench.arm()
    epoch = _relay(bench, Relay.CLOSED).epoch
    bench.checker.car = Car(mission=mission, relay=Relay.OPEN)
    decision = bench.poll(bench.now + ms)
    assert (decision.reason, decision.epoch) == (reason, (epoch + 1) % 2**32)  # one latch
    # A Stop is the newer cause.
    assert bench.send('ben', Kind.STOP, action=1).reason == Reason.STOP


@pytest.mark.parametrize('late, reason', [(1, Reason.GO_UNUSED), (301, Reason.LINK_LOST)])
@pytest.mark.parametrize('mission', [Mission.READY, Mission.DRIVING])
def test_the_end_of_a_go_comes_before_the_reports_and_after_the_link(mission, late, reason):
    bench = Bench()
    bench.go()
    _report(bench, Mission.OFF)  # so a drive would latch too
    epoch = _hold(bench, GO_MS - 50, Mission.READY).epoch
    bench.checker.car = Car(mission=mission, relay=Relay.OPEN)
    decision = bench.poll(bench.now + late)
    assert (decision.reason, decision.epoch) == (reason, (epoch + 1) % 2**32)  # one latch


def test_a_go_from_an_earlier_arming_is_refused():
    bench = Bench()
    bench.arm()
    bench.checker.car = READY
    first = bench.status['ana'].epoch
    bench.send('ana', Kind.STOP, action=1)
    bench.settle('ana')
    bench.send('ana', Kind.ARM)
    # The app still repeats the first Go, with a fresh challenge.
    assert bench.send('ana', Kind.GO, epoch=first).refusal == Refusal.EPOCH
    assert not bench.poll().go


def test_go_is_refused_while_stopped():
    bench = Bench()
    bench.checker.car = READY
    bench.settle('ana')
    assert bench.send('ana', Kind.GO).refusal == Refusal.NOT_ARMED
    assert not bench.poll().feed


# ----------------------------------------------------------------------
# The age limit
# ----------------------------------------------------------------------
def test_the_age_counts_from_the_issue_of_the_challenge():
    bench = Bench()
    status = bench.arm()
    issued = bench.now
    # This heartbeat needs 200 ms to arrive. The feed ends 300 ms after BEVO
    # issued the challenge, not after the arrival.
    heartbeat = bench.packet('ana', Kind.HEARTBEAT, challenge=status.challenge)
    bench.give(heartbeat, at=issued + 200)
    assert bench.poll(issued + 300).feed
    decision = bench.checker.poll((issued + 300) * MS + 1)
    assert (decision.feed, decision.reason) == (False, Reason.LINK_LOST)


def test_a_steady_stream_of_old_packets_is_not_alive():
    bench = Bench()
    bench.go()
    start = bench.now
    # A queue of 2 s: the packets come at 20 Hz, but each one is old.
    queue = [bench.packet('ana', Kind.HEARTBEAT) for _ in range(40)]
    for i, packet in enumerate(queue):
        bench.give(packet, at=start + i * 50)
    assert bench.poll().reason == Reason.LINK_LOST
    stopped = [r['t_ns'] for r in bench.events('state')][-1]
    assert stopped <= (start + 350) * MS


def test_a_late_packet_cannot_repair_a_lost_link():
    bench = Bench()
    bench.arm()
    armed = bench.now
    challenge = bench.send('ben', Kind.HELLO, at=armed + 250).challenge
    # Nobody polled at 300 ms. This proof is only 100 ms old, but the feed
    # had to end before it arrived.
    bench.send('ana', Kind.HEARTBEAT, at=armed + 350, challenge=challenge)
    assert bench.poll().reason == Reason.LINK_LOST


def test_a_lost_link_latches():
    bench = Bench()
    bench.go()
    bench.now += 301
    for _ in range(50):
        bench.now += 50
        bench.send('ana', Kind.HEARTBEAT)
        assert not bench.poll().feed
    status = bench.status['ana']
    assert (status.state, status.reason) == (State.STOPPED, Reason.LINK_LOST)
    assert (status.state_by, status.stop_count) == ('ana', 0)
    assert status.flags == FLAG_CAN_ARM | FLAG_STATE_BY_YOU
    # The other phone sees who lost the link too.
    other = bench.send('ben', Kind.HELLO)
    assert (other.state_by, other.flags) == ('ana', 0)
    assert bench.send('ana', Kind.ARM).state == State.ARMED


@pytest.mark.parametrize('kind, holds', [
    (Kind.HELLO, False), (Kind.HEARTBEAT, True), (Kind.ARM, True), (Kind.GO, True)])
def test_which_kinds_hold_the_car(kind, holds):
    bench = Bench()
    bench.arm(action=1)
    armed = bench.now
    for _ in range(10):
        bench.now += 50
        # This HELLO is from before the Arm, so it does not end the control. But its
        # challenge is new, so only its kind can make it worth nothing.
        bench.send('ana', kind, action=0 if kind == Kind.HELLO else 1)
        assert bench.poll().feed is (holds or bench.now <= armed + 300)
    assert bench.poll().reason == (Reason.BOOT if holds else Reason.LINK_LOST)


def test_the_other_phone_does_not_hold_the_car():
    bench = Bench()
    bench.arm()
    for _ in range(10):
        bench.now += 50
        bench.send('ben', Kind.HEARTBEAT)
    assert bench.poll().reason == Reason.LINK_LOST


def test_an_older_proof_changes_nothing():
    bench = Bench()
    bench.arm()
    old = bench.packet('ana', Kind.HEARTBEAT)
    armed = bench.now
    bench.send('ana', Kind.HEARTBEAT, at=armed + 100)  # gets a challenge from +100
    bench.send('ana', Kind.HEARTBEAT, at=armed + 150)  # returns it
    bench.give(old, at=armed + 160)
    bench.give(old, at=armed + 170)
    assert bench.poll(armed + 400).feed
    assert not bench.poll(armed + 401).feed


# ----------------------------------------------------------------------
# A phone that gives up control
# ----------------------------------------------------------------------
def _held(state=State.ARMED, **config):
    """Return a bench where Ana holds the car, with Arm as press 3 and Go as press 4."""
    bench = Bench(**config)
    bench.arm(action=3)
    if state == State.GO:
        bench.ready()
        bench.send('ana', Kind.GO, action=4)
    assert bench.poll().state == state
    return bench


# The challenge does not matter, as for a Stop. The number of the press gives the order.
@pytest.mark.parametrize('challenge', [None, NO_CHALLENGE, b'whatever'])
@pytest.mark.parametrize('state, action', [(State.ARMED, 3), (State.GO, 4)])
def test_a_phone_that_gives_up_control_stops_the_car_at_once(state, action, challenge):
    bench = _held(state)
    epoch = bench.poll().epoch
    fields = {} if challenge is None else {'challenge': challenge}
    status = bench.send('ana', Kind.HELLO, action=action, **fields)
    decision = bench.poll()  # no time passed
    assert (decision.state, decision.feed, decision.go) == (State.STOPPED, False, False)
    assert (decision.reason, decision.epoch) == (Reason.RELEASED, (epoch + 1) % 2**32)
    assert (status.state, status.reason) == (State.STOPPED, Reason.RELEASED)
    assert (status.state_by, status.stop_count) == ('ana', 0)
    assert status.flags == FLAG_CAN_ARM | FLAG_STATE_BY_YOU
    # The other phone sees who gave up control, and so does the log.
    other = bench.send('ben', Kind.HELLO)
    assert (other.reason, other.state_by, other.flags & FLAG_STATE_BY_YOU) == (
        Reason.RELEASED, 'ana', 0)
    assert bench.events('state')[-1]['phone'] == 'ana'


@pytest.mark.parametrize('state', [State.ARMED, State.GO])
def test_a_phone_that_gave_up_control_can_arm_again(state):
    bench = _held(state)
    hellos = [bench.packet('ana', Kind.HELLO, action=4) for _ in range(5)]
    epoch = bench.give(hellos[0]).epoch
    for hello in hellos[1:]:
        # Each one is not a new release, or an Arm on its way would meet a new epoch.
        assert bench.give(hello).epoch == epoch
    # The link was good all the time, so nothing makes the operator wait.
    assert bench.send('ana', Kind.ARM, action=5, epoch=epoch).state == State.ARMED
    # Copies of the old HELLO do not stop the car again.
    for hello in hellos:
        assert bench.give(hello).state == State.ARMED
    for _ in range(20):
        bench.now += 50
        bench.send('ana', Kind.HEARTBEAT, action=5)
        assert bench.poll().feed


@pytest.mark.parametrize('state', [State.ARMED, State.GO])
def test_a_late_hello_from_before_the_arm_changes_nothing(state):
    bench = Bench()
    bench.settle('ana')
    # The app sent this before the slide, and the network held it.
    late = bench.packet('ana', Kind.HELLO, action=2)
    bench.arm(action=3)
    if state == State.GO:
        bench.ready()
        bench.send('ana', Kind.GO, action=4)
    decision = bench.poll()
    for _ in range(3):
        assert bench.give(late).state == state
        assert bench.poll() == decision
    # It does not hold the car either. Silence of the app is still a lost link.
    bench.now += 50
    held = bench.now
    for _ in range(2):  # the second one returns the challenge of this moment
        bench.send('ana', Kind.HEARTBEAT, action=4)
    bench.send('ana', Kind.HELLO, at=held + 250, action=2)
    assert bench.poll(held + 300).feed
    assert bench.poll(held + 301).reason == Reason.LINK_LOST


def test_a_hello_from_before_the_go_changes_nothing():
    # The app sends no HELLO between its Arm and its Go. The checker still obeys the newest.
    bench = _held(State.GO)
    assert bench.send('ana', Kind.HELLO, action=3).state == State.GO


@pytest.mark.parametrize('state', [State.ARMED, State.GO])
def test_a_hello_from_a_phone_without_control_changes_nothing(state):
    bench = _held(state)
    decision = bench.poll()
    for action in (0, 3, 4, 99):
        assert bench.send('ben', Kind.HELLO, action=action).state == state
        assert bench.poll() == decision


def test_a_hello_from_another_start_of_the_app_changes_nothing():
    # The numbers of two starts have no order, so this can be an old one.
    bench = _held()
    armed = bench.now
    for ms in (50, 250, 300):
        bench.send('ana', Kind.HELLO, at=armed + ms, session=2, action=9)
        assert bench.poll().state == State.ARMED
    assert bench.poll(armed + 301).reason == Reason.LINK_LOST


def test_a_go_that_was_refused_is_also_a_press():
    # The phone goes on to hold the car after the refusal, and then it gives up control.
    bench = _held(ready_ms=READY_MS)
    assert bench.send('ana', Kind.GO, action=4).refusal == Refusal.NOT_READY
    bench.send('ana', Kind.HEARTBEAT, action=4)
    assert bench.poll().feed
    assert bench.send('ana', Kind.HELLO, action=4).reason == Reason.RELEASED


def test_a_second_arm_that_finds_the_car_armed_holds_it():
    # The network held one copy of the first Arm, and the app gave that press up. Then
    # the person pressed Arm again, for the same epoch. The old copy arrives first.
    bench = Bench()
    bench.settle('ana')
    epoch = bench.status['ana'].epoch
    first = bench.packet('ana', Kind.ARM, action=1)
    late = bench.packet('ana', Kind.HELLO, action=1)
    second = bench.packet('ana', Kind.ARM, action=2)
    assert bench.give(first).epoch == epoch + 1
    status = bench.give(second)
    assert (status.state, status.refusal) == (State.ARMED, Refusal.NONE)  # so the app holds
    assert bench.give(late).state == State.ARMED
    assert bench.give(first).state == State.ARMED  # a copy does not bring the old press back
    assert bench.give(late).state == State.ARMED
    bench.send('ana', Kind.HEARTBEAT, action=2)
    assert bench.send('ana', Kind.HELLO, action=2).reason == Reason.RELEASED


def test_a_hello_that_overtakes_its_arm_does_not_keep_the_car_armed():
    # The app gave up a press that did not arrive yet.
    bench = Bench()
    bench.settle('ana')
    arm = bench.packet('ana', Kind.ARM, action=1)
    assert bench.send('ana', Kind.HELLO, action=1).reason == Reason.BOOT
    assert bench.give(arm).state == State.ARMED
    assert bench.send('ana', Kind.HELLO, action=1).reason == Reason.RELEASED


def test_a_hello_does_not_replace_another_reason():
    bench = _held()
    bench.send('ben', Kind.STOP, action=1)
    status = bench.send('ana', Kind.HELLO, action=3)
    assert (status.reason, status.state_by) == (Reason.STOP, 'ben')
    # A lost link comes first too, also if nobody polled before this HELLO.
    bench = _held()
    assert bench.send('ana', Kind.HELLO, at=bench.now + 301, action=3).reason == Reason.LINK_LOST


# ----------------------------------------------------------------------
# Stop
# ----------------------------------------------------------------------
@pytest.mark.parametrize('name', ['ana', 'ben'])
@pytest.mark.parametrize('challenge', [NO_CHALLENGE, b'whatever'])
def test_a_stop_from_any_paired_phone_needs_no_fresh_challenge(name, challenge):
    bench = Bench()
    bench.go()
    status = bench.send(name, Kind.STOP, action=5, challenge=challenge)
    assert (status.state, status.reason) == (State.STOPPED, Reason.STOP)
    assert (status.state_by, status.stop_count) == (name, 1)
    decision = bench.poll()
    assert (decision.feed, decision.go) == (False, False)


def test_a_stop_that_waited_in_a_queue_still_stops():
    bench = Bench()
    bench.go()
    bench.checker.car = Car(mission=Mission.DRIVING)
    stop = bench.packet('ben', Kind.STOP, action=1)
    for _ in range(130):
        bench.now += 50
        bench.send('ana', Kind.HEARTBEAT)
    assert bench.poll().feed
    assert bench.give(stop).state == State.STOPPED


def test_copies_of_a_done_stop_do_not_stop_the_car_again():
    bench = Bench()
    bench.arm()
    burst = [bench.packet('ben', Kind.STOP, action=1) for _ in range(10)]
    bench.give(burst[0])
    epoch = bench.poll().epoch
    bench.give(burst[1])
    assert bench.poll().epoch == epoch
    bench.settle('ana', 'ben')
    bench.send('ana', Kind.ARM)
    for packet in burst:
        bench.give(packet)
        assert bench.poll().feed
    # The next press is a new Stop. So is a press after the app restarts.
    bench.send('ben', Kind.STOP, action=2)
    assert not bench.poll().feed
    bench.send('ana', Kind.ARM, epoch=bench.poll().epoch)
    assert bench.poll().feed
    bench.send('ben', Kind.STOP, action=1, session=2)
    assert not bench.poll().feed


def test_one_phone_cannot_use_up_the_stop_of_another():
    bench = Bench()
    bench.arm()
    bench.send('ben', Kind.STOP, action=7)
    bench.settle('ana')
    bench.send('ana', Kind.ARM)
    bench.send('ana', Kind.STOP, action=1)
    assert not bench.poll().feed


def test_a_forgotten_session_stops_the_car_rather_than_not():
    bench = Bench()
    bench.arm()
    first = bench.packet('ben', Kind.STOP, action=1, session=100)
    bench.give(first)
    for session in range(101, 109):
        bench.send('ben', Kind.STOP, action=1, session=session)
    bench.settle('ana')
    bench.send('ana', Kind.ARM)
    assert bench.poll().feed
    bench.give(first)
    assert not bench.poll().feed


def test_an_arm_on_its_way_cannot_release_a_stop_that_nobody_saw():
    bench = Bench()
    bench.arm()
    bench.send('ana', Kind.STOP, action=1)
    bench.settle('ana', 'ben')
    seen = bench.status['ana'].epoch
    bench.send('ben', Kind.STOP, action=1)
    # The app repeats the Arm with fresh challenges and the epoch of the press.
    for _ in range(5):
        bench.now += 50
        assert bench.send('ana', Kind.ARM, epoch=seen).refusal == Refusal.EPOCH
    assert bench.status['ana'].state_by == 'ben'
    assert bench.send('ana', Kind.ARM).state == State.ARMED


def test_the_status_names_the_other_person_first():
    bench = Bench(phones=('ana', 'ben', 'cy'))
    bench.arm()
    bench.send('ben', Kind.STOP, action=1)
    ana = bench.send('ana', Kind.STOP, action=1)
    assert (ana.state_by, ana.stop_count, ana.flags & FLAG_STATE_BY_YOU) == ('ben', 2, 0)
    ben = bench.send('ben', Kind.HELLO)
    assert (ben.state_by, ben.stop_count) == ('ana', 2)
    # Ben again: the newest is Ben, and the count is of phones, not presses.
    bench.send('ben', Kind.STOP, action=2)
    cy = bench.send('cy', Kind.HELLO)
    assert (cy.state_by, cy.stop_count) == ('ben', 2)
    bench.settle('ana')
    armed = bench.send('ana', Kind.ARM)
    assert (armed.state, armed.state_by, armed.stop_count) == (State.ARMED, 'ana', 0)


def test_boot_and_clock_name_nobody_but_keep_a_stop():
    bench = Bench()
    status = bench.send('ana', Kind.HELLO)
    assert (status.reason, status.state_by, status.stop_count) == (Reason.BOOT, '', 0)
    bench.arm()
    bench.poll(bench.now - 1)
    status = bench.send('ana', Kind.HELLO)
    assert (status.reason, status.state_by, status.stop_count) == (Reason.CLOCK, '', 0)
    bench.send('ben', Kind.STOP, action=1)
    bench.poll(bench.now - 1)
    status = bench.send('ana', Kind.HELLO)
    assert (status.reason, status.state_by, status.stop_count) == (Reason.CLOCK, 'ben', 1)


# ----------------------------------------------------------------------
# Two phones, restarts, strangers
# ----------------------------------------------------------------------
def test_only_the_active_phone_can_give_go_and_only_one_phone_is_active():
    bench = Bench()
    bench.arm()
    bench.ready()
    assert bench.send('ben', Kind.GO, epoch=bench.poll().epoch).refusal == Refusal.OTHER_PHONE
    assert bench.send('ben', Kind.ARM, epoch=bench.poll().epoch).refusal == Refusal.OTHER_PHONE
    assert bench.poll().state == State.ARMED
    # Ben takes over only through a Stop.
    bench.send('ben', Kind.STOP, action=1)
    bench.settle('ana', 'ben')
    assert bench.send('ben', Kind.ARM).flags & FLAG_ACTIVE
    assert bench.send('ana', Kind.GO, epoch=bench.poll().epoch).refusal == Refusal.OTHER_PHONE
    assert bench.send('ben', Kind.GO, epoch=bench.poll().epoch).state == State.GO


def test_nothing_from_before_a_restart_counts():
    before = Bench()
    before.go()
    packets = [before.packet('ana', kind) for kind in (Kind.HEARTBEAT, Kind.ARM, Kind.GO)]
    after = Bench(seed=2)
    after.checker.car = READY
    after.settle('ana')
    for packet in packets:
        assert after.give(packet) is not None  # the phone still gets a status
        assert after.poll().state == State.STOPPED
    # The app repeats its Arm with a fresh challenge and the old epoch.
    old = before.status['ana'].epoch
    assert after.send('ana', Kind.ARM, epoch=old).refusal == Refusal.EPOCH


def test_a_restarted_app_can_arm_again():
    bench = Bench()
    bench.arm()
    # The packet numbers of the new session start at 0 again.
    for seq in range(20):
        bench.send('ana', Kind.HELLO, at=bench.now + 50, session=2, seq=seq)
    assert bench.poll().reason == Reason.LINK_LOST
    assert bench.send('ana', Kind.ARM, session=2, seq=20).state == State.ARMED
    for seq in range(21, 40):
        bench.send('ana', Kind.HEARTBEAT, at=bench.now + 50, session=2, seq=seq)
        assert bench.poll().feed


def test_a_new_address_changes_nothing():
    bench = Bench()
    bench.arm()
    for port in range(20):
        bench.now += 50
        packet = bench.packet('ana', Kind.HEARTBEAT)
        assert bench.give(packet, source=('100.64.0.7', port)) is not None
        bench.status['ana'] = bench.give(packet, source=('100.64.0.8', port))
    assert bench.poll().feed


def test_a_stranger_gets_no_reply_and_stops_nothing():
    bench = Bench()
    bench.arm()
    for kind in Kind:
        assert bench.send('mallory', kind, action=1) is None
    forged = bytearray(bench.packet('mallory', Kind.STOP, action=1))
    forged[8:16] = bench.keys['ana'].id
    assert bench.give(bytes(forged)) is None
    assert bench.poll().feed
    assert [r['bad'] for r in bench.events('dropped')] == ['UNKNOWN_PHONE', 'SIGNATURE']


def test_a_revoked_phone_is_a_stranger_after_the_restart():
    bench = Bench(phones=('ana',))
    bench.keys['ben'] = Bench().keys['ben']
    bench.arm('ana', others=())
    assert bench.send('ben', Kind.STOP, action=1) is None
    assert bench.poll().feed


def test_no_paired_phone_means_no_feed():
    checker = Checker({}, Config(300), 0, bytes)
    assert not checker.poll(10**12).feed


# ----------------------------------------------------------------------
# The clock, the memory and the log
# ----------------------------------------------------------------------
def test_a_clock_that_goes_back_latches():
    bench = Bench()
    bench.go()
    assert bench.poll(bench.now).feed
    decision = bench.checker.poll(bench.now * MS - 1)
    assert (decision.feed, decision.reason) == (False, Reason.CLOCK)
    # The old challenges are gone, so the link must get steady again.
    assert bench.send('ana', Kind.ARM, epoch=decision.epoch).refusal == Refusal.STALE


def test_a_flood_of_bad_packets_leaves_no_state_and_few_records():
    bench = Bench()
    bench.go()
    bench.checker.records.clear()
    for i in range(5000):
        bench.now += 0.01
        bench.give(bench.random.randbytes(bench.random.choice((0, 40, 111, 112, 113, 1400))),
                   source=('100.64.0.9', i))
    assert bench.poll().feed
    assert len(bench.checker.records) <= 2
    assert len(bench.checker._challenges) <= 32


def test_a_flood_of_good_packets_cannot_push_out_a_challenge():
    bench = Bench()
    status = bench.arm()
    hello = bench.packet('ben', Kind.HELLO)
    for _ in range(2900):
        bench.now += 0.1
        bench.give(hello)
    assert len(bench.checker._challenges) <= 300 // 10 + 1
    bench.send('ana', Kind.HEARTBEAT, challenge=status.challenge)
    assert bench.checker.records[-1]['age_ms'] == pytest.approx(290)


def test_dropped_packets_are_counted_once_a_second():
    bench = Bench()
    for ms in range(2500):
        bench.give(b'x', at=ms)
    assert [r['packets'] for r in bench.events('dropped')] == [1, 1000, 1000]


def test_the_log_has_the_numbers_for_200():
    bench = Bench()
    status = bench.send('ana', Kind.HELLO, at=1000, seq=1)
    bench.send('ana', Kind.HELLO, at=1070, seq=2, hold_ms=25)
    bench.status['ana'] = status  # two status packets are lost
    bench.send('ana', Kind.HEARTBEAT, at=1220, seq=5, hold_ms=100, phone_ms=77)
    first, second, third = bench.events('packet')
    assert (first['gap_ms'], first['age_ms'], first['peak_age_ms'], first['rtt_ms'],
            first['lost']) == (None, None, None, None, None)
    assert (second['gap_ms'], second['age_ms'], second['rtt_ms'], second['lost']) == (
        70, 70, 45, 0)
    assert third == {
        't_ns': 1220 * MS, 'event': 'packet', 'phone': 'ana', 'kind': 'HEARTBEAT',
        'session': 1, 'seq': 5, 'action': 0, 'source': "('127.0.0.1', 1)", 'phone_ms': 77,
        'gap_ms': 150, 'age_ms': 220, 'peak_age_ms': 220, 'rtt_ms': 120, 'lost': 2}


def test_the_status_shows_the_age_of_the_active_phone():
    bench = Bench()
    assert bench.send('ana', Kind.HELLO).age_ms == U16_UNKNOWN
    bench.arm()
    armed = bench.now
    # The Arm returned a challenge that BEVO issued in the same millisecond.
    assert bench.status['ana'].age_ms == 0
    assert bench.send('ben', Kind.HELLO, at=armed + 100).age_ms == 100


def test_the_epoch_wraps():
    checker = Bench().checker
    checker._epoch = 0xFFFFFFFF
    checker.poll(-1)  # any latch
    assert checker.poll(0).epoch == 0


def test_a_random_source_that_gives_zero_is_asked_again():
    numbers = iter([bytes(4), bytes(8), bytes(8), b'12345678'])
    bench = Bench()
    bench.checker = Checker({'ana': bench.keys['ana'].public}, Config(300), 0,
                            lambda count: next(numbers))
    assert bench.send('ana', Kind.HELLO).challenge == b'12345678'


@pytest.mark.parametrize('field', ['max_age_ms', 'settle_ms', 'go_ms', 'ready_ms'])
@pytest.mark.parametrize('value', [0, -1, 10_001, 0.5, 300.0, float('nan'), True, None, '300'])
def test_a_bad_config_is_refused(field, value):
    with pytest.raises(ValueError, match=field):
        Config(**{'max_age_ms': 300, field: value})


def test_the_time_for_a_drive_can_be_set():
    assert Config(300).go_ms == GO_MS
    bench = Bench(go_ms=100)
    bench.go()
    assert _hold(bench, 100).go
    assert bench.poll(bench.now + 1).reason == Reason.GO_UNUSED


def test_the_time_in_ready_can_be_set():
    assert Config(300).ready_ms == READY_MS  # DD.3.2
    bench = Bench(ready_ms=100)
    bench.arm()
    _hold(bench, 99, Mission.READY)
    assert bench.send('ana', Kind.GO).refusal == Refusal.NOT_READY
    assert bench.send('ana', Kind.GO, at=bench.now + 1).state == State.GO


def test_the_age_limit_has_no_default():
    # #200 picks it. A default here would become the car's number by accident.
    with pytest.raises(TypeError):
        Config()
