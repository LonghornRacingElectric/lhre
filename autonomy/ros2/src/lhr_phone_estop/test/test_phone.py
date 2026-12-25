"""What the app sends and shows. The iOS app must do the same."""

import dataclasses

from estop_bench import Bench, Key, MS
from lhr_phone_estop import phone
from lhr_phone_estop.checker import Config
from lhr_phone_estop.packets import (
    Bad, BadPacket, Car, FLAG_ACTIVE, FLAG_CAN_ARM, Kind, Mission, NO_CHALLENGE,
    parse_phone, parse_status, Reason, Refusal, Relay, State)
from lhr_phone_estop.phone import Mode, PhoneApp
import pytest


class Pair:
    """One app and one checker with no delay, in ms."""

    def __init__(self, **bench):
        self.bench = Bench(**bench)
        self.now = 0
        self.app = self.start('ana')
        self.link = True

    def start(self, name, session=77):
        key = Key(name)
        return PhoneApp(key.sign, key.id, session, int(self.now * MS),
                        self.bench.checker.config.ready_ms)

    def exchange(self):
        """Send one packet and give the app the answer. Return the packet."""
        self.now = max(self.now, self.app.due_ns / MS)
        data = self.app.next_packet(int(self.now * MS))
        if self.link:
            reply = self.bench.checker.handle(data, 'app', int(self.now * MS))
            self.app.on_status(reply, int(self.now * MS))
        return parse_phone(data)[0]

    def run(self, ms):
        end = self.now + ms
        packets = []
        while self.app.due_ns <= end * MS:
            packets.append(self.exchange())
        self.now = end
        return packets

    def arm(self):
        self.run(500)
        assert self.app.slide_arm(int(self.now * MS))
        self.run(100)
        assert self.app.mode == Mode.HOLDING

    def screen(self):
        return self.app.screen(int(self.now * MS))

    def headline(self):
        return self.app.headline(int(self.now * MS))

    def warning(self):
        return self.app.warning(int(self.now * MS))

    def car(self, mission=Mission.UNKNOWN, relay=Relay.UNKNOWN):
        self.bench.checker.car = Car(mission=mission, relay=relay)


def test_it_sends_20_hz_in_every_mode():
    pair = Pair()
    first = pair.exchange()
    assert (first.kind, first.challenge, first.hold_ms) == (Kind.HELLO, NO_CHALLENGE, 0)
    assert [p.phone_ms for p in pair.run(200)] == [50, 100, 150, 200]
    pair.arm()
    packets = pair.run(500)
    assert {p.kind for p in packets} == {Kind.HEARTBEAT}
    assert len(packets) == 10
    assert all(p.epoch == 0 and p.hold_ms == 50 for p in packets)


def test_arm_go_and_stop():
    pair = Pair()
    pair.arm()
    assert 'ARMED | this phone has control' in pair.screen()
    assert not pair.app.press_go(int(pair.now * MS))  # the car is not READY
    pair.car(Mission.READY)
    pair.run(100)
    assert pair.app.press_go(int(pair.now * MS))
    assert pair.exchange().kind == Kind.GO
    assert pair.app.mode == Mode.HOLDING
    assert pair.screen() == 'GO | this phone has control | mission READY'
    pair.app.press_stop(int(pair.now * MS))
    assert pair.screen() == 'STOP SENT, NOT CONFIRMED'
    assert pair.exchange().kind == Kind.STOP
    assert pair.app.mode == Mode.IDLE
    assert pair.screen().startswith('STOPPED | STOP BY ana (you)')
    assert pair.screen().endswith('STOP CONFIRMED')
    assert {p.kind for p in pair.run(300)} == {Kind.HELLO}


@pytest.mark.parametrize('go', [False, True])
def test_a_phone_that_gives_up_control_stops_the_car_with_its_next_packet(go):
    pair = Pair()
    pair.arm()
    pair.car(Mission.READY)
    pair.run(100)
    if go:
        assert pair.app.press_go(int(pair.now * MS))
        pair.run(100)
    pair.app.give_up(int(pair.now * MS))
    assert pair.app.mode == Mode.IDLE
    assert pair.bench.checker.poll(int(pair.now * MS)).feed  # BEVO cannot know it yet
    start = pair.now
    assert pair.exchange().kind == Kind.HELLO
    assert pair.now - start <= 50
    decision = pair.bench.checker.poll(int(pair.now * MS))
    assert (decision.feed, decision.reason) == (False, Reason.RELEASED)
    assert pair.screen() == ('STOPPED | RELEASED BY ana (you), slide to arm | mission READY | '
                             'control ended')
    pair.run(1000)
    assert pair.bench.checker.poll(int(pair.now * MS)).epoch == decision.epoch
    pair.arm()
    pair.run(1000)
    assert pair.bench.checker.poll(int(pair.now * MS)).feed


def test_only_a_hold_can_be_given_up():
    pair = Pair()
    pair.run(200)
    pair.app.give_up(int(pair.now * MS))
    assert (pair.app.mode, pair.app.message) == (Mode.IDLE, '')
    pair.app.press_stop(int(pair.now * MS))
    pair.app.give_up(int(pair.now * MS))
    assert pair.app.mode == Mode.STOPPING


def test_an_arm_that_worked_without_an_answer_does_not_stay():
    # The path to the phone is broken, so the app does not know that the Arm worked.
    pair = Pair(max_age_ms=5000)
    pair.run(500)
    assert pair.app.slide_arm(int(pair.now * MS))
    checker = pair.bench.checker
    states = []
    while pair.app.due_ns <= 3000 * MS:
        now_ns = pair.app.due_ns
        checker.handle(pair.app.next_packet(now_ns), 'app', now_ns)
        states.append((pair.app.mode, checker.poll(now_ns).reason, checker.poll(now_ns).feed))
    assert states[0] == (Mode.ARMING, Reason.BOOT, True)
    # The first HELLO after the limit of the press ends it, long before the age limit.
    first = states.index((Mode.IDLE, Reason.RELEASED, False))
    assert all(mode == Mode.ARMING and feed for mode, _, feed in states[:first])


def test_a_press_does_not_wait_for_the_next_period():
    pair = Pair()
    pair.arm()
    pair.now += 7
    pair.app.press_stop(int(pair.now * MS))
    assert pair.app.due_ns == int(pair.now * MS)


def test_a_stop_without_a_link_is_a_burst_and_then_goes_on():
    pair = Pair()
    pair.arm()
    pair.link = False
    start = pair.now
    pair.app.press_stop(int(start * MS))
    packets = pair.run(1000)
    assert {p.kind for p in packets} == {Kind.STOP}
    assert len({p.action for p in packets}) == 1
    times = [p.phone_ms - int(start) for p in packets]
    assert times[:12] == [0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 230, 280]
    assert pair.headline() == 'STOP SENT, NOT CONFIRMED'
    pair.link = True
    pair.run(100)
    assert pair.app.mode == Mode.IDLE
    confirmed = [r for r in pair.app.records if r['event'] == 'confirmed'][-1]
    assert (confirmed['kind'], confirmed['after_ms']) == ('STOP', 1030)


def test_stop_works_with_no_status_at_all():
    pair = Pair()
    pair.app.press_stop(0)
    packet = pair.exchange()
    assert (packet.kind, packet.challenge) == (Kind.STOP, NO_CHALLENGE)
    assert pair.bench.checker.poll(0).reason == Reason.STOP


def test_an_old_status_does_not_confirm_a_stop():
    pair = Pair()
    pair.run(300)  # the state is STOPPED, from before the press
    late = pair.app.next_packet(int(pair.now * MS))
    reply = pair.bench.checker.handle(late, 'app', int(pair.now * MS))
    pair.app.press_stop(int(pair.now * MS))
    pair.app.on_status(reply, int(pair.now * MS))
    assert pair.app.mode == Mode.STOPPING


def test_every_packet_of_one_arm_has_the_epoch_and_action_of_the_press():
    pair = Pair()
    pair.run(500)
    epoch = pair.app.status.epoch
    assert pair.app.slide_arm(int(pair.now * MS))
    pair.link = False
    first = pair.run(200)
    # Somebody else stops the car. The answer to an Arm on its way tells it.
    pair.bench.now = pair.now
    pair.bench.send('ben', Kind.STOP, action=1)
    pair.app.status = dataclasses.replace(pair.app.status, epoch=epoch + 1)
    packets = first + pair.run(200)
    assert {(p.kind, p.epoch, p.action) for p in packets} == {(Kind.ARM, epoch, 1)}
    pair.link = True
    pair.exchange()
    assert pair.app.message == 'ARM refused: STALE'
    assert pair.app.mode == Mode.IDLE
    assert not pair.bench.checker.poll(int(pair.now * MS)).feed


def test_an_arm_without_an_answer_ends_after_2_s():
    pair = Pair(max_age_ms=5000)
    pair.run(500)
    pair.app.slide_arm(int(pair.now * MS))
    pair.link = False
    kinds = [p.kind for p in pair.run(3000)]
    assert kinds.count(Kind.ARM) == 41
    assert set(kinds[41:]) == {Kind.HELLO}
    assert pair.app.message == 'ARM refused: no answer'


def test_the_buttons_need_a_fresh_screen():
    pair = Pair()
    now = int(pair.now * MS)
    assert not pair.app.slide_arm(now)
    assert not pair.app.press_go(now)
    pair.run(500)
    pair.now += 301
    assert not pair.app.slide_arm(int(pair.now * MS))
    pair.arm()
    pair.now += 301
    assert not pair.app.press_go(int(pair.now * MS))


def test_an_arm_is_offered_only_when_bevo_accepts_one():
    pair = Pair()
    pair.exchange()
    assert not pair.app.status.flags & FLAG_CAN_ARM
    assert not pair.app.slide_arm(int(pair.now * MS))
    assert pair.screen().endswith('BOOT, BEVO restarted, wait | mission UNKNOWN')


def test_the_screen_when_the_status_is_late():
    pair = Pair()
    pair.arm()
    pair.run(100)
    pair.link = False
    last = pair.app._status_ns / MS
    assert pair.app.screen(int((last + 300) * MS)).startswith('ARMED')
    # The status answers a packet from the same millisecond here.
    late = pair.app.screen(int((last + 301) * MS))
    assert late == ('NO LINK | last state ARMED | BEVO HAS STOPPED THE FEED'
                    ' | a Stop may not arrive')


def test_the_age_of_a_status_starts_when_its_packet_left():
    pair = Pair()
    pair.arm()
    data = pair.app.next_packet(int(pair.now * MS))
    reply = pair.bench.checker.handle(data, 'app', int(pair.now * MS))
    sent = pair.now
    pair.app.on_status(reply, int((sent + 290) * MS))
    assert pair.app.live(int((sent + 300) * MS))
    assert not pair.app.live(int((sent + 301) * MS))
    # The feed can still run: the challenge is as young as its arrival.
    assert not pair.app.feed_is_over(int((sent + 590) * MS))
    assert pair.app.feed_is_over(int((sent + 591) * MS))


def test_the_arm_screen_names_the_other_person():
    pair = Pair()
    pair.arm()
    pair.bench.now = pair.now
    pair.bench.send('ben', Kind.STOP, action=1)
    pair.run(100)
    assert pair.app.mode == Mode.IDLE
    pair.app.press_stop(int(pair.now * MS))
    pair.run(100)
    assert 'STOP BY ben, 2 phones pressed Stop' in pair.screen()


def test_it_ignores_a_status_that_is_not_for_it():
    pair = Pair()
    pair.run(200)
    good = pair.app.status
    now = int(pair.now * MS)
    newer = dataclasses.replace(good, state=State.GO, flags=FLAG_ACTIVE)
    for wrong in (
            dataclasses.replace(newer, phone_id=b'somebody', seq=good.seq),
            dataclasses.replace(newer, session=good.session + 1),
            dataclasses.replace(newer, seq=good.seq),  # the same again
            dataclasses.replace(newer, seq=good.seq - 1),  # an older one
            dataclasses.replace(newer, seq=good.seq + 50)):  # never sent
        pair.app.on_status(wrong.to_bytes(), now)
        assert pair.app.status is good
    pair.app.on_status(b'junk', now)
    assert pair.app.status is good


def test_an_arm_that_meets_a_closed_relay_says_why():
    pair = Pair()
    pair.run(500)
    assert pair.app.slide_arm(int(pair.now * MS))
    pair.car(Mission.EMERGENCY, Relay.CLOSED)  # measured after the slide
    pair.exchange()
    assert pair.app.message == 'ARM refused: RELAY_CLOSED'
    assert (pair.app.mode, pair.headline()) == (Mode.IDLE, 'STOPPING')
    assert not pair.app.slide_arm(int(pair.now * MS))


@pytest.mark.parametrize('relay', Relay)
def test_go_is_not_offered_while_the_relay_reads_open(relay):
    pair = Pair()
    pair.arm()
    pair.car(Mission.READY, relay)
    pair.run(100)
    assert pair.app.press_go(int(pair.now * MS)) is (relay != Relay.OPEN)


def test_a_go_that_meets_an_open_relay_says_why():
    pair = Pair()
    pair.arm()
    pair.car(Mission.READY)  # the relay did not report yet
    pair.run(100)
    assert pair.app.press_go(int(pair.now * MS))
    pair.car(Mission.READY, Relay.OPEN)  # measured after the press
    pair.exchange()
    assert pair.app.message == 'GO refused: RELAY_OPEN'
    assert pair.app.mode == Mode.HOLDING


def test_a_go_that_starts_no_drive_ends_the_hold():
    pair = Pair(go_ms=500)
    pair.arm()
    pair.car(Mission.READY, Relay.CLOSED)
    pair.run(100)
    assert pair.app.press_go(int(pair.now * MS))
    pair.run(400)
    assert pair.screen() == 'GO | this phone has control | mission READY'
    pair.run(200)
    # The relay did not open yet, so the app waits before it offers an Arm.
    assert pair.screen() == 'STOPPING | GO_UNUSED, wait | mission READY'
    pair.car(Mission.EMERGENCY, Relay.OPEN)
    pair.exchange()
    assert pair.screen() == 'STOPPED | GO_UNUSED, slide to arm | mission EMERGENCY'
    assert pair.app.mode == Mode.IDLE


def test_a_relay_that_opens_ends_the_hold():
    pair = Pair()
    pair.arm()
    pair.car(Mission.READY, Relay.CLOSED)
    pair.run(100)
    assert pair.app.press_go(int(pair.now * MS))
    pair.car(Mission.READY, Relay.OPEN)
    pair.exchange()
    assert pair.app.mode == Mode.IDLE
    assert pair.screen() == ('STOPPED | RELAY_OPENED, slide to arm | mission READY | '
                             'GO refused: NOT_ARMED')


@pytest.mark.parametrize('press, reason', [('arm', Reason.BOOT), ('go', Reason.LINK_LOST)])
def test_an_app_that_does_not_know_a_refusal_ends_stopped(monkeypatch, press, reason):
    def older(data):
        status = parse_status(data)
        if status.refusal > Refusal.DRIVING:
            raise BadPacket(Bad.KIND)
        return status

    monkeypatch.setattr(phone, 'parse_status', older)
    pair = Pair()
    if press == 'arm':
        pair.run(500)
        assert pair.app.slide_arm(int(pair.now * MS))
        pair.car(Mission.EMERGENCY, Relay.CLOSED)
    else:
        pair.arm()
        pair.car(Mission.READY)
        pair.run(100)
        assert pair.app.press_go(int(pair.now * MS))
        pair.car(Mission.READY, Relay.OPEN)
    # It drops the answers, so it returns an old challenge until that is too old.
    pair.run(400)
    decision = pair.bench.checker.poll(int(pair.now * MS))
    assert (decision.state, decision.reason) == (State.STOPPED, reason)
    assert pair.app.message == {
        'arm': 'ARM refused: STALE', 'go': 'GO refused: NOT_ARMED'}[press]


@pytest.mark.parametrize('new', [Reason.RELAY_OPENED, Reason.GO_UNUSED, Reason.RELEASED])
def test_an_app_that_does_not_know_a_reason_has_no_link_until_a_stop(monkeypatch, new):
    def older(data):
        status = parse_status(data)
        if status.reason > Reason.NO_GO:
            raise BadPacket(Bad.KIND)
        return status

    monkeypatch.setattr(phone, 'parse_status', older)
    pair = Pair(go_ms=500)
    pair.arm()
    pair.car(Mission.READY, Relay.CLOSED)
    pair.run(100)
    assert pair.app.press_go(int(pair.now * MS))
    pair.run(100)
    pair.car(Mission.READY, Relay.OPEN if new == Reason.RELAY_OPENED else Relay.UNKNOWN)
    if new == Reason.RELEASED:
        pair.app.give_up(int(pair.now * MS))
    pair.run(3000)
    assert pair.bench.checker.poll(int(pair.now * MS)).reason == new
    # Each status has the reason, so the app drops all of them.
    assert pair.headline() == 'NO LINK'
    assert not pair.app.slide_arm(int(pair.now * MS))
    pair.app.press_stop(int(pair.now * MS))
    pair.run(500)
    assert pair.screen() == ('STOPPED | STOP BY ana (you), slide to arm | mission READY | '
                             'STOP CONFIRMED')
    assert pair.app.slide_arm(int(pair.now * MS))


def test_a_refused_go_keeps_the_car_held():
    pair = Pair()
    pair.arm()
    pair.car(Mission.READY)
    pair.run(100)
    assert pair.app.press_go(int(pair.now * MS))
    pair.car(Mission.EMERGENCY)  # the car changed after the press
    pair.exchange()
    assert pair.app.message == f'GO refused: {Refusal.NOT_READY.name}'
    assert pair.app.mode == Mode.HOLDING
    pair.run(1000)
    assert pair.bench.checker.poll(int(pair.now * MS)).feed


def test_go_is_offered_only_when_the_car_is_ready():
    pair = Pair()
    pair.arm()
    for mission in Mission:
        if mission != Mission.DRIVING:  # that latches: nobody gave a Go
            pair.car(mission)
            pair.run(100)
            assert pair.app.press_go(int(pair.now * MS)) is (mission == Mission.READY)
            pair.exchange()


# ----------------------------------------------------------------------
# The time in READY before a Go
# ----------------------------------------------------------------------
READY_MS = 5000


def _first_ready(pair):
    """Let the car get READY. Return the time of the first status that shows it, in ms."""
    pair.car(Mission.READY)
    pair.exchange()
    return pair.now


def test_the_app_and_the_checker_have_the_same_time():
    # A status does not carry the time, so the app has it as a fixed number.
    app = PhoneApp(None, b'', 1, 0)
    assert app.ready_ms == Config(300).ready_ms == READY_MS


def test_the_app_counts_the_time_in_ready_down():
    pair = Pair(ready_ms=READY_MS)
    pair.arm()
    start = _first_ready(pair)
    for after, seconds in ((0, 5), (1, 5), (1000, 4), (1001, 4), (4000, 1), (4999, 1)):
        pair.run(start + after - pair.now)
        assert pair.screen() == (
            f'ARMED | this phone has control | mission READY | Go in {seconds} s'), after
        assert not pair.app.press_go(int(pair.now * MS))
    pair.run(1)
    assert pair.screen() == 'ARMED | this phone has control | mission READY'
    assert pair.app.press_go(int(pair.now * MS))
    pair.exchange()  # BEVO saw READY no later than the app, so it accepts this Go
    assert (pair.headline(), pair.app.message) == ('GO', '')


@pytest.mark.parametrize('between', ['mission', 'silent car', 'no link'])
def test_the_app_starts_the_time_in_ready_again(between):
    pair = Pair(ready_ms=READY_MS)
    _first_ready(pair)
    pair.run(READY_MS)
    if between == 'no link':
        # The app does not know what the car did in the last 0.4 s.
        pair.link = False
        pair.run(400)
        pair.link = True
    else:
        pair.car(Mission.OFF if between == 'mission' else Mission.UNKNOWN)
        pair.exchange()
    start = _first_ready(pair)
    pair.arm()
    pair.run(start + READY_MS - 1 - pair.now)
    assert pair.screen().endswith('mission READY | Go in 1 s')
    assert not pair.app.press_go(int(pair.now * MS))
    pair.run(1)
    assert pair.app.press_go(int(pair.now * MS))


def test_an_arm_after_the_time_in_ready_needs_no_second_wait():
    pair = Pair(ready_ms=READY_MS)
    _first_ready(pair)
    pair.run(READY_MS)
    assert 'Go in' not in pair.screen()  # nobody armed the car
    assert pair.app.slide_arm(int(pair.now * MS))
    pair.exchange()
    assert pair.app.press_go(int(pair.now * MS))
    pair.exchange()
    assert pair.headline() == 'GO'


def test_the_app_shows_the_time_only_while_nothing_else_is_missing():
    pair = Pair(ready_ms=READY_MS)
    _first_ready(pair)
    assert 'Go in' not in pair.screen()
    pair.arm()
    assert 'Go in' in pair.screen()
    pair.car(Mission.READY, Relay.OPEN)
    pair.exchange()
    assert 'Go in' not in pair.screen()  # the end of the time would not bring a Go
    pair.car(Mission.READY, Relay.CLOSED)
    pair.exchange()
    assert 'Go in' in pair.screen()
    pair.link = False
    pair.run(400)
    assert 'Go in' not in pair.screen()


def test_a_break_that_no_status_showed_is_refused_by_bevo():
    pair = Pair(ready_ms=READY_MS)
    pair.arm()
    start = _first_ready(pair)
    pair.run(1010)
    for mission in (Mission.OFF, Mission.READY):  # both between two packets
        pair.car(mission)
        pair.bench.poll(pair.now)
    pair.run(start + READY_MS - pair.now)
    assert pair.app.press_go(int(pair.now * MS))
    pair.exchange()
    assert pair.app.message == 'GO refused: NOT_READY'
    assert (pair.app.mode, pair.headline()) == (Mode.HOLDING, 'ARMED')
    pair.run(1100)
    assert pair.app.press_go(int(pair.now * MS))
    pair.exchange()
    assert pair.headline() == 'GO'


def test_the_feed_is_over_only_for_the_phone_that_had_control():
    # Ben arms at the same moment as Ana, and then Ana loses the link.
    pair = Pair()
    pair.bench.settle('ben')
    pair.now = pair.bench.now
    pair.run(250)
    pair.bench.now = pair.now
    pair.bench.send('ben', Kind.HELLO)
    assert pair.app.slide_arm(int(pair.now * MS))
    assert pair.bench.send('ben', Kind.ARM).state == State.ARMED
    pair.link = False
    pair.run(400)
    assert pair.app.mode == Mode.ARMING
    assert pair.headline() == 'NO LINK'
    assert 'BEVO HAS STOPPED THE FEED' not in pair.screen()  # Ben still holds the car


def test_an_unconfirmed_stop_also_says_that_the_feed_is_over():
    pair = Pair()
    pair.arm()
    pair.link = False
    pair.app.press_stop(int(pair.now * MS))
    pair.run(200)
    assert 'BEVO HAS STOPPED THE FEED' not in pair.screen()
    pair.run(200)
    assert pair.headline() == 'STOP SENT, NOT CONFIRMED'
    assert 'BEVO HAS STOPPED THE FEED' in pair.screen()


def test_the_age_of_a_status_is_right_after_an_hour_without_a_link():
    pair = Pair()
    pair.run(200)
    last = pair.now
    pair.link = False
    for minutes in (1, 60):  # more packets than the send times that it keeps
        pair.run(minutes * 60_000 - (pair.now - last))
        assert pair.app.status_age_ns(int(pair.now * MS)) == minutes * 60_000 * MS


def test_a_late_timer_does_not_lower_the_rate():
    pair = Pair()
    times = []
    for _ in range(100):
        pair.app.next_packet(pair.app.due_ns + 7 * MS)  # each wake-up is 7 ms late
        times.append(pair.app.due_ns / MS)
    assert times == [50 * n for n in range(1, 101)]
    # A long pause must not end in a burst of the packets that it missed.
    pair.app.next_packet(10_000 * MS)
    assert pair.app.due_ns == 10_050 * MS


def test_a_restarted_app_says_that_it_gave_up_control():
    pair = Pair()
    pair.arm()
    pair.app = pair.start('ana', session=78)
    pair.run(100)
    assert pair.app.status.flags & FLAG_ACTIVE  # BEVO still feeds for a moment
    assert pair.screen().startswith('ARMED | this phone gave up control')


def test_another_phone_that_has_control_is_named():
    pair = Pair()
    pair.run(500)
    pair.bench.now = pair.now
    pair.bench.arm('ben', others=())
    pair.now = pair.bench.now
    pair.exchange()
    assert pair.screen().startswith('ARMED | ben has control')


def test_a_message_ends_when_the_state_changes():
    pair = Pair()
    pair.run(500)
    pair.app.slide_arm(int(pair.now * MS))
    pair.bench.now = pair.now
    pair.bench.send('ben', Kind.STOP, action=1)
    pair.exchange()
    assert pair.app.message == 'ARM refused: EPOCH'
    pair.run(500)
    assert pair.app.message == 'ARM refused: EPOCH'  # the state is the same
    pair.bench.now = pair.now
    pair.bench.send('ben', Kind.STOP, action=2)
    pair.run(100)
    assert pair.app.message == ''


def test_stop_is_ready_only_while_bevo_answers():
    pair = Pair()
    assert not pair.app.stop_ready(0)
    assert pair.screen() == 'NO LINK | a Stop may not arrive'
    pair.run(200)
    assert pair.app.stop_ready(int(pair.now * MS))
    assert 'may not arrive' not in pair.screen()
    pair.link = False
    pair.run(400)
    assert not pair.app.stop_ready(int(pair.now * MS))
    assert 'a Stop may not arrive' in pair.screen()


# ----------------------------------------------------------------------
# The headline after a Stop
# ----------------------------------------------------------------------
WARNING = 'THE CAR MAY STILL MOVE. Use another way to stop the car.'


@pytest.mark.parametrize('car, headline', [
    ({}, 'STOP IS ON'),  # nobody measured the car, so the screen does not say STOPPED
    ({'mission': Mission.EMERGENCY}, 'STOPPED'),
    ({'relay': Relay.OPEN}, 'STOPPED'),
    ({'mission': Mission.EMERGENCY, 'relay': Relay.OPEN}, 'STOPPED'),
    ({'mission': Mission.DRIVING}, 'STOPPING'),
    ({'relay': Relay.CLOSED}, 'STOPPING'),
    ({'mission': Mission.DRIVING, 'relay': Relay.OPEN}, 'STOPPING'),
    ({'mission': Mission.EMERGENCY, 'relay': Relay.CLOSED}, 'STOPPING')])
def test_the_headline_after_a_stop(car, headline):
    pair = Pair()
    pair.arm()
    pair.app.press_stop(int(pair.now * MS))
    pair.car(**car)
    pair.exchange()
    stopped = pair.now
    assert pair.app.message == 'STOP CONFIRMED'
    assert (pair.headline(), pair.warning()) == (headline, '')
    pair.run(950)
    assert pair.warning() == ''
    pair.run(1000 - (pair.now - stopped))
    assert pair.headline() == headline
    assert pair.warning() == (WARNING if headline == 'STOPPING' else '')
    # The slide would release the latch of a car that may still move.
    assert pair.app.slide_arm(int(pair.now * MS)) is (headline != 'STOPPING')


def test_the_warning_ends_with_the_contradiction():
    pair = Pair()
    pair.arm()
    pair.car(relay=Relay.CLOSED)
    pair.app.press_stop(int(pair.now * MS))
    pair.run(1500)
    assert pair.warning() == WARNING
    # A second press does not start the 1 s again.
    pair.app.press_stop(int(pair.now * MS))
    pair.exchange()
    assert pair.warning() == WARNING
    pair.car(relay=Relay.OPEN)
    pair.run(100)
    assert (pair.headline(), pair.warning()) == ('STOPPED', '')
    # The next Stop has its own 1 s.
    pair.arm()
    pair.app.press_stop(int(pair.now * MS))
    pair.car(relay=Relay.CLOSED)
    pair.exchange()
    assert (pair.headline(), pair.warning()) == ('STOPPING', '')


def test_an_unconfirmed_stop_warns_after_1_s():
    pair = Pair()
    pair.arm()
    pair.link = False
    pair.app.press_stop(int(pair.now * MS))
    pair.run(990)
    assert pair.warning() == ''
    pair.run(10)
    assert pair.warning() == WARNING


@pytest.mark.parametrize('mode', ['idle', 'holding'])
def test_a_restarted_app_does_not_hold_the_car(mode):
    pair = Pair()
    if mode == 'holding':
        pair.arm()
    pair.app = pair.start('ana', session=78)
    assert {p.kind for p in pair.run(500)} == {Kind.HELLO}
    assert not pair.bench.checker.poll(int(pair.now * MS)).feed
