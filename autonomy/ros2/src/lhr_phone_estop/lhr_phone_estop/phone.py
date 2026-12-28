"""
What the phone app does, without a screen, a socket or a clock.

The test sender and the random tests use it, and the iOS app can copy its
modes. The caller gives a sign function and a monotonic time.
"""

from collections import OrderedDict
from enum import Enum

from lhr_phone_estop.packets import (
    BadPacket, FLAG_ACTIVE, FLAG_CAN_ARM, FLAG_STATE_BY_YOU, Kind, Mission,
    NO_CHALLENGE, parse_status, PhonePacket, Reason, Refusal, Relay, State, U32)

MS = 1_000_000  # nanoseconds
PERIOD_NS = 50 * MS
BURST_PACKETS = 10
BURST_PERIOD_NS = 20 * MS
PRESS_LIMIT_NS = 2000 * MS  # an ARM or a GO without an answer ends after this
SENT_KEPT = 1000  # send times kept, about 50 s
# How long the car must be READY before the screen offers Go (DD.3.2). A status does
# not carry the time of BEVO, ready_ms in checker.py, so the two must be the same.
READY_MS = 5000
# The time that a Stop has to show its effect, before the screen warns.
STOP_PATIENCE_NS = 1000 * MS
WARNING = 'THE CAR MAY STILL MOVE. Use another way to stop the car.'


class Mode(Enum):
    IDLE = Kind.HELLO
    ARMING = Kind.ARM
    HOLDING = Kind.HEARTBEAT
    GOING = Kind.GO
    STOPPING = Kind.STOP


class PhoneApp:

    def __init__(self, sign, phone_id: bytes, session: int, now_ns: int,
                 ready_ms: int = READY_MS):
        """sign(data) returns the 64-byte raw signature. session is random at each start."""
        self.ready_ms = ready_ms
        self.mode = Mode.IDLE
        self.status = None  # the newest StatusPacket
        self.message = ''  # what became of the last press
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
        self._asked_ns = None  # when the packet that it answers left
        self._stopped_ns = None  # when this phone first saw the present STOPPED
        self._ready_ns = None  # when this phone first saw the present READY
        self._message_epoch = None  # a newer state than this one ends the message

    # ------------------------------------------------------------------
    # The operator
    # ------------------------------------------------------------------
    def press_stop(self, now_ns: int):
        """Stop always works, in every mode and with no status."""
        self._press(Mode.STOPPING, now_ns)
        self._burst = BURST_PACKETS

    def slide_arm(self, now_ns: int) -> bool:
        """Start an ARM if the screen offers it. Return whether it does."""
        if (self.mode != Mode.IDLE or not self.live(now_ns) or self._may_move()
                or not self.status.flags & FLAG_CAN_ARM):
            return False
        self._press(Mode.ARMING, now_ns)
        return True

    def press_go(self, now_ns: int) -> bool:
        """Start a GO if the screen offers it. Return whether it does."""
        if self.go_wait_ns(now_ns) != 0:
            return False
        self._press(Mode.GOING, now_ns)
        return True

    def give_up(self, now_ns: int):
        """
        End the hold, as when the app is not in front of the operator. A Stop goes on.

        The next packet is a HELLO, and BEVO stops the car when it gets it.
        """
        if self.mode in (Mode.ARMING, Mode.HOLDING, Mode.GOING):
            self._log(now_ns, 'hold_ended', kind=self.mode.value.name, action=self._action)
            self.mode = Mode.IDLE
            self._show('control ended', None)

    def go_wait_ns(self, now_ns: int):
        """
        Return the time until the screen offers Go. 0 means that it does now.

        Return None if more than time is missing. The phone sees READY after BEVO
        does, so BEVO refuses this Go only if it saw a break that no status showed.
        """
        if (self.mode != Mode.HOLDING or not self.live(now_ns)
                or self.status.state != State.ARMED
                or self.status.car.mission != Mission.READY
                or self.status.car.relay == Relay.OPEN):
            return None
        return max(0, self._ready_ns + self.ready_ms * MS - now_ns)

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
        # Count from the planned time, or a late timer would lower the rate. After a
        # long pause, count from now, or the packets that it missed would be a burst.
        step_ns = BURST_PERIOD_NS if self._burst > 0 else PERIOD_NS
        planned_ns = self.due_ns + step_ns
        self.due_ns = planned_ns if planned_ns > now_ns else now_ns + step_ns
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
        if status.state != State.STOPPED:
            self._stopped_ns = None
        elif self._stopped_ns is None:
            self._stopped_ns = now_ns
        if status.car.mission != Mission.READY:
            self._ready_ns = None
        elif self._ready_ns is None or not self.live(now_ns):
            # Also after NO LINK: the car can enter READY again in that time.
            self._ready_ns = now_ns
        self.status = status
        self._status_ns = now_ns
        self._asked_ns = self._sent[status.seq]
        self._follow(status, now_ns)
        if self._message_epoch not in (None, status.epoch):
            self.message = ''

    def _follow(self, status, now_ns: int):
        """Move between the modes from what BEVO answered."""
        answers_press = status.seq >= self._press_seq
        holds = bool(status.flags & FLAG_ACTIVE)
        if self.mode == Mode.STOPPING:
            if answers_press and status.state == State.STOPPED:
                self._confirm(now_ns, Mode.IDLE)
                self._show('STOP CONFIRMED', status.epoch)
        elif self.mode in (Mode.ARMING, Mode.GOING) and answers_press:
            wanted = State.ARMED if self.mode == Mode.ARMING else State.GO
            if status.refusal != Refusal.NONE:
                self._end_press(status.refusal.name, status.epoch)
            elif holds and status.state == wanted:
                self._confirm(now_ns, Mode.HOLDING)
        if self.mode in (Mode.HOLDING, Mode.GOING) and not holds:
            self.mode = Mode.IDLE  # somebody stopped the car, or the link was lost

    def _confirm(self, now_ns: int, mode: Mode):
        self._log(now_ns, 'confirmed', kind=self.mode.value.name, action=self._action,
                  after_ms=(now_ns - self._press_ns) / MS)
        self.mode = mode
        self._burst = 0

    def _end_press(self, why: str, epoch=None):
        self._show(f'{self.mode.value.name} refused: {why}', epoch)
        self.mode = Mode.IDLE if self.mode == Mode.ARMING else Mode.HOLDING

    def _show(self, message: str, epoch):
        """Show message until the next press. With an epoch, a newer state also ends it."""
        self.message = message
        self._message_epoch = epoch

    # ------------------------------------------------------------------
    # The screen
    # ------------------------------------------------------------------
    def status_age_ns(self, now_ns: int) -> int:
        """
        Return the greatest possible age of the newest status.

        BEVO made it after this phone sent the packet that it answers.
        """
        return now_ns - self._asked_ns

    def live(self, now_ns: int) -> bool:
        """Return whether the screen may show the status as current."""
        return (self.status is not None
                and self.status_age_ns(now_ns) <= self.status.max_age_ms * MS)

    def feed_is_over(self, now_ns: int) -> bool:
        """
        Return whether BEVO cannot be feeding for this phone, without a word from it.

        No proof from this phone is newer than its newest challenge, and that
        challenge was issued before the status arrived. This says nothing about
        another phone, so it needs a status that showed this phone in control.
        """
        return (self.status is not None and bool(self.status.flags & FLAG_ACTIVE)
                and now_ns - self._status_ns > self.status.max_age_ms * MS)

    def stop_ready(self, now_ns: int) -> bool:
        """Return whether BEVO answers this phone. If it does not, a Stop may not arrive."""
        return self.live(now_ns)

    def _may_move(self) -> bool:
        """Return whether the car contradicts a STOPPED, which is only the state of BEVO."""
        status = self.status
        return status.state == State.STOPPED and (
            status.car.mission == Mission.DRIVING or status.car.relay == Relay.CLOSED)

    def headline(self, now_ns: int) -> str:
        """Return the largest text of the screen."""
        if self.mode == Mode.STOPPING:
            return 'STOP SENT, NOT CONFIRMED'
        if not self.live(now_ns):
            return 'NO LINK'
        status = self.status
        if status.state != State.STOPPED:
            return status.state.name
        if self._may_move():
            return 'STOPPING'
        if status.car.mission == Mission.UNKNOWN and status.car.relay == Relay.UNKNOWN:
            return 'STOP IS ON'  # nobody measured the car
        return 'STOPPED'

    def warning(self, now_ns: int) -> str:
        """Return the warning that a Stop shows no effect, or nothing."""
        if self.mode == Mode.STOPPING:
            late = now_ns - self._press_ns >= STOP_PATIENCE_NS
        else:
            late = (self.live(now_ns) and self._may_move()
                    and now_ns - self._stopped_ns >= STOP_PATIENCE_NS)
        return WARNING if late else ''

    def screen(self, now_ns: int) -> str:
        """Return the text that the app shows."""
        parts = [self.headline(now_ns), self.warning(now_ns)]
        if self.status is not None and not self.live(now_ns):
            parts.append(f'last state {self.status.state.name}')
            if self.feed_is_over(now_ns):
                parts.append('BEVO HAS STOPPED THE FEED')
        elif self.status is not None and self.mode != Mode.STOPPING:
            parts += [self._state_text(), f'mission {self.status.car.mission.name}']
            wait_ns = self.go_wait_ns(now_ns)
            if wait_ns:
                parts.append(f'Go in {-(-wait_ns // (1000 * MS))} s')  # rounded up
        parts.append(self.message)
        if not self.stop_ready(now_ns) and self.mode != Mode.STOPPING:
            parts.append('a Stop may not arrive')
        return ' | '.join(part for part in parts if part)

    def _state_text(self) -> str:
        status = self.status
        if status.state != State.STOPPED:
            if self.mode in (Mode.HOLDING, Mode.GOING):
                return 'this phone has control'
            if status.flags & FLAG_ACTIVE:
                return 'this phone gave up control'  # after a restart of the app
            return f'{status.state_by} has control'
        text = status.reason.name
        if status.state_by:
            you = ' (you)' if status.flags & FLAG_STATE_BY_YOU else ''
            text += f' BY {status.state_by}{you}'
        if status.stop_count > 1:
            text += f', {status.stop_count} phones pressed Stop'
        if status.reason == Reason.BOOT:
            text += ', BEVO restarted'
        ready = status.flags & FLAG_CAN_ARM and not self._may_move()
        return text + (', slide to arm' if ready else ', wait')

    def _log(self, now_ns: int, event: str, **fields):
        self.records.append({'t_ns': now_ns, 'event': event, **fields})
