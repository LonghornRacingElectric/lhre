"""
The bytes of the phone e-stop, version 1.

docs/plans/phone-estop-protocol.md is the definition. This module only turns
bytes into fields and back. It does not check a signature and it holds no
state. All integers are unsigned and big-endian.
"""

from dataclasses import dataclass
from enum import IntEnum
import struct

MAGIC = b'LHRE'
VERSION = 1

PHONE_LAYOUT = struct.Struct('>4sBBH8sIIII8sII')
SIGNED_BYTES = PHONE_LAYOUT.size  # the signature covers these
SIGNATURE_BYTES = 64
PHONE_BYTES = SIGNED_BYTES + SIGNATURE_BYTES

STATUS_KIND = 128
STATUS_LAYOUT = struct.Struct('>4sBBBB8sIIIHBB8sHBBHBB16s')
STATUS_BYTES = STATUS_LAYOUT.size
NAME_BYTES = 16

NO_CHALLENGE = bytes(8)
U8_UNKNOWN = 0xFF
U16_UNKNOWN = 0xFFFF
U32 = 0xFFFFFFFF

FLAG_ACTIVE = 1  # the receiver is the active phone
FLAG_CAN_ARM = 2  # BEVO accepts an ARM from the receiver now
FLAG_STATE_BY_YOU = 4  # state_by names the receiver


class Kind(IntEnum):
    """What a phone packet asks for. 6 is reserved for RELEASE."""

    HELLO = 1
    HEARTBEAT = 2
    STOP = 3
    ARM = 4
    GO = 5


class State(IntEnum):
    STOPPED = 1
    ARMED = 2
    GO = 3


class Reason(IntEnum):
    """Why the car last stopped."""

    BOOT = 1
    STOP = 2
    LINK_LOST = 3
    CLOCK = 4
    NO_GO = 5  # the car started to drive, and no phone gave a Go for that drive
    RELAY_OPENED = 6  # the relay opened while the checker fed the timer
    GO_UNUSED = 7  # a phone gave Go, and the car did not start to drive in time
    RELEASED = 8  # the active phone said that it does not hold the car any more


class Refusal(IntEnum):
    """Why BEVO refused an ARM or a GO."""

    NONE = 0
    STALE = 1
    EPOCH = 2
    NOT_STEADY = 3
    OTHER_PHONE = 4
    NOT_ARMED = 5
    NOT_READY = 6
    STOP_HELD = 7  # reserved: the checker never sends it
    DRIVING = 8  # the car still drives, so an Arm would let it drive on
    RELAY_CLOSED = 9  # nothing feeds the timer, but the relay did not open
    RELAY_OPEN = 10  # the checker feeds the timer, but the relay did not close


class Mission(IntEnum):
    UNKNOWN = 0
    OFF = 1
    READY = 2
    DRIVING = 3
    FINISHED = 4
    EMERGENCY = 5


class Relay(IntEnum):
    UNKNOWN = 0
    OPEN = 1
    CLOSED = 2


class Bad(IntEnum):
    """Why the receiver dropped a packet. For logs only, never on the wire."""

    LENGTH = 1
    MAGIC = 2
    VERSION = 3
    KIND = 4
    RESERVED = 5
    UNKNOWN_PHONE = 6
    SIGNATURE = 7


class BadPacket(Exception):

    def __init__(self, bad: Bad):
        super().__init__(bad.name)
        self.bad = bad


@dataclass(frozen=True)
class PhonePacket:
    kind: Kind
    phone_id: bytes
    session: int
    seq: int
    epoch: int = 0
    action: int = 0
    challenge: bytes = NO_CHALLENGE
    phone_ms: int = 0
    hold_ms: int = 0

    def signed_bytes(self) -> bytes:
        """Return bytes 0 to 47, which the phone signs."""
        return PHONE_LAYOUT.pack(
            MAGIC, VERSION, self.kind, 0, self.phone_id, self.session, self.seq,
            self.epoch, self.action, self.challenge, self.phone_ms, self.hold_ms)


@dataclass(frozen=True)
class Car:
    """What the car reports, for the status packet. The defaults mean unknown."""

    mission: Mission = Mission.UNKNOWN
    fault: int = U8_UNKNOWN
    orin_age_ms: int = U16_UNKNOWN
    relay: Relay = Relay.UNKNOWN


@dataclass(frozen=True)
class StatusPacket:
    state: State
    reason: Reason
    phone_id: bytes
    session: int
    seq: int
    epoch: int
    max_age_ms: int
    challenge: bytes
    refusal: Refusal = Refusal.NONE
    flags: int = 0
    age_ms: int = U16_UNKNOWN
    car: Car = Car()
    stop_count: int = 0
    state_by: str = ''  # who stopped the car, or who has control now

    def to_bytes(self) -> bytes:
        return STATUS_LAYOUT.pack(
            MAGIC, VERSION, STATUS_KIND, self.state, self.reason, self.phone_id,
            self.session, self.seq, self.epoch, self.max_age_ms, self.refusal,
            self.flags, self.challenge, self.age_ms, self.car.mission, self.car.fault,
            min(self.car.orin_age_ms, U16_UNKNOWN), self.car.relay, self.stop_count,
            self.state_by.encode('ascii'))


def _check_header(data: bytes, length: int):
    if len(data) != length:
        raise BadPacket(Bad.LENGTH)
    if data[:4] != MAGIC:
        raise BadPacket(Bad.MAGIC)
    if data[4] != VERSION:
        raise BadPacket(Bad.VERSION)


def _enum(kind, value: int):
    try:
        return kind(value)
    except ValueError:
        raise BadPacket(Bad.KIND) from None


def parse_phone(data: bytes) -> tuple:
    """Return the PhonePacket and its signature, or raise BadPacket."""
    _check_header(data, PHONE_BYTES)
    (_, _, kind, reserved, *fields) = PHONE_LAYOUT.unpack(data[:SIGNED_BYTES])
    kind = _enum(Kind, kind)
    if reserved != 0:
        raise BadPacket(Bad.RESERVED)
    return PhonePacket(kind, *fields), data[SIGNED_BYTES:]


def parse_status(data: bytes) -> StatusPacket:
    """Return the StatusPacket, or raise BadPacket."""
    _check_header(data, STATUS_BYTES)
    (_, _, kind, state, reason, phone_id, session, seq, epoch, max_age_ms, refusal,
     flags, challenge, age_ms, mission, fault, orin_age_ms, relay, stop_count,
     state_by) = STATUS_LAYOUT.unpack(data)
    if kind != STATUS_KIND:
        raise BadPacket(Bad.KIND)
    return StatusPacket(
        _enum(State, state), _enum(Reason, reason), phone_id, session, seq, epoch,
        max_age_ms, challenge, _enum(Refusal, refusal), flags, age_ms,
        Car(_enum(Mission, mission), fault, orin_age_ms, _enum(Relay, relay)),
        stop_count, state_by.rstrip(b'\0').decode('ascii', 'replace'))
