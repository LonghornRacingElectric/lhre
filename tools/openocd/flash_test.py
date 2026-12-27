"""Runs the OpenOCD flash script against a stand-in for openocd, which writes
down its arguments."""

import contextlib
import io
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from tools.openocd import flash

OPENOCD = """#!/bin/sh
for arg in "$@"; do printf '%s\\n' "$arg"; done > "$0.log"
exit EXIT
"""


class FlashTest(unittest.TestCase):
    def flash(self, exit_code):
        """(exit code, the arguments of openocd, stdout)"""
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve() / "Team Laptop"
            (root / "bin").mkdir(parents=True)
            tool = root / "bin" / "openocd"
            tool.write_text(OPENOCD.replace("EXIT", str(exit_code)))
            tool.chmod(0o755)
            runfiles = SimpleNamespace(Rlocation=lambda path: str(root / path))
            with (
                mock.patch.object(flash.Runfiles, "Create", return_value=runfiles),
                mock.patch("sys.argv", ["flash", "bin/openocd", "vcu.elf", "board.cfg"]),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                try:
                    code = flash.main() or 0
                except SystemExit as stop:
                    code = stop.code
            arguments = pathlib.Path(f"{tool}.log").read_text().splitlines()
            return code, [arg.replace(root.as_posix(), "ROOT") for arg in arguments], out.getvalue()

    def test_writes_and_verifies_the_firmware(self):
        code, arguments, out = self.flash(0)
        self.assertEqual(arguments, [
            "-s", "ROOT/openocd/scripts", "-f", "ROOT/board.cfg",
            "-c", 'program "ROOT/vcu.elf" verify reset exit',
        ])
        self.assertEqual(code, 0)
        self.assertIn("Flash Complete", out)

    def test_a_failed_write_is_a_failure(self):
        code, _, out = self.flash(1)
        self.assertEqual(code, 1)
        self.assertNotIn("Flash Complete", out)


if __name__ == "__main__":
    unittest.main()
