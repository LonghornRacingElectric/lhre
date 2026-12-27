"""Tests for shell_stops_on_failure.sh, on a temp folder and a fake git that lists its files."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("shell_stops_on_failure.sh").resolve()
FAKE_GIT = r"""#!/bin/sh
case "$*" in
  "rev-parse --show-toplevel") pwd ;;
  *ls-files*)
    # Like git: new-* files are untracked, and a non-ASCII name is quoted by default.
    find . -type f | sed 's|^[.]/||' | while IFS= read -r f; do
      case "$f" in new-*) case "$*" in *--others*) ;; *) continue ;; esac ;; esac
      case "$f" in *é*) case "$*" in *core.quotePath=false*) ;; *) f='"quoted"' ;; esac ;; esac
      printf '%s\n' "$f"
    done ;;
  *) exit 99 ;;
esac
"""


class ShellStopsOnFailureTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "repo"
        self.root.mkdir()
        git = Path(tmp.name) / "bin/git"
        git.parent.mkdir()
        git.write_text(FAKE_GIT, encoding="utf-8")
        git.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{git.parent}:/usr/bin:/bin"}

    def lint(self, text, name="tool.sh"):
        """The exit code and stderr of the check when `name` holds `text`."""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        done = subprocess.run(
            [shutil.which("bash"), str(SCRIPT)], cwd=self.root, env=self.env, capture_output=True, text=True, check=False
        )
        return done.returncode, done.stderr

    def test_script_that_ignores_a_failed_copy_fails(self):
        for shebang in ("#!/usr/bin/env bash", "#!/bin/sh", "#!/bin/dash", "#!/usr/bin/env zsh"):
            code, err = self.lint(f"{shebang}\nset -u\ncp missing out/\necho copied\n")
            self.assertEqual(code, 1)
            self.assertIn("file=tool.sh::Add 'set -euo pipefail'", err)

    def test_script_with_no_extension_is_checked(self):
        self.assertEqual(self.lint("#!/bin/sh\ncp a b\n", "deploy/bridge")[0], 1)

    def test_untracked_script_is_checked(self):
        self.lint("#!/bin/sh\nset -e\n", "good.sh")
        self.assertEqual(self.lint("#!/bin/sh\ncp a b\n", "new-tool.sh")[0], 1)

    def test_script_with_a_non_ascii_name_is_checked(self):
        self.lint("#!/bin/sh\nset -e\n", "good.sh")
        self.assertEqual(self.lint("#!/bin/sh\ncp a b\n", "é.sh")[0], 1)

    def test_each_way_to_set_errexit_passes(self):
        for line in ("set -e", "set -euo pipefail", "set -u -e", "set -o errexit"):
            with self.subTest(line):
                self.assertEqual(self.lint(f"#!/usr/bin/env bash\n{line}\ncp a b\n"), (0, ""))

    def test_opt_out_needs_a_reason(self):
        self.assertEqual(self.lint("#!/bin/sh\n# no set -e: a menu\ncp a b\n")[0], 0)
        self.assertEqual(self.lint("#!/bin/sh\n# no set -e:\ncp a b\n")[0], 1)

    def test_tee_needs_pipefail(self):
        code, err = self.lint("#!/usr/bin/env bash\nset -e\nmake | tee log\n")
        self.assertEqual(code, 1)
        self.assertIn("hides the exit code", err)
        self.assertEqual(self.lint("#!/usr/bin/env bash\nset -eo pipefail\nmake | tee log\n")[0], 0)

    def test_sourced_file_and_dated_record_are_skipped(self):
        self.lint("#!/bin/sh\nset -e\n", "good.sh")
        self.assertEqual(self.lint("cp a b\n", "env.sh"), (0, ""))
        self.assertEqual(self.lint("#!/bin/sh\ncp a b\n", "autonomy/testing/2026-12-02-x/run.sh"), (0, ""))

    def test_no_script_found_is_an_error(self):
        code, err = self.lint("notes\n", "notes.txt")
        self.assertEqual(code, 1)
        self.assertIn("found no shell script", err)


if __name__ == "__main__":
    unittest.main()
