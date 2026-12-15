"""Pins when a queue run may reuse a PR run. A wrong match puts code on
main that no run checked, so each refusal here is deliberate."""

import io
import os
import subprocess
import tempfile
import unittest

from tools.ci import tested_tree

TREE = "a" * 40
REPO = "LonghornRacingElectric/lhre"
REPO_ID = 1295956785


def pr_run(**changes):
    run = {
        "id": 7,
        "event": "pull_request",
        "path": ".github/workflows/ci.yml",
        "status": "completed",
        "conclusion": "success",
        "head_repository": {"id": REPO_ID},
        "actor": {"login": "raorjun"},
        "html_url": "https://github.com/LonghornRacingElectric/lhre/actions/runs/7",
    }
    run.update(changes)
    return run


def artifact(run_id=7, name="tested-tree-" + TREE, head_repository_id=REPO_ID):
    return {"name": name, "workflow_run": {"id": run_id, "head_repository_id": head_repository_id}}


class FakeApi:
    def __init__(self, artifacts, runs):
        self.artifacts = artifacts
        self.runs = {r["id"]: r for r in runs}
        self.paths = []

    def __call__(self, path):
        self.paths.append(path)
        if "/actions/artifacts?" in path:
            return {"artifacts": self.artifacts}
        return self.runs[int(path.rsplit("/", 1)[1])]


def find(artifacts, runs, tree=TREE):
    return tested_tree.passed_run(tree, REPO, REPO_ID, FakeApi(artifacts, runs))


class PassedRunTest(unittest.TestCase):
    def test_passed_pr_run_of_the_same_tree_counts(self):
        self.assertEqual(find([artifact()], [pr_run()])["id"], 7)

    def test_asks_for_the_artifact_of_this_tree(self):
        api = FakeApi([], [])
        tested_tree.passed_run(TREE, REPO, REPO_ID, api)
        self.assertEqual(api.paths, [f"repos/{REPO}/actions/artifacts?name=tested-tree-{TREE}&per_page=100"])

    def test_no_artifact_means_no_run(self):
        self.assertIsNone(find([], []))

    def test_failed_cancelled_or_running_runs_do_not_count(self):
        for change in ({"conclusion": "failure"}, {"conclusion": "cancelled"}, {"status": "in_progress", "conclusion": None}):
            with self.subTest(change=change):
                self.assertIsNone(find([artifact()], [pr_run(**change)]))

    def test_only_pull_request_runs_of_ci_yml_count(self):
        for change in ({"event": "push"}, {"event": "merge_group"}, {"path": ".github/workflows/docs.yml"}):
            with self.subTest(change=change):
                self.assertIsNone(find([artifact()], [pr_run(**change)]))

    def test_fork_runs_do_not_count(self):
        # A fork's PR run has no secrets, so it skipped the telemetry
        # integration tests that the queue run would run.
        self.assertIsNone(find([artifact(head_repository_id=1)], [pr_run(head_repository={"id": 1})]))
        self.assertIsNone(find([artifact()], [pr_run(head_repository={"id": 1})]))
        self.assertIsNone(find([artifact()], [pr_run(head_repository=None)]))

    def test_dependabot_runs_do_not_count(self):
        self.assertIsNone(find([artifact()], [pr_run(actor={"login": "dependabot[bot]"})]))

    def test_another_tree_name_does_not_count(self):
        # The API matches names exactly, but the script checks again.
        self.assertIsNone(find([artifact(name="tested-tree-" + "b" * 40)], [pr_run()]))

    def test_a_later_artifact_can_prove_it(self):
        runs = [pr_run(id=7, conclusion="failure"), pr_run(id=8)]
        self.assertEqual(find([artifact(7), artifact(8)], runs)["id"], 8)

    def test_a_malformed_tree_asks_nothing(self):
        for tree in ("", "HEAD", "a" * 39, "A" * 40, TREE + "&name=x"):
            with self.subTest(tree=tree):
                api = FakeApi([artifact()], [pr_run()])
                self.assertIsNone(tested_tree.passed_run(tree, REPO, REPO_ID, api))
                self.assertEqual(api.paths, [])


class MainTest(unittest.TestCase):
    def run_main(self, api, **env):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "output")
            environ = {"TREE": TREE, "GITHUB_REPOSITORY": REPO, "REPO_ID": str(REPO_ID), "GITHUB_OUTPUT": output}
            environ.update(env)
            log = io.StringIO()
            tested_tree.main(environ, api, log)
            with open(output, encoding="utf-8") as f:
                return f.read().splitlines(), log.getvalue()

    def test_writes_true_and_the_run(self):
        lines, log = self.run_main(FakeApi([artifact()], [pr_run()]))
        self.assertEqual(lines, ["already_tested=true", "tested_run=" + pr_run()["html_url"]])
        self.assertIn("::notice::", log)

    def test_writes_false_without_a_run(self):
        lines, _ = self.run_main(FakeApi([], []))
        self.assertEqual(lines, ["already_tested=false"])

    def test_api_errors_write_false(self):
        def broken(path):
            raise subprocess.CalledProcessError(1, ["gh", "api", path])

        for api in (broken, lambda path: (_ for _ in ()).throw(ValueError("bad json"))):
            with self.subTest(api=api):
                lines, log = self.run_main(api)
                self.assertEqual(lines, ["already_tested=false"])
                self.assertIn("::warning::", log)

    def test_missing_repo_id_writes_false(self):
        lines, _ = self.run_main(FakeApi([artifact()], [pr_run()]), REPO_ID="")
        self.assertEqual(lines, ["already_tested=false"])


if __name__ == "__main__":
    unittest.main()
