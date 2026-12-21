"""Tests for check.sh: its flags, and the Stop hook's exit codes and retry limit.

git and the lint scripts are fakes, so the test needs no repo and no network.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check.sh")
TOOLS = ("bash", "cat", "grep", "mktemp", "rm", "sed", "sort", "tail", "tr")

FAKE_GIT = """
case "$1 $2" in
  "rev-parse --show-toplevel") echo "$FAKE_ROOT" ;;
  "rev-parse -q") exit 1 ;;
  "diff --name-only") cat "$FAKE_ROOT/changed" ;;
  "ls-files --others") ;;
  *) echo "fake git: $*" >&2; exit 99 ;;
esac
"""
# The fake lint fails while a file named BAD exists.
FAKE_LINT = '[ ! -e BAD ] || { echo "BAD is switched off"; exit 1; }\n'


def write(path, text, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IEXEC)


class CheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "repo"
        self.tmpdir = Path(tmp.name) / "tmp"
        self.tmpdir.mkdir()
        bin_dir = Path(tmp.name) / "bin"
        for tool in TOOLS:
            # The system copy, not a shell wrapper of the same name earlier on PATH.
            found = shutil.which(tool, path="/usr/bin:/bin") or shutil.which(tool)
            self.assertIsNotNone(found, tool)
            write(bin_dir / tool, f'#!/bin/sh\nexec {found} "$@"\n', executable=True)
        write(bin_dir / "git", f"#!{shutil.which('bash')}" + FAKE_GIT, executable=True)
        write(bin_dir / "python3", f'#!/bin/sh\nexec {sys.executable} "$@"\n', executable=True)
        self.path = str(bin_dir)
        write(self.root / "changed", "")
        write(self.root / "tools/lint/no_switched_off_tests.sh", FAKE_LINT)
        write(self.root / "tools/skills/sync.py", "")
        write(self.root / "tools/docs_check/docs_check.py", "")

    def check(self, *args, stdin=""):
        env = {"PATH": self.path, "FAKE_ROOT": str(self.root), "TMPDIR": str(self.tmpdir)}
        return subprocess.run(
            [shutil.which("bash"), str(SCRIPT), *args],
            cwd=self.root,
            input=stdin,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def hook(self):
        return self.check("--hook", stdin=json.dumps({"session_id": "s-1", "stop_hook_active": False}))

    def change(self, bad):
        write(self.root / "changed", "a.py\n")
        if bad:
            write(self.root / "BAD", "")
        elif (self.root / "BAD").exists():
            (self.root / "BAD").unlink()

    def test_unknown_flag_exits_2(self):
        self.assertEqual(self.check("--nope").returncode, 2)

    def test_hook_with_no_changes_passes_silently(self):
        result = self.hook()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_hook_skips_a_missing_tool(self):
        self.change(bad=False)
        result = self.hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SKIP  ruff: no uv", result.stderr)

    def test_fast_fails_on_a_missing_tool(self):
        self.change(bad=False)
        result = self.check("--fast")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL  ruff: uv is not installed", result.stdout)

    def test_hook_sends_claude_back_then_gives_up_after_3_tries(self):
        self.change(bad=True)
        first, second, third = self.hook(), self.hook(), self.hook()
        self.assertEqual([first.returncode, second.returncode], [2, 2])
        self.assertIn("BAD is switched off", first.stderr)
        self.assertIn("Try 2 of 3", second.stderr)
        self.assertEqual(third.returncode, 0)
        self.assertIn("no switched-off tests", json.loads(third.stdout)["systemMessage"])

    def test_a_pass_resets_the_tries(self):
        self.change(bad=True)
        self.assertEqual(self.hook().returncode, 2)
        self.change(bad=False)
        self.assertEqual(self.hook().returncode, 0)
        self.change(bad=True)
        self.assertIn("Try 1 of 3", self.hook().stderr)


if __name__ == "__main__":
    unittest.main()
