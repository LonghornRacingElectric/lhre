"""
The reference checker of the phone e-stop. It decides if the timer gets a feed.

docs/plans/phone-estop-protocol.md has the rules and the reason for each one.
The caller gives bytes, a source address and a monotonic time. The checker
gives a Decision, a reply and log records. It reads no clock, opens no socket
and never sleeps, so a port to another language is a copy of this file.

The rule that everything here serves: the checker feeds only while the active
phone proves that it answered a challenge that is at most max_age_ms old.
"""

from collections import deque, OrderedDict
from dataclasses import dataclass

from lhr_phone_estop.keys import check_name, PublicKey
from lhr_phone_estop.packets import (
    Bad, BadPacket, Car, FLAG_ACTIVE, FLAG_CAN_ARM, FLAG_STATE_BY_YOU, Kind,
    Mission, NO_CHALLENGE, parse_phone, Reason, Refusal, Relay, State, StatusPacket,
    U16_UNKNOWN, U32)

MS = 1_000_000  # nanoseconds
# A challenge is reused for this long, so a flood cannot fill the memory.
CHALLENGE_NS = 10 * MS
# One log record for each reason to drop a packet in this time.
DROP_LOG_NS = 1000 * MS
# Sessions (app starts) whose Stops are remembered, for each phone.
SESSIONS = 8


@dataclass(frozen=True)
class Config:
    """max_age_ms has no default: #200 picks it."""

    max_age_ms: int
    settle_ms: int = 2000  # how long a link must be fresh before an ARM
    go_ms: int = 5000  # the car must start to drive in this time after a GO
    ready_ms: int = 5000  # how long the car must be READY before a GO (DD.3.2)

    def __post_init__(self):
        for name in ('max_age_ms', 'settle_ms', 'go_ms', 'ready_ms'):
            value = getattr(self, name)
            if type(value) is not int or not 0 < value <= 10_000:
                raise ValueError(f'{name} must be a whole number from 1 to 10000, not {value!r}')


@dataclass(frozen=True)
class Decision:
    feed: bool  # feed the hardware timer now
    go: bool  # the active phone gave Go
    state: State
    reason: Reason  # why the car last stopped
    epoch: int  # changes at each change of state


class Phone:
    """What the checker knows about one paired phone."""

    def __init__(self, name: str, key: bytes):
        check_name(name)
        self.name = name
        self.key = PublicKey(key)
        self.proof_ns = None  # issue time of the newest challenge it returned
        self.steady_ns = None  # start of the current run of fresh proofs
        self.stops = OrderedDict()  # session -> the last Stop action done
        # For the logs only.
        self.arrival_ns = None
        self.session = None
        self.seq = None


class Checker:
    """Feed it packets with handle(), and call poll() immediately before each feed."""

    def __init__(self, phones: dict, config: Config, now_ns: int, random_bytes):
        """Take phones, a {name: 65-byte public key}, and random_bytes(n) -> n random bytes."""
        self.config = config
        self.car = Car()  # the caller keeps this current
        self.records = []  # the caller takes these and empties the list
        self._max_age_ns = config.max_age_ms * MS
        self._random = random_bytes
        self._phones = {}
        for name, key in phones.items():
            phone = Phone(name, key)
            self._phones[phone.key.id] = phone
        self._now = now_ns
        self._challenges = deque()  # (challenge, issue time), oldest first
        self._drops = {}  # Bad -> [packets since the last record, time of that record]
        self._state = State.STOPPED
        self._reason = Reason.BOOT
        # Random, so that a command from before a restart cannot match.
        self._epoch = int.from_bytes(random_bytes(4), 'big')
        self._active = None  # the phone that holds the car
        self._proof_ns = None  # its newest proof
        self._hold_session = self._hold_action = 0  # its newest press, an ARM or a GO
        self._stoppers = []  # phones that sent a Stop since the last ARM, newest last
        self._lost = None  # who lost the link or gave up control, until the next change
        self._drives = False  # the last mission that the car reported was DRIVING
        self._may_drive = False  # a phone gave Go, and it is not used up
        self._go_ns = None  # the time of a Go that did not start a drive yet
        self._ready_ns = None  # the first READY since another report or silence
        self._must_stay_closed = False  # the relay did close, or there is a Go
        self._log_state(None)

    # ------------------------------------------------------------------
    def poll(self, now_ns: int) -> Decision:
        """Return the decision at now_ns. Do not keep it for a later feed."""
        self._advance(now_ns)
        return Decision(feed=self._state != State.STOPPED, go=self._state == State.GO,
                        state=self._state, reason=self._reason, epoch=self._epoch)

    def handle(self, data: bytes, source, now_ns: int):
        """
        Take one datagram. Return the bytes to send back to source, or None.

        source is only for the log. The key identifies the phone.
        """
        # First the age at the current time, then the packet. A late packet
        # must not repair a link that was already lost.
        self._advance(now_ns)
        try:
            packet, signature = parse_phone(data)
            phone = self._phones.get(packet.phone_id)
            if phone is None:
                raise BadPacket(Bad.UNKNOWN_PHONE)
            if not phone.key.verify(signature, packet.signed_bytes()):
                raise BadPacket(Bad.SIGNATURE)
        except BadPacket as error:
            self._drop(error.bad, source)
            return None

        issued_ns = self._issued(packet.challenge)
        self._log_packet(phone, packet, issued_ns, source)
        if packet.kind == Kind.STOP:
            # No test of freshness, order or role: a missed stop is dangerous.
            self._stop(phone, packet)
        self._follow_hold(phone, packet)
        if issued_ns is not None:
            self._prove(phone, packet, issued_ns)
        refusal = Refusal.NONE
        if packet.kind == Kind.ARM:
            refusal = self._arm(phone, packet, issued_ns)
        elif packet.kind == Kind.GO:
            refusal = self._go(phone, packet, issued_ns)
        if refusal != Refusal.NONE:
            self._log('refused', phone=phone.name, kind=packet.kind.name, refusal=refusal.name)
        return self._status(phone, packet, refusal)

    # ------------------------------------------------------------------
    def _advance(self, now_ns: int):
        """Move to now_ns. Latch if the time or a report of the car does not allow a feed."""
        if now_ns < self._now:
            # Nothing measured before this moment has a known age.
            self._now = now_ns
            self._challenges.clear()
            for phone in self._phones.values():
                phone.proof_ns = phone.steady_ns = phone.arrival_ns = None
            self._drops.clear()
            self._ready_ns = None
            self._latch(Reason.CLOCK, None)
        self._now = now_ns
        while self._challenges and now_ns - self._challenges[0][1] > self._max_age_ns:
            self._challenges.popleft()
        if self._state != State.STOPPED and now_ns - self._proof_ns > self._max_age_ns:
            self._latch(Reason.LINK_LOST, self._active)
        if self._go_ns is not None and now_ns - self._go_ns > self.config.go_ms * MS:
            # Also after silence: the car reported READY at the Go, so it can report.
            self._latch(Reason.GO_UNUSED, None)
        if self.car.mission != Mission.UNKNOWN:
            # Silence does not end a drive: the controller can still have the
            # last mission. A car that never reported one can arm.
            drove, self._drives = self._drives, self.car.mission == Mission.DRIVING
            # One Go is for one drive, from the READY of that Go. That READY can
            # still arrive for a moment. Any other report uses up the Go.
            if not self._drives and (drove or self.car.mission != Mission.READY):
                self._may_drive = False
        # A latch and an Arm change nothing here. Silence does: the car can enter
        # READY again in it.
        if self.car.mission != Mission.READY:
            self._ready_ns = None
        elif self._ready_ns is None:
            self._ready_ns = now_ns
        if self._drives:
            self._go_ns = None
            if not self._may_drive and self._state != State.STOPPED:
                self._latch(Reason.NO_GO, None)
        # Silence changes nothing here. After an Arm, the relay needs a moment to close.
        if self._state != State.STOPPED and self.car.relay == Relay.CLOSED:
            self._must_stay_closed = True
        if self._must_stay_closed and self.car.relay == Relay.OPEN:
            self._latch(Reason.RELAY_OPENED, None)

    def _latch(self, reason: Reason, phone):
        """Go to STOPPED. In STOPPED it changes the epoch, so an ARM on its way is refused."""
        self._state = State.STOPPED
        self._reason = reason
        self._active = None
        self._proof_ns = None
        self._may_drive = self._must_stay_closed = False
        self._go_ns = None
        self._lost = phone if reason in (Reason.LINK_LOST, Reason.RELEASED) else None
        self._new_epoch(phone)

    def _new_epoch(self, phone):
        self._epoch = (self._epoch + 1) & U32
        self._log_state(phone)

    # ------------------------------------------------------------------
    def _issued(self, challenge: bytes):
        """Return when the checker issued this challenge, or None if unknown or too old."""
        for known, issued_ns in reversed(self._challenges):
            if known == challenge:
                return issued_ns
        return None

    def _challenge(self) -> bytes:
        """Return the newest challenge. Issue one if the newest is CHALLENGE_NS old."""
        if not self._challenges or self._now - self._challenges[-1][1] >= CHALLENGE_NS:
            challenge = NO_CHALLENGE
            while challenge == NO_CHALLENGE:
                challenge = self._random(len(NO_CHALLENGE))
            self._challenges.append((challenge, self._now))
        return self._challenges[-1][0]

    def _prove(self, phone: Phone, packet, issued_ns: int):
        """Record that phone answered a challenge from issued_ns."""
        if phone.proof_ns is None or self._now - phone.proof_ns > self._max_age_ns:
            phone.steady_ns = self._now
            phone.proof_ns = issued_ns
        phone.proof_ns = max(phone.proof_ns, issued_ns)
        # HELLO is from an app that does not hold the car, so it is no proof for the feed.
        if phone is self._active and packet.kind in (Kind.HEARTBEAT, Kind.ARM, Kind.GO):
            self._proof_ns = max(self._proof_ns, issued_ns)

    def _stop(self, phone: Phone, packet):
        if packet.action <= phone.stops.get(packet.session, -1):
            return  # a copy of a Stop that is already done
        phone.stops[packet.session] = packet.action
        phone.stops.move_to_end(packet.session)
        while len(phone.stops) > SESSIONS:
            phone.stops.popitem(last=False)
        self._stoppers = [p for p in self._stoppers if p is not phone] + [phone]
        self._latch(Reason.STOP, phone)

    def _follow_hold(self, phone: Phone, packet):
        """Latch if the active phone sends HELLO after its newest press: it gave up control."""
        if phone is not self._active or packet.session != self._hold_session:
            return  # a new start of the app has new numbers, so nothing gives an order
        if packet.kind != Kind.HELLO:
            # Also the repeats: the app can hold with a press that found the car armed.
            self._hold_action = max(self._hold_action, packet.action)
        elif packet.action >= self._hold_action:
            # No test of freshness. Only a new press ends HELLO in the app, and it adds
            # 1 to action. So a HELLO from before the press has a lower one, however late.
            self._latch(Reason.RELEASED, phone)

    def _steady(self, phone: Phone) -> bool:
        return (phone.proof_ns is not None
                and self._now - phone.proof_ns <= self._max_age_ns
                and self._now - phone.steady_ns >= self.config.settle_ms * MS)

    def _car_refuses(self) -> Refusal:
        """Return why the car is not safe to arm, or NONE. Only for STOPPED."""
        if self._drives:
            return Refusal.DRIVING  # it would drive on
        if self.car.relay == Relay.CLOSED:
            # No feed, but the relay is not open. So a Stop does not work, or not yet.
            return Refusal.RELAY_CLOSED
        return Refusal.NONE

    def _arm(self, phone: Phone, packet, issued_ns) -> Refusal:
        if self._state != State.STOPPED:
            # A repeat from the active phone asks for nothing new.
            return Refusal.NONE if phone is self._active else Refusal.OTHER_PHONE
        if issued_ns is None:
            return Refusal.STALE
        if packet.epoch != self._epoch:
            return Refusal.EPOCH
        if self._car_refuses() != Refusal.NONE:
            return self._car_refuses()
        if not self._steady(phone):
            return Refusal.NOT_STEADY
        self._state = State.ARMED
        self._active = phone
        self._proof_ns = issued_ns
        self._hold_session, self._hold_action = packet.session, packet.action
        self._stoppers = []
        self._lost = None
        self._new_epoch(phone)
        return Refusal.NONE

    def _go(self, phone: Phone, packet, issued_ns) -> Refusal:
        if self._state == State.STOPPED:
            return Refusal.NOT_ARMED
        if phone is not self._active:
            return Refusal.OTHER_PHONE
        if self._state == State.GO:
            return Refusal.NONE  # a repeat
        if issued_ns is None:
            return Refusal.STALE
        if packet.epoch != self._epoch:
            return Refusal.EPOCH
        if (self._ready_ns is None
                or self._now - self._ready_ns < self.config.ready_ms * MS):
            return Refusal.NOT_READY  # also when the mission is unknown
        if self.car.relay == Relay.OPEN:
            # The brakes hold the car. It would start when the relay closes.
            return Refusal.RELAY_OPEN
        self._state = State.GO
        self._may_drive = self._must_stay_closed = True
        self._go_ns = self._now
        self._new_epoch(phone)
        return Refusal.NONE

    # ------------------------------------------------------------------
    def _state_by(self, receiver: Phone):
        """Return the phone to name: who has control, or who stopped the car."""
        if self._active:
            return self._active
        # A Stop from another phone comes before the receiver's.
        others = [p for p in self._stoppers if p is not receiver]
        if others:
            return others[-1]
        return self._stoppers[-1] if self._stoppers else self._lost

    def _status(self, phone: Phone, packet, refusal: Refusal) -> bytes:
        flags = 0
        if phone is self._active:
            flags |= FLAG_ACTIVE
        if (self._state == State.STOPPED and self._steady(phone)
                and self._car_refuses() == Refusal.NONE):
            flags |= FLAG_CAN_ARM
        state_by = self._state_by(phone)
        if state_by is phone:
            flags |= FLAG_STATE_BY_YOU
        age_ms = U16_UNKNOWN if self._proof_ns is None else (self._now - self._proof_ns) // MS
        return StatusPacket(
            state=self._state, reason=self._reason, phone_id=phone.key.id,
            session=packet.session, seq=packet.seq, epoch=self._epoch,
            max_age_ms=self.config.max_age_ms, challenge=self._challenge(),
            refusal=refusal, flags=flags, age_ms=age_ms, car=self.car,
            stop_count=min(len(self._stoppers), 255),
            state_by=state_by.name if state_by else '').to_bytes()

    # ------------------------------------------------------------------
    def _log(self, event: str, **fields):
        self.records.append({'t_ns': self._now, 'event': event, **fields})

    def _log_state(self, phone):
        self._log('state', state=self._state.name, reason=self._reason.name,
                  epoch=self._epoch, phone=phone.name if phone else None)

    def _log_packet(self, phone: Phone, packet, issued_ns, source):
        """Log one good packet, with the numbers #200 needs. No rule reads them."""
        now = self._now
        age_ns = None if issued_ns is None else now - issued_ns
        same = packet.session == phone.session
        self._log(
            'packet', phone=phone.name, kind=packet.kind.name, session=packet.session,
            seq=packet.seq, action=packet.action, source=str(source), phone_ms=packet.phone_ms,
            gap_ms=_ms(None if phone.arrival_ns is None else now - phone.arrival_ns),
            age_ms=_ms(age_ns),
            peak_age_ms=_ms(None if phone.proof_ns is None else now - phone.proof_ns),
            rtt_ms=None if age_ns is None else _ms(age_ns - packet.hold_ms * MS),
            lost=max(0, packet.seq - phone.seq - 1) if same else None)
        phone.arrival_ns = now
        if not same or packet.seq > phone.seq:
            phone.session, phone.seq = packet.session, packet.seq

    def _drop(self, bad: Bad, source):
        """Count a dropped packet. Log at most one record a second for each reason."""
        drop = self._drops.setdefault(bad, [0, None])
        drop[0] += 1
        if drop[1] is None or self._now - drop[1] >= DROP_LOG_NS:
            self._log('dropped', bad=bad.name, packets=drop[0], source=str(source))
            self._drops[bad] = [0, self._now]


def _ms(duration_ns):
    return None if duration_ns is None else round(duration_ns / MS, 3)
