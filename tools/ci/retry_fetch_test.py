"""Tests for retry_fetch.sh: it runs a command again only after a fetch error."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("retry_fetch.sh")
# Bazel's lines from a failed fetch, as in the run that took #512 out of the
# merge queue.
FETCH_ERROR = (
    "ERROR: /home/runner/.cache/bazel/external/gazelle+/internal/go_repository.bzl:298:13: "
    "An error occurred during the fetch of repository 'gazelle++go_deps+x':"
)
NO_SUCH_PACKAGE = (
    "ERROR: no such package '@@gazelle++go_deps+x//': gazelle++go_deps+x: fetch_repo: "
    'x@v1.0.0: Get "https://proxy.golang.org/x/@v/v1.0.0.info": net/http: TLS handshake timeout'
)

# Bazelisk's line from the run that took #796 out of the merge queue.
NO_BAZEL = (
    "2027/01/02 00:47:28 could not download Bazel: failed to download bazel: failed to download bazel: "
    "could not copy from https://releases.bazel.build/9.2.0/release/bazel-9.2.0-linux-x86_64 to /tmp/download1: "
    "stream error: stream ID 1; INTERNAL_ERROR; received from peer"
)


class RetryFetchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR"))
        self.addCleanup(tmp.cleanup)
        self.count = Path(tmp.name) / "count"
        self.count.write_text("0")

    def run_fake(self, outputs):
        """Runs a fake command. Call n prints outputs[n][0] and exits outputs[n][1]."""
        for n, (text, _) in enumerate(outputs):
            self.count.with_name(f"out{n}").write_text(text + "\n")
        cases = "\n".join(f"  {n}) exit {code} ;;" for n, (_, code) in enumerate(outputs))
        fake = (
            'n=$(cat "$1"); echo $((n + 1)) > "$1"\n'
            'cat "$(dirname "$1")/out$n" 2>/dev/null\n'
            f"case $n in\n{cases}\nesac\nexit 99\n"
        )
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
            NO_SUCH_PACKAGE,
            NO_BAZEL,
            "ERROR: An error occurred during the fetch of repository 'x':\n"
            "Error downloading [https://example.invalid/a.tar.gz] to /tmp/a",
            "ERROR: java.io.IOException: Error downloading [https://example.invalid/a.tar.gz] to /tmp/a",
            "\x1b[31m\x1b[1mERROR: \x1b[0m" + FETCH_ERROR.removeprefix("ERROR: "),
        ):
            with self.subTest(text):
                self.count.write_text("0")
                result, calls = self.run_fake([(text, 1), ("ok", 0)])
                self.assertEqual((result.returncode, calls), (0, 2))

    def test_fetch_words_outside_an_error_line_are_not_retried(self):
        # A failed test step must not run again because its log holds a
        # download that Bazel retried, or a test that prints the same words.
        for text in (
            "WARNING: Download from https://example.invalid/a.tar.gz failed: "
            "Error downloading [https://example.invalid/a.tar.gz] to /tmp/a\n"
            "FAIL: //lib:some_test",
            "go_deps+x: fetch_repo: Get https://proxy.golang.org/x: TLS handshake timeout\n"
            "FAIL: //lib:some_test",
            "AssertionError: could not download Bazel: x\nFAIL: //lib:some_test",
            "  An error occurred during the fetch of repository 'x'\nFAIL: //lib:some_test",
        ):
            with self.subTest(text):
                self.count.write_text("0")
                result, calls = self.run_fake([(text, 3), ("ok", 0)])
                self.assertEqual((result.returncode, calls), (3, 1))
                self.assertNotIn("::warning::", result.stdout)

    def test_output_is_passed_through(self):
        result, _ = self.run_fake([("hello from the command", 0)])
        self.assertIn("hello from the command", result.stdout)

    def test_no_command_is_a_usage_error(self):
        result = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage", result.stderr)


if __name__ == "__main__":
    unittest.main()
