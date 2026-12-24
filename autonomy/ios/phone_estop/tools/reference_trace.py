#!/usr/bin/env python3
"""
Write what the reference phone does on a bad network, for the Swift tests.

It runs the simulated network of lhr_phone_estop's own random tests: two or
three phones, people who press buttons, lost, late and copied packets, and
restarts. For each phone it prints every call to phone.py and the answer, one
JSON list in each line. ReferenceTests.swift gives the same calls to the app's
logic and compares each packet.
"""

import json
from pathlib import Path
import sys

PACKAGE = Path(__file__).parents[3] / 'ros2/src/lhr_phone_estop'
sys.path[:0] = [str(PACKAGE), str(PACKAGE / 'test')]

import test_random_streams as streams  # noqa: E402
from lhr_phone_estop.packets import SIGNED_BYTES  # noqa: E402
from lhr_phone_estop.phone import PhoneApp  # noqa: E402

traces = []


class Traced(PhoneApp):

    def __init__(self, sign, phone_id, session, now_ns):
        super().__init__(sign, phone_id, session, now_ns)
        self.trace = [{'t': now_ns, 'do': 'start', 'data': phone_id.hex(), 'session': session}]
        traces.append(self.trace)

    def _add(self, now_ns, do, data=None, ok=None):
        self.trace.append({'t': now_ns, 'do': do, 'data': data, 'ok': ok, 'mode': self.mode.name,
                           'live': self.live(now_ns), 'due': self.due_ns})

    def press_stop(self, now_ns):
        super().press_stop(now_ns)
        self._add(now_ns, 'stop')

    def slide_arm(self, now_ns):
        ok = super().slide_arm(now_ns)
        self._add(now_ns, 'arm', ok=ok)
        return ok

    def press_go(self, now_ns):
        ok = super().press_go(now_ns)
        self._add(now_ns, 'go', ok=ok)
        return ok

    def next_packet(self, now_ns):
        data = super().next_packet(now_ns)
        self._add(now_ns, 'packet', data[:SIGNED_BYTES].hex())
        return data

    def on_status(self, data, now_ns):
        super().on_status(data, now_ns)
        self._add(now_ns, 'status', data.hex())


if __name__ == '__main__':
    streams.PhoneApp = Traced
    for seed in range(int(sys.argv[1])):
        streams.World(seed).run(60)
    for trace in traces:
        print(json.dumps(trace))
