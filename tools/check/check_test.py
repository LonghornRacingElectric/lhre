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
TOOLS = ("bash", "cat", "dirname", "grep", "mktemp", "rm", "sed", "sort", "tail", "tr")

FAKE_GIT = """
case "$1 $2" in
  "rev-parse --show-toplevel") echo "$FAKE_ROOT" ;;
  "rev-parse --show-prefix") echo ;;
  "rev-parse -q") exit 1 ;;
  "diff --name-only") cat "$FAKE_ROOT/changed" ;;
  "ls-files --others") ;;
  *) echo "fake git: $*" >&2; exit 99 ;;
esac
"""
# The fake lint fails while a file named BAD exists.
FAKE_LINT = '[ ! -e BAD ] || { echo "BAD is switched off"; exit 1; }\n'
# The fake area map turns on Bazel only.
FAKE_CHANGES = 'import sys\nsys.stdin.read()\nprint("bazel=true")\n'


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
        write(self.root / "tools/ci/changes.py", FAKE_CHANGES)
        write(self.root / "boards/VCU/main.c", "")
        self.bazel_log = Path(tmp.name) / "bazel.log"
        write(bin_dir / "bazel", f'#!/bin/sh\necho "$*" >> {self.bazel_log}\n', executable=True)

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

    def test_unknown_path_exits_2(self):
        self.assertEqual(self.check("--fast", "nope").returncode, 2)

    def test_a_path_limits_the_changed_files(self):
        self.change(bad=True)
        self.assertEqual(self.check("--pre-push").returncode, 1)
        # a.py is outside boards/, so nothing in scope changed.
        result = self.check("--pre-push", "boards")
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_a_path_limits_the_bazel_targets(self):
        result = self.check("boards/VCU/main.c")
        self.assertIn("--test_output=errors //boards/VCU/...", self.bazel_log.read_text())
        self.assertIn("No .bazelrc.user", result.stdout)

    def test_no_path_tests_every_bazel_target(self):
        self.change(bad=False)
        self.check()
        self.assertIn("--test_output=errors //...", self.bazel_log.read_text())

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

    def test_pre_push_skips_a_missing_tool_and_fails_on_a_finding(self):
        self.change(bad=False)
        result = self.check("--pre-push")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("SKIP  ruff: no uv", result.stdout)
        self.change(bad=True)
        result = self.check("--pre-push")
        self.assertEqual(result.returncode, 1)
        self.assertIn("--no-verify", result.stdout)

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
