"""The UDP loop and the sender, with a virtual clock and a pretend socket."""

import itertools
import select
import stat
import sys

from estop_bench import Bench, Key, MS
from lhr_phone_estop import udp
from lhr_phone_estop.keys import parse_key_list
from lhr_phone_estop.packets import Car, Kind, Mission, Reason, State
from lhr_phone_estop.phone import PhoneApp
from lhr_phone_estop.sender import main, new_key, parse_step, Sender
import pytest

BEVO = ('127.0.0.1', 47396)
PHONE = ('127.0.0.1', 50000)


class Wire:
    """One end of a pretend UDP link with no delay."""

    def __init__(self, address):
        self.address = address
        self.waiting = []
        self.others = {address: self}
        self.closed = False

    def join(self, other):
        self.others[other.address] = other
        other.others[self.address] = self

    def sendto(self, data, address):
        if address not in self.others:
            raise OSError('nobody there')
        self.others[address].waiting.append((data, self.address))

    def recvfrom(self, size):
        if not self.waiting:
            raise BlockingIOError
        data, source = self.waiting.pop(0)
        return data[:size], source


class Link:
    """A sender, a checker and a clock that moves 2 ms in each step."""

    def __init__(self, script):
        self.bench = Bench(ready_ms=5000)  # the default, which the app counts too
        self.bevo, self.phone = Wire(BEVO), Wire(PHONE)
        self.bevo.join(self.phone)
        self.now = 0
        key = Key('ana')
        self.app = PhoneApp(key.sign, key.id, 5, 0)
        self.sender = Sender(self.app, self.phone, BEVO,
                             iter([parse_step(step) for step in script.split(',')]), 0)

    def run(self, seconds=200):
        states = []
        self.times = []  # when each state came, in ms
        while self.now < seconds * 1000 * MS and self.sender.tick(self.now):
            udp.pump(self.bevo, self.bench.checker, lambda: self.now)
            decision = self.bench.checker.poll(self.now)
            # A car that gets ready when it is armed.
            self.bench.checker.car = Car(
                mission=Mission.READY if decision.feed else Mission.OFF)
            if not states or states[-1] != (decision.state, decision.reason):
                states.append((decision.state, decision.reason))
                self.times.append(self.now / MS)
            self.now += 2 * MS
        return states


def test_a_script_drives_the_whole_story():
    link = Link('until can-arm, arm, until can-go, go, until go, wait 1, stop, until stopped, '
                'until can-arm, arm, until armed, drop 0.5, until stopped')
    assert link.run() == [
        (State.STOPPED, Reason.BOOT), (State.ARMED, Reason.BOOT), (State.GO, Reason.BOOT),
        (State.STOPPED, Reason.STOP), (State.ARMED, Reason.STOP),
        (State.STOPPED, Reason.LINK_LOST)]
    assert link.sender.error is None
    # The car gets READY one step after the Arm.
    assert 5000 <= link.times[2] - link.times[1] <= 5100


def test_a_script_can_give_up_control():
    link = Link('until can-arm, arm, until armed, wait 1, give-up, until stopped, '
                'until can-arm, arm, until armed')
    assert link.run() == [
        (State.STOPPED, Reason.BOOT), (State.ARMED, Reason.BOOT),
        (State.STOPPED, Reason.RELEASED), (State.ARMED, Reason.RELEASED)]
    assert link.sender.error is None


def test_a_go_before_the_end_of_the_time_in_ready_is_an_error():
    link = Link('until can-arm, arm, until armed, wait 1.5, go')
    link.run()
    assert link.sender.error == (
        'the app does not offer "go": ARMED | this phone has control | mission READY | Go in 4 s')


def test_a_press_that_the_app_does_not_offer_is_an_error():
    link = Link('arm')
    link.run()
    assert link.sender.error == 'the app does not offer "arm": NO LINK | a Stop may not arrive'


def test_a_condition_that_never_comes_ends_with_an_error():
    link = Link('until driving')
    link.run()
    assert link.sender.error == 'gave up on "until driving" after 120 s'


def test_it_ignores_other_senders():
    link = Link('wait 1')
    stranger = Wire(('127.0.0.1', 9))
    stranger.join(link.phone)
    link.run(0.1)
    before = link.app.status
    reply = link.bench.checker.handle(link.app.next_packet(link.now), 'x', link.now)
    stranger.sendto(reply, PHONE)
    link.sender.tick(link.now)
    assert link.app.status is before


@pytest.mark.parametrize('text', [
    '', 'fly', 'arm now', 'wait', 'wait -1', 'wait nan', 'wait inf', 'drop 1 2',
    'until', 'until later'])
def test_a_bad_step_is_refused(text):
    with pytest.raises(ValueError):
        parse_step(text)


def test_new_key_makes_a_list_that_loads(tmp_path, capsys):
    folder = tmp_path / 'keys'
    new_key(folder, 'ana')
    key_list = new_key(folder, 'ben')
    keys = parse_key_list(key_list.read_text(encoding='ascii'))
    assert list(keys) == ['ana', 'ben']
    if sys.platform != 'win32':
        assert stat.S_IMODE((folder / 'ana.pem').stat().st_mode) == 0o600
    assert 'PRIVATE' not in capsys.readouterr().out
    before = (folder / 'ana.pem').read_bytes()
    with pytest.raises(ValueError, match='twice'):
        new_key(folder, 'ana')
    assert (folder / 'ana.pem').read_bytes() == before
    assert main(['new-key', str(folder), 'a name']) == 1


# ----------------------------------------------------------------------
# The UDP loop
# ----------------------------------------------------------------------
def test_pump_takes_a_limited_number_of_packets():
    bench = Bench()
    bevo, phone = Wire(BEVO), Wire(PHONE)
    bevo.join(phone)
    for _ in range(100):
        phone.sendto(b'junk', BEVO)
    clock = itertools.count()
    assert udp.pump(bevo, bench.checker, lambda: next(clock)) == udp.MAX_PACKETS
    assert next(clock) == udp.MAX_PACKETS  # a new time for each packet
    assert udp.pump(bevo, bench.checker, lambda: 100) == 100 - udp.MAX_PACKETS
    assert udp.pump(bevo, bench.checker, lambda: 100) == 0


def test_pump_replies_to_the_source_and_survives_a_failed_send():
    bench = Bench()
    bevo, phone = Wire(BEVO), Wire(PHONE)
    bevo.join(phone)
    phone.sendto(bench.packet('ana', Kind.HELLO), BEVO)
    bevo.waiting.append((bench.packet('ana', Kind.STOP, action=1), ('127.0.0.1', 1)))
    assert udp.pump(bevo, bench.checker, lambda: 0) == 2
    assert len(phone.waiting) == 1
    assert bench.checker.poll(0).reason == Reason.STOP


def test_a_real_socket_is_on_localhost_and_does_not_cut_a_long_packet():
    server, client = udp.open_socket(0), udp.open_socket(0)
    try:
        assert server.getsockname()[0] == '127.0.0.1'
        assert udp.receive(server) is None
        packet = Bench().packet('ana', Kind.STOP, action=1) + b'x'
        client.sendto(packet, server.getsockname())
        assert select.select([server], [], [], 30)[0]
        assert udp.receive(server) == (packet, client.getsockname())
    finally:
        server.close()
        client.close()


def test_a_busy_port_is_an_error():
    first = udp.open_socket(0)
    try:
        with pytest.raises(OSError):
            udp.open_socket(first.getsockname()[1])
    finally:
        first.close()
