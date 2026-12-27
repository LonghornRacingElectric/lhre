"""Tests for the pre-push hook: it refuses a force push or a delete of main, and runs check.sh."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).with_name("pre-push")
INSTALL = Path(__file__).with_name("install.sh")
OLD, NEW, ZERO = "a" * 40, "b" * 40, "0" * 40


class PrePushTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "repo"
        bash = shutil.which("bash", path="/usr/bin:/bin") or shutil.which("bash")
        check = self.root / "tools/check/check.sh"
        check.parent.mkdir(parents=True)
        check.write_text('echo "check.sh $*"\nexit "${FAKE_CHECK:-0}"\n')
        bin_dir = Path(tmp.name) / "bin"
        bin_dir.mkdir()
        git = bin_dir / "git"
        git.write_text(
            f"#!{bash}\n"
            'case "$1" in\n'
            '  rev-parse) if [ "$2" = --show-toplevel ]; then echo "$FAKE_ROOT"; else echo "$FAKE_HEAD"; fi ;;\n'
            '  merge-base) exit "${FAKE_ANCESTOR:-0}" ;;\n'
            '  config) [ "${FAKE_NOHOOKS:-0}" = 1 ] && echo true ;;\n'
            "  *) exit 99 ;;\n"
            "esac\n"
        )
        git.chmod(0o755)
        os.symlink(bash, bin_dir / "bash")
        self.bash = bash
        self.path = str(bin_dir)

    def push(self, *refs, ancestor=0, check=0, head=NEW, nohooks=0):
        lines = "".join(f"{local} {lsha} {remote} {rsha}\n" for local, lsha, remote, rsha in refs)
        env = {
            "PATH": self.path,
            "FAKE_ROOT": str(self.root),
            "FAKE_ANCESTOR": str(ancestor),
            "FAKE_CHECK": str(check),
            "FAKE_HEAD": head,
            "FAKE_NOHOOKS": str(nohooks),
        }
        return subprocess.run(
            [self.bash, str(HOOK), "scratch", "url"],
            input=lines,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def test_branch_push_runs_the_fast_check(self):
        result = self.push(("refs/heads/x", NEW, "refs/heads/arjun/x", OLD), ancestor=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"check.sh --pre-push --rev {NEW}", result.stdout)

    def test_a_branch_that_is_not_checked_out_is_not_linted(self):
        result = self.push(("refs/heads/x", NEW, "refs/heads/arjun/x", OLD), head=OLD, check=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("not checked out", result.stderr)
        self.assertNotIn("check.sh", result.stdout)

    def test_a_tag_or_a_branch_delete_is_not_linted(self):
        result = self.push(
            ("refs/tags/v1", NEW, "refs/tags/v1", ZERO),
            ("(delete)", ZERO, "refs/heads/arjun/old", OLD),
            check=1,
        )
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_check_failure_blocks_the_push(self):
        result = self.push(("refs/heads/x", NEW, "refs/heads/arjun/x", OLD), check=1)
        self.assertEqual(result.returncode, 1)

    def test_fast_forward_of_main_passes(self):
        result = self.push(("refs/heads/main", NEW, "refs/heads/main", OLD), ancestor=0)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_force_push_of_main_is_refused(self):
        result = self.push(("refs/heads/x", NEW, "refs/heads/main", OLD), ancestor=1)
        self.assertEqual(result.returncode, 1)
        self.assertIn("does not contain scratch's main", result.stderr)
        self.assertNotIn("check.sh", result.stdout)

    def test_delete_of_main_is_refused(self):
        result = self.push(("(delete)", ZERO, "refs/heads/main", OLD))
        self.assertEqual(result.returncode, 1)
        self.assertIn("delete main on scratch", result.stderr)

    def test_no_hooks_opts_out(self):
        result = self.push(("refs/heads/x", NEW, "refs/heads/main", OLD), ancestor=1, nohooks=1)
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_new_main_on_an_empty_remote_passes(self):
        result = self.push(("refs/heads/main", NEW, "refs/heads/main", ZERO), ancestor=1)
        self.assertEqual(result.returncode, 0, result.stderr)


class InstallTest(unittest.TestCase):
    def test_a_config_that_git_cannot_write_is_not_reported_as_installed(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as tmp:
            git = Path(tmp) / "git"
            git.write_text(
                '#!/bin/sh\ncase "$*" in\n'
                f'  "rev-parse --show-toplevel") echo "{tmp}" ;;\n'
                f'  "rev-parse --git-path hooks") echo "{tmp}/hooks" ;;\n'
                '  "config --local core.hooksPath tools/githooks") exit "$FAKE_WRITE" ;;\n'
                "  *) exit 1 ;;\nesac\n"
            )
            git.chmod(0o755)
            for write_code, said in ((0, True), (4, False)):
                done = subprocess.run(
                    [shutil.which("bash"), str(INSTALL)],
                    env={"PATH": f"{tmp}:/usr/bin:/bin", "FAKE_WRITE": str(write_code)},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(done.returncode, write_code, done.stderr)
                self.assertEqual("Git hooks installed" in done.stdout, said)


if __name__ == "__main__":
    unittest.main()
