"""Runs the DFU flash script against a stand-in for dfu-util, which writes
down its arguments. A failed flash must never look like a finished one."""

import contextlib
import io
import os
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import serial

from tools.dfu import flash

DEVICES = """dfu-util 0.11
Found DFU: [0483:3748] ver=0200, path="1-9", alt=0, name="@Debug probe"
Found DFU: [0483:df11] ver=0200, path="1-2.3", alt=1, name="@Option Bytes"
Found DFU: [0483:df11] ver=0200, path="1-2.4", alt=0, name="@Internal Flash"
"""
DFU_UTIL = """#!/bin/sh
for arg in "$@"; do printf '%s|' "$arg" >> "$0.log"; done; echo >> "$0.log"
case "$*" in
  --list) cat "$0.devices" ;;
  *leave*) exit 74 ;;
  *) exit "$(cat "$0.exit")" ;;
esac
"""


class Port(SimpleNamespace):
    def __lt__(self, other):
        return self.device < other.device


BOARD = Port(device="/dev/ttyACM1", description="LHRe VCU", hwid="USB VID:PID=0483:5740")
OTHER = Port(device="/dev/ttyACM0", description=None, hwid=None)


class FlashTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # A home folder on Windows and macOS often has a space in its name.
        self.folder = pathlib.Path(tmp.name) / "Team Laptop"
        self.folder.mkdir()
        self.tool = self.folder / "dfu-util"
        self.tool.write_text(DFU_UTIL)
        self.tool.chmod(0o755)
        self.firmware = str(self.folder / "vcu.bin")
        self.sent = []

    def flash(self, devices=DEVICES, exit_code=0, ports=(), refuses=False):
        """(exit code, the calls of dfu-util, stdout, stderr)"""
        pathlib.Path(f"{self.tool}.devices").write_text(devices)
        pathlib.Path(f"{self.tool}.exit").write_text(str(exit_code))
        test = self

        class Serial(contextlib.nullcontext):
            def __init__(self, name, baudrate, timeout):
                if refuses:
                    raise serial.SerialException("busy")
                super().__init__(SimpleNamespace(
                    write=lambda data: test.sent.append((name, baudrate, data)), flush=lambda: None))

        out, err = io.StringIO(), io.StringIO()
        runfiles = SimpleNamespace(Rlocation=lambda path: str(self.folder / path))
        with (
            mock.patch.object(flash.Runfiles, "Create", return_value=runfiles),
            mock.patch.object(flash.serial.tools.list_ports, "comports", return_value=list(ports)),
            mock.patch.object(flash.serial, "Serial", Serial),
            mock.patch.object(flash.time, "sleep"),
            mock.patch("sys.argv", ["flash", "dfu-util", "vcu.bin"]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            try:
                code = flash.main()
            except SystemExit as stop:
                code = stop.code
        log = pathlib.Path(f"{self.tool}.log")
        calls = [line.rstrip("|").split("|") for line in log.read_text().splitlines()] if log.exists() else []
        return code or 0, calls, out.getvalue(), err.getvalue()

    def test_writes_the_firmware_to_the_board_and_starts_it(self):
        code, calls, out, _ = self.flash()
        self.assertEqual(calls, [
            ["--list"],
            ["-a", "0", "-p", "1-2.3", "--dfuse-address", "0x08000000", "-D", self.firmware],
            ["-a", "0", "-p", "1-2.3", "-s", ":leave"],
        ])
        # dfu-util reports an error for :leave, because the board resets.
        self.assertEqual(code, 0)
        self.assertIn("Flash Complete", out)

    def test_a_failed_write_is_a_failure_and_does_not_start_the_board(self):
        code, calls, out, err = self.flash(exit_code=74)
        self.assertEqual(code, 74)
        self.assertNotIn("Flash Complete", out)
        self.assertIn("exit code 74", err)
        self.assertNotIn(":leave", calls[-1])

    def test_a_write_that_is_killed_is_a_failure(self):
        self.tool.write_text(DFU_UTIL.replace('exit "$(cat "$0.exit")"', "kill -9 $$"))
        code, _, out, _ = self.flash()
        self.assertNotEqual(code, 0)
        self.assertNotIn("Flash Complete", out)

    def test_no_board_in_dfu_mode_writes_nothing(self):
        code, calls, _, err = self.flash(devices=DEVICES.replace("df11", "3748"))
        self.assertEqual((code, calls), (1, [["--list"]]))
        self.assertIn("No firmware was written", err)

    def test_a_missing_dfu_util_is_a_failure(self):
        os.rename(self.tool, f"{self.tool}.gone")
        code, _, out, _ = self.flash()
        self.assertEqual(code, 1)
        self.assertNotIn("Flash Complete", out)

    def test_tells_only_the_running_board_to_enter_dfu_mode(self):
        for board in (
            BOARD,
            Port(device="COM7", description="n/a", hwid="USB VID:PID=0483:5740 SER=1"),
            Port(device="COM8", description="USB Serial Device (COM8)", hwid=None),
        ):
            with self.subTest(board=board):
                self.sent.clear()
                self.flash(ports=[board, OTHER])
                self.assertEqual(self.sent, [(board.device, 115200, b"update.\n")])
        self.sent.clear()
        self.flash(ports=[OTHER])
        self.assertEqual(self.sent, [])

    def test_flashes_a_board_whose_serial_port_is_busy(self):
        code, calls, _, err = self.flash(ports=[BOARD], refuses=True)
        self.assertEqual((code, len(calls)), (0, 3))
        self.assertIn("Could not open or write to /dev/ttyACM1", err)


if __name__ == "__main__":
    unittest.main()
