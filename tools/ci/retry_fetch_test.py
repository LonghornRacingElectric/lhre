"""Tests for retry_fetch.sh: it runs a command again only after a fetch error."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("retry_fetch.sh")
FETCH_ERROR = "ERROR: An error occurred during the fetch of repository 'go_deps+x'"


class RetryFetchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR"))
        self.addCleanup(tmp.cleanup)
        self.count = Path(tmp.name) / "count"
        self.count.write_text("0")

    def run_fake(self, outputs):
        """Runs a fake command. Call n prints outputs[n][0] and exits outputs[n][1]."""
        cases = "\n".join(
            f"  {n}) echo {text!r}; exit {code} ;;" for n, (text, code) in enumerate(outputs)
        )
        fake = f'n=$(cat "$1"); echo $((n + 1)) > "$1"\ncase $n in\n{cases}\nesac\nexit 99\n'
        env = dict(os.environ, RETRY_FETCH_DELAY="0")
        result = subprocess.run(
            ["bash", str(SCRIPT), "bash", "-c", fake, "fake", str(self.count)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        return result, int(self.count.read_text())

    def test_success_runs_once(self):
        result, calls = self.run_fake([("ok", 0)])
        self.assertEqual((result.returncode, calls), (0, 1))
        self.assertNotIn("::warning::", result.stdout)

    def test_fetch_error_then_success_passes(self):
        result, calls = self.run_fake([(FETCH_ERROR, 1), ("ok", 0)])
        self.assertEqual((result.returncode, calls), (0, 2))
        self.assertIn("::warning::", result.stdout)

    def test_fetch_error_twice_fails_after_two_runs(self):
        result, calls = self.run_fake([(FETCH_ERROR, 1), (FETCH_ERROR, 1)])
        self.assertEqual((result.returncode, calls), (1, 2))

    def test_other_failure_is_not_run_again(self):
        result, calls = self.run_fake([("FAIL: //lib:some_test", 3), ("ok", 0)])
        self.assertEqual((result.returncode, calls), (3, 1))
        self.assertNotIn("::warning::", result.stdout)

    def test_second_run_keeps_its_own_exit_status(self):
        result, calls = self.run_fake([(FETCH_ERROR, 1), ("FAIL: //lib:some_test", 3)])
        self.assertEqual((result.returncode, calls), (3, 2))

    def test_other_fetch_messages_are_retried(self):
        for text in (
            "go_deps+x: fetch_repo: Get https://proxy.golang.org/x: TLS handshake timeout",
            "Error downloading [https://example.invalid/a.tar.gz] to /tmp/a",
        ):
            with self.subTest(text):
                self.count.write_text("0")
                result, calls = self.run_fake([(text, 1), ("ok", 0)])
                self.assertEqual((result.returncode, calls), (0, 2))

    def test_output_is_passed_through(self):
        result, _ = self.run_fake([("hello from the command", 0)])
        self.assertIn("hello from the command", result.stdout)

    def test_no_command_is_a_usage_error(self):
        result = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage", result.stderr)


if __name__ == "__main__":
    unittest.main()
