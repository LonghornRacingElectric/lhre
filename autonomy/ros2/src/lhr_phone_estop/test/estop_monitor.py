"""
The rules that must always hold, checked after every single step.

Monitor stands between a test and the checker. It sees only what goes in and
what comes out, and the truth that the checker cannot see: who made each
packet, when it was sent, and what was on the screen when a person pressed.
It is a second reading of the protocol page and shares no code with checker.py.

1.  FEED: a feed needs an answer from the active phone to a challenge that is
    at most max_age_ms old, and the phone really sent a packet in that time.
2.  GAP: a feed that had to end does not come back when a late packet arrives.
3.  ARM: only a valid Arm leaves the latch: paired key, fresh challenge,
    current epoch, steady link, a car whose last report is not DRIVING, and a
    relay that does not read closed.
4.  GO: only a valid Go gives go: active phone, fresh challenge, current epoch,
    a car that reported READY and nothing else for ready_ms, and a relay that does
    not read open. Silence is something else. There is no way from STOPPED to GO in
    one step. A car that drives in ARMED latches. So does a car that drives in GO,
    unless it is the one drive that follows the READY of that Go. That drive must
    start at most go_ms after the Go, or the car latches.
5.  STOP: each new Stop from a paired phone latches at once, whatever its age.
    A copy of a Stop that is already done changes nothing.
6.  SEEN: an Arm releases only a stop that was on the screen at the press, and
    a Go starts only the arming that was on the screen at the press.
7.  NOISE: a packet that is not from a paired phone changes nothing and gets
    no reply. A reply is never longer than its packet.
8.  RESTART: after a restart or a clock that goes back, the checker is
    stopped and nothing from before counts.
9.  EPOCH: each change of state changes the epoch, and nothing else does,
    except a new Stop in STOPPED.
10. STATUS: each reply tells its receiver the truth. It names who stopped, or
    who has control.
11. MEMORY: the state stays small, whatever arrives.
12. RELAY: a relay that opens while BEVO feeds latches. In ARMED it must first
    read closed after the Arm. In GO each open relay counts. Silence never does.
13. RELEASE: a HELLO of the app that armed the car latches at once, whatever its
    age, if that app made it after each press that it held the car with. A HELLO
    from before one of them changes nothing. So does one from another phone or
    from another start of the app.

Each rule is checked in both directions: what is allowed must also work.
"""

from dataclasses import dataclass

from lhr_phone_estop.checker import CHALLENGE_NS, SESSIONS
from lhr_phone_estop.packets import (
    FLAG_ACTIVE, FLAG_CAN_ARM, FLAG_STATE_BY_YOU, Kind, Mission, parse_status, Reason,
    Refusal, Relay, State, U16_UNKNOWN)

MS = 1_000_000
PROOFS = (Kind.HEARTBEAT, Kind.ARM, Kind.GO)


@dataclass(frozen=True)
class Made:
    """The truth about one packet that a paired phone made."""

    name: str
    kind: Kind
    session: int
    seq: int
    epoch: int
    action: int
    challenge: bytes
    sent: int = None  # true time, not the clock of the checker
    seen: int = None  # when the status on the screen at the press was made


class Monitor:

    def __init__(self, checker, ids, made, old_challenges=()):
        """Watch checker. ids is {phone name: phone_id}, made is {bytes: Made}."""
        self.checker = checker
        self.ids = ids
        self.made = made
        self.old = set(old_challenges)
        self.limit = checker.config.max_age_ms * MS
        self.settle = checker.config.settle_ms * MS
        self.patience = checker.config.go_ms * MS
        self.hold = checker.config.ready_ms * MS
        self.issued = {}  # challenge -> first reply that carried it
        self.fresh = {name: [] for name in ids}  # (arrival, issue) of fresh packets
        self.stops = {}  # (name, session) -> newest action
        self.stoppers = []
        self.lost = None
        self.active = None
        self.proof = None
        self.app = None  # the session of the Arm
        self.held = set()  # the presses with which that app held the car
        self.sent = None  # true time of the newest packet of the active phone
        self.reported = None  # the last mission that was not UNKNOWN
        self.missions = []  # (time, mission) of each change, UNKNOWN too
        self.go = None  # when the checker took the Go
        self.run = []  # what the car did since the Go, without UNKNOWN and repeats
        self.relays = []  # what the relay did since the Arm, without UNKNOWN and repeats
        self.changed = 0  # true time of the last change of the epoch
        self.count = {}  # what happened, so that a test can show it was not idle
        self.now = checker._now
        self.last = checker.poll(self.now)
        assert (self.last.state, self.last.reason) == (State.STOPPED, Reason.BOOT)

    def note(self, what):
        self.count[what] = self.count.get(what, 0) + 1

    # ------------------------------------------------------------------
    def poll(self, now, true=None):
        self._time(now, now if true is None else true)
        self._check(self.checker.poll(now))
        return self.last

    def give(self, data, now, true=None, source='monitor'):
        """Deliver data. Return the reply."""
        true = now if true is None else true
        self._time(now, true)
        packet = self.made.get(data)
        car = self.checker.car
        reply = self.checker.handle(data, source, now)
        if packet is None:
            assert reply is None, 'NOISE: a reply to a stranger'
            self.note('noise')
        else:
            assert reply is not None and len(reply) <= len(data), 'NOISE: reply'
            self._packet(packet, car, true)
        self._check(self.checker.poll(now))
        if packet is not None:
            self._reply(packet, parse_status(reply))
        return reply

    # ------------------------------------------------------------------
    # What must happen
    # ------------------------------------------------------------------
    def _latch(self, reason, lost=None, true=None):
        self.expect = (State.STOPPED, reason, (self.expect[2] + 1) % 2**32)
        self.active = self.proof = self.sent = None
        self.lost = lost
        self.changed = true
        self.note(reason.name)

    def _time(self, now, true):
        """Expect the changes that time alone makes."""
        self.expect = (self.last.state, self.last.reason, self.last.epoch)
        if now < self.now:
            self.old |= set(self.issued)
            self.issued.clear()
            for arrivals in self.fresh.values():
                arrivals.clear()
            self.missions.clear()
            self._latch(Reason.CLOCK, true=true)
        elif self.active and now - self.proof > self.limit:
            self._latch(Reason.LINK_LOST, lost=self.active, true=true)
        if (self.expect[0] == State.GO and now - self.go > self.patience
                and Mission.DRIVING not in self.run):
            self.note('late drive' if self.checker.car.mission == Mission.DRIVING
                      else 'silent go' if self.checker.car.mission == Mission.UNKNOWN
                      else 'unused go')
            self._latch(Reason.GO_UNUSED, true=true)
        mission = self.checker.car.mission
        if not self.missions or self.missions[-1][1] != mission:
            self.missions.append((now, mission))
        if mission != Mission.UNKNOWN:
            self.reported = mission
            if self.run[-1:] != [mission]:
                self.run.append(mission)
        if self.expect[0] == State.ARMED and self.reported == Mission.DRIVING:
            self._latch(Reason.NO_GO, true=true)
        # One Go allows READY, then DRIVING, then anything but DRIVING.
        if self.expect[0] == State.GO and Mission.DRIVING in self.run[2:]:
            self.note('second drive' if self.run[1] == Mission.DRIVING else 'lost go')
            self._latch(Reason.NO_GO, true=true)
        relay = self.checker.car.relay
        if relay != Relay.UNKNOWN and self.relays[-1:] != [relay]:
            self.relays.append(relay)
        if self.expect[0] == State.ARMED and self.relays[-2:] == [Relay.CLOSED, Relay.OPEN]:
            self.note('opened in ARMED')
            self._latch(Reason.RELAY_OPENED, true=true)
        elif self.expect[0] == State.GO and relay == Relay.OPEN:
            self.note('opened in GO')
            self._latch(Reason.RELAY_OPENED, true=true)
        self.now = now

    def _packet(self, packet, car, true):
        """Expect the changes that a good packet makes."""
        now = self.now
        issue = self.issued.get(packet.challenge)
        if issue is not None and now - issue > self.limit:
            issue = None
            self.note('stale')
        if packet.kind == Kind.STOP:
            key = (packet.name, packet.session)
            if packet.action > self.stops.get(key, -1):
                self.stops[key] = packet.action
                if packet.name in self.stoppers:
                    self.stoppers.remove(packet.name)
                self.stoppers.append(packet.name)
                self._latch(Reason.STOP, true=true)
            else:
                self.note('copy of a stop')
        if packet.name == self.active:
            if packet.session != self.app:
                self.note(f'{packet.kind.name} of another start')
            elif packet.kind != Kind.HELLO:
                self.held.add(packet.action)
            elif any(packet.action < action for action in self.held):
                self.note('late hello')
            else:
                self.note(f'released in {self.expect[0].name}')
                self._latch(Reason.RELEASED, lost=self.active, true=true)
        if issue is not None:
            self.fresh[packet.name].append((now, issue))
            if packet.name == self.active and packet.kind in PROOFS:
                self.proof = max(self.proof, issue)
                if packet.sent is not None:
                    self.sent = max(self.sent, packet.sent)
        state, reason, epoch = self.expect
        current = issue is not None and packet.epoch == epoch
        if (packet.kind == Kind.ARM and state == State.STOPPED and current
                and self._steady(packet.name) and self.reported != Mission.DRIVING
                and car.relay in (Relay.UNKNOWN, Relay.OPEN)):
            assert packet.seen is None or packet.seen >= self.changed, 'SEEN: arm'
            self.expect = (State.ARMED, reason, (epoch + 1) % 2**32)
            self.active, self.proof, self.sent = packet.name, issue, packet.sent
            self.stoppers, self.lost, self.changed = [], None, true
            self.relays = []
            self.app, self.held = packet.session, {packet.action}
            self.note('armed')
        elif (packet.kind == Kind.GO and state == State.ARMED and current
                and packet.name == self.active and car.mission == Mission.READY
                and car.relay in (Relay.UNKNOWN, Relay.CLOSED) and self._ready_long()):
            assert packet.seen is None or packet.seen >= self.changed, 'SEEN: go'
            self.expect = (State.GO, reason, (epoch + 1) % 2**32)
            self.changed = true
            self.go = now
            self.run = [Mission.READY]
            self.note('go')
        elif packet.kind in (Kind.ARM, Kind.GO):
            self.note(f'no {packet.kind.name}')
            if (packet.kind == Kind.GO and state == State.ARMED and current
                    and packet.name == self.active and car.mission == Mission.READY
                    and not self._ready_long()):
                self.note('early go')
        self.true = true

    def _ready_long(self):
        """Return whether the car was READY, as far as anybody saw, for the whole time."""
        since = self.now - self.hold
        # The mission at the start of that time, and each one in it.
        before = [mission for time, mission in self.missions if time <= since][-1:]
        during = [mission for time, mission in self.missions if time > since]
        return bool(before) and {*before, *during} == {Mission.READY}

    def _steady(self, name):
        """Return whether the newest answer was fresh at each moment of the settle time."""
        start = self.now - self.settle
        newest = None
        covered = False
        for arrival, issue in self.fresh[name]:
            if newest is None or arrival - newest > self.limit:
                covered = arrival <= start
            newest = issue if newest is None else max(newest, issue)
        return covered and self.now - newest <= self.limit

    # ------------------------------------------------------------------
    # What did happen
    # ------------------------------------------------------------------
    def _check(self, decision):
        got = (decision.state, decision.reason, decision.epoch)
        assert got == self.expect, f'at {self.now}: got {got}, the rules say {self.expect}'
        assert decision.feed == (decision.state != State.STOPPED)
        assert decision.go == (decision.state == State.GO)
        if decision.feed:
            assert self.now - self.proof <= self.limit, 'FEED: the proof is too old'
        self.last = decision
        checker = self.checker
        assert len(checker._challenges) <= self.limit // CHALLENGE_NS + 1, 'MEMORY'
        assert all(len(p.stops) <= SESSIONS for p in checker._phones.values()), 'MEMORY'

    def check_sender(self, true):
        """Check rule 1 against the true time at which the active phone sent."""
        if self.last.feed:
            assert true - self.sent <= self.limit, 'FEED: the phone was silent for longer'

    def _reply(self, packet, status):
        now, name = self.now, packet.name
        if status.challenge not in self.issued:
            assert status.challenge not in self.old, 'RESTART: a challenge came back'
            self.issued[status.challenge] = now
        assert now - self.issued[status.challenge] < CHALLENGE_NS, 'STATUS: old challenge'
        assert (status.state, status.reason, status.epoch) == self.expect
        assert status.phone_id == self.ids[name]
        assert (status.session, status.seq) == (packet.session, packet.seq)
        assert status.max_age_ms * MS == self.limit
        assert status.car == self.checker.car
        assert status.age_ms == (
            U16_UNKNOWN if self.proof is None else (now - self.proof) // MS)
        others = [other for other in self.stoppers if other != name]
        if self.active:
            by = self.active
        elif others:
            by = others[-1]
        elif self.stoppers:
            by = name
        else:
            by = self.lost or ''
        assert (status.state_by, status.stop_count) == (by, len(self.stoppers))
        flags = 0
        if name == self.active:
            flags |= FLAG_ACTIVE
        if (status.state == State.STOPPED and self._steady(name)
                and self.reported != Mission.DRIVING and status.car.relay != Relay.CLOSED):
            flags |= FLAG_CAN_ARM
        if by == name:
            flags |= FLAG_STATE_BY_YOU
        assert status.flags == flags
        wanted = {Kind.ARM: State.ARMED, Kind.GO: State.GO}.get(packet.kind)
        if wanted is None:
            assert status.refusal == 0
        else:
            # The app reads "no refusal" as "it worked", and ends the press at a
            # refusal. So a repeat of an Arm that worked must not be refused.
            worked = name == self.active and status.state >= wanted
            assert (status.refusal == 0) == worked, 'STATUS: wrong refusal'
        # The operator acts on these, so they must be true.
        if status.refusal == Refusal.NOT_READY:
            assert not self._ready_long(), 'STATUS: the car was ready for long enough'
        if status.refusal == Refusal.DRIVING:
            assert self.reported == Mission.DRIVING, 'STATUS: the car does not drive'
        if status.refusal == Refusal.RELAY_CLOSED:
            assert status.car.relay == Relay.CLOSED, 'STATUS: the relay is not closed'
        if status.refusal == Refusal.RELAY_OPEN:
            assert status.car.relay == Relay.OPEN, 'STATUS: the relay is not open'
        self.note(f'refusal {status.refusal.name}')
