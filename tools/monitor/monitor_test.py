"""Runs the monitor against a stand-in board on a pseudo-terminal. The board
answers /version as the firmware shell does. `git` and `bazel` are stand-ins."""

import os
import pathlib
import select
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from tools.monitor import monitor

SHA = "4f1c2d3e5a6b"
HEAD = SHA + "0" * 28
GIT = f"""#!/bin/sh
case "$1" in
  rev-parse) echo {HEAD} ;;
  status) cat "$0.status" ;;
esac
"""
BAZEL = """#!/bin/sh
echo "$PWD $*" > "$0.log"
exit 3
"""


class Board:
    """Echoes what it gets, one byte at a time, and answers /version."""

    def __init__(self, version):
        self.version = version
        self.received = b""
        self.end, slave = os.openpty()
        self.port = os.ttyname(slave)
        self.slave = slave  # keeps the port present between two opens
        self.answered, self.gone = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.gone.is_set():
            if not select.select([self.end], [], [], 0.02)[0]:
                continue
            data = os.read(self.end, 1)
            self.received += data
            os.write(self.end, data)
            if self.received.endswith(b"/version\r"):
                if self.version:
                    # A log line that looks like a version must not count.
                    os.write(self.end, b"\r\n[boot] (ready)\r\n" + self.version + b"\r\n> ")
                self.answered.set()

    def unplug(self):
        self.gone.set()
        self.thread.join()
        os.close(self.slave)
        os.close(self.end)


class MonitorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = pathlib.Path(tmp.name).resolve()
        for name, text in (("git", GIT), ("bazel", BAZEL)):
            (self.folder / name).write_text(text)
            (self.folder / name).chmod(0o755)
        self.edits("")

    def edits(self, status):
        (self.folder / "git.status").write_text(status)

    def start(self, *args):
        env = {**os.environ, "PATH": f"{self.folder}:/usr/bin:/bin", "BUILD_WORKSPACE_DIRECTORY": str(self.folder)}
        return subprocess.Popen([sys.executable, monitor.__file__, *args], env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def check(self, version):
        """(exit code, what the monitor says about the board)"""
        board = Board(version)
        self.addCleanup(board.unplug)
        out, _ = (process := self.start("--check", "--port", board.port)).communicate(timeout=20)
        return process.returncode, out.decode()

    def test_passes_only_for_the_firmware_of_this_checkout(self):
        code, out = self.check(f"VCU v1.2-3 ({SHA})".encode())
        self.assertEqual(code, 0, out)
        self.assertIn("UP TO DATE", out)
        self.assertIn(f"Board Banner:  VCU v1.2-3 ({SHA})\n", out)

    def test_every_doubt_fails_the_check(self):
        for version, status, verdict in (
            (b"VCU v1.1 (0123456789ab)", "", "OUT OF DATE"),
            (f"VCU v1.2 ({SHA}-dirty)".encode(), "", "UNCOMMITTED CHANGES"),
            (f"VCU v1.2 ({SHA})".encode(), " M boards/VCU/main.cpp\n", "UNCOMMITTED CHANGES"),
            (b"VCU unstamped (unknown)", "", "UNSTAMPED"),
            (None, "", "NO /version RESPONSE"),
        ):
            with self.subTest(version=version, status=status):
                self.edits(status)
                code, out = self.check(version)
                self.assertEqual(code, 1, out)
                self.assertIn(verdict, out)

    def test_joins_a_pipe_to_the_board_until_it_is_unplugged(self):
        board = Board(f"VCU v1.2 ({SHA})".encode())
        process = self.start("--port", board.port)
        self.assertTrue(board.answered.wait(10))
        process.stdin.write(b"/adc 3\r")
        process.stdin.close()
        seen = b""
        while b"/adc 3" not in seen:  # The board echoes the command.
            chunk = process.stdout.read1()
            self.assertTrue(chunk, seen)
            seen += chunk
        # The end of the input does not end the log.
        os.write(board.end, b"fault: APPS\r\n")
        while b"fault: APPS\r\n" not in seen:
            chunk = process.stdout.read1()
            self.assertTrue(chunk, seen)
            seen += chunk
        board.unplug()
        self.assertEqual(process.wait(10), 0)
        self.assertTrue(board.received.endswith(b"/adc 3\r"))
        process.stdout.close()
        process.stderr.close()

    def test_a_failed_flash_stops_before_the_port_opens(self):
        process = self.start("--flash", "//boards/VCU:openocd", "--port", "/dev/no-such-port")
        _, err = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 1)
        self.assertIn(b"flash failed (exit 3)", err)
        self.assertEqual((self.folder / "bazel.log").read_text(), f"{self.folder} run //boards/VCU:openocd\n")

    def test_a_port_that_does_not_open_and_a_wrong_baud_are_errors(self):
        for args, message in (
            (["--port", "/dev/no-such-port"], b"cannot open /dev/no-such-port"),
            (["--port", "/dev/no-such-port", "--baud", "115201"], b"unsupported baud 115201"),
        ):
            process = self.start(*args)
            _, err = process.communicate(timeout=20)
            self.assertEqual(process.returncode, 1)
            self.assertIn(message, err)

    def test_finds_the_one_port_and_asks_when_there_are_more(self):
        def find(*ports):
            with mock.patch.object(monitor.glob, "glob", lambda pattern: list(ports) * (pattern == "/dev/ttyACM*")):
                return monitor.find_port()

        self.assertEqual(find("/dev/ttyACM0"), "/dev/ttyACM0")
        with self.assertRaisesRegex(SystemExit, "no serial port found"):
            find()
        with self.assertRaisesRegex(SystemExit, "multiple serial ports.*\n.*ttyACM0\n.*ttyACM1"):
            find("/dev/ttyACM1", "/dev/ttyACM0")


if __name__ == "__main__":
    unittest.main()
