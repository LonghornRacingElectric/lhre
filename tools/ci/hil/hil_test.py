"""Pins how the autonomy job is routed to hil and how hil's runner is fenced.
A wrong condition here runs an unreviewed fork's code on hil, or quietly
sends every job back to GitHub's slower runner, so each check is deliberate."""

import contextlib
import io
import json
import re
import unittest

from runfiles import Runfiles

from tools.ci.hil import hil_mode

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


class RoutingTest(unittest.TestCase):
    def setUp(self):
        self.hil = value(job("changes"), "autonomy_hil")
        self.autonomy = job("autonomy")

    def test_fork_prs_never_run_on_hil(self):
        # A PR runs on hil only when its head branch is in this repo.
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", self.hil)
        self.assertIn("github.event_name != 'pull_request' ||", self.hil)

    def test_the_variable_sends_every_run_to_github(self):
        self.assertTrue(self.hil.startswith("${{ vars.AUTONOMY_RUNNER != 'github' && ("), self.hil)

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
