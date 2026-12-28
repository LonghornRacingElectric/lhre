"""
Play the phone from a terminal, for the sim hookup and the bench.

It uses a throwaway key that it makes itself. It never asks for a real key.

    phone_estop_sender new-key FOLDER NAME
    phone_estop_sender run FOLDER NAME --port PORT --script "until can-arm, arm, until can-go, go"
"""

import argparse
import json
import os
from pathlib import Path
import queue
import socket
import sys
import threading
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from lhr_phone_estop.keys import check_name, parse_key_list, phone_id
from lhr_phone_estop.packets import FLAG_ACTIVE, FLAG_CAN_ARM, Mission, State
from lhr_phone_estop.phone import PhoneApp
from lhr_phone_estop.udp import LOCALHOST, open_socket, receive

KEY_LIST = 'phones.txt'
UNTIL_LIMIT_S = 120.0

CONDITIONS = {  # of an app with a current status, and the time
    'can-arm': lambda app, _: bool(app.status.flags & FLAG_CAN_ARM),
    'armed': lambda app, _: (app.status.state == State.ARMED
                             and bool(app.status.flags & FLAG_ACTIVE)),
    'can-go': lambda app, now_ns: app.go_wait_ns(now_ns) == 0,
    'go': lambda app, _: app.status.state == State.GO,
    'driving': lambda app, _: app.status.car.mission == Mission.DRIVING,
    'stopped': lambda app, _: app.status.state == State.STOPPED,
}
STEPS = ('arm', 'go', 'stop', 'give-up', 'wait S', 'drop S', 'until CONDITION')


def public_bytes(private_key) -> bytes:
    """Return the 65-byte public key of a private key."""
    return private_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def signer(private_key):
    """Return a function that signs like CryptoKit: 64 bytes, r then s."""
    def sign(data: bytes) -> bytes:
        r, s = decode_dss_signature(private_key.sign(data, ec.ECDSA(hashes.SHA256())))
        return r.to_bytes(32, 'big') + s.to_bytes(32, 'big')
    return sign


def new_key(folder: Path, name: str) -> Path:
    """Make a throwaway key in folder and add it to the key list there."""
    check_name(name)
    folder.mkdir(parents=True, exist_ok=True)
    key_list = folder / KEY_LIST
    text = key_list.read_text(encoding='ascii') if key_list.exists() else ''
    private_key = ec.generate_private_key(ec.SECP256R1())
    public = public_bytes(private_key)
    text += f'{name} {public.hex()}\n'
    parse_key_list(text)  # refuses a name that is already there
    # 0600, and never over an existing file.
    path = folder / f'{name}.pem'
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as file:
        file.write(private_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
    key_list.write_text(text, encoding='ascii')
    print(f'{name}: phone_id {phone_id(public).hex()}, key list {key_list}')
    return key_list


def parse_step(text: str) -> tuple:
    """Return (command, argument) of one script step, or raise ValueError."""
    words = text.split()
    if len(words) == 1 and words[0] in ('arm', 'go', 'stop', 'give-up'):
        return words[0], None
    if len(words) == 2 and words[0] in ('wait', 'drop'):
        seconds = float(words[1])
        if 0.0 <= seconds < 3600.0:
            return words[0], seconds
    if len(words) == 2 and words[0] == 'until' and words[1] in CONDITIONS:
        return words[0], words[1]
    raise ValueError(f'unknown step {text!r}: use {", ".join(STEPS)}, '
                     f'with one of {", ".join(CONDITIONS)}')


class Sender:
    """Run the steps against one checker. Each step starts when the last one ends."""

    def __init__(self, app: PhoneApp, sock, target, steps, now_ns: int):
        self.app = app
        self.error = None
        self.step = None  # the step that runs now
        self._sock = sock
        self._target = target
        self._steps = steps  # an iterator. It gives None while it waits for more
        self._end_ns = now_ns
        self._drop_until_ns = 0

    def tick(self, now_ns: int) -> bool:
        """Send, receive and move through the steps. Return False at the end."""
        dropping = now_ns < self._drop_until_ns
        while (received := receive(self._sock)) is not None:
            if received[1] == self._target and not dropping:
                self.app.on_status(received[0], now_ns)
        if not self._advance(now_ns):
            return False
        if now_ns >= self.app.due_ns:
            data = self.app.next_packet(now_ns)
            if not dropping:
                self._sock.sendto(data, self._target)
        return True

    def _advance(self, now_ns: int) -> bool:
        while self._done(now_ns):
            if self.error:
                return False
            try:
                self.step = next(self._steps)
            except StopIteration:
                return False
            if self.step is None:
                return True
            self._start(now_ns)
        return True

    def _done(self, now_ns: int) -> bool:
        command, argument = self.step or (None, None)
        if self.error or command is None:
            return True
        if command == 'until':
            if self.app.live(now_ns) and CONDITIONS[argument](self.app, now_ns):
                return True
            if now_ns >= self._end_ns:
                self.error = f'gave up on "until {argument}" after {UNTIL_LIMIT_S:.0f} s'
                return True
            return False
        return now_ns >= self._end_ns

    def _start(self, now_ns: int):
        command, argument = self.step
        self._end_ns = now_ns
        if command == 'stop':
            self.app.press_stop(now_ns)
        elif command == 'give-up':
            self.app.give_up(now_ns)
        elif command in ('arm', 'go'):
            press = self.app.slide_arm if command == 'arm' else self.app.press_go
            if not press(now_ns):
                self.error = f'the app does not offer "{command}": {self.app.screen(now_ns)}'
        else:
            seconds = UNTIL_LIMIT_S if command == 'until' else argument
            self._end_ns = now_ns + int(seconds * 1e9)
            if command == 'drop':
                self._drop_until_ns = self._end_ns


def _typed_steps(lines):
    """Give the steps that a person types, and None while there is no new one."""
    waiting = queue.Queue()

    def read():
        for line in lines:
            waiting.put(line)
        waiting.put(None)

    threading.Thread(target=read, daemon=True).start()
    while True:
        try:
            line = waiting.get_nowait()
        except queue.Empty:
            yield None
            continue
        if line is None:
            return
        if line.strip():
            try:
                yield parse_step(line)
            except ValueError as error:
                print(error, file=sys.stderr)


def run(folder: Path, name: str, port: int, steps, log=None) -> int:
    """Send until the steps end. Return the exit code."""
    private_key = serialization.load_pem_private_key(
        (folder / f'{name}.pem').read_bytes(), password=None)
    clock = time.monotonic_ns
    app = PhoneApp(signer(private_key), phone_id(public_bytes(private_key)),
                   int.from_bytes(os.urandom(4), 'big'), clock())
    sock = open_socket(0)
    sender = Sender(app, sock, (LOCALHOST, port), steps, clock())
    shown = None
    start_ns = clock()
    try:
        while sender.tick(clock()):
            now_ns = clock()
            screen = app.screen(now_ns)
            if screen != shown:
                shown = screen
                print(f'{(now_ns - start_ns) / 1e9:8.3f} s  {screen}', flush=True)
            if log:
                log.writelines(json.dumps(record) + '\n' for record in app.records)
            app.records.clear()
            time.sleep(0.002)
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()
    if sender.error:
        print(sender.error, file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog='phone_estop_sender', description='Play the e-stop phone on localhost.')
    commands = parser.add_subparsers(dest='command', required=True)
    for command, text in (('new-key', 'make a throwaway key and add it to the key list'),
                          ('run', 'send packets')):
        sub = commands.add_parser(command, help=text)
        sub.add_argument('folder', type=Path, help='folder of the keys, outside the repo')
        sub.add_argument('name', help='name of the phone')
        if command == 'run':
            sub.add_argument('--port', type=int, required=True)
            sub.add_argument('--script', help=(
                f'steps with commas between them: {", ".join(STEPS)}. '
                'Without it, type one step in each line'))
            sub.add_argument('--log', type=argparse.FileType('w', encoding='utf-8'),
                             help='write the phone log here, one JSON record in each line')
    args = parser.parse_args(argv)
    try:
        if args.command == 'new-key':
            new_key(args.folder, args.name)
            return 0
        steps = (iter([parse_step(step) for step in args.script.split(',')]) if args.script
                 else _typed_steps(sys.stdin))
        return run(args.folder, args.name, args.port, steps, args.log)
    except (ValueError, OSError, socket.error) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
