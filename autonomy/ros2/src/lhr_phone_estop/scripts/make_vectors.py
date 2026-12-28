#!/usr/bin/env python3
"""
Write vectors/v1.json, the fixed bytes that the iOS app and the BEVO port check.

The two keys are PUBLISHED TEST KEYS from RFC 6979 and RFC 5903. Everybody has
their private halves, so the key list loader refuses them.

Run it only when the format changes, which needs a new version number. It
needs cryptography 43 or later for signatures that are the same in each run
(RFC 6979). The tests only read the file, so they run on the older version in
Ubuntu 24.04.
"""

import dataclasses
import json
from pathlib import Path
import sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lhr_phone_estop.checker import Checker, Config  # noqa: E402,I100
from lhr_phone_estop.keys import phone_id  # noqa: E402
from lhr_phone_estop.packets import (  # noqa: E402
    Car, Kind, Mission, NO_CHALLENGE, parse_status, PhonePacket, Reason, Refusal, Relay,
    State, StatusPacket)
from lhr_phone_estop.sender import public_bytes  # noqa: E402

OUT = ROOT / 'vectors' / 'v1.json'
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
MS = 1_000_000

KEYS = {
    'rfc6979': ('RFC 6979, A.2.5',
                'C9AFA9D845BA75166B5C215767B1D6934E50C3DB36E89B127B8A622B120F6721'),
    'rfc5903': ('RFC 5903, 8.1, initiator',
                'C88F01F510D9AC3F70A292DAA2316DE544E9AAB8AFE84049C62A9C57862D1433'),
}


class Key:

    def __init__(self, private_hex):
        self.private = ec.derive_private_key(int(private_hex, 16), ec.SECP256R1())
        self.public = public_bytes(self.private)
        self.id = phone_id(self.public)

    def sign(self, data):
        r, s = decode_dss_signature(self.private.sign(
            data, ec.ECDSA(hashes.SHA256(), deterministic_signing=True)))
        return r.to_bytes(32, 'big') + s.to_bytes(32, 'big')

    def packet(self, kind, seq, session=0x01020304, **fields):
        data = PhonePacket(kind, self.id, session, seq, **fields).signed_bytes()
        return data + self.sign(data)


def high_s(signature):
    """Return the other correct signature of the same data: (r, n - s)."""
    s = int.from_bytes(signature[32:], 'big')
    return signature[:32] + (N - s).to_bytes(32, 'big')


def signature_checks(a, b):
    good = a.sign(b'sample')
    return [
        {'name': 'the RFC 6979 answer for "sample"', 'signature': good.hex(), 'correct': True},
        {'name': 'the same with n - s, which is correct too',
         'signature': high_s(good).hex(), 'correct': True},
        {'name': 's then r', 'signature': (good[32:] + good[:32]).hex(), 'correct': False},
        {'name': 'signed by another key', 'signature': b.sign(b'sample').hex(),
         'correct': False},
        {'name': 'all zeros', 'signature': bytes(64).hex(), 'correct': False},
    ]


def phone_packets(a):
    challenge = bytes.fromhex('1122334455667788')
    rows = [
        ('hello without a challenge', Kind.HELLO, {'seq': 0}),
        ('heartbeat', Kind.HEARTBEAT, {'seq': 7, 'action': 1, 'challenge': challenge,
                                       'phone_ms': 350, 'hold_ms': 12}),
        ('stop without a challenge', Kind.STOP, {'seq': 8, 'action': 2, 'phone_ms': 400}),
        ('arm', Kind.ARM, {'seq': 60, 'epoch': 0xA0B0C0D0, 'action': 3,
                           'challenge': challenge, 'phone_ms': 3000, 'hold_ms': 25}),
        ('go, with every field at its largest', Kind.GO, {
            'seq': 0xFFFFFFFF, 'session': 0xFFFFFFFF, 'epoch': 0xFFFFFFFF,
            'action': 0xFFFFFFFF, 'challenge': b'\xff' * 8, 'phone_ms': 0xFFFFFFFF,
            'hold_ms': 0xFFFFFFFF}),
    ]
    result = []
    for name, kind, fields in rows:
        data = a.packet(kind, **fields)
        full = {'session': 0x01020304, 'epoch': 0, 'action': 0, 'challenge': NO_CHALLENGE,
                'phone_ms': 0, 'hold_ms': 0, **fields}
        full['challenge'] = full['challenge'].hex()
        result.append({'name': name, 'kind': kind.name, 'phone_id': a.id.hex(), **full,
                       'bytes': data.hex()})
    return result


def dropped_packets(a, b):
    good = a.packet(Kind.STOP, 9, action=2)

    def signed(offset, value):
        data = bytearray(good[:48])
        data[offset] = value
        return bytes(data) + a.sign(bytes(data))

    return [{'name': name, 'bytes': data.hex(), 'reason': reason} for name, data, reason in [
        ('empty', b'', 'LENGTH'),
        ('one byte short', good[:-1], 'LENGTH'),
        ('one byte long', good + b'\0', 'LENGTH'),
        ('wrong magic', signed(0, 0x4D), 'MAGIC'),
        ('version 0', signed(4, 0), 'VERSION'),
        ('version 2', signed(4, 2), 'VERSION'),
        ('kind 0', signed(5, 0), 'KIND'),
        ('kind 6, which is reserved', signed(5, 6), 'KIND'),
        ('reserved bytes not 0', signed(7, 1), 'RESERVED'),
        ('a key that is not paired', b.packet(Kind.STOP, 9, action=2), 'UNKNOWN_PHONE'),
        ('kind changed after the signature', good[:5] + b'\x02' + good[6:], 'SIGNATURE'),
        ('signature of another packet', good[:48] + a.packet(Kind.STOP, 10, action=2)[48:],
         'SIGNATURE'),
    ]]


def status_fields(status):
    return {
        'state': status.state.name, 'reason': status.reason.name,
        'phone_id': status.phone_id.hex(), 'session': status.session, 'seq': status.seq,
        'epoch': status.epoch, 'max_age_ms': status.max_age_ms,
        'refusal': status.refusal.name, 'flags': status.flags,
        'challenge': status.challenge.hex(), 'age_ms': status.age_ms,
        'mission': status.car.mission.name, 'fault': status.car.fault,
        'orin_age_ms': status.car.orin_age_ms, 'relay': status.car.relay.name,
        'stop_count': status.stop_count, 'state_by': status.state_by}


def status_packets(a):
    rows = [
        ('after a restart, with nothing known about the car', StatusPacket(
            State.STOPPED, Reason.BOOT, a.id, 0x01020304, 0, 0xA0B0C0D0, 800,
            bytes.fromhex('1122334455667788'))),
        ('two phones pressed Stop, an old Arm is refused', StatusPacket(
            State.STOPPED, Reason.STOP, a.id, 0x01020304, 61, 0xA0B0C0D3, 800,
            bytes.fromhex('99aabbccddeeff00'), Refusal.EPOCH, 2, 0xFFFF,
            Car(Mission.EMERGENCY, 1, 60, Relay.OPEN), 2, 'sixteen-letters_')),
        ('driving', StatusPacket(
            State.GO, Reason.LINK_LOST, a.id, 0x01020304, 900, 0xA0B0C0D5, 800,
            bytes.fromhex('0102030405060708'), Refusal.NONE, 5, 47,
            Car(Mission.DRIVING, 0, 20, Relay.CLOSED), 0, 'ana')),
        ('the car still drives after a Stop, so the Arm is refused', StatusPacket(
            State.STOPPED, Reason.STOP, a.id, 0x01020304, 950, 0xA0B0C0D6, 800,
            bytes.fromhex('1020304050607080'), Refusal.DRIVING, 4, 0xFFFF,
            Car(Mission.DRIVING, 0, 20, Relay.CLOSED), 1, 'ana')),
        ('the car started to drive without a Go', StatusPacket(
            State.STOPPED, Reason.NO_GO, a.id, 0x01020304, 990, 0xA0B0C0D8, 800,
            bytes.fromhex('8070605040302010'), Refusal.NONE, 0, 0xFFFF,
            Car(Mission.DRIVING, 0, 20, Relay.OPEN))),
        ('the relay did not open after a Stop, so the Arm is refused', StatusPacket(
            State.STOPPED, Reason.STOP, a.id, 0x01020304, 1010, 0xA0B0C0DA, 800,
            bytes.fromhex('1121314151617181'), Refusal.RELAY_CLOSED, 4, 0xFFFF,
            Car(Mission.EMERGENCY, 0, 20, Relay.CLOSED), 1, 'ana')),
        ('the relay is still open after an Arm, so the Go is refused', StatusPacket(
            State.ARMED, Reason.STOP, a.id, 0x01020304, 1070, 0xA0B0C0DB, 800,
            bytes.fromhex('2232425262728292'), Refusal.RELAY_OPEN, 5, 47,
            Car(Mission.READY, 0, 20, Relay.OPEN), 0, 'ana')),
        ('the relay opened while BEVO fed the timer', StatusPacket(
            State.STOPPED, Reason.RELAY_OPENED, a.id, 0x01020304, 1100, 0xA0B0C0DD, 800,
            bytes.fromhex('3343536373839303'), Refusal.NONE, 2, 0xFFFF,
            Car(Mission.EMERGENCY, 0, 20, Relay.OPEN))),
        ('the car did not start in time after the Go', StatusPacket(
            State.STOPPED, Reason.GO_UNUSED, a.id, 0x01020304, 1300, 0xA0B0C0E0, 800,
            bytes.fromhex('4454647484940414'), Refusal.NONE, 0, 0xFFFF,
            Car(Mission.READY, 0, 20, Relay.CLOSED))),
        ('this phone gave up control', StatusPacket(
            State.STOPPED, Reason.RELEASED, a.id, 0x01020304, 1500, 0xA0B0C0E3, 800,
            bytes.fromhex('5565758595a5b5c5'), Refusal.NONE, 6, 0xFFFF,
            Car(Mission.EMERGENCY, 0, 20, Relay.OPEN), 0, 'ana')),
    ]
    return [{'name': name, **status_fields(status), 'bytes': status.to_bytes().hex()}
            for name, status in rows]


class Transcript:
    """Drive the checker and write down each input and each output."""

    def __init__(self, a, b, max_age_ms, settle_ms, go_ms, ready_ms):
        self.config = {'max_age_ms': max_age_ms, 'settle_ms': settle_ms, 'go_ms': go_ms,
                       'ready_ms': ready_ms, 'start_ns': 0}
        self.random = []
        self.steps = []
        self.status = {}  # phone -> its newest status
        self.seq = 0
        self.checker = Checker(
            {'rfc6979': a.public, 'rfc5903': b.public},
            Config(max_age_ms, settle_ms, go_ms, ready_ms), 0, self._random)

    def _random(self, count):
        # A plain pattern. A real checker needs a secure random source.
        data = bytes((17 * len(self.random) + 31 * i + 1) % 256 for i in range(count))
        self.random.append(data.hex())
        return data

    def send(self, t_ns, note, key, kind, mission=None, relay=None, **fields):
        status = self.status.get(key)
        fields.setdefault('challenge', status.challenge if status else NO_CHALLENGE)
        self.seq += 1
        self.step(t_ns, note, key.packet(kind, self.seq, **fields), key, mission, relay)

    def step(self, t_ns, note, data, key=None, mission=None, relay=None):
        new = {'mission': mission, 'relay': relay}
        self.checker.car = dataclasses.replace(
            self.checker.car, **{name: value for name, value in new.items() if value is not None})
        reply = None if data is None else self.checker.handle(data, 'vectors', t_ns)
        decision = self.checker.poll(t_ns)
        if reply is not None:
            self.status[key] = parse_status(reply)
        self.steps.append({
            'note': note, 't_ns': t_ns, 'mission': self.checker.car.mission.name,
            'relay': self.checker.car.relay.name,
            'packet': data.hex() if data is not None else None,
            'reply': reply.hex() if reply is not None else None,
            'refusal': self.status[key].refusal.name if reply is not None else None,
            'feed': decision.feed, 'go': decision.go, 'state': decision.state.name,
            'reason': decision.reason.name, 'epoch': decision.epoch})

    def epoch(self, key):
        return self.status[key].epoch


def transcript(a, b):
    t = Transcript(a, b, max_age_ms=300, settle_ms=200, go_ms=100, ready_ms=10)
    t.step(0, 'the checker starts', None)
    t.send(10 * MS, 'first contact: no challenge yet', a, Kind.HELLO)
    t.send(60 * MS, 'the first proof', a, Kind.HELLO)
    t.send(110 * MS, 'an Arm before the link is steady', a, Kind.ARM, action=1,
           epoch=t.epoch(a))
    for ms in (160, 210, 260):
        t.send(ms * MS, 'the link gets steady', a, Kind.HELLO, action=1)
    t.send(265 * MS, 'the other phone says hello', b, Kind.HELLO)
    t.send(310 * MS, 'an Arm for an old epoch', a, Kind.ARM, action=2, epoch=t.epoch(a) - 1)
    t.send(330 * MS, 'an Arm', a, Kind.ARM, action=3, epoch=t.epoch(a))
    t.send(350 * MS, 'a Go while the mission is unknown', a, Kind.GO, action=4,
           epoch=t.epoch(a))
    t.send(370 * MS, 'a Go from the phone that is not active', b, Kind.GO, action=1,
           epoch=t.epoch(a), mission=Mission.READY)
    t.send(390 * MS, 'a Go', a, Kind.GO, action=5, epoch=t.epoch(a))
    t.send(440 * MS, 'a heartbeat', a, Kind.HEARTBEAT, action=5, mission=Mission.DRIVING)
    stop = b.packet(Kind.STOP, 200, action=2)
    t.step(450 * MS, 'a Stop from the other phone, with no challenge', stop, b)
    t.step(460 * MS, 'a copy of that Stop: the epoch stays', stop, b)
    t.send(470 * MS, 'a heartbeat does not release the latch', a, Kind.HEARTBEAT, action=5)
    t.send(480 * MS, 'a Stop from the first phone too: it still sees the other name', a,
           Kind.STOP, action=6)
    t.send(490 * MS, 'an Arm while the car still drives', a, Kind.ARM, action=7,
           epoch=t.epoch(a))
    t.send(500 * MS, 'the car reports nothing now: that does not end the drive', a, Kind.ARM,
           action=8, epoch=t.epoch(a), mission=Mission.UNKNOWN)
    t.send(530 * MS, 'an Arm that quotes the newest epoch', a, Kind.ARM, action=9,
           epoch=t.epoch(a), mission=Mission.EMERGENCY)
    t.step(540 * MS, 'the copy of the Stop again: it is done, so nothing changes', stop, b)
    t.step(550 * MS, 'the car drives, and nobody gave a Go', None, mission=Mission.DRIVING)
    t.send(560 * MS, 'the car stopped', a, Kind.HEARTBEAT, action=9,
           mission=Mission.EMERGENCY)
    t.send(570 * MS, 'a new Arm', a, Kind.ARM, action=10, epoch=t.epoch(a))
    t.send(580 * MS, 'the last heartbeat', a, Kind.HEARTBEAT, action=10)
    # Its challenge came with the reply at 570 ms.
    t.step(870 * MS, 'the proof is exactly max_age_ms old', None)
    t.step(870 * MS + 1, 'one nanosecond more', None)
    t.step(900 * MS, 'the clock runs', None)
    t.step(899 * MS, 'the clock goes back', None)
    for ms in range(910, 1161, 50):
        t.send(ms * MS, 'the link gets steady again', a, Kind.HELLO, action=10,
               mission=Mission.OFF, relay=Relay.OPEN)
    t.send(1170 * MS, 'an Arm. The relay still reads open', a, Kind.ARM, action=11,
           epoch=t.epoch(a))
    t.send(1180 * MS, 'the relay closed', a, Kind.HEARTBEAT, action=11, relay=Relay.CLOSED)
    t.step(1190 * MS, 'the relay is silent: nothing changes', None, relay=Relay.UNKNOWN)
    t.step(1200 * MS, 'the relay opens, but the checker feeds', None, relay=Relay.OPEN)
    t.send(1210 * MS, 'the relay closes by itself: the latch stays, and an Arm is refused', a,
           Kind.ARM, action=12, epoch=t.epoch(a) + 1, relay=Relay.CLOSED)
    t.send(1220 * MS, 'a new Arm', a, Kind.ARM, action=13, epoch=t.epoch(a), relay=Relay.OPEN)
    t.step(1220 * MS, 'the car gets READY', None, mission=Mission.READY)
    t.send(1230 * MS, 'a Go while the relay reads open', a, Kind.GO, action=14,
           epoch=t.epoch(a))
    t.send(1240 * MS, 'a Go while the relay is unknown', a, Kind.GO, action=15,
           epoch=t.epoch(a), relay=Relay.UNKNOWN)
    t.step(1250 * MS, 'an open relay after a Go. It never read closed after this Arm', None,
           relay=Relay.OPEN)
    t.send(1260 * MS, 'a new Arm', a, Kind.ARM, action=16, epoch=t.epoch(a) + 1)
    t.send(1270 * MS, 'a Go', a, Kind.GO, action=17, epoch=t.epoch(a), relay=Relay.CLOSED)
    t.send(1300 * MS, 'the car reports nothing: the time for a drive goes on', a,
           Kind.HEARTBEAT, action=17, mission=Mission.UNKNOWN)
    t.send(1340 * MS, 'the car did not start yet', a, Kind.HEARTBEAT, action=17,
           mission=Mission.READY)
    t.step(1370 * MS, 'the Go is exactly go_ms old', None)
    t.step(1370 * MS + 1, 'one nanosecond more, and the car starts now', None,
           mission=Mission.DRIVING)
    t.send(1380 * MS, 'the car stopped', a, Kind.HELLO, action=17, mission=Mission.OFF,
           relay=Relay.OPEN)
    t.send(1390 * MS, 'a new Arm', a, Kind.ARM, action=18, epoch=t.epoch(a))
    t.send(1400 * MS, 'the car gets READY. The time before a Go starts', a, Kind.HEARTBEAT,
           action=18, mission=Mission.READY, relay=Relay.CLOSED)
    t.send(1410 * MS - 1, 'a Go one nanosecond before ready_ms', a, Kind.GO, action=19,
           epoch=t.epoch(a))
    t.step(1412 * MS, 'the car reports nothing', None, mission=Mission.UNKNOWN)
    t.step(1414 * MS, 'the car reports READY again, so the time starts again', None,
           mission=Mission.READY)
    t.send(1424 * MS - 1, 'a Go one nanosecond too early again', a, Kind.GO, action=20,
           epoch=t.epoch(a))
    t.send(1424 * MS, 'a Go exactly ready_ms after that READY', a, Kind.GO, action=21,
           epoch=t.epoch(a))
    t.send(1430 * MS, 'a Stop', a, Kind.STOP, action=22)
    t.send(1433 * MS, 'a new Arm. The car was READY all the time', a, Kind.ARM, action=23,
           epoch=t.epoch(a), relay=Relay.OPEN)
    t.send(1436 * MS, 'so a Go needs no second wait', a, Kind.GO, action=24,
           epoch=t.epoch(a), relay=Relay.CLOSED)
    t.send(1450 * MS, 'a Stop, and the car leaves READY', a, Kind.STOP, action=25,
           mission=Mission.OFF)
    t.send(1460 * MS, 'the car gets READY while the checker is stopped', a, Kind.HELLO,
           action=25, mission=Mission.READY, relay=Relay.OPEN)
    t.send(1465 * MS, 'a new Arm. It does not start the time', a, Kind.ARM, action=26,
           epoch=t.epoch(a))
    t.send(1470 * MS - 1, 'a Go one nanosecond too early', a, Kind.GO, action=27,
           epoch=t.epoch(a), relay=Relay.CLOSED)
    t.send(1470 * MS, 'a Go exactly ready_ms after READY', a, Kind.GO, action=28,
           epoch=t.epoch(a))
    t.send(1475 * MS, 'a late HELLO from before that Arm: nothing changes', a, Kind.HELLO,
           action=25)
    t.send(1480 * MS, 'a HELLO from another start of the app: nothing changes', a, Kind.HELLO,
           action=30, session=0x01020305)
    t.send(1485 * MS, 'a HELLO from the phone without control: nothing changes', b, Kind.HELLO,
           action=30)
    t.send(1490 * MS, 'a HELLO with the number of the Go: the phone gave up control', a,
           Kind.HELLO, action=28)
    t.send(1495 * MS, 'the other phone sees the name', b, Kind.HELLO, action=30)
    t.send(1500 * MS, 'a new Arm', a, Kind.ARM, action=29, epoch=t.epoch(a), relay=Relay.OPEN)
    t.send(1505 * MS, 'the last HELLO again, late: nothing changes', a, Kind.HELLO, action=28)
    t.send(1510 * MS, 'the phone gives up control in ARMED. It needs no known challenge', a,
           Kind.HELLO, action=29, challenge=NO_CHALLENGE)
    return {'config': t.config, 'random': t.random, 'steps': t.steps}


def main():
    keys = {name: Key(private) for name, (_, private) in KEYS.items()}
    a, b = keys['rfc6979'], keys['rfc5903']
    OUT.write_text(json.dumps({
        'about': 'Fixed bytes of the phone e-stop, version 1. '
                 'Made by scripts/make_vectors.py. See README.md.',
        'warning': 'THESE ARE PUBLISHED TEST KEYS. NEVER PUT ONE IN A KEY LIST.',
        'keys': [{'name': name, 'source': KEYS[name][0], 'private': KEYS[name][1].lower(),
                  'public': key.public.hex(), 'phone_id': key.id.hex()}
                 for name, key in keys.items()],
        'signature_checks': signature_checks(a, b),
        'phone_packets': phone_packets(a),
        'dropped_packets': dropped_packets(a, b),
        'status_packets': status_packets(a),
        'transcript': transcript(a, b),
    }, indent=1) + '\n', encoding='ascii', newline='\n')
    print(f'wrote {OUT}')


if __name__ == '__main__':
    main()
