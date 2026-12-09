"""Pins how the autonomy job is routed to hil, that the sanitizer jobs stay
off it, and how hil's runner is fenced. A wrong condition here runs an
unreviewed fork's code on hil, or quietly sends every job back to GitHub's
slower runner, so each check is deliberate."""

import contextlib
import io
import json
import os
import re
import tempfile
import unittest
import urllib.error

from runfiles import Runfiles

from tools.ci.hil import hil_mode, route

_RUNFILES = Runfiles.Create()


def read(path):
    """A file from the repo, by its path from the root."""
    with open(_RUNFILES.Rlocation("_main/" + path), encoding="utf-8") as stream:
        return stream.read()


def job(name):
    """One job's block of ci.yml, as text (no YAML parser in this Bazel env)."""
    lines = read(".github/workflows/ci.yml").splitlines()
    start = lines.index(f"  {name}:")
    end = next(
        (i for i in range(start + 1, len(lines)) if re.match(r"  \S", lines[i])),
        len(lines),
    )
    return "\n".join(lines[start:end])


def value(block, key):
    """The value of the first `key:` line in a block."""
    match = re.search(rf"^\s*{re.escape(key)}:\s*(.+)$", block, re.MULTILINE)
    if not match:
        raise AssertionError(f"no {key}: in\n{block}")
    return match.group(1).strip()


def digest(text):
    match = re.search(r"ros:jazzy-ros-base@(sha256:[0-9a-f]{64})", text)
    if not match:
        raise AssertionError("no pinned ros:jazzy-ros-base digest")
    return match.group(1)


def step(block, name):
    """One step of a job block, from its `- name:` line to the next step."""
    lines = block.splitlines()
    start = lines.index(f"      - name: {name}")
    end = next(
        (i for i in range(start + 1, len(lines)) if re.match(r"      - |  \S", lines[i])),
        len(lines),
    )
    return "\n".join(lines[start:end])


REPO = "LonghornRacingElectric/lhre"
FORK = "someone/lhre"


def runners(*entries):
    """A runners API answer: (name, status, labels) per runner."""
    return lambda: {
        "total_count": len(entries),
        "runners": [
            {"name": name, "status": status, "busy": False, "labels": [{"name": label} for label in labels]}
            for name, status, labels in entries
        ],
    }


ONLINE = runners(("hil", "online", ["self-hosted", "Linux", "X64", "hil"]))


def fails(error):
    def fetch():
        raise error

    return fetch


def decide(override="", event="pull_request", head_repo=REPO, fetch=ONLINE):
    return route.route(override=override, event=event, head_repo=head_repo, repo=REPO, runners=fetch)[0]


class RouteTest(unittest.TestCase):
    """route.py: hil only when nothing argues against it."""

    def test_online_hil_runner_means_hil(self):
        for event in ("pull_request", "merge_group", "push", "schedule", "workflow_dispatch"):
            self.assertTrue(decide(event=event, head_repo=REPO if event == "pull_request" else ""), event)

    def test_merge_queue_runs_follow_the_runner_like_a_branch_pr(self):
        # A queue run has no pull_request, so HEAD_REPO is empty. It comes
        # from a branch of this repo after an approval, even for a fork PR,
        # so an empty head repo must not read as a fork here.
        self.assertTrue(decide(event="merge_group", head_repo=""))
        self.assertTrue(decide(event="merge_group", head_repo="", override="hil", fetch=None))
        self.assertFalse(decide(event="merge_group", head_repo="", override="github"))
        self.assertFalse(decide(event="merge_group", head_repo="", fetch=None))
        self.assertFalse(decide(event="merge_group", head_repo="", fetch=runners(("hil", "offline", ["hil"]))))

    def test_fork_prs_never_run_on_hil(self):
        # Not even when the variable asks for hil: a fork's workflow is its own.
        self.assertFalse(decide(head_repo=FORK))
        self.assertFalse(decide(head_repo=FORK, override="hil"))
        # A PR whose head repo was deleted has no name; treat it as a fork.
        self.assertFalse(decide(head_repo="", override="hil"))

    def test_the_variable_overrides_the_check(self):
        self.assertFalse(decide(override="github"))
        self.assertTrue(decide(override="hil", fetch=None))
        self.assertTrue(decide(override="hil", fetch=fails(OSError("down"))))
        # A typo is not a reason to use hil.
        self.assertFalse(decide(override="Hil"))

    def test_no_token_means_github(self):
        self.assertFalse(decide(fetch=None))

    def test_a_failed_check_means_github(self):
        for error in (
            urllib.error.HTTPError("https://api.github.com", 403, "Forbidden", {}, None),
            urllib.error.URLError("timed out"),
            TimeoutError(),
            json.JSONDecodeError("bad", "", 0),
        ):
            self.assertFalse(decide(fetch=fails(error)), error)

    def test_an_odd_answer_means_github(self):
        for answer in ({}, {"runners": None}, {"runners": [{"name": "hil"}]}, []):
            self.assertFalse(decide(fetch=lambda answer=answer: answer), answer)

    def test_only_an_online_runner_with_the_label_counts(self):
        self.assertFalse(decide(fetch=runners()))
        self.assertFalse(decide(fetch=runners(("hil", "offline", ["self-hosted", "hil"]))))
        self.assertFalse(decide(fetch=runners(("hil", "online", ["self-hosted", "Linux"]))))
        self.assertTrue(
            decide(fetch=runners(("old", "offline", ["hil"]), ("hil-2", "online", ["self-hosted", "hil"])))
        )

    def test_main_writes_the_output_and_never_fails(self):
        env = {"EVENT": "push", "REPO": REPO, "RUNNER_TOKEN": "t0ken"}
        seen = []

        def online(repo, token):
            seen.append((repo, token))
            return ONLINE()

        def broken(repo, token):
            raise RuntimeError("boom")

        cases = [
            (env, online, "autonomy_hil=true\n"),
            (env, broken, "autonomy_hil=false\n"),
            ({**env, "RUNNER_TOKEN": ""}, online, "autonomy_hil=false\n"),
        ]
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as tmp:
            for case_env, fetch, expected in cases:
                path = os.path.join(tmp, "output")
                with open(path, "w", encoding="utf-8") as output:
                    output.write("autonomy=true\n")
                with contextlib.redirect_stdout(io.StringIO()) as log:
                    self.assertEqual(route.main({**case_env, "GITHUB_OUTPUT": path}, fetch), 0)
                with open(path, encoding="utf-8") as output:
                    self.assertEqual(output.read(), "autonomy=true\n" + expected)
                if expected.endswith("false\n"):
                    self.assertIn("::notice title=Autonomy runner::", log.getvalue())
        self.assertEqual(seen, [(REPO, "t0ken")])


class RoutingTest(unittest.TestCase):
    """How ci.yml wires route.py in."""

    def setUp(self):
        self.changes = job("changes")
        self.autonomy = job("autonomy")
        self.token = step(self.changes, "Get a token to read hil's runner status")
        self.choose = step(self.changes, "Choose the autonomy job's runner")

    def test_changes_takes_the_decision_from_route(self):
        self.assertEqual(value(self.changes, "autonomy_hil"), "${{ steps.runner.outputs.autonomy_hil }}")
        self.assertIn("id: runner\n", self.choose)
        self.assertEqual(value(self.choose, "OVERRIDE"), "${{ vars.AUTONOMY_RUNNER }}")
        self.assertEqual(value(self.choose, "HEAD_REPO"), "${{ github.event.pull_request.head.repo.full_name }}")
        self.assertEqual(value(self.choose, "RUNNER_TOKEN"), "${{ steps.runner-token.outputs.token }}")

    def test_routing_cannot_fail_changes(self):
        # A failed Changes runs every job and fails all-checks.
        for block in (self.token, self.choose):
            self.assertEqual(value(block, "continue-on-error"), "true")
        self.assertEqual(
            value(self.choose, "run"),
            'python3 tools/ci/hil/route.py || echo "autonomy_hil=false" >> "$GITHUB_OUTPUT"',
        )

    def test_forks_never_get_a_token(self):
        condition = value(self.token, "if")
        self.assertIn(
            "github.event_name != 'pull_request' || "
            "github.event.pull_request.head.repo.full_name == github.repository",
            condition,
        )
        self.assertIn("vars.AUTONOMY_RUNNER == ''", condition)

    def test_the_token_can_only_read_runner_status(self):
        self.assertEqual(re.findall(r"permission-[\w-]+: \w+", self.token), ["permission-administration: read"])
        self.assertNotIn("skip-token-revoke", self.token)

    def test_runs_on_hil_only_when_changes_says_so(self):
        # A missing output (Changes failed) falls back to GitHub's runner.
        self.assertEqual(
            value(self.autonomy, "runs-on"),
            "${{ needs.changes.outputs.autonomy_hil == 'true' && "
            "fromJSON('[\"self-hosted\", \"hil\"]') || 'ubuntu-latest' }}",
        )

    def test_hil_image_is_the_one_setup_builds(self):
        image = value(self.autonomy, "image")
        built = re.search(r"^ci_image=(\S+)$", read("tools/ci/hil/setup.sh"), re.MULTILINE).group(1)
        self.assertIn(f"autonomy_hil == 'true' && '{built}' ||", image)

    def test_hil_image_starts_from_the_fallback_digest(self):
        self.assertEqual(digest(value(self.autonomy, "image")), digest(read("tools/ci/hil/ci.Dockerfile")))

    def test_image_and_job_skip_the_same_rosdep_keys(self):
        skip = r'--skip-keys "([^"]+)"'
        self.assertEqual(
            re.search(skip, self.autonomy).group(1),
            re.search(skip, read("tools/ci/hil/ci.Dockerfile")).group(1),
        )

    def test_a_hung_job_cannot_hold_the_runner(self):
        self.assertLessEqual(int(value(self.autonomy, "timeout-minutes")), 60)

    def test_tsan_can_still_turn_aslr_off(self):
        self.assertEqual(value(self.autonomy, "options"), "--security-opt seccomp=unconfined")


class SanitizerJobsTest(unittest.TestCase):
    """The sanitizer jobs: the autonomy job's GitHub container, never hil."""

    def setUp(self):
        self.autonomy = job("autonomy")
        self.sanitizers = job("autonomy-sanitizers")

    def test_they_never_take_hils_runner(self):
        # hil's runner takes one job at a time. Three autonomy jobs from one
        # run would queue behind each other there, and queue runs wait in
        # the same line.
        self.assertEqual(value(self.sanitizers, "runs-on"), "ubuntu-latest")
        self.assertNotIn("autonomy_hil", self.sanitizers)
        self.assertNotIn("hil", value(self.sanitizers, "image"))

    def test_they_use_the_autonomy_jobs_fallback_image(self):
        self.assertEqual(digest(value(self.sanitizers, "image")), digest(value(self.autonomy, "image")))

    def test_they_skip_the_same_rosdep_keys(self):
        skip = r'--skip-keys "([^"]+)"'
        self.assertEqual(re.search(skip, self.sanitizers).group(1), re.search(skip, self.autonomy).group(1))

    def test_tsan_can_turn_aslr_off(self):
        self.assertEqual(value(self.sanitizers, "options"), "--security-opt seccomp=unconfined")

    def test_a_runtime_that_cannot_start_fails_the_job(self):
        self.assertEqual(value(self.sanitizers, "LHR_REQUIRE_SANITIZERS"), '"1"')

    def test_both_modes_run_and_neither_hides_the_other(self):
        self.assertEqual(value(self.sanitizers, "mode"), '["address,undefined", thread]')
        self.assertEqual(value(self.sanitizers, "fail-fast"), "false")
        self.assertIn('scripts/sanitize.sh "$MODE"', self.sanitizers)
        self.assertEqual(value(self.sanitizers, "MODE"), "${{ matrix.mode }}")

    def test_the_autonomy_job_no_longer_runs_them(self):
        self.assertNotIn("sanitize.sh", self.autonomy)


class HilModeTest(unittest.TestCase):
    NODE1 = "12-23,36-47"

    def names(self, mode):
        return [prop.split("=", 1)[0] for prop in hil_mode.properties(mode, self.NODE1)]

    def test_every_mode_sets_every_limit(self):
        # Otherwise quiet's CPU set would survive a switch back to idle.
        for mode in hil_mode.MODES:
            self.assertEqual(self.names(mode), ["CPUWeight", "AllowedCPUs", "AllowedMemoryNodes"], mode)

    def test_idle_is_the_boot_default(self):
        self.assertEqual(hil_mode.properties("idle", self.NODE1), ["CPUWeight=12", "AllowedCPUs=", "AllowedMemoryNodes="])
        self.assertIn(f"CPUWeight={hil_mode.WEIGHT}\n", read("tools/ci/hil/ci.slice"))

    def test_campaign_keeps_a_guaranteed_ci_share(self):
        # cpu.idle (CPUWeight=idle) starved a job beside a busy campaign into
        # its timeout on 12/5; CI keeps its weight instead.
        self.assertEqual(hil_mode.properties("campaign", self.NODE1), hil_mode.properties("idle", self.NODE1))
        self.assertNotIn("CPUWeight=idle", hil_mode.properties("campaign", self.NODE1))

    def test_quiet_keeps_ci_on_node_1(self):
        self.assertEqual(
            hil_mode.properties("quiet", self.NODE1),
            ["CPUWeight=12", "AllowedCPUs=12-23,36-47", "AllowedMemoryNodes=1"],
        )

    def test_quiet_needs_a_second_node(self):
        with self.assertRaises(ValueError):
            hil_mode.properties("quiet", "")

    def test_unknown_modes_are_refused(self):
        with self.assertRaises(ValueError):
            hil_mode.properties("off", self.NODE1)
        with contextlib.redirect_stderr(io.StringIO()) as usage:
            self.assertEqual(hil_mode.main(["off"]), 2)
            self.assertEqual(hil_mode.main(["idle", "quiet"]), 2)
        self.assertIn("hil-mode quiet", usage.getvalue())


class HostFenceTest(unittest.TestCase):
    def test_runner_user_is_kept_off_the_tailnet_lan_and_hil(self):
        rules = read("tools/ci/hil/egress.nft")
        self.assertIn("meta skuid != @UID@ accept", rules)
        for net in ("10.0.0.0/8", "100.64.0.0/10", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"):
            self.assertIn(net, rules)
        self.assertIn('oifname "tailscale0" reject', rules)
        self.assertIn("meta nfproto ipv6 reject", rules)
        # hil's own services are off limits but DNS and the CI image registry.
        self.assertIn('oifname "lo" ip daddr 127.0.0.1 tcp dport 5000 accept', rules)
        self.assertIn('oifname "lo" reject', rules)

    def test_runner_runs_in_ci_slice_and_only_behind_the_firewall(self):
        conf = read("tools/ci/hil/runner-manager.conf")
        self.assertIn("Slice=ci.slice", conf)
        self.assertIn("Requires=gha-runner-egress.service", conf)

    def test_ci_slice_is_capped_below_hil_memory(self):
        unit = read("tools/ci/hil/ci.slice")
        self.assertIn("MemoryMax=16G\n", unit)
        self.assertIn("MemorySwapMax=0\n", unit)

    def test_containers_resolve_through_hil_not_the_lan(self):
        daemon = json.loads(read("tools/ci/hil/daemon.json"))
        self.assertEqual(daemon["dns"], ["10.0.2.3"])
        self.assertIn("native.cgroupdriver=cgroupfs", daemon["exec-opts"])


if __name__ == "__main__":
    unittest.main()
