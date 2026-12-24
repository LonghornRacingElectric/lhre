"""
What the phone app does, without a screen, a socket or a clock.

The test sender and the random tests use it, and the iOS app can copy its
modes. The caller gives a sign function and a monotonic time.
"""

from collections import OrderedDict
from enum import Enum

from lhr_phone_estop.packets import (
    BadPacket, FLAG_ACTIVE, FLAG_CAN_ARM, FLAG_STOPPED_BY_YOU, Kind, NO_CHALLENGE,
    parse_status, PhonePacket, Reason, Refusal, State, U32)

MS = 1_000_000  # nanoseconds
PERIOD_NS = 50 * MS
BURST_PACKETS = 10
BURST_PERIOD_NS = 20 * MS
PRESS_LIMIT_NS = 2000 * MS  # an ARM or a GO without an answer ends after this
SENT_KEPT = 1000  # send times kept, about 50 s


class Mode(Enum):
    IDLE = Kind.HELLO
    ARMING = Kind.ARM
    HOLDING = Kind.HEARTBEAT
    GOING = Kind.GO
    STOPPING = Kind.STOP


class PhoneApp:

    def __init__(self, sign, phone_id: bytes, session: int, now_ns: int):
        """sign(data) returns the 64-byte raw signature. session is random at each start."""
        self.mode = Mode.IDLE
        self.status = None  # the newest StatusPacket
        self.message = ''  # why the last ARM or GO did not work
        self.records = []  # the caller takes these and empties the list
        self.due_ns = now_ns  # when to call next_packet()
        self._sign = sign
        self._id = phone_id
        self._session = session
        self._start_ns = now_ns
        self._seq = 0
        self._action = 0
        self._epoch = 0  # the epoch on the screen at the last ARM or GO
        self._press_ns = now_ns
        self._press_seq = 0  # the first packet of the last press
        self._burst = 0
        self._sent = OrderedDict()  # seq -> send time
        self._status_ns = None  # when the newest status arrived

    # ------------------------------------------------------------------
    # The operator
    # ------------------------------------------------------------------
    def press_stop(self, now_ns: int):
        """Stop always works, in every mode and with no status."""
        self._press(Mode.STOPPING, now_ns)
        self._burst = BURST_PACKETS

    def slide_arm(self, now_ns: int) -> bool:
        """Start an ARM if the screen offers it. Return whether it does."""
        if (self.mode != Mode.IDLE or not self.live(now_ns)
                or not self.status.flags & FLAG_CAN_ARM):
            return False
        self._press(Mode.ARMING, now_ns)
        return True

    def press_go(self, now_ns: int) -> bool:
        """Start a GO if the screen offers it. Return whether it does."""
        if (self.mode != Mode.HOLDING or not self.live(now_ns)
                or self.status.state != State.ARMED):
            return False
        self._press(Mode.GOING, now_ns)
        return True

    def _press(self, mode: Mode, now_ns: int):
        self.mode = mode
        self.message = ''
        self._action += 1
        # The epoch on the screen now. A repeat must not follow a newer one,
        # or it could release a Stop that the operator never saw.
        self._epoch = self.status.epoch if self.status else 0
        self._press_ns = now_ns
        self._press_seq = self._seq
        self.due_ns = now_ns  # do not wait for the next period
        self._log(now_ns, 'press', kind=mode.value.name, action=self._action)

    # ------------------------------------------------------------------
    # The link
    # ------------------------------------------------------------------
    def next_packet(self, now_ns: int) -> bytes:
        """Return the packet to send at due_ns, and move due_ns."""
        if self.mode in (Mode.ARMING, Mode.GOING) and now_ns - self._press_ns > PRESS_LIMIT_NS:
            self._end_press('no answer')
        kind = self.mode.value
        packet = PhonePacket(
            kind, self._id, self._session, self._seq,
            epoch=self._epoch if kind in (Kind.ARM, Kind.GO) else 0,
            action=self._action,
            challenge=self.status.challenge if self.status else NO_CHALLENGE,
            phone_ms=(now_ns - self._start_ns) // MS & U32,
            hold_ms=(now_ns - self._status_ns) // MS & U32 if self.status else 0)
        self._sent[self._seq] = now_ns
        if len(self._sent) > SENT_KEPT:
            self._sent.popitem(last=False)
        self._seq = (self._seq + 1) & U32
        if self._burst > 0:
            self._burst -= 1
        self.due_ns = now_ns + (BURST_PERIOD_NS if self._burst > 0 else PERIOD_NS)
        data = packet.signed_bytes()
        return data + self._sign(data)

    def on_status(self, data: bytes, now_ns: int):
        """Take one datagram from BEVO."""
        try:
            status = parse_status(data)
        except BadPacket:
            return
        if (status.phone_id != self._id or status.session != self._session
                or status.seq not in self._sent
                or (self.status and status.seq <= self.status.seq)):
            return
        self._log(now_ns, 'status', session=status.session, seq=status.seq,
                  rtt_ms=(now_ns - self._sent[status.seq]) / MS,
                  gap_ms=None if self._status_ns is None else (now_ns - self._status_ns) / MS,
                  state=status.state.name, reason=status.reason.name, epoch=status.epoch,
                  refusal=status.refusal.name, age_ms=status.age_ms)
        self.status = status
        self._status_ns = now_ns
        self._follow(status, now_ns)

    def _follow(self, status, now_ns: int):
        """Move between the modes from what BEVO answered."""
        answers_press = status.seq >= self._press_seq
        holds = bool(status.flags & FLAG_ACTIVE)
        if self.mode == Mode.STOPPING:
            if answers_press and status.state == State.STOPPED:
                self._confirm(now_ns, Mode.IDLE)
        elif self.mode in (Mode.ARMING, Mode.GOING) and answers_press:
            wanted = State.ARMED if self.mode == Mode.ARMING else State.GO
            if status.refusal != Refusal.NONE:
                self._end_press(status.refusal.name)
            elif holds and status.state == wanted:
                self._confirm(now_ns, Mode.HOLDING)
        if self.mode in (Mode.HOLDING, Mode.GOING) and not holds:
            self.mode = Mode.IDLE  # somebody stopped the car, or the link was lost

    def _confirm(self, now_ns: int, mode: Mode):
        self._log(now_ns, 'confirmed', kind=self.mode.value.name, action=self._action,
                  after_ms=(now_ns - self._press_ns) / MS)
        self.mode = mode
        self._burst = 0

    def _end_press(self, why: str):
        self.message = f'{self.mode.value.name} refused: {why}'
        self.mode = Mode.IDLE if self.mode == Mode.ARMING else Mode.HOLDING

    # ------------------------------------------------------------------
    # The screen
    # ------------------------------------------------------------------
    def status_age_ns(self, now_ns: int) -> int:
        """
        Return the greatest possible age of the newest status.

        BEVO made it after this phone sent the packet that it answers.
        """
        return now_ns - self._sent.get(self.status.seq, self._start_ns)

    def live(self, now_ns: int) -> bool:
        """Return whether the screen may show the status as current."""
        return (self.status is not None
                and self.status_age_ns(now_ns) <= self.status.max_age_ms * MS)

    def feed_is_over(self, now_ns: int) -> bool:
        """
        Return whether BEVO cannot be feeding for this phone, without a word from it.

        No proof from this phone is newer than its newest challenge, and that
        challenge was issued before the status arrived.
        """
        return (self.status is not None
                and now_ns - self._status_ns > self.status.max_age_ms * MS)

    def screen(self, now_ns: int) -> str:
        """Return the text that the app shows."""
        if self.mode == Mode.STOPPING:
            return 'STOP SENT, NOT CONFIRMED'
        if self.status is None:
            return 'NO LINK'
        if not self.live(now_ns):
            text = f'NO LINK. Last state: {self.status.state.name}'
            if self.mode != Mode.IDLE and self.feed_is_over(now_ns):
                text += '. BEVO HAS STOPPED THE FEED'
            return text
        return ' | '.join(part for part in (
            self._state_text(), f'mission {self.status.car.mission.name}', self.message) if part)

    def _state_text(self) -> str:
        status = self.status
        if status.state != State.STOPPED:
            who = 'you hold the car' if status.flags & FLAG_ACTIVE else 'another phone holds it'
            return f'{status.state.name}, {who}'
        text = f'STOPPED: {status.reason.name}'
        if status.stopped_by:
            you = ' (you)' if status.flags & FLAG_STOPPED_BY_YOU else ''
            text += f' BY {status.stopped_by}{you}'
        if status.stop_count > 1:
            text += f', {status.stop_count} phones pressed Stop'
        if status.reason == Reason.BOOT:
            text += ', the checker restarted'
        return text + (', slide to arm' if status.flags & FLAG_CAN_ARM else ', wait')

    def _log(self, now_ns: int, event: str, **fields):
        self.records.append({'t_ns': now_ns, 'event': event, **fields})
