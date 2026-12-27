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
TOOLS = ("basename", "bash", "cat", "dirname", "find", "grep", "mktemp", "rm", "sed", "sort", "tail", "tr")

# FAKE_ORIGIN=1 gives the clone an origin/main. FAKE_MERGE_BASE=0 makes
# merge-base fail, as in a shallow clone. Each diff logs its base.
FAKE_GIT = """
case "$1 $2" in
  "rev-parse --show-toplevel") echo "$FAKE_ROOT" ;;
  "rev-parse -q") [ "${FAKE_ORIGIN:-0}" = 1 ] ;;
  "diff --quiet") [ "${FAKE_DIRTY:-0}" = 0 ] ;;
  "hash-object -t") echo emptytree ;;
  "merge-base "*) [ "${FAKE_MERGE_BASE:-1}" = 1 ] && echo base0123456789 ;;
  "diff --name-only") echo "${4:-}" >> "$FAKE_ROOT/../diff-bases"; cat "$FAKE_ROOT/changed" ;;
  "ls-files --others") ;;
  *) echo "fake git: $*" >&2; exit 99 ;;
esac
"""
# The fake lint fails while a file named BAD exists.
FAKE_LINT = '[ ! -e BAD ] || { echo "BAD is switched off"; exit 1; }\n'
FAKE_SHELL_LINT = '[ ! -e BAD_SHELL ] || { echo "BAD_SHELL hides a failure"; exit 1; }\n'
FAKE_CHANGES = 'import os, sys\nsys.stdin.read()\nprint(os.environ.get("FAKE_AREAS", "bazel=true"))\n'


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
        # bazel, docker and make log their arguments to calls.log.
        self.calls = Path(tmp.name) / "calls.log"
        for tool in ("bazel", "docker", "make"):
            write(bin_dir / tool, f'#!/bin/sh\necho "{tool} $*" >> {self.calls}\n', executable=True)
        self.path = str(bin_dir)
        self.bin_dir = bin_dir
        write(self.root / "changed", "")
        write(self.root / "tools/lint/no_switched_off_tests.sh", FAKE_LINT)
        write(self.root / "tools/lint/shell_stops_on_failure.sh", FAKE_SHELL_LINT)
        write(self.root / "tools/skills/sync.py", "")
        write(self.root / "tools/docs_check/docs_check.py", "")
        write(self.root / "tools/ci/changes.py", FAKE_CHANGES)
        write(self.root / "boards/VCU/main.c", "")
        write(self.root / "boards/VCU/BUILD.bazel", "")

    def check(self, *args, stdin="", cwd=None, **extra_env):
        env = {"PATH": self.path, "FAKE_ROOT": str(self.root), "TMPDIR": str(self.tmpdir), **extra_env}
        return subprocess.run(
            [shutil.which("bash"), str(SCRIPT), *args],
            cwd=cwd or self.root,
            input=stdin,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def hook(self):
        return self.check(
            "--hook", stdin=json.dumps({"session_id": "s-1", "stop_hook_active": False}), FAKE_ORIGIN="1"
        )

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
        self.assertEqual(self.check("--pre-push", FAKE_ORIGIN="1").returncode, 1)
        # a.py is outside boards/, so nothing in scope changed.
        result = self.check("--pre-push", "boards", FAKE_ORIGIN="1")
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_a_path_limits_the_bazel_targets(self):
        result = self.check("boards/VCU/main.c")
        self.assertIn("--test_output=errors //boards/VCU/...", self.calls_text())
        self.assertIn("No BuildBuddy key", result.stdout)

    def test_a_path_outside_bazel_runs_no_bazel_test(self):
        (self.root / "simulation").mkdir()
        self.check("--all", "simulation", FAKE_ORIGIN="1")
        self.assertNotIn("bazel test", self.calls_text())

    def test_a_root_file_path_runs_no_bazel_test(self):
        (self.root / "README.md").write_text("x\n")
        self.check("--all", "README.md", FAKE_ORIGIN="1")
        self.assertNotIn("bazel test", self.calls_text())

    def test_a_root_path_beside_another_path_checks_the_whole_repo(self):
        self.check("--all", ".", "boards", FAKE_ORIGIN="1")
        self.assertIn("--test_output=errors //...", self.calls_text())

    def test_a_folder_inside_a_package_tests_that_package(self):
        write(self.root / "boards/VCU/Src/app.c", "")
        self.check("--all", "boards/VCU/Src", FAKE_ORIGIN="1")
        self.assertIn("--test_output=errors //boards/VCU/...", self.calls_text())

    def test_a_package_sibling_does_not_pull_in_the_parent(self):
        write(self.root / "boards/Other/src/a.c", "")
        self.check("--all", "boards/Other/src", FAKE_ORIGIN="1")
        self.assertNotIn("bazel test", self.calls_text())

    def test_a_folder_in_no_package_runs_no_bazel_test(self):
        write(self.root / "notes/a.txt", "")
        self.check("--all", "notes", FAKE_ORIGIN="1")
        self.assertNotIn("bazel test", self.calls_text())

    def test_no_test_targets_is_not_a_failure(self):
        write(self.bin_dir / "bazel", f'#!/bin/sh\necho "bazel $*" >> {self.calls}\ncase "$1" in test) exit 4;; esac\n', executable=True)
        result = self.check("--all", "boards/VCU", FAKE_ORIGIN="1")
        self.assertIn("PASS  bazel test //boards/VCU/...", result.stdout)

    def test_no_path_tests_every_bazel_target(self):
        self.change(bad=False)
        self.check()
        self.assertIn("--test_output=errors //...", self.calls_text())

    def test_a_relative_path_resolves_from_the_current_folder(self):
        result = self.check("..", cwd=self.root / "boards/VCU", FAKE_ORIGIN="1")
        self.assertIn("in boards.", result.stdout)
        self.assertIn("--test_output=errors //boards/...", self.calls_text())

    def test_dot_at_the_root_is_the_whole_repo(self):
        self.change(bad=False)
        result = self.check(".", FAKE_ORIGIN="1")
        self.assertIn("Checking 1 changed file(s)", result.stdout)
        self.assertIn("--test_output=errors //...", self.calls_text())

    def test_a_path_outside_the_repo_exits_2(self):
        self.assertEqual(self.check("..").returncode, 2)

    def test_rev_checks_the_pushed_commit(self):
        self.change(bad=False)
        self.check("--pre-push", "--rev", "c0ffee", FAKE_ORIGIN="1")
        self.assertEqual((self.root / "../diff-bases").read_text(), "base0123456789\n")

    def test_rev_refuses_uncommitted_edits_in_pushed_files(self):
        self.change(bad=False)
        result = self.check("--pre-push", "--rev", "c0ffee", FAKE_ORIGIN="1", FAKE_DIRTY="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("uncommitted edits", result.stderr)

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
        self.assertIn("last blocked stop", second.stderr)
        self.assertEqual(third.returncode, 0)
        self.assertIn("no switched-off tests", json.loads(third.stdout)["systemMessage"])

    def test_hook_stays_quiet_after_it_gives_up(self):
        self.change(bad=True)
        results = [self.hook() for _ in range(5)]
        self.assertEqual([r.returncode for r in results], [2, 2, 0, 0, 0])
        self.assertEqual((results[3].stdout, results[4].stdout), ("", ""))

    def add_uv(self):
        write(self.bin_dir / "uv", f'#!/bin/sh\necho "uv $*" >> {self.calls}\n', executable=True)

    def calls_text(self):
        return self.calls.read_text() if self.calls.exists() else ""

    def test_shallow_clone_diffs_against_origin_main(self):
        self.change(bad=False)
        self.check("--fast", FAKE_ORIGIN="1", FAKE_MERGE_BASE="0")
        self.assertEqual((self.root / "../diff-bases").read_text(), "origin/main\n")

    def test_no_origin_main_checks_every_file_and_warns(self):
        self.change(bad=False)
        self.assertIn("WARN  No origin/main", self.check("--fast").stdout)
        self.assertEqual((self.root / "../diff-bases").read_text(), "emptytree\n")

    def test_a_broken_area_map_fails(self):
        self.change(bad=False)
        self.add_uv()
        write(self.root / "tools/ci/changes.py", 'raise SystemExit("boom")\n')
        result = self.check(FAKE_ORIGIN="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL  area map", result.stdout)

    def test_no_change_runs_no_area_tests(self):
        result = self.check(FAKE_ORIGIN="1")
        self.assertIn("Nothing changed since origin/main", result.stdout)
        self.assertEqual(self.calls_text(), "")

    def test_no_key_builds_locally(self):
        self.change(bad=False)
        self.check(FAKE_ORIGIN="1")
        self.assertIn("bazel test --config=local --test_output=errors //...", self.calls_text())

    def test_a_key_builds_remotely(self):
        self.change(bad=False)
        self.add_uv()
        write(self.root / ".bazelrc.user", "common --remote_header=x-buildbuddy-api-key=k\n")
        result = self.check(FAKE_ORIGIN="1")
        self.assertIn("bazel test --test_output=errors //...", self.calls_text())
        self.assertNotIn("FAIL", result.stdout)

    def test_simulation_tests_run_with_docker_and_the_submodule(self):
        self.change(bad=False)
        self.add_uv()
        write(self.root / "simulation/bobsim/.git", "gitdir: x\n")
        result = self.check(FAKE_ORIGIN="1", FAKE_AREAS="sim=true")
        self.assertIn("make -C simulation test", self.calls_text())
        self.assertIn("All checks passed.", result.stdout)

    def test_a_skipped_area_is_not_all_passed(self):
        self.change(bad=False)
        self.add_uv()
        result = self.check(FAKE_ORIGIN="1", FAKE_AREAS="autonomy=true")
        self.assertIn("1 check(s) did not run", result.stdout)
        self.assertNotIn("All checks passed.", result.stdout)

    def test_a_script_that_hides_a_failure_fails_the_check(self):
        self.change(bad=False)
        write(self.root / "BAD_SHELL", "")
        result = self.check("--fast", FAKE_ORIGIN="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("BAD_SHELL hides a failure", result.stdout)

    def test_a_ruff_config_change_lints_every_file(self):
        self.add_uv()
        write(self.root / "a.py", "")
        for changed, whole_repo in (("a.py\n", False), ("ruff.toml\n", True), ("autonomy/ruff.toml\n", True)):
            with self.subTest(changed):
                self.calls.unlink(missing_ok=True)
                write(self.root / "changed", changed)
                self.check("--fast", FAKE_ORIGIN="1")
                self.assertEqual("uv run --group lint ruff check\n" in self.calls_text(), whole_repo)

    def test_a_pass_resets_the_tries(self):
        self.change(bad=True)
        self.assertEqual(self.hook().returncode, 2)
        self.change(bad=False)
        self.assertEqual(self.hook().returncode, 0)
        self.change(bad=True)
        self.assertIn("Blocked stop 1 of 2", self.hook().stderr)


if __name__ == "__main__":
    unittest.main()
