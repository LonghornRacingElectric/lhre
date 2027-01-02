"""Pins the autonomy CI image: every autonomy job runs in it by one digest, it
installs what the jobs' install step installs, and only the workflow's
non-PR runs push it. A tag instead of a digest would let a push to GHCR
change a PR's result, and an image that lacks a dependency makes every job
download it again, so each check is deliberate."""

import re
import unittest

from runfiles import Runfiles

from tools.ci.autonomy_image import compressed_size

_RUNFILES = Runfiles.Create()

IMAGE = "ghcr.io/longhornracingelectric/autonomy-ci"
PIN = re.compile(rf"^{re.escape(IMAGE)}@sha256:[0-9a-f]{{64}}$")
BASE = re.compile(r"ros:jazzy-ros-base@(sha256:[0-9a-f]{64})")
SCRIPT = '"$GITHUB_WORKSPACE/tools/ci/autonomy_image/install_deps.sh" src'
WORKFLOW = ".github/workflows/autonomy-image.yml"


def read(path):
    """A file from the repo, by its path from the root."""
    with open(_RUNFILES.Rlocation("_main/" + path), encoding="utf-8") as stream:
        return stream.read()


def blocks(text, indent):
    """Each `<indent><name>:` block of a YAML text, by name, as text (no YAML
    parser in this Bazel env)."""
    pattern = rf"^{indent}([A-Za-z0-9_-]+):[ \t]*\n(.*?)(?=^{indent}\S|^\S|\Z)"
    return dict(re.findall(pattern, text, re.MULTILINE | re.DOTALL))


def jobs(text):
    return blocks(text[re.search(r"^jobs:\n", text, re.MULTILINE).end() :], "  ")


def steps(block):
    """A job's steps, from each `- ` line to the next, as text."""
    body = block[block.index("    steps:\n") :]
    return [s for s in re.split(r"^      - ", body, flags=re.MULTILINE)[1:]]


def step(block, name):
    (found,) = [s for s in steps(block) if s.startswith(f"name: {name}\n")]
    return found


def value(block, key):
    match = re.search(rf"^\s*{re.escape(key)}:\s*(.+)$", block, re.MULTILINE)
    if not match:
        raise AssertionError(f"no {key}: in\n{block}")
    return match.group(1).strip()


def code(text):
    """Text without comment lines and with line continuations joined."""
    lines = (line for line in text.splitlines() if not line.strip().startswith("#"))
    return re.sub(r"\\\n\s*", " ", "\n".join(lines))


def apt_packages(text):
    """The packages that each `apt-get install` or `apt install` in a text
    names, less its options."""
    found = set()
    for args in re.findall(r"\bapt(?:-get)? install ([^\n&;|]+)", code(text)):
        found.update(word for word in args.split() if not word.startswith("-"))
    return found


def missing_from_image(job_block, dockerfile):
    """The packages that a job installs with apt but the image does not."""
    return apt_packages(job_block) - apt_packages(dockerfile)


def autonomy_jobs(text):
    """Every job that works in the autonomy workspace."""
    return {name: block for name, block in jobs(text).items() if "working-directory: autonomy/ros2" in block}


class PinTest(unittest.TestCase):
    """ci.yml: every autonomy job runs in the image, by one digest."""

    def setUp(self):
        self.ci = read(".github/workflows/ci.yml")
        self.jobs = autonomy_jobs(self.ci)

    def test_the_autonomy_jobs_are_the_ones_expected(self):
        # A fifth autonomy job comes under every check below by itself.
        self.assertLessEqual({"autonomy", "autonomy-sanitizers", "autonomy-clang-tidy"}, set(self.jobs))

    def test_every_autonomy_job_pins_the_image_by_digest(self):
        # A tag, or an expression that picks an image, would let something
        # other than a commit here change what a job starts from.
        for name, block in self.jobs.items():
            with self.subTest(name):
                self.assertRegex(value(block, "image"), PIN)

    def test_every_autonomy_job_pins_the_same_digest(self):
        self.assertEqual(len({value(block, "image") for block in self.jobs.values()}), 1)

    def test_ci_yml_names_no_other_image_digest(self):
        # The workflow's summary command moves every pin with one sed line.
        pins = set(re.findall(rf"{re.escape(IMAGE)}@sha256:[0-9a-f]{{64}}", self.ci))
        self.assertEqual(pins, {value(block, "image") for block in self.jobs.values()})
        self.assertNotRegex(self.ci, BASE)

    def test_jobs_pull_with_their_own_token(self):
        # The package may be private. The token needs packages: read, and a
        # fork PR's read-only token still has it.
        self.assertIn("  packages: read\n", self.ci[: self.ci.index("\njobs:\n")])
        for name, block in self.jobs.items():
            with self.subTest(name):
                self.assertEqual(value(block, "username"), "${{ github.actor }}")
                self.assertEqual(value(block, "password"), "${{ secrets.GITHUB_TOKEN }}")

    def test_the_workflow_pushes_the_image_that_ci_pins(self):
        self.assertEqual(value(read(WORKFLOW), "IMAGE"), IMAGE)


class InstallTest(unittest.TestCase):
    """The image installs what the jobs' install step installs."""

    def setUp(self):
        self.jobs = autonomy_jobs(read(".github/workflows/ci.yml"))
        self.dockerfile = read("tools/ci/autonomy_image/Dockerfile")

    def test_every_job_installs_through_the_script(self):
        # The script holds the rosdep call and its skip keys, so a job cannot
        # install a different set from the image.
        for name, block in self.jobs.items():
            with self.subTest(name):
                self.assertEqual(value(step(block, "Install dependencies"), "run"), f"'{SCRIPT}'")
                self.assertNotIn("rosdep", code(block))

    def test_the_image_runs_the_same_script_on_the_same_packages(self):
        self.assertIn("COPY tools/ci/autonomy_image/install_deps.sh /usr/local/bin/lhr-install-deps\n", self.dockerfile)
        self.assertIn("COPY autonomy/ros2/src /tmp/src\n", self.dockerfile)
        self.assertIn("RUN lhr-install-deps /tmp/src", self.dockerfile)
        # The build fails if the result still lacks a dependency.
        self.assertIn("lhr-install-deps --check /tmp/src", self.dockerfile)

    def test_every_package_a_job_installs_is_in_the_image(self):
        for name, block in self.jobs.items():
            with self.subTest(name):
                self.assertEqual(missing_from_image(block, self.dockerfile), set())

    def test_the_check_catches_a_package_the_image_lacks(self):
        job = "        run: |\n          apt-get update\n          apt-get install -y --no-install-recommends ccache gdb\n"
        self.assertEqual(missing_from_image(job, self.dockerfile), {"gdb"})
        self.assertEqual(missing_from_image("# apt-get install gdb\n", self.dockerfile), set())

    def test_the_image_has_ccache(self):
        self.assertIn("ccache", apt_packages(self.dockerfile))

    def test_the_image_has_the_plugin_that_reruns_a_failed_pytest(self):
        # colcon's --retest-until-pass only logs a warning without it.
        self.assertIn("python3-pytest-rerunfailures", apt_packages(self.dockerfile))

    def test_a_jobs_rosdep_finds_the_images_cache(self):
        # GitHub sets HOME to /github/home in a job container, and rosdep
        # looks for its cache under $ROS_HOME, or else ~/.ros.
        self.assertIn("ENV ROS_HOME=/root/.ros\n", self.dockerfile)
        self.assertIn("-e HOME=/github/home", read(WORKFLOW))

    def test_the_script_skips_only_gazebos_runtime(self):
        script = read("tools/ci/autonomy_image/install_deps.sh")
        self.assertIn('skip_keys="ros_gz_sim ros_gz_bridge"\n', script)
        self.assertEqual(script.count('--skip-keys "$skip_keys"'), 2)
        # A current image must not reach apt or the network.
        self.assertLess(script.index("rosdep check"), script.index("apt-get update"))


class BuildTest(unittest.TestCase):
    """What goes into the image, and where it starts from."""

    def setUp(self):
        self.dockerfile = read("tools/ci/autonomy_image/Dockerfile")

    def test_the_base_is_pinned_by_digest(self):
        (base,) = re.findall(r"^FROM (.+)$", self.dockerfile, re.MULTILINE)
        self.assertRegex(base, rf"^{BASE.pattern}$")

    def test_the_readme_names_the_same_base(self):
        readme = read("tools/ci/autonomy_image/README.md")
        self.assertEqual(set(BASE.findall(readme)), set(BASE.findall(self.dockerfile)))

    def test_the_context_is_the_script_and_the_package_manifests(self):
        # Any other file in the context could change the image without a
        # change to what the jobs install.
        rules = [line for line in read("tools/ci/autonomy_image/Dockerfile.dockerignore").splitlines() if line]
        rules = [line for line in rules if not line.startswith("#")]
        self.assertEqual(rules[0], "*")
        self.assertEqual(
            set(rules[1:]),
            {
                "!tools/ci/autonomy_image/install_deps.sh",
                "!autonomy/ros2/src/**/package.xml",
                "!autonomy/ros2/src/**/COLCON_IGNORE",
                "!autonomy/ros2/src/**/AMENT_IGNORE",
                "!autonomy/ros2/src/**/CATKIN_IGNORE",
            },
        )

    def test_the_image_names_its_source_commit(self):
        self.assertIn("org.opencontainers.image.revision=$REVISION", self.dockerfile)
        self.assertIn('--build-arg "REVISION=$REVISION"', read(WORKFLOW))


class WorkflowTest(unittest.TestCase):
    """autonomy-image.yml: when it builds, and that only non-PR runs push."""

    def setUp(self):
        self.text = read(WORKFLOW)
        self.on = blocks(self.text[self.text.index("\non:\n") + 1 :], "  ")
        (self.job,) = jobs(self.text).values()

    def test_it_builds_when_an_input_of_the_image_changes(self):
        for event in ("pull_request", "push"):
            with self.subTest(event):
                paths = set(re.findall(r"^      - (\S+)$", self.on[event], re.MULTILINE))
                self.assertEqual(
                    paths,
                    {"tools/ci/autonomy_image/**", "autonomy/ros2/src/**/package.xml", WORKFLOW},
                )
        self.assertEqual(value(self.on["push"], "branches"), "[main]")
        self.assertIn("cron:", self.on["schedule"])
        self.assertIn("workflow_dispatch", self.on)

    def test_pull_requests_never_log_in_or_push(self):
        # A fork or Dependabot PR has no secret, and a PR's image is not
        # reviewed yet.
        pushing = [s for s in steps(self.job) if re.search(r"docker (login|push)", code(s))]
        self.assertTrue(pushing)
        for found in pushing:
            self.assertEqual(value(found, "if"), "github.event_name != 'pull_request'")
        build = step(self.job, "Build the image")
        self.assertNotIn("if:", build)
        self.assertNotIn("--push", build)

    def test_only_main_moves_the_main_tag(self):
        push = step(self.job, "Push the image")
        self.assertIn('if [ "$GITHUB_REF" = refs/heads/main ]; then\n', push)
        self.assertLess(push.index("refs/heads/main"), push.index('"$IMAGE:main"'))

    def test_every_run_checks_the_image_as_a_job_sees_it(self):
        check = step(self.job, "Check that the image has every dependency")
        self.assertNotIn("if:", check)
        self.assertIn("lhr-install-deps --check /src", check)

    def test_the_summary_moves_every_pin(self):
        # The sed line must match what PinTest requires of ci.yml.
        self.assertIn("s/autonomy-ci@sha256:[0-9a-f]\\\\{64\\\\}/autonomy-ci@$DIGEST/", self.text)


class CompressedSizeTest(unittest.TestCase):
    def test_an_image_manifest_is_the_sum_of_its_layers(self):
        manifest = {"layers": [{"size": 3}, {"size": 4}]}
        self.assertEqual(compressed_size.layer_bytes(manifest, fetch=None), 7)

    def test_an_index_counts_its_linux_amd64_image(self):
        index = {
            "manifests": [
                {"digest": "sha256:a", "platform": {"os": "unknown", "architecture": "unknown"}},
                {"digest": "sha256:b", "platform": {"os": "linux", "architecture": "amd64"}},
            ]
        }
        images = {"sha256:b": {"layers": [{"size": 5}]}}
        self.assertEqual(compressed_size.layer_bytes(index, fetch=images.__getitem__), 5)


if __name__ == "__main__":
    unittest.main()
