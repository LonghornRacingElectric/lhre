"""Tests for run_tests.py: a flake passes and is reported, a real failure still fails."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.ci import run_tests

SCRIPT = run_tests.__file__

# From real runs of colcon test --retest-until-pass 1 and bazel test
# --flaky_test_attempts=2, less the lines between.
COLCON = """\
--- output: lhr_safety
2/3 Test #2: test_latch ............................***Failed    0.00 sec
The following tests FAILED:
\t  2 - test_latch (Failed)
\t  3 - pytest (Timeout)
Errors while running CTest
1/2 Test #2: test_latch ............................   Passed    0.00 sec
The following tests FAILED:
\t  3 - pytest (Timeout)
Errors while running CTest
---
--- stderr: lhr_safety
Errors while running CTest
---
--- output: lhr_control
The following tests FAILED:
\t  9 - pytest (Failed)
Errors while running CTest
100% tests passed, 0 tests failed out of 1
---
--- output: lhr_gazebo
RERUN test/test_launch.py::test_car[a - b]
RERUN test/test_launch.py::test_pose
FAILED test/test_launch.py::test_pose - AssertionError: assert 0
---
"""


class RunTestsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR"))
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def call(self, statuses, *options):
        """Runs a command that exits with each status in turn. Returns the
        result, how many times the command ran, and the summary page."""
        count = self.tmp / "count"
        count.write_text("0")
        page = self.tmp / "summary.md"
        fake = (
            "import pathlib, sys\n"
            "count = pathlib.Path(sys.argv[1])\n"
            "n = int(count.read_text())\n"
            "count.write_text(str(n + 1))\n"
            "print('output of try', n + 1)\n"
            "sys.exit(int(sys.argv[2 + n]))\n"
        )
        command = [sys.executable, "-c", fake, str(count), *map(str, statuses)]
        result = subprocess.run(
            [sys.executable, SCRIPT, *options, *command],
            capture_output=True,
            text=True,
            env={**os.environ, "GITHUB_STEP_SUMMARY": str(page)},
            check=False,
        )
        return result, int(count.read_text()), page.read_text() if page.exists() else ""

    def test_a_flake_passes_and_is_reported_with_its_first_output(self):
        result, runs, page = self.call([1, 0], "--retry")
        self.assertEqual((result.returncode, runs), (0, 2))
        self.assertIn("::warning title=Flaky test::", result.stdout)
        self.assertIn("output of try 1", page)
        self.assertNotIn("output of try 2", page)

    def test_a_real_failure_fails_with_its_own_status(self):
        result, runs, page = self.call([1, 3], "--retry")
        self.assertEqual((result.returncode, runs, page), (3, 2, ""))
        self.assertNotIn("::warning", result.stdout)

    def test_a_pass_runs_once_and_reports_nothing(self):
        result, runs, page = self.call([0], "--retry")
        self.assertEqual((result.returncode, runs, page), (0, 1, ""))
        self.assertIn("output of try 1", result.stdout)

    def test_without_retry_a_failure_runs_once(self):
        result, runs, page = self.call([5, 0])
        self.assertEqual((result.returncode, runs, page), (5, 1, ""))

    def test_no_command_is_a_usage_error(self):
        for args in ([], ["--retry"], ["--rety", "true"]):
            with self.subTest(args):
                with self.assertRaises(SystemExit) as stop:
                    run_tests.main(args)
                self.assertEqual(stop.exception.code, 2)

    def test_a_strict_flake_fails_and_another_flake_passes(self):
        log = self.tmp / "colcon.log"
        log.write_text("--- output: lhr_safety\nRERUN test/test_stop.py::test_latch\n---\n")
        show = [sys.executable, "-c", f"print(open({str(log)!r}).read())"]
        for pattern, status in (("lhr_safety:|estop", 1), ("lhr_gazebo:", 0)):
            with self.subTest(pattern):
                result = subprocess.run(
                    [sys.executable, SCRIPT, "--strict", pattern, *show], capture_output=True, text=True, check=False
                )
                self.assertEqual(result.returncode, status)
                self.assertEqual("::error" in result.stdout, status == 1)
                self.assertIn("::warning title=Flaky test::lhr_safety: test/test_stop.py::test_latch", result.stdout)

    def test_colcon_flakes_are_the_tests_that_failed_only_once(self):
        # Two packages have a ctest test named pytest. One is a flake and the
        # other fails both tries.
        self.assertEqual(
            set(run_tests.test_flakes(COLCON.splitlines())),
            {"lhr_safety: test_latch", "lhr_control: pytest", "lhr_gazebo: test/test_launch.py::test_car[a - b]"},
        )

    def test_a_plain_pytest_run_reports_its_reruns(self):
        # The simulation tests, which run with no colcon.
        lines = [
            "RERUN tests/test_car.py::test_a",
            "RERUN tests/test_car.py::test_b",
            "FAILED tests/test_car.py::test_b - AssertionError",
        ]
        self.assertEqual(set(run_tests.test_flakes(lines)), {"tests/test_car.py::test_a"})

    def test_bazel_flakes_have_the_log_of_the_failed_try(self):
        log = self.tmp / "attempt_1.log"
        log.write_text("the race\n")
        lines = [
            "//tools:bad_test                FAILED in 2 out of 2 in 0.1s",
            "  /x/test_attempts/attempt_1.log",
            "//apps/telemetry:flake_test     FLAKY, failed in 1 out of 2 in 0.1s",
            "  Stats over 2 runs: max = 0.1s, min = 0.1s, avg = 0.1s, dev = 0.0s",
            f"  {log}",
            "//tools:good_test               PASSED in 0.1s",
        ]
        self.assertEqual(run_tests.bazel_flakes(lines), {"//apps/telemetry:flake_test": ["the race"]})

    def test_a_missing_log_does_not_hide_the_flake(self):
        lines = ["//a:b   FLAKY, failed in 1 out of 2 in 0.1s", f"  {self.tmp / 'gone.log'}"]
        (log,) = run_tests.bazel_flakes(lines).values()
        self.assertIn("Cannot read the log", log[0])


if __name__ == "__main__":
    unittest.main()
