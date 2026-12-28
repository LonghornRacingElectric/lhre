#!/usr/bin/env python3
"""
Play BEVO on a computer, to test the app without a car.

This runs the reference checker of lhr_phone_estop on a UDP port. It feeds no
timer and moves no car. Give it one command in each line, on stdin or as a UDP
datagram on localhost with --control:

    pair NAME KEY     add a phone, with the public key in hex from the setup screen
    unpair            remove every phone that "pair" added
    mission READY     set what the car reports. Also: relay CLOSED, fault 1
    stop              press Stop on a second phone
    mute 1.5          lose every packet for 1.5 s. "mute 0" ends it
    restart           forget everything, like BEVO after a power cut
    version 2         speak another version. "version 1" goes back
    quit

README.md has the steps for a real phone.
"""

import argparse
import json
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).parents[3] / 'ros2/src/lhr_phone_estop'))

from lhr_phone_estop import packets, udp  # noqa: E402
from lhr_phone_estop.checker import Checker, Config  # noqa: E402
from lhr_phone_estop.keys import check_name, parse_key_list, PublicKey  # noqa: E402
from lhr_phone_estop.sender import KEY_LIST, new_key  # noqa: E402

HELPER = 'sam'  # the second phone
POLL_S = 0.002


class Bench:

    def __init__(self, args):
        self.args = args
        self.config = Config(args.max_age_ms, args.settle_ms)
        self.folder = tempfile.TemporaryDirectory()
        new_key(Path(self.folder.name), HELPER)
        self.phones = parse_key_list((Path(self.folder.name) / KEY_LIST).read_text())
        if args.keys:
            self.phones.update(parse_key_list(args.keys.read_text(encoding='ascii')))
        self.paired = dict(self.phones)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((args.bind, args.port))
        self.sock.setblocking(False)
        self.mute_until = 0.0
        self.car = packets.Car()
        self.shown = None
        self.helpers = []
        self.restart()

    def restart(self):
        self.checker = Checker(self.phones, self.config, time.monotonic_ns(), os.urandom)
        self.checker.car = self.car

    def command(self, line: str) -> bool:
        """Obey one line. Return False at the end."""
        words = line.split()
        if words == ['quit']:
            return False
        if words == ['restart']:
            self.restart()
        elif words == ['stop']:
            self.helpers.append(subprocess.Popen(
                [sys.executable, '-m', 'lhr_phone_estop.sender', 'run', self.folder.name, HELPER,
                 '--port', str(self.sock.getsockname()[1]), '--script', 'wait 0.2, stop, wait 0.2'],
                env={**os.environ, 'PYTHONPATH': sys.path[0]}, stdout=subprocess.DEVNULL))
        elif words == ['unpair']:
            self.phones = dict(self.paired)
            self.restart()
        elif len(words) == 2 and words[0] == 'mute':
            self.mute_until = time.monotonic() + float(words[1])
        elif len(words) == 2 and words[0] == 'version':
            packets.VERSION = int(words[1])
        elif len(words) == 2 and words[0] in ('mission', 'relay', 'fault'):
            value = {'mission': lambda text: packets.Mission[text.upper()],
                     'relay': lambda text: packets.Relay[text.upper()],
                     'fault': int}[words[0]](words[1])
            self.car = packets.Car(**{**vars(self.car), words[0]: value})
            self.checker.car = self.car
        elif len(words) == 3 and words[0] == 'pair':
            check_name(words[1])
            self.phones[words[1]] = PublicKey(bytes.fromhex(words[2])) and bytes.fromhex(words[2])
            self.restart()
        else:
            raise ValueError(f'unknown command {line!r}')
        return True

    def step(self):
        if time.monotonic() < self.mute_until:
            while udp.receive(self.sock) is not None:
                pass
        else:
            udp.pump(self.sock, self.checker, time.monotonic_ns)
        decision = self.checker.poll(time.monotonic_ns())
        shown = (f'{decision.state.name}, {decision.reason.name}, '
                 f'feed {"yes" if decision.feed else "no"}, go {"yes" if decision.go else "no"}')
        if shown != self.shown:
            self.shown = shown
            print(f'{time.monotonic():.3f} {shown}', flush=True)
        for record in self.checker.records:
            if self.args.log:
                self.args.log.write(json.dumps(record) + '\n')
            if record['event'] == 'dropped':
                print(f'dropped {record["packets"]}: {record["bad"]}', flush=True)
        self.checker.records.clear()

    def close(self):
        for helper in self.helpers:
            helper.wait(5)
        self.sock.close()
        self.folder.cleanup()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--bind', default=udp.LOCALHOST,
                        help='address of this computer that the phone can reach')
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--max-age-ms', type=int, required=True)
    parser.add_argument('--settle-ms', type=int, default=2000)
    parser.add_argument('--keys', type=Path, help='key list, with one NAME KEY in each line')
    parser.add_argument('--control', type=int, help='UDP port on localhost for commands')
    parser.add_argument('--log', type=argparse.FileType('w', encoding='utf-8'),
                        help="write the checker's half of the #200 log here")
    args = parser.parse_args()

    bench = Bench(args)
    control = udp.open_socket(args.control) if args.control is not None else None
    lines = queue.Queue()
    if control:
        print(f'control port {control.getsockname()[1]}')
    else:
        threading.Thread(target=lambda: [lines.put(line) for line in sys.stdin],
                         daemon=True).start()
    print(f'BEVO port {bench.sock.getsockname()[1]}', flush=True)
    running = True
    try:
        while running:
            bench.step()
            received = udp.receive(control) if control else None
            if received:
                lines.put(received[0].decode())
            while running and not lines.empty():
                try:
                    running = bench.command(lines.get().strip() or 'mute 0')
                    answer = 'ok'
                except (ValueError, KeyError) as error:
                    answer = f'error: {error}'
                    print(answer, file=sys.stderr)
                if received:
                    control.sendto(answer.encode(), received[1])
            time.sleep(POLL_S)
    except KeyboardInterrupt:
        pass
    finally:
        bench.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
