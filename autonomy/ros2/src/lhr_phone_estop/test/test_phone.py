"""What the app sends and shows. The iOS app must do the same."""

import dataclasses

from estop_bench import Bench, Key, MS
from lhr_phone_estop.packets import (
    Car, FLAG_ACTIVE, FLAG_CAN_ARM, Kind, Mission, NO_CHALLENGE, parse_phone, Reason,
    Refusal, State)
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
        return PhoneApp(key.sign, key.id, session, int(self.now * MS))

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
    assert 'ARMED, you hold the car' in pair.screen()
    pair.bench.checker.car = Car(mission=Mission.READY)
    assert pair.app.press_go(int(pair.now * MS))
    assert pair.exchange().kind == Kind.GO
    assert pair.app.mode == Mode.HOLDING
    assert pair.screen() == 'GO, you hold the car | mission READY'
    pair.app.press_stop(int(pair.now * MS))
    assert pair.screen() == 'STOP SENT, NOT CONFIRMED'
    assert pair.exchange().kind == Kind.STOP
    assert pair.app.mode == Mode.IDLE
    assert pair.screen().startswith('STOPPED: STOP BY ana (you)')
    assert {p.kind for p in pair.run(300)} == {Kind.HELLO}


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
    assert pair.screen() == 'STOP SENT, NOT CONFIRMED'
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
    assert pair.screen().endswith('the checker restarted, wait | mission UNKNOWN')


def test_the_screen_when_the_status_is_late():
    pair = Pair()
    pair.arm()
    pair.run(100)
    pair.link = False
    last = pair.app._status_ns / MS
    assert pair.app.screen(int((last + 300) * MS)).startswith('ARMED')
    # The status answers a packet from the same millisecond here.
    late = pair.app.screen(int((last + 301) * MS))
    assert late == 'NO LINK. Last state: ARMED. BEVO HAS STOPPED THE FEED'


def test_the_age_of_a_status_starts_when_its_packet_left():
    pair = Pair()
    pair.run(200)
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
    assert pair.screen().startswith('STOPPED: STOP BY ben, 2 phones pressed Stop')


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


def test_a_refused_go_keeps_the_car_held():
    pair = Pair()
    pair.arm()
    assert pair.app.press_go(int(pair.now * MS))
    pair.exchange()
    assert pair.app.message == f'GO refused: {Refusal.NOT_READY.name}'
    assert pair.app.mode == Mode.HOLDING
    pair.run(1000)
    assert pair.bench.checker.poll(int(pair.now * MS)).feed


@pytest.mark.parametrize('mode', ['idle', 'holding'])
def test_a_restarted_app_does_not_hold_the_car(mode):
    pair = Pair()
    if mode == 'holding':
        pair.arm()
    pair.app = pair.start('ana', session=78)
    assert {p.kind for p in pair.run(500)} == {Kind.HELLO}
    assert not pair.bench.checker.poll(int(pair.now * MS)).feed
