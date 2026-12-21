"""Tests for the pre-push hook: it refuses a force push or a delete of main, and runs check.sh."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).with_name("pre-push")
OLD, NEW, ZERO = "a" * 40, "b" * 40, "0" * 40


class PrePushTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "repo"
        bash = shutil.which("bash", path="/usr/bin:/bin") or shutil.which("bash")
        check = self.root / "tools/check/check.sh"
        check.parent.mkdir(parents=True)
        check.write_text('echo "check.sh $1"\nexit "${FAKE_CHECK:-0}"\n')
        bin_dir = Path(tmp.name) / "bin"
        bin_dir.mkdir()
        git = bin_dir / "git"
        git.write_text(
            f"#!{bash}\n"
            'case "$1" in\n'
            '  rev-parse) echo "$FAKE_ROOT" ;;\n'
            '  merge-base) exit "${FAKE_ANCESTOR:-0}" ;;\n'
            "  *) exit 99 ;;\n"
            "esac\n"
        )
        git.chmod(0o755)
        os.symlink(bash, bin_dir / "bash")
        self.bash = bash
        self.path = str(bin_dir)

    def push(self, *refs, ancestor=0, check=0):
        lines = "".join(f"{local} {lsha} {remote} {rsha}\n" for local, lsha, remote, rsha in refs)
        env = {
            "PATH": self.path,
            "FAKE_ROOT": str(self.root),
            "FAKE_ANCESTOR": str(ancestor),
            "FAKE_CHECK": str(check),
        }
        return subprocess.run(
            [self.bash, str(HOOK), "origin", "url"],
            input=lines,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def test_branch_push_runs_the_fast_check(self):
        result = self.push(("refs/heads/x", NEW, "refs/heads/arjun/x", OLD), ancestor=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("check.sh --pre-push", result.stdout)

    def test_check_failure_blocks_the_push(self):
        result = self.push(("refs/heads/x", NEW, "refs/heads/arjun/x", OLD), check=1)
        self.assertEqual(result.returncode, 1)

    def test_fast_forward_of_main_passes(self):
        result = self.push(("refs/heads/main", NEW, "refs/heads/main", OLD), ancestor=0)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_force_push_of_main_is_refused(self):
        result = self.push(("refs/heads/x", NEW, "refs/heads/main", OLD), ancestor=1)
        self.assertEqual(result.returncode, 1)
        self.assertIn("force-push main", result.stderr)
        self.assertNotIn("check.sh", result.stdout)

    def test_delete_of_main_is_refused(self):
        result = self.push(("(delete)", ZERO, "refs/heads/main", OLD))
        self.assertEqual(result.returncode, 1)
        self.assertIn("delete main", result.stderr)

    def test_new_main_on_an_empty_remote_passes(self):
        result = self.push(("refs/heads/main", NEW, "refs/heads/main", ZERO), ancestor=1)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
