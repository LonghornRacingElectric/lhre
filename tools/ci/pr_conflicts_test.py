"""Pins when the merge-conflict label goes on a PR and when it comes off."""

import contextlib
import io
import json
import re
import unittest
from unittest import mock

from tools.ci import pr_conflicts


def pr(mergeable, labeled=False, state="OPEN", number=7):
    labels = [{"name": "telemetry"}] + [{"name": pr_conflicts.LABEL}] * labeled
    return {"number": number, "state": state, "mergeable": mergeable, "labels": labels}


class FakeGh:
    """Answers each read with the next list of PRs, and records the writes."""

    def __init__(self, *reads):
        self.reads = list(reads)
        self.asked = []
        self.writes = []

    def __call__(self, *args, missing_ok=False):
        if args[0] == "pr":
            self.asked.append(args[1:3])
            prs = self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]
            return json.dumps(prs[0] if args[1] == "view" else prs)
        path = next(a for a in args if a.startswith("repos/"))
        self.writes.append(("DELETE" if "DELETE" in args else "POST", path.removeprefix("repos/o/r/issues/")))
        return ""


def run(*reads, number=""):
    gh, waits = FakeGh(*reads), []
    with contextlib.redirect_stdout(io.StringIO()):
        pr_conflicts.main("o/r", number, run=gh, sleep=waits.append)
    return gh, waits


REMOVED = [("DELETE", "7/labels/merge-conflict")]


class PrConflictsTest(unittest.TestCase):
    def test_a_new_conflict_gets_the_label_and_one_comment(self):
        gh, _ = run([pr("CONFLICTING")])
        self.assertEqual(gh.writes, [("POST", "7/labels"), ("POST", "7/comments")])

    def test_a_known_conflict_gets_no_second_comment(self):
        self.assertEqual(run([pr("CONFLICTING", labeled=True)])[0].writes, [])

    def test_the_label_comes_off_when_the_conflict_is_gone(self):
        self.assertEqual(run([pr("MERGEABLE", labeled=True)])[0].writes, REMOVED)

    def test_the_label_comes_off_a_merged_pr(self):
        # GitHub never computes mergeability for a merged PR, so do not wait.
        gh, waits = run([pr("UNKNOWN", labeled=True, state="MERGED")], number="7")
        self.assertEqual(gh.writes, REMOVED)
        self.assertEqual(waits, [])

    def test_a_clean_pr_is_left_alone(self):
        self.assertEqual(run([pr("MERGEABLE")])[0].writes, [])

    def test_waits_until_github_has_an_answer(self):
        gh, waits = run([pr("UNKNOWN", labeled=True)], [pr("MERGEABLE", labeled=True)])
        self.assertEqual(gh.writes, REMOVED)
        self.assertEqual(waits, [pr_conflicts.WAIT_S])

    def test_no_answer_changes_nothing_and_does_not_block_other_prs(self):
        gh, waits = run([pr("UNKNOWN", labeled=True, number=8), pr("MERGEABLE", labeled=True)])
        self.assertEqual(gh.writes, REMOVED)
        self.assertEqual(len(waits), pr_conflicts.ATTEMPTS - 1)

    def test_a_pr_number_reads_only_that_pr(self):
        self.assertEqual(run([pr("MERGEABLE")], number="7")[0].asked, [("view", "7")])
        self.assertEqual(run([pr("MERGEABLE")])[0].asked, [("list", "--state")])


class GhTest(unittest.TestCase):
    """The whole step, with a stand-in for the `gh` program."""

    def step(self, *answers):
        """`answers`: (exit code, stdout, stderr) of each call."""
        results = [mock.Mock(returncode=code, stdout=out, stderr=err) for code, out, err in answers]
        with (
            mock.patch.object(pr_conflicts.subprocess, "run", side_effect=results),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            pr_conflicts.main("o/r")

    def test_an_error_from_github_fails_the_job_and_says_why(self):
        for error in ("HTTP 403: rate limit", "gh: Not Found (HTTP 404)"):
            with self.subTest(error), self.assertRaisesRegex(SystemExit, re.escape(error)):
                self.step((1, "", f"{error}\n"))

    def test_a_label_that_another_run_took_off_first_is_fine(self):
        resolved = (0, json.dumps([pr("MERGEABLE", labeled=True)]), "")
        self.step(resolved, (1, "", "gh: Not Found (HTTP 404)"))
        with self.assertRaisesRegex(SystemExit, "HTTP 500"):
            self.step(resolved, (1, "", "HTTP 500"))


if __name__ == "__main__":
    unittest.main()
