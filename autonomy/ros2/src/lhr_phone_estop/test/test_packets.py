"""The layout tables of the protocol page, byte by byte."""

import dataclasses
from pathlib import Path
import re

from lhr_phone_estop import checker, packets
from lhr_phone_estop.packets import (
    Bad, BadPacket, Car, Kind, Mission, parse_phone, parse_status, PhonePacket, Reason,
    Refusal, Relay, State, StatusPacket)
import pytest

PAGE = Path(__file__).parents[4] / 'docs' / 'plans' / 'phone-estop-protocol.md'

# offset, bytes, field, value. Copied from the page by hand.
PHONE = [
    (0, 4, 'magic', b'LHRE'), (4, 1, 'version', 1), (5, 1, 'kind', 4), (6, 2, 'reserved', 0),
    (8, 8, 'phone_id', b'abcdefgh'), (16, 4, 'session', 0x10111213),
    (20, 4, 'seq', 0x14151617), (24, 4, 'epoch', 0x18191A1B), (28, 4, 'action', 0x1C1D1E1F),
    (32, 8, 'challenge', b'ABCDEFGH'), (40, 4, 'phone_ms', 0x28292A2B),
    (44, 4, 'hold_ms', 0x2C2D2E2F), (48, 64, 'signature', bytes(range(64))),
]
STATUS = [
    (0, 4, 'magic', b'LHRE'), (4, 1, 'version', 1), (5, 1, 'kind', 128), (6, 1, 'state', 3),
    (7, 1, 'reason', 4), (8, 8, 'phone_id', b'abcdefgh'), (16, 4, 'session', 0x10111213),
    (20, 4, 'seq', 0x14151617), (24, 4, 'epoch', 0x18191A1B), (28, 2, 'max_age_ms', 0x1C1D),
    (30, 1, 'refusal', 6), (31, 1, 'flags', 5), (32, 8, 'challenge', b'ABCDEFGH'),
    (40, 2, 'age_ms', 0x2829), (42, 1, 'mission', 3), (43, 1, 'fault', 11),
    (44, 2, 'orin_age_ms', 0x2C2D), (46, 1, 'relay', 2), (47, 1, 'stop_count', 9),
    (48, 16, 'state_by', b'gray' + bytes(12)),
]


def _bytes(rows):
    data = b''
    for offset, size, _, value in rows:
        assert len(data) == offset
        data += value if isinstance(value, bytes) else value.to_bytes(size, 'big')
        assert len(data) == offset + size
    return data


def test_a_phone_packet_has_the_bytes_of_the_page():
    data = _bytes(PHONE)
    assert len(data) == packets.PHONE_BYTES == 112
    packet, signature = parse_phone(data)
    fields = {name: value for _, _, name, value in PHONE}
    assert signature == fields.pop('signature')
    for name in ('magic', 'version', 'reserved'):
        fields.pop(name)
    assert packet == PhonePacket(**{**fields, 'kind': Kind.ARM})
    assert packet.signed_bytes() == data[:48]


def test_a_status_packet_has_the_bytes_of_the_page():
    data = _bytes(STATUS)
    assert len(data) == packets.STATUS_BYTES == 64
    status = StatusPacket(
        State.GO, Reason.CLOCK, b'abcdefgh', 0x10111213, 0x14151617, 0x18191A1B, 0x1C1D,
        b'ABCDEFGH', Refusal.NOT_READY, 5, 0x2829,
        Car(Mission.DRIVING, 11, 0x2C2D, Relay.CLOSED), 9, 'gray')
    assert status.to_bytes() == data
    assert parse_status(data) == status


@pytest.mark.parametrize('heading, rows', [
    ('### Phone to BEVO, 112 bytes', PHONE), ('### BEVO to phone, 64 bytes', STATUS)])
def test_the_page_has_the_same_table(heading, rows):
    section = PAGE.read_text(encoding='utf-8').split(heading, 1)[1].split('\n###', 1)[0]
    table = re.findall(r'^\| (\d+) \| (\d+) \| `(\w+)` \|', section, re.MULTILINE)
    assert table == [(str(o), str(n), name) for o, n, name, _ in rows]


@pytest.mark.parametrize('enum', [State, Reason, Refusal, Mission, Kind, Relay])
def test_the_page_has_the_same_codes(enum):
    text = ' '.join(PAGE.read_text(encoding='utf-8').split())
    for code in enum:
        assert (f'{code.value} `{code.name}`' in text
                or f'| {code.value} | `{code.name}` |' in text
                or f'{code.value} {code.name.lower()}' in text), code


@pytest.mark.parametrize('name', ['settle_ms', 'go_ms', 'ready_ms'])
def test_the_page_has_the_same_defaults(name):
    value = getattr(checker.Config(max_age_ms=1), name)
    assert f'`{name}` ({value:,} ms)' in PAGE.read_text(encoding='utf-8')


def test_one_kind_or_version_more_is_dropped():
    for rows, parse, kinds in ((PHONE, parse_phone, {1, 2, 3, 4, 5}),
                               (STATUS, parse_status, {128})):
        for value in range(256):
            data = bytearray(_bytes(rows))
            data[5] = value
            if value in kinds:
                parse(bytes(data))
            else:
                with pytest.raises(BadPacket) as error:
                    parse(bytes(data))
                assert error.value.bad == Bad.KIND
            data = bytearray(_bytes(rows))
            data[4] = value
            if value != 1:
                with pytest.raises(BadPacket) as error:
                    parse(bytes(data))
                assert error.value.bad == Bad.VERSION


@pytest.mark.parametrize('offset', [6, 7, 30, 42, 46])
def test_unknown_codes_are_dropped(offset):
    data = bytearray(_bytes(STATUS))
    data[offset] = 0xEE
    with pytest.raises(BadPacket):
        parse_status(bytes(data))


def test_a_long_orin_silence_reads_as_unknown():
    status = dataclasses.replace(parse_status(_bytes(STATUS)), car=Car(orin_age_ms=10**9))
    assert parse_status(status.to_bytes()).car.orin_age_ms == packets.U16_UNKNOWN


def test_the_age_limit_always_fits_its_field():
    checker.Config(max_age_ms=10_000)
    with pytest.raises(ValueError):
        checker.Config(max_age_ms=10_001)
