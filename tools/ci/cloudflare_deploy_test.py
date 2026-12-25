"""Pins which checks become a deployment, and on which commit."""

import contextlib
import io
import unittest

from tools.ci import cloudflare_deploy

BUILT = "c32a65f19e0a3597aedb26ba6c3236960ac3b9d3"
REPO = "LonghornRacingElectric/lhre"
LOG = "https://dash.cloudflare.com/example/builds/1"


def event(app="cloudflare-workers-and-pages", branch="main", **check):
    return {
        "action": "completed",
        "check_run": {
            "name": "Workers Builds: lhr-autonomous",
            "conclusion": "success",
            "head_sha": BUILT,
            "details_url": LOG,
            "app": {"slug": app},
            "check_suite": {"head_branch": branch},
            **check,
        },
    }


class DeploymentTest(unittest.TestCase):
    def test_records_the_commit_that_cloudflare_built(self):
        body, status = cloudflare_deploy.deployment(event())
        self.assertEqual(body["ref"], BUILT)
        self.assertEqual(body["environment"], "autonomous-website")
        self.assertEqual(status["environment_url"], "https://autonomous.lhre.org")
        self.assertEqual(status["log_url"], LOG)

    def test_github_does_not_merge_main_or_wait_for_checks(self):
        body, _ = cloudflare_deploy.deployment(event())
        self.assertIs(body["auto_merge"], False)
        self.assertEqual(body["required_contexts"], [])

    def test_a_queue_commit_counts_as_main(self):
        branch = "gh-readonly-queue/main/pr-643-7ace07652f82e31f82db685149961a70bcfd64ae"
        self.assertIsNotNone(cloudflare_deploy.deployment(event(branch=branch)))

    def test_a_failed_build_is_a_failed_deployment(self):
        _, status = cloudflare_deploy.deployment(event(conclusion="failure"))
        self.assertEqual(status["state"], "failure")

    def test_ignores_every_other_check(self):
        for other in (
            event(app="coderabbitai"),
            event(name="Workers Builds: some-other-worker"),
            event(branch="gray/website"),
            event(branch="main-copy"),
            event(branch="gh-readonly-queue/vms/pr-1-abc"),
            event(branch=None),
            event(conclusion="cancelled"),
            event(conclusion="skipped"),
            event(conclusion=None),
            {},
        ):
            with self.subTest(other=other):
                self.assertIsNone(cloudflare_deploy.deployment(other))


class MainTest(unittest.TestCase):
    def run_main(self, payload):
        calls = []

        def api(path, body):
            calls.append((path, body))
            return {"id": 42}

        with contextlib.redirect_stdout(io.StringIO()):
            cloudflare_deploy.main(payload, REPO, api)
        return calls

    def test_creates_the_deployment_then_its_status(self):
        calls = self.run_main(event(conclusion="failure"))
        self.assertEqual(
            [path for path, _ in calls],
            [f"repos/{REPO}/deployments", f"repos/{REPO}/deployments/42/statuses"],
        )
        self.assertEqual(calls[1][1]["state"], "failure")

    def test_calls_nothing_for_another_check(self):
        self.assertEqual(self.run_main(event(app="coderabbitai")), [])


if __name__ == "__main__":
    unittest.main()
