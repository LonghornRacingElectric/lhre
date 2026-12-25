"""Shared by the tests: seeded keys, hand-made packets, and a checker with a phone."""

import functools
import random

from cryptography.hazmat.primitives.asymmetric import ec
from lhr_phone_estop.checker import Checker, Config
from lhr_phone_estop.keys import phone_id
from lhr_phone_estop.packets import (
    Car, Kind, Mission, NO_CHALLENGE, parse_status, PhonePacket)
from lhr_phone_estop.sender import public_bytes, signer

MS = 1_000_000


@functools.lru_cache(maxsize=None)
def private_key(name):
    """Return a throwaway key that is the same in each run. It is not a published key."""
    return ec.derive_private_key(
        random.Random(f'phone e-stop test {name}').getrandbits(250) + 1, ec.SECP256R1())


class Key:

    def __init__(self, name):
        self.name = name
        self.private = private_key(name)
        self.public = public_bytes(self.private)
        self.id = phone_id(self.public)
        self.sign = signer(self.private)


class Bench:
    """One checker and hand-made packets, with the time in milliseconds."""

    def __init__(self, phones=('ana', 'ben'), max_age_ms=300, settle_ms=200, ready_ms=1,
                 seed=1, **config):
        self.random = random.Random(seed)
        self.keys = {name: Key(name) for name in (*phones, 'mallory')}
        self.checker = Checker({name: self.keys[name].public for name in phones},
                               Config(max_age_ms, settle_ms, ready_ms=ready_ms, **config), 0,
                               self.random.randbytes)
        self.now = 0
        self.seq = 0
        self.status = {}  # phone -> its newest status

    def packet(self, name, kind, **fields):
        self.seq += 1
        fields = {'session': 1, 'seq': self.seq, **fields}
        status = self.status.get(name)
        fields.setdefault('challenge', status.challenge if status else NO_CHALLENGE)
        if kind in (Kind.ARM, Kind.GO):
            fields.setdefault('epoch', status.epoch if status else 0)
        key = self.keys[name]
        data = PhonePacket(kind, key.id, **fields).signed_bytes()
        return data + key.sign(data)

    def give(self, data, at=None, source=('127.0.0.1', 1)):
        """Deliver bytes at a time in ms. Return the status, or None for no reply."""
        self.now = self.now if at is None else at
        reply = self.checker.handle(data, source, int(self.now * MS))
        return None if reply is None else parse_status(reply)

    def send(self, name, kind, at=None, **fields):
        self.now = self.now if at is None else at
        status = self.give(self.packet(name, kind, **fields))
        if status is not None:
            self.status[name] = status
        return status

    def poll(self, at=None):
        self.now = self.now if at is None else at
        return self.checker.poll(int(self.now * MS))

    def settle(self, *names):
        """Make the link of each phone steady."""
        for _ in range(6):
            self.now += 50
            for name in names:
                self.send(name, Kind.HELLO)

    def arm(self, name='ana', others=('ben',), **fields):
        self.settle(name, *others)
        status = self.send(name, Kind.ARM, **fields)
        assert self.poll().feed, status
        return status

    def ready(self, **car):
        """Let the car report READY for just long enough. It needs a short ready_ms."""
        self.checker.car = Car(mission=Mission.READY, **car)
        self.poll()
        self.now += self.checker.config.ready_ms

    def go(self, name='ana'):
        self.arm(name)
        self.ready()
        status = self.send(name, Kind.GO)
        assert self.poll().go, status
        return status

    def events(self, event):
        return [record for record in self.checker.records if record['event'] == event]
