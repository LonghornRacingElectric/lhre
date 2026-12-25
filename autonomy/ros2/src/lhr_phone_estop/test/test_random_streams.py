"""
Seeded random streams against the rules in estop_monitor.py.

test_hostile_packets makes packets that no app would make: any mix of kind,
epoch, challenge and time, with copies, broken bytes and wrong keys.
test_apps_on_a_bad_network runs real app logic on a network that loses,
delays, reorders, doubles and holds packets, with people who press buttons.
"""

from collections import Counter
import heapq
import random

from estop_bench import Key, MS
from estop_monitor import Made, Monitor
from lhr_phone_estop.checker import Checker, Config
from lhr_phone_estop.packets import (
    Car, Kind, Mission, NO_CHALLENGE, parse_phone, PhonePacket, Reason, Relay, State)
from lhr_phone_estop.phone import Mode, PhoneApp
import pytest

HOSTILE_SEEDS = 120
APP_SEEDS = 40


def _damage(rng, data):
    """Return data with a small fault."""
    fault = rng.randrange(4)
    if fault == 0:
        return data[:rng.randrange(len(data))]
    if fault == 1:
        return data + rng.randbytes(rng.randrange(1, 30))
    broken = bytearray(data)
    broken[rng.randrange(len(data))] ^= 1 << rng.randrange(8)
    return bytes(broken)


# ----------------------------------------------------------------------
# Hostile packets
# ----------------------------------------------------------------------
class Hostile:

    def __init__(self, seed):
        self.rng = random.Random(f'hostile {seed}')
        self.keys = {name: Key(name) for name in ('ana', 'ben')}
        self.stranger = Key('mallory')
        self.config = Config(self.rng.choice((25, 100, 300)), self.rng.choice((1, 40, 150)),
                             self.rng.choice((15, 60, 1000)), self.rng.choice((1, 5, 25)))
        self.made = {}
        self.history = []
        self.seq = 0
        self.now = 0
        self.count = Counter()
        self.monitor = None
        self.boot()

    def boot(self):
        old = set()
        if self.monitor:
            self.count.update(self.monitor.count)
            self.count['restart'] += 1
            old = self.monitor.old | set(self.monitor.issued)
        checker = Checker({name: key.public for name, key in self.keys.items()},
                          self.config, self.now, self.rng.randbytes)
        self.monitor = Monitor(checker, {n: k.id for n, k in self.keys.items()},
                               self.made, old)
        self.challenges = [*list(old)[:3], NO_CHALLENGE]

    def step(self):
        rng, monitor = self.rng, self.monitor
        self.now += self._wait()
        # A GO is still short here, so the car must do more in it.
        changes = {State.STOPPED: 0.2, State.ARMED: 0.3, State.GO: 0.9}
        if rng.random() < changes[monitor.last.state]:
            monitor.checker.car = self._car()
        what = rng.random()
        if what < 0.01:
            self.now -= rng.choice((1, 5 * MS, 500 * MS))
            monitor.poll(self.now)
        elif what < 0.015:
            self.boot()
        elif what < 0.15:
            monitor.poll(self.now)
        else:
            reply = monitor.give(self._data(), self.now)
            if reply:
                self.challenges.append(reply[32:40])
                del self.challenges[:-30]

    def _car(self):
        """Return any car, but often one that does what the state asks for."""
        state = self.monitor.last.state
        likely = [Mission.DRIVING] * 3 if state == State.GO else [Mission.READY] * 9
        if state == State.GO and self.monitor.last.epoch % 3 == 0:
            likely = [Mission.READY, Mission.UNKNOWN] * 9  # the Orin never gets this Go
        works = Relay.OPEN if state == State.STOPPED else Relay.CLOSED
        # An open relay ends a GO, and the car must do more in it.
        usual = 9 if state == State.GO else 3
        return Car(mission=self.rng.choice((*likely, *Mission)),
                   relay=self.rng.choice((*[works] * usual, *Relay)))

    def _wait(self):
        """Return a time step. Go often to the exact edge of a limit."""
        rng, monitor = self.rng, self.monitor
        if monitor.proof is not None and rng.random() < 0.06:
            edge = monitor.proof + monitor.limit
            if monitor.last.go:
                edge = min(edge, monitor.go + monitor.patience)
            return max(0, edge + rng.choice((0, 0, 1)) - self.now)
        if (monitor.last.state == State.ARMED and monitor.missions[-1][1] == Mission.READY
                and rng.random() < 0.3):
            edge = monitor.missions[-1][0] + monitor.hold
            return max(0, edge - rng.choice((0, 0, 1)) - self.now)
        return rng.choice((0, 1, MS, rng.randrange(12 * MS), rng.randrange(12 * MS),
                           rng.randrange(40 * MS)))

    def _data(self):
        rng = self.rng
        what = rng.random()
        if self.history and what < 0.15:
            return rng.choice(self.history[-200:])
        if self.history and what < 0.20:
            data = _damage(rng, rng.choice(self.history[-50:]))
            # A flip in the signature could in theory still be correct.
            return data
        if what < 0.23:
            key = self.stranger
            data = PhonePacket(rng.choice(list(Kind)), rng.choice(
                (key.id, self.keys['ana'].id)), 1, 1, self.monitor.last.epoch,
                rng.randrange(9), self.challenges[-1]).signed_bytes()
            return data + key.sign(data)
        name = rng.choice(('ana', 'ana', 'ana', 'ben'))
        # Many a Go in ARMED, and then mostly heartbeats, so that a GO lasts.
        kind = rng.choices(list(Kind), {
            State.STOPPED: (4, 8, 1, 6, 4), State.ARMED: (4, 8, 1, 3, 18),
            State.GO: (4, 20, 1, 1, 1)}[self.monitor.last.state])[0]
        epoch = self.monitor.last.epoch + rng.choice((0, 0, 0, 0, 0, 0, 1, -1, -2))
        challenge = self.challenges[-1] if rng.random() < 0.7 else rng.choice(self.challenges)
        self.seq += 1
        made = Made(name, kind, rng.randrange(1, 4), self.seq, epoch % 2**32,
                    rng.choice((rng.randrange(5), self.seq)), challenge)
        key = self.keys[name]
        data = PhonePacket(kind, key.id, made.session, made.seq, made.epoch, made.action,
                           made.challenge).signed_bytes()
        data += key.sign(data)
        self.made[data] = made
        self.history.append(data)
        return data


def test_hostile_packets():
    count = Counter()
    for seed in range(HOSTILE_SEEDS):
        hostile = Hostile(seed)
        for step in range(1500):
            try:
                hostile.step()
            except AssertionError as error:
                raise AssertionError(f'seed {seed}, step {step}: {error}') from error
        count += hostile.count + Counter(hostile.monitor.count)
    # The streams must reach everything, or they prove nothing.
    for what in ('armed', 'go', 'STOP', 'LINK_LOST', 'CLOCK', 'restart', 'noise', 'stale',
                 'copy of a stop', 'refusal NONE', 'refusal STALE', 'refusal EPOCH',
                 'refusal NOT_STEADY', 'refusal OTHER_PHONE', 'refusal NOT_ARMED',
                 'refusal NOT_READY', 'refusal DRIVING', 'refusal RELAY_CLOSED',
                 'refusal RELAY_OPEN', 'NO_GO', 'second drive', 'lost go', 'opened in ARMED',
                 'opened in GO', 'GO_UNUSED', 'early go', 'released in ARMED', 'late hello',
                 'HELLO of another start'):
        assert count[what] >= 100, (what, count)
    for what in ('unused go', 'silent go', 'late drive', 'released in GO'):
        assert count[what] >= 20, (what, count)


# ----------------------------------------------------------------------
# Apps, people and a bad network
# ----------------------------------------------------------------------
class World:
    """Two or three phones, one checker, and an event queue in true time."""

    def __init__(self, seed, calm=False):
        self.rng = rng = random.Random(f'world {seed}')
        self.calm = calm
        self.keys = {name: Key(name) for name in ('ana', 'ben', 'cy')[:rng.choice((2, 2, 3))]}
        self.config = Config(rng.choice((400, 800, 1500)), rng.choice((500, 2000)),
                             5000 if calm else rng.choice((500, 1000, 3000)),
                             5000 if calm else rng.choice((100, 500, 1000)))
        self.loss = 0 if calm else rng.choice((0, 0.02, 0.1, 0.3))
        self.delay = 23 * MS if calm else rng.choice((5, 25, 100)) * MS
        self.measured = calm or rng.random() < 0.7  # the car reports its relay
        self.true = 0
        self.offset = 0  # clock of the checker = true time + offset
        self.events = []
        self.order = 0
        self.made = {}
        self.created = {}  # status bytes -> true time
        self.sniffed = []
        self.count = Counter()
        self.monitor = None
        self.apps = {}
        self.held_until = dict.fromkeys(self.keys, 0)
        self.seen = {}  # phone -> when the status at its last press was made
        self.boot()
        for name in self.keys:
            self.start_app(name)
            self.at(rng.randrange(3000 * MS), self.person, name)
        self.at(0, self.tick)
        self.at(0, self.mission)
        if not calm:
            self.at(rng.randrange(5000 * MS), self.trouble)

    # ------------------------------------------------------------------
    def at(self, delay, action, *args):
        self.order += 1
        heapq.heappush(self.events, (self.true + int(delay), self.order, action, args))

    def run(self, seconds):
        while self.events[0][0] <= seconds * 1000 * MS:
            self.true, _, action, args = heapq.heappop(self.events)
            action(*args)
        self.count += Counter(self.monitor.count)
        return self

    def boot(self):
        old = set()
        if self.monitor:
            self.count += Counter(self.monitor.count)
            self.count['restart'] += 1
            old = self.monitor.old | set(self.monitor.issued)
        checker = Checker({name: key.public for name, key in self.keys.items()},
                          self.config, self.true + self.offset, self.rng.randbytes)
        self.monitor = Monitor(checker, {n: k.id for n, k in self.keys.items()},
                               self.made, old)
        self.monitor.changed = self.true

    def start_app(self, name):
        key = self.keys[name]
        app = PhoneApp(key.sign, key.id, self.rng.getrandbits(32), self.true,
                       self.config.ready_ms)
        self.apps[name] = app
        self.at(0, self.send, name, app, 0)

    # ------------------------------------------------------------------
    def tick(self):
        """Poll like the feed loop on BEVO, with some late loops."""
        self.monitor.poll(self.true + self.offset, self.true)
        self.monitor.check_sender(self.true)
        self.at(self.rng.choice((10, 10, 10, 10, 10, 10, 10, 10, 10, 300)) * MS
                if not self.calm else 10 * MS, self.tick)

    def send(self, name, app, due):
        if self.apps[name] is not app or app.due_ns > self.true or due not in (0, app.due_ns):
            return  # the app is gone, or a press moved its next packet
        data = app.next_packet(self.true)
        packet, _ = parse_phone(data)
        self.made[data] = Made(
            name, packet.kind, packet.session, packet.seq, packet.epoch, packet.action,
            packet.challenge, self.true, self.seen.get(name))
        if not self.calm and self.rng.random() < 0.01:
            # Only on the way to BEVO. A status has no signature: the tailnet
            # lets nobody change one, so the app does not have to notice it.
            data = _damage(self.rng, data)
        self.path(name, data, self.arrive, name)
        self.at(app.due_ns - self.true, self.send, name, app, app.due_ns)

    def path(self, name, data, action, *args):
        """Send data through the network."""
        rng = self.rng
        if self.true < self.held_until[name] and rng.random() < 0.3:
            return  # a full queue
        if rng.random() < self.loss:
            return
        for _ in range(1 if self.calm or rng.random() < 0.95 else 2):
            delay = self.delay if self.calm else rng.expovariate(1 / self.delay)
            arrival = max(self.true, self.held_until[name]) + delay
            self.at(arrival - self.true, action, data, *args)

    def arrive(self, data, name):
        if not self.calm and self.rng.random() < 0.02:
            self.sniffed.append(data)
        reply = self.give(data, 'monitor')
        if reply is not None:
            self.created[reply] = self.true
            self.path(name, reply, self.status, name, self.apps[name])

    def give(self, data, source):
        """Deliver data to the checker, and check what it cannot see. Return the reply."""
        monitor = self.monitor
        name, session = monitor.active, monitor.app
        reply = monitor.give(data, self.true + self.offset, self.true, source)
        monitor.check_sender(self.true)
        if name and not monitor.last.feed and monitor.last.reason == Reason.RELEASED:
            app = self.apps[name]
            assert app._session != session or app.mode not in (Mode.HOLDING, Mode.GOING), (
                'RELEASE: a late packet stopped a car that the phone holds')
        return reply

    def status(self, data, name, app):
        if self.apps[name] is not app:
            return
        app.on_status(data, self.true)
        self.check_app(name)

    # ------------------------------------------------------------------
    def person(self, name):
        """Press what the screen offers, and sometimes Stop."""
        app, rng, now = self.apps[name], self.rng, self.true
        shown = self.created[app.status.to_bytes()] if app.status else -1
        if self.calm:
            pressed = name == 'ana' and (app.slide_arm(now) or app.press_go(now))
        elif rng.random() < (0.05 if name == 'ana' else 0.1):
            app.press_stop(now)
            pressed = True
            self.at(self.config.max_age_ms * MS + 1, self.stop_works, name, app, app._action)
        else:
            pressed = (name == 'ana' or rng.random() < 0.2) and (
                app.slide_arm(now) or app.press_go(now))
        if pressed:
            self.seen[name] = shown
        self.at(app.due_ns - now, self.send, name, app, app.due_ns)
        self.at(rng.randrange(200, 2500) * MS, self.person, name)

    def stop_works(self, name, app, action):
        """Check the promise of the button: with or without a network, no feed is left."""
        self.monitor.poll(self.true + self.offset, self.true)
        if self.monitor.active == name and app._action == action and self.apps[name] is app:
            # Only a phone that held the car makes this promise. Its packets
            # are Stops now, so the feed ends with or without a network.
            raise AssertionError('STOP: a feed one age limit after the press')

    def check_app(self, name):
        """Check that the screen never shows an old status as current."""
        app = self.apps[name]
        if app.live(self.true):
            age = self.true - self.created[app.status.to_bytes()]
            assert age <= self.config.max_age_ms * MS, 'APP: an old status looks current'

    def mission(self):
        """Move the car through its mission states."""
        rng, car = self.rng, self.monitor.checker.car
        if self.monitor.last.feed:
            nobody = not self.calm and rng.random() < 0.03  # drives without a Go
            mission = Mission.DRIVING if self.monitor.last.go or nobody else Mission.READY
            if self.monitor.last.go and not self.calm and self.monitor.last.epoch % 3 == 0:
                # The Orin never gets this Go. Some of these cars are silent too.
                mission = rng.choice((Mission.READY, Mission.READY, Mission.UNKNOWN))
            # A trip, a restart, the end, silence, or READY for a moment after the Go.
            odd = 0.3 if car.mission == Mission.READY else 0.05
            if self.monitor.last.go and not self.calm and rng.random() < odd:
                mission = rng.choice(list(Mission))
        else:
            mission = car.mission if rng.random() < 0.5 else rng.choice(list(Mission))
        self.monitor.checker.car = Car(mission=mission, relay=self.relay())
        self.at(200 * MS, self.mission)

    def relay(self):
        """Measure the relay. It follows the feed, but sometimes it fails, stays or is silent."""
        if not self.measured:
            return Relay.UNKNOWN
        fault = 1 if self.calm else self.rng.random()
        if fault < 0.05:
            return self.rng.choice((Relay.UNKNOWN, Relay.OPEN))
        if fault < 0.2:
            return self.monitor.checker.car.relay
        return Relay.CLOSED if self.monitor.last.feed else Relay.OPEN

    def trouble(self):
        """One fault from the list in the protocol page."""
        rng, name = self.rng, self.rng.choice(list(self.apps))
        fault = rng.choice(('hold', 'hold', 'app', 'boot', 'clock', 'replay', 'replay',
                            'give up', 'give up'))
        self.count[fault] += 1
        if fault == 'hold':
            self.held_until[name] = self.true + rng.randrange(100, 7000) * MS
        elif fault == 'app':
            self.seen.pop(name, None)
            self.start_app(name)
        elif fault == 'give up':
            self.apps[self.monitor.active or name].give_up(self.true)
        elif fault == 'boot':
            self.boot()
        elif fault == 'clock':
            self.offset -= rng.randrange(1, 3000 * MS)
        else:
            for data in rng.sample(self.sniffed, min(20, len(self.sniffed))):
                self.at(rng.randrange(500 * MS), self.replay, data)
        self.at(rng.randrange(1000, 8000) * MS, self.trouble)

    def replay(self, data):
        self.give(data, 'attacker')


def test_apps_on_a_bad_network():
    count = Counter()
    for seed in range(APP_SEEDS):
        try:
            count += World(seed).run(80).count
        except AssertionError as error:
            raise AssertionError(f'seed {seed}: {error}') from error
    for what in ('armed', 'go', 'STOP', 'LINK_LOST', 'CLOCK', 'restart', 'noise', 'stale',
                 'copy of a stop', 'hold', 'app', 'replay', 'refusal EPOCH', 'NO_GO',
                 'second drive', 'lost go', 'opened in ARMED', 'opened in GO', 'GO_UNUSED',
                 'give up', 'released in ARMED', 'released in GO', 'late hello'):
        assert count[what] >= 20, (what, count)


@pytest.mark.parametrize('seed', range(4))
def test_a_calm_network_never_stops_the_car(seed):
    world = World(f'calm {seed}', calm=True)  # only Ana presses, and never Stop
    world.run(30)
    assert world.count['armed'] == world.count['go'] == 1
    assert world.count['LINK_LOST'] == world.count['STOP'] == world.count['no GO'] == 0
    assert world.count['RELEASED'] == 0
    assert world.monitor.last.state == State.GO
