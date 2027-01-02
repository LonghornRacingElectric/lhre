"""Pins which CI jobs a change runs. A wrong `false` silently skips a check
that should have caught something, so each skip here is deliberate."""

import contextlib
import io
import pathlib
import re
import unittest
from unittest import mock

from tools.ci import changes, tested_tree

try:
    from runfiles import Runfiles
except ImportError:  # python3 -m unittest from the repo root, without Bazel
    Runfiles = None

VIEWER = "apps/telemetry/analysis/database/viewer_tool/"
ALL_AREAS = {"bazel", "sim", "runner", "car", "fmu", "autonomy", "ios", "bevo", "docs", "telemetry", "viewer", "kafka_plugin", "logsync", "website"}
# Triggers whose Changes run passes --everything, so they skip no job.
EVERYTHING_EVENTS = {"schedule", "workflow_dispatch"}


def ci_yml_path():
    if Runfiles is None:
        return pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
    return pathlib.Path(Runfiles.Create().Rlocation("_main/.github/workflows/ci.yml"))


def ci_yml():
    """ci.yml as text (no YAML parser in this Bazel env)."""
    return ci_yml_path().read_text(encoding="utf-8")


def jobs(text):
    """Each job's id and block of ci.yml, as text."""
    body = text[re.search(r"^jobs:\n", text, re.MULTILINE).end() :]
    return dict(re.findall(r"^  ([A-Za-z0-9_-]+):[ \t]*\n(.*?)(?=^  \S|\Z)", body, re.MULTILINE | re.DOTALL))


def needs(block):
    """The job ids in a block's `needs:` line."""
    line = re.search(r"^    needs: (.+)$", block, re.MULTILINE).group(1)
    return {n.strip() for n in line.strip("[]").split(",")}


def colcon_tests(block):
    """Each `colcon test` in a block: its `--packages-*` options, and the ctest
    label it runs alone (`-L`) or leaves out (`-LE`), as sets."""
    joined = re.sub(r"\\\n\s*", " ", block)
    return [
        {
            flag: set(values.split())
            for flag, values in re.findall(r"(--packages-[a-z-]+|(?<= )-LE?)((?: [^-\s]\S*)*)", line)
        }
        for line in re.findall(r"colcon test (.+)", joined)
    ]


def on(paths, event="pull_request", everything=False):
    """The areas that run, as a set."""
    return {a for a, v in changes.classify(paths, event, everything).items() if v}


class ViewerOnlyTest(unittest.TestCase):
    def test_viewer_source_runs_only_the_viewer(self):
        # PRs #309 and #311: the npm app only. Bazel never reads it.
        paths = [VIEWER + "src/components/ui/button.tsx", VIEWER + "package-lock.json"]
        self.assertEqual(on(paths), {"viewer"})

    def test_viewer_readme_also_runs_docs(self):
        self.assertEqual(on([VIEWER + "README.md"]), {"viewer", "docs"})

    def test_viewer_python_still_runs_bazel_and_telemetry(self):
        # analysis_lib globs **/*.py, so get_schema.py is in every image.
        self.assertEqual(on([VIEWER + "get_schema.py"]), {"bazel", "telemetry", "viewer"})

    def test_build_file_in_viewer_runs_bazel(self):
        for name in ("BUILD", "BUILD.bazel", "defs.bzl"):
            with self.subTest(name=name):
                self.assertIn("bazel", on([VIEWER + "tools/" + name]))
                self.assertIn("telemetry", on([VIEWER + "tools/" + name]))

    def test_python_renamed_out_of_viewer_runs_bazel(self):
        # The old path comes in the list too, so a move is seen from both ends.
        self.assertIn("bazel", on([VIEWER + "old.py", "apps/telemetry/analysis/new.py"]))

    def test_viewer_plus_other_telemetry_runs_everything_telemetry(self):
        paths = [VIEWER + "src/app/page.tsx", "apps/telemetry/stack/ingest/BUILD.bazel"]
        self.assertEqual(on(paths), {"bazel", "telemetry", "viewer"})

    def test_lookalike_prefix_is_not_the_viewer(self):
        self.assertIn("bazel", on(["apps/telemetry/analysis/database/viewer_tool_old/x.ts"]))

    def test_rest_of_telemetry_runs_the_viewer_too(self):
        # The viewer job still runs on what it ran on before (spec, BEVO).
        for path in ("lib/spec/messages.textproto", "apps/BEVO/dashd/main.cc"):
            with self.subTest(path=path):
                self.assertTrue({"telemetry", "viewer"} <= on([path]))


class AreasTest(unittest.TestCase):
    def test_simulation_only_skips_bazel(self):
        self.assertEqual(on(["simulation/tools/car.py"]), {"sim", "car"})

    def test_fmu_tools_run_the_fmu_comparison(self):
        for tool in ("build_fmu.py", "compare_fmu.py", "invalidation.py"):
            with self.subTest(tool=tool):
                self.assertEqual(on([f"simulation/tools/{tool}"]), {"sim", "car", "fmu"})

    def test_autonomy_only_skips_bazel(self):
        self.assertEqual(on(["autonomy/ros2/src/x.py"]), {"autonomy"})

    def test_phone_app_runs_only_the_mac_job(self):
        # colcon never reads the app, and no other job can build it.
        app = "autonomy/ios/phone_estop/"
        for path in ("App/MainView.swift", "PhoneEstop.xcodeproj/project.pbxproj", "tools/bench_checker.py"):
            with self.subTest(path=path):
                self.assertEqual(on([app + path]), {"ios"})
        self.assertEqual(on([app + "README.md"]), {"docs"})

    def test_reference_checker_also_runs_the_phone_app(self):
        # The app's tests compare the app with this package.
        package = "autonomy/ros2/src/lhr_phone_estop/"
        for path in ("vectors/v1.json", "lhr_phone_estop/checker.py", "test/test_random_streams.py"):
            with self.subTest(path=path):
                self.assertEqual(on([package + path]), {"autonomy", "ios"})
        self.assertEqual(on([package + "README.md"]), {"docs"})
        self.assertEqual(on(["autonomy/ros2/src/lhr_phone_estop_old/x.py"]), {"autonomy"})

    def test_fault_list_also_runs_the_phone_app(self):
        # The app has a sentence for each fault. A new fault without one must
        # fail in the PR that adds the fault.
        safety = "autonomy/ros2/src/lhr_safety/"
        self.assertEqual(on([safety + "include/lhr_safety/monitors.hpp"]), {"autonomy", "ios"})
        self.assertEqual(on([safety + "src/monitors.cpp"]), {"autonomy"})

    def test_image_install_script_runs_the_autonomy_jobs(self):
        # Every autonomy job runs it. The image's other files change no job
        # until ci.yml's pin moves, and a change to ci.yml runs everything.
        self.assertEqual(on(["tools/ci/autonomy_image/install_deps.sh"]), {"bazel", "autonomy"})
        self.assertEqual(on(["tools/ci/autonomy_image/Dockerfile"]), {"bazel"})
        self.assertEqual(on([".github/workflows/autonomy-image.yml"]), {"bazel"})

    def test_the_fmu_model_file_runs_autonomy(self):
        self.assertEqual(on(["simulation/tools/fmu_model.py"]), {"sim", "car", "fmu", "autonomy"})

    def test_the_tire_files_that_the_fmu_plant_loads_run_autonomy(self):
        for path in ("simulation/tools/fmu_tires.py", "simulation/tools/private_tire.py"):
            with self.subTest(path=path):
                self.assertEqual(on([path]), {"sim", "car", "autonomy"})

    def test_bobsim_fetch_script_runs_every_job_that_fetches_bobsim(self):
        self.assertEqual(on(["tools/ci/init_bobsim.sh"]), {"bazel", "sim", "car", "fmu", "autonomy"})

    def test_vehicle_runs_sim_car_and_autonomy(self):
        self.assertEqual(on(["vehicle/vehicle.yml"]), {"bazel", "sim", "car", "fmu", "autonomy"})

    def test_autonomy_vehicle_file_runs_sim_but_not_four_post(self):
        # The BeamNG generator reads its steering. FourPost does not read it.
        # A file with a longer name runs FourPost too.
        self.assertEqual(on(["vehicle/autonomy.yml"]), {"bazel", "sim", "autonomy"})
        self.assertEqual(on(["vehicle/autonomy.yml.bak"]), {"bazel", "sim", "car", "fmu", "autonomy"})

    def test_vehicle_loader_runs_sim_but_not_four_post(self):
        # The BeamNG generator loads the Python loader. A loader/ elsewhere runs FourPost too.
        self.assertEqual(on(["vehicle/loader/python/vehicle_loader/__init__.py"]), {"bazel", "sim", "autonomy"})
        self.assertEqual(on(["vehicle/loader/cpp/src/vehicle.cpp"]), {"bazel", "sim", "autonomy"})
        self.assertEqual(on(["vehicle/loader.yml"]), {"bazel", "sim", "car", "fmu", "autonomy"})

    def test_markdown_anywhere_runs_docs(self):
        self.assertEqual(on(["simulation/docs/tests.md"]), {"sim", "docs"})

    def test_docs_hook_runs_docs(self):
        # The hook and its tests run only in the Docs job (tools/docs/README.md).
        self.assertIn("docs", on(["tools/docs/nav_hook.py"]))

    def test_mkdocs_nav_runs_docs_only(self):
        # No Bazel target reads it; a nav line alone ran both Bazel legs (#365).
        self.assertEqual(on(["mkdocs.yml"]), {"docs"})

    def test_root_docs_page_runs_docs_only(self):
        # No Bazel target reads the root docs/; an ADR alone ran both Bazel legs.
        for path in ("docs/architecture/040-gpl-beamng-folder.md", "docs/testing.md", "docs/img/flow.png"):
            with self.subTest(path=path):
                self.assertEqual(on([path]), {"docs"})

    def test_simulation_pr_with_an_adr_skips_bazel(self):
        paths = ["simulation/beamng/generator/build.py", "docs/architecture/040-gpl-beamng-folder.md", "mkdocs.yml"]
        self.assertEqual(on(paths), {"sim", "docs"})

    def test_build_file_under_root_docs_still_runs_bazel(self):
        for path in ("docs/BUILD.bazel", "docs/tools/BUILD", "docs/defs.bzl"):
            with self.subTest(path=path):
                self.assertIn("bazel", on([path]))

    def test_docs_folder_below_root_still_runs_bazel(self):
        self.assertIn("bazel", on(["apps/BEVO/docs/notes.md"]))

    def test_autonomy_page_runs_docs_only(self):
        # The autonomy jobs take about 25 min and compile no page.
        paths = ["autonomy/testing/2026-12-02-x/README.md", "autonomy/AGENTS.md", "mkdocs.yml"]
        self.assertEqual(on(paths), {"docs"})
        self.assertEqual(on([*paths, "autonomy/ros2/src/x.py"]), {"autonomy", "docs"})
        self.assertEqual(on(["autonomy/ros2/src/x.md.py"]), {"autonomy"})

    def test_vehicle_page_skips_autonomy(self):
        # PR #803 ran the autonomy jobs four times for this page.
        self.assertEqual(on(["vehicle/private/README.md"]), {"bazel", "sim", "car", "fmu", "docs"})

    def test_the_page_that_an_autonomy_test_reads_runs_autonomy(self):
        # lhr_phone_estop's test_packets.py compares its tables with the code.
        self.assertEqual(on(["autonomy/docs/plans/phone-estop-protocol.md"]), {"autonomy", "docs"})
        self.assertEqual(on(["autonomy/docs/plans/cpp-port.md"]), {"docs"})

    def test_mkdocs_yml_below_root_still_runs_bazel(self):
        self.assertIn("bazel", on(["apps/site/mkdocs.yml"]))

    def test_other_firmware_runs_bazel_only(self):
        self.assertEqual(on(["boards/HVC/App/monitor.cpp"]), {"bazel"})

    def test_vcu_firmware_runs_native_telemetry_integration(self):
        self.assertEqual(on(["boards/VCU/App/app/critical_tx.cpp"]), {"bazel", "telemetry"})

    def test_module_bazel_runs_bevo(self):
        self.assertEqual(on(["MODULE.bazel.lock"]), {"bazel", "bevo"})

    def test_contract_and_registry_changes_run_both_schema_consumers(self):
        for path in ("lib/telemetry/contract.py", "apps/telemetry/schema_registry/registry.py"):
            with self.subTest(path=path):
                self.assertEqual(on([path]), {"bazel", "bevo", "telemetry", "viewer"})

    def test_job_runner(self):
        self.assertEqual(on(["apps/job_runner/server.mjs"]), {"bazel", "runner"})

    def test_kafka_plugin_and_logsync_run_their_own_jobs(self):
        for path, area in (
            ("apps/telemetry/stack/ingest/grafana-kafka-datasource/package-lock.json", "kafka_plugin"),
            ("apps/telemetry/stack/logsync/requirements.txt", "logsync"),
        ):
            with self.subTest(path=path):
                self.assertEqual(on([path]), {"bazel", "telemetry", "viewer", area})

    def test_website_runs_only_its_own_job(self):
        # No colcon package reads the website.
        self.assertEqual(on(["autonomy/website/package-lock.json"]), {"website"})

    def test_workflow_and_classifier_run_everything(self):
        for path in (".github/workflows/ci.yml", "tools/ci/changes.py"):
            with self.subTest(path=path):
                self.assertEqual(on([path]), ALL_AREAS)

    def test_other_workflow_runs_bazel_only(self):
        self.assertEqual(on([".github/workflows/docs.yml"]), {"bazel"})


class AutonomyImageTest(unittest.TestCase):
    """A PR that only moves the autonomy image's digest does not build the FMUs."""

    CI = ".github/workflows/ci.yml"
    OLD = "-      image: ghcr.io/longhornracingelectric/autonomy-ci@sha256:" + "a" * 64
    NEW = "+      image: ghcr.io/longhornracingelectric/autonomy-ci@sha256:" + "b" * 64
    HUNK = "@@ -594,7 +594,7 @@ jobs:\n     container:\n"

    def areas(self, patch, paths=(CI,), event="pull_request"):
        return {a for a, v in changes.classify(list(paths), event, ci_patch=patch).items() if v}

    def test_only_the_digest_skips_the_fmus_and_nothing_else(self):
        patch = "\n".join([self.HUNK + self.OLD, self.NEW, "     steps:", self.HUNK + self.OLD, self.NEW])
        for event in ("pull_request", "merge_group", "push"):
            with self.subTest(event=event):
                self.assertEqual(self.areas(patch, event=event), ALL_AREAS - {"fmu"})

    def test_any_other_line_runs_the_fmus(self):
        for line in ("+        run: make fmu-lite", "-    timeout-minutes: 60", "+", "+      image: ghcr.io/other/image@sha256:" + "b" * 64, self.NEW + " # note"):
            with self.subTest(line=line):
                self.assertEqual(self.areas("\n".join([self.OLD, self.NEW, line])), ALL_AREAS)

    def test_no_patch_runs_the_fmus(self):
        for patch in ("", self.HUNK):
            with self.subTest(patch=patch):
                self.assertEqual(self.areas(patch), ALL_AREAS)

    def test_another_fmu_input_in_the_same_change_runs_the_fmus(self):
        patch = "\n".join([self.OLD, self.NEW])
        for path in ("vehicle/vehicle.yml", "tools/ci/changes.py", "simulation/tools/build_fmu.py"):
            with self.subTest(path=path):
                self.assertIn("fmu", self.areas(patch, [self.CI, path]))

    def test_the_image_in_ci_yml_has_the_form_that_the_classifier_knows(self):
        images = re.findall(r"^( +image: .*autonomy-ci@.*)$", ci_yml(), re.MULTILINE)
        self.assertTrue(images)
        self.assertTrue(changes.moves_only_the_autonomy_image("\n".join("+" + image for image in images)))

    def test_changes_passes_the_patch_of_ci_yml(self):
        step = jobs(ci_yml())["changes"]
        self.assertIn('select(.filename == ".github/workflows/ci.yml") | .patch // empty', step)
        self.assertIn("export CI_PATCH", step)


class EventTest(unittest.TestCase):
    def test_everything_runs_every_area(self):
        self.assertEqual(on([], event="workflow_dispatch", everything=True), ALL_AREAS)

    def test_schedule_leaves_four_post_out(self):
        self.assertEqual(on([], event="schedule", everything=True), ALL_AREAS - {"car"})

    def test_schedule_never_runs_four_post(self):
        self.assertNotIn("car", on(["vehicle/vehicle.yml"], event="schedule"))

    def test_empty_list_runs_everything(self):
        self.assertEqual(on(["", ""]), ALL_AREAS)

    def test_merge_queue_skips_like_a_pull_request(self):
        # The Changes job lists the files between the merge group and its
        # parent commit. An area outside that list is the same as in the
        # parent, and the parent (main or the entry ahead) has its own run.
        for path in ("autonomy/ros2/src/x.py", VIEWER + "src/app/page.tsx", "mkdocs.yml", "vehicle/vehicle.yml"):
            with self.subTest(path=path):
                self.assertEqual(on([path], event="merge_group"), on([path]))
        self.assertEqual(on(["autonomy/ros2/src/x.py"], event="merge_group"), {"autonomy"})

    def test_unlisted_event_runs_everything_even_with_a_list(self):
        # A new trigger skips nothing until PATH_GATED_EVENTS names it.
        for event in ("workflow_dispatch", "pull_request_target", "merge_queue"):
            with self.subTest(event=event):
                self.assertEqual(on(["autonomy/ros2/src/x.py"], event=event), ALL_AREAS)

    def test_already_tested_queue_run_skips_every_area(self):
        # tested_tree.py found a passed PR run of this exact tree.
        for paths, everything in ((["autonomy/ros2/src/x.py"], False), (["vehicle/vehicle.yml"], True), ([], False)):
            with self.subTest(paths=paths, everything=everything):
                areas = changes.classify(paths, "merge_group", everything, already_tested=True)
                self.assertEqual(set(areas), ALL_AREAS)
                self.assertFalse(any(areas.values()))

    def test_already_tested_is_only_for_queue_runs(self):
        # A PR or push run is the run that a queue run reuses, so it never
        # skips on this flag.
        for event in ("pull_request", "push", "schedule", "workflow_dispatch"):
            with self.subTest(event=event), self.assertRaises(ValueError):
                changes.classify(["autonomy/ros2/src/x.py"], event, already_tested=True)

    def test_schedule_with_a_list_still_leaves_four_post_out(self):
        self.assertEqual(on(["autonomy/ros2/src/x.py"], event="schedule"), ALL_AREAS - {"car"})


class WorkflowTest(unittest.TestCase):
    """How ci.yml's triggers and its Changes job match PATH_GATED_EVENTS."""

    def setUp(self):
        text = ci_yml()
        triggers = re.search(r"^on:\n(.*?)^\S", text, re.MULTILINE | re.DOTALL).group(1)
        self.triggers = set(re.findall(r"^  ([a-z_]+):", triggers, re.MULTILINE))
        case = re.search(r'case "\$EVENT" in\n(.*?)\n\s*esac', text, re.DOTALL).group(1)
        self.listed = {e for branch in re.findall(r"^\s*([a-z_|]+)\)", case, re.MULTILINE) for e in branch.split("|")}

    def test_merge_queue_trigger_is_on(self):
        # Without it the required check never reports in the queue, and the
        # queue drops every PR at its timeout.
        self.assertIn("merge_group", self.triggers)

    def test_every_trigger_is_path_gated_or_runs_everything(self):
        # A new trigger needs a decision: list its files or run everything.
        self.assertEqual(self.triggers - changes.PATH_GATED_EVENTS - EVERYTHING_EVENTS, set())

    def test_changes_lists_files_for_exactly_the_path_gated_events(self):
        self.assertEqual(self.listed, changes.PATH_GATED_EVENTS)


class TestedTreeWorkflowTest(unittest.TestCase):
    """How ci.yml records PR trees and reuses them in the queue."""

    def setUp(self):
        self.changes = jobs(ci_yml())["changes"]

    def step(self, name):
        match = re.search(rf"^      - name: {re.escape(name)}\n(.*?)(?=^      - |\Z)", self.changes, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(match, name)
        return match.group(1)

    def test_only_pr_runs_record_their_tree(self):
        record = self.step("Record the tree that this PR run tests")
        self.assertIn("if: github.event_name == 'pull_request'", record)
        self.assertIn("name: tested-tree-${{ steps.tree.outputs.tree }}", record)
        self.assertIn(f"name: {tested_tree.ARTIFACT_PREFIX}", record)

    def test_only_queue_runs_look_for_a_tested_tree(self):
        look = self.step("Look for a passed PR run of this exact tree")
        self.assertIn("if: github.event_name == 'merge_group'", look)
        self.assertIn("run: python3 tools/ci/tested_tree.py", look)

    def test_shortcut_steps_cannot_fail_changes(self):
        # A failed Changes job runs everything and fails All checks passed.
        for name in ("Find the tree this run tests", "Record the tree that this PR run tests", "Look for a passed PR run of this exact tree"):
            with self.subTest(name=name):
                self.assertIn("continue-on-error: true", self.step(name))

    def test_classifier_skips_only_on_the_lookup(self):
        check = self.step("Find the areas this change touches")
        self.assertIn("ALREADY_TESTED: ${{ steps.tested.outputs.already_tested }}", check)
        self.assertIn('[ "$ALREADY_TESTED" != true ] || everything=(--already-tested)', check)

    def test_changes_can_list_artifacts(self):
        self.assertRegex(self.changes, r"permissions:\n(?:      .*\n)*?      actions: read\n")


class JobsTest(unittest.TestCase):
    """How ci.yml's jobs feed All checks passed."""

    def setUp(self):
        self.jobs = jobs(ci_yml())

    def test_all_checks_needs_every_job(self):
        # A job missing here can fail and still merge. all-checks also
        # catches this at run time, but only after a full run.
        self.assertEqual(needs(self.jobs["all-checks"]), set(self.jobs) - {"all-checks"})

    def test_publish_waits_for_every_check(self):
        self.assertEqual(needs(self.jobs["publish"]), set(self.jobs) - {"publish", "all-checks"})

    def test_publish_is_behind_the_release_environment(self):
        # The binaries run on the car. The check comes first, because GitHub
        # creates a missing environment with no rules and runs the job.
        publish = self.jobs["publish"]
        self.assertIn("\n    environment: release\n", publish)
        first = publish[publish.index("    steps:\n") :].split("\n      - ")[1]
        self.assertIn("environments/release", first)
        self.assertIn("required_reviewers", first)
        self.assertIn("deployment_branch_policy != null", first)
        self.assertIn("exit 1", first)

    def test_only_publish_can_write_packages(self):
        writers = {name for name, block in self.jobs.items() if "packages: write" in block}
        self.assertEqual(writers, {"publish"})
        self.assertEqual(ci_yml().count("packages: write"), 1)

    def test_publish_signs_the_core_before_a_server_can_offer_it(self):
        publish = self.jobs["publish"]
        sign = publish.index("apps.BEVO.updater.sign_release")
        self.assertLess(publish.index("//apps/BEVO:pi_core_push"), sign)
        self.assertLess(sign, publish.index("//apps/telemetry/schema_registry:release_push"))
        # Only this job gets the key, behind the release environment.
        self.assertEqual(ci_yml().count("secrets.BEVO_RELEASE_SIGNING_KEY"), 1)

    def test_publish_builds_without_the_shared_cache(self):
        publish = self.jobs["publish"]
        self.assertNotIn("BUILDBUDDY", publish)
        config = publish.index('echo "build --config=local" > .bazelrc.user')
        self.assertLess(config, publish.index("bazel run"))

    def test_split_out_jobs_run_exactly_when_the_autonomy_job_runs(self):
        # The sanitizers and clang-tidy moved out of the autonomy job. A
        # different gate would skip them on a change that runs it.
        autonomy = self.jobs["autonomy"]
        gate = re.compile(r"^    if: (.+)$", re.MULTILINE)
        for name in ("autonomy-sanitizers", "autonomy-clang-tidy"):
            with self.subTest(name):
                split = self.jobs[name]
                self.assertEqual(needs(split), {"changes"})
                self.assertEqual(gate.search(split).group(1), gate.search(autonomy).group(1))
                self.assertIn("needs.changes.outputs.autonomy != 'false'", gate.search(split).group(1))

    def test_docs_job_tests_the_commands_in_the_autonomy_pages(self):
        # An autonomy page alone skips the autonomy jobs, which also run it.
        self.assertIn(
            "run: python3 autonomy/ros2/src/lhr_mission_manager/test/test_mission_docs.py\n", self.jobs["docs"]
        )

    def test_phone_app_job_runs_the_reference_tests(self):
        # Without ESTOP_PYTHON, swift test skips the comparison with the
        # reference checker and still passes.
        app = self.jobs["phone-estop-app"]
        self.assertIn("needs.changes.outputs.ios != 'false'", app)
        self.assertRegex(app, r"(?m)^    timeout-minutes: \d+$")
        self.assertLess(app.index("ESTOP_PYTHON="), app.index("swift test"))
        # The screen tests depend on the speed of the Mac, so they must not gate.
        self.assertIn("xcodebuild build-for-testing", app)
        self.assertNotIn("xcodebuild test", app)

    def test_telemetry_stack_tests_run_exactly_when_telemetry_runs(self):
        # The Docker tests moved out of the Telemetry job so the two run side
        # by side. A different gate would skip them on a change that runs
        # Telemetry. Branch rules and people read the job name "Telemetry",
        # so it stays.
        gate = re.compile(r"^    if: (.+)$", re.MULTILINE)
        telemetry = self.jobs["telemetry"]
        self.assertIn("    name: Telemetry\n", telemetry)
        self.assertIn("    name: Telemetry stack tests\n", self.jobs["telemetry-stack"])
        for name in ("telemetry-stack", "telemetry-stack-routing"):
            with self.subTest(name):
                stack = self.jobs[name]
                self.assertEqual(needs(stack), {"changes"})
                self.assertEqual(gate.search(stack).group(1), gate.search(telemetry).group(1))
                self.assertIn("needs.changes.outputs.telemetry != 'false'", gate.search(stack).group(1))

    def test_each_telemetry_docker_test_runs_in_one_job(self):
        # One job ran each of these in series. Now three jobs share them. A
        # test left in two jobs runs twice, and a test left in none does not
        # run. The query gateway script runs alone, so its two tests share
        # one image load.
        tests = (
            "run_query_gateway_test.sh",
            "decode_router_integration_test",
            "kafka_integration_test",
            "docker_updater_test",
        )
        docker_jobs = ("telemetry", "telemetry-stack", "telemetry-stack-routing")
        for test in tests:
            with self.subTest(test):
                self.assertNotIn(test, self.jobs["telemetry"])
                self.assertEqual(sum(self.jobs[name].count(test) for name in docker_jobs), 1)
        self.assertIn("run_query_gateway_test.sh --all\n", self.jobs["telemetry-stack"])
        for test in tests[1:]:
            self.assertIn(test, self.jobs["telemetry-stack-routing"])

    def test_telemetry_jobs_have_a_timeout(self):
        # A Docker Compose step that hangs holds a runner for GitHub's default
        # 360 min without a timeout.
        for name in ("telemetry", "telemetry-stack", "telemetry-stack-routing"):
            with self.subTest(name):
                self.assertRegex(self.jobs[name], r"(?m)^    timeout-minutes: \d+$")

    def test_first_fetch_of_each_job_runs_again_after_a_fetch_error(self):
        # The first Bazel command in a job fetches the external repositories.
        # A network error there is not the change, so retry_fetch.sh runs it
        # again once. See tools/ci/README.md.
        steps = {
            "bazel": "- name: Build everything\n",
            "telemetry": "- name: Build all telemetry images\n",
            "telemetry-stack": "- name: Exercise native BEVO firmware",
            "telemetry-stack-routing": "- name: Exercise sign-in, schema routing",
        }
        for job, step in steps.items():
            with self.subTest(job):
                body = self.jobs[job].split(step, 1)[1].split("- name:", 1)[0]
                self.assertIn("bash tools/ci/retry_fetch.sh", body)

    def test_windows_bazel_cache_holds_the_output_root_on_d(self):
        # The cache step must save and restore the directory that Bazel
        # really uses, or every run starts cold. It is on D:, because
        # unpacking it onto C: took 4 to 5 min of each Windows run.
        bazel = self.jobs["bazel"]
        root = re.search(r'echo "startup --output_user_root=(\S+)"', bazel).group(1)
        cache = re.search(r'- name: Cache Bazel\n.*?path: "([^"]+)"', bazel, re.DOTALL).group(1)
        self.assertEqual(root, cache)
        self.assertTrue(root.startswith("D:/"), root)
        self.assertIn(f"tars {root};", bazel)

    def test_telemetry_needs_no_database_secret(self):
        # The stack lives only as long as the job. A stored password is one
        # that a PR can read, and one that fork PRs do not get, so their
        # integration tests would not run.
        block = self.jobs["telemetry"]
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", block)), {"BUILDBUDDY_API_KEY"})
        step = re.search(r"- name: Integration tests\n(.*?)(?=\n\n|\Z)", block, re.DOTALL).group(1)
        self.assertIn("//apps/telemetry:integration_tests", step)
        self.assertNotIn("if:", step)

    def autonomy_caches(self, action):
        """Each autonomy job's `actions/cache/<action>` steps, as text."""
        return {
            name: re.findall(
                rf"^      - name: [^\n]+\n(?:(?!      - ).*\n)*?        uses: actions/cache/{action}@(?:(?!      - ).*\n)*",
                self.jobs[name],
                re.MULTILINE,
            )
            for name in ("autonomy", "autonomy-sanitizers", "autonomy-clang-tidy")
        }

    def test_every_autonomy_job_compiles_through_a_restored_ccache(self):
        # A job that misses one of these parts compiles everything again, and
        # stays green.
        for name, found in self.autonomy_caches("restore").items():
            with self.subTest(name):
                (restore,) = found
                block = self.jobs[name]
                store = re.search(r"^      CCACHE_DIR: (\S+)$", block, re.MULTILINE).group(1)
                self.assertIn(f"          path: {store}\n", restore)
                for language in ("C", "CXX"):
                    self.assertIn(f"      CMAKE_{language}_COMPILER_LAUNCHER: ccache\n", block)
                self.assertLess(block.index(restore), block.index("colcon build"))
                # The key ends in the hash, and the fallback is all before it.
                prefix, _ = re.search(r"key: (.+-)(\$\{\{ hashFiles\(.+\) \}\})\n", restore).groups()
                self.assertIn(f"restore-keys: |\n            {prefix}\n", restore)
                # GitHub refuses a key with a comma, as in the mode's name.
                self.assertNotIn("matrix.mode }}", prefix)

    def test_each_ccache_has_one_writer_that_never_runs_on_hil(self):
        # A store that no job saves stays empty. hil keeps its own store and
        # uploads none, so the autonomy job cannot be the writer.
        saves = self.autonomy_caches("save")
        self.assertEqual({name: len(found) for name, found in saves.items()}, {"autonomy": 0, "autonomy-sanitizers": 1, "autonomy-clang-tidy": 1})
        restores = {name: re.search(r"key: (.+)", found[0]).group(1) for name, found in self.autonomy_caches("restore").items()}
        self.assertEqual(restores["autonomy"], restores["autonomy-clang-tidy"])
        self.assertNotEqual(restores["autonomy"], restores["autonomy-sanitizers"])

    def test_only_runs_outside_prs_save_the_ccache(self):
        # No other PR can read a PR's or a queue run's cache, and each one
        # would push main's out of the repo's 10 GB.
        for name, found in self.autonomy_caches("save").items():
            for save in found:
                with self.subTest(name):
                    self.assertIn("steps.ccache.outputs.cache-hit != 'true'", save)
                    self.assertIn("github.event_name != 'pull_request' && github.event_name != 'merge_group'", save)

    def test_clang_tidy_runs_in_its_own_job(self):
        # ament_clang_tidy labels its test clang_tidy (lhr_cpp's lint_labels
        # test checks it). The autonomy job leaves that label out, and the
        # clang-tidy job runs it alone in the C++ packages, which it takes
        # from sanitize.sh --list (//tools/ci/hil:hil_test checks).
        self.assertEqual(colcon_tests(self.jobs["autonomy"]), [{"-LE": {"clang_tidy"}}])
        self.assertEqual(
            colcon_tests(self.jobs["autonomy-clang-tidy"]),
            [{"--packages-select": {'"${packages[@]}"'}, "-L": {"clang_tidy"}}],
        )

    def test_each_autonomy_test_runs_in_exactly_one_job(self):
        # The autonomy job tests the workspace less the packages it skips and
        # less the labels it leaves out. Each other colcon test selects whole
        # packages, or runs one label alone. Together they must take every
        # skipped package and every left-out label once: none dropped, none
        # run twice.
        runs = {name: found for name, block in self.jobs.items() if (found := colcon_tests(block))}
        (whole,) = runs.pop("autonomy")
        self.assertLessEqual(set(whole), {"--packages-skip", "-LE"})
        packages, labels = [], []
        for name, found in runs.items():
            for options in found:
                if "-L" in options:
                    self.assertEqual(set(options), {"--packages-select", "-L"}, name)
                    labels.append(options["-L"])
                else:
                    self.assertEqual(set(options), {"--packages-select"}, name)
                    packages.append(options["--packages-select"])
        skipped = whole.get("--packages-skip", set())
        self.assertEqual(set().union(*packages), skipped)
        self.assertEqual(sum(map(len, packages)), len(skipped))
        left_out = whole.get("-LE", set())
        self.assertEqual(set().union(*labels), left_out)
        self.assertEqual(sum(map(len, labels)), len(left_out))

    def test_sanitizers_and_clang_tidy_do_not_run_a_failed_test_again(self):
        # A race that a sanitizer finds once is real (docs/testing.md).
        for name in ("autonomy-sanitizers", "autonomy-clang-tidy"):
            with self.subTest(name):
                self.assertNotIn("run_tests.py", self.jobs[name])
                self.assertNotIn("--retest-until-pass", self.jobs[name])
        self.assertIn("--retest-until-pass 1", self.jobs["autonomy"])


class ActionPinTest(unittest.TestCase):
    """Every workflow names its actions by commit."""

    def test_every_action_is_pinned_to_a_commit(self):
        # The owner of an action can move a tag to new code, which then runs
        # here with this repo's secrets. A commit SHA cannot move. Dependabot
        # reads the version from the comment and updates both.
        workflows = sorted(ci_yml_path().parent.glob("*.yml"))
        self.assertGreater(len(workflows), 1)
        uses = [
            (path.name, line.strip())
            for path in workflows
            for line in path.read_text(encoding="utf-8").splitlines()
            if re.match(r"\s*(- )?uses:", line)
        ]
        self.assertTrue(uses)
        for name, line in uses:
            with self.subTest(workflow=name, line=line):
                self.assertRegex(line, r"uses: [\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$")


class BazelrcUserTest(unittest.TestCase):
    """How ci.yml writes .bazelrc.user when a run has no BuildBuddy key.

    Fork and Dependabot PRs get no secrets, so they take this path. A PR from
    this repo does not, so only these tests catch a break in it before a
    Dependabot PR goes red."""

    def setUp(self):
        self.text = ci_yml()
        self.jobs = jobs(self.text)

    def test_local_config_is_a_build_line(self):
        # .bazelrc defines `local` only for build and test. `common
        # --config=local` made `bazel query` and `bazel shutdown` fail with
        # "Config value 'local' is not defined", so Bazel (Windows) and the
        # firmware memory summary failed on every Dependabot PR.
        lines = re.findall(r"^\s*echo \"(\S+) --config=local\"", self.text, re.MULTILINE)
        self.assertTrue(lines)
        self.assertEqual(set(lines), {"build"})

    def test_local_linux_build_unblocks_the_sandbox(self):
        # Without user namespaces, Bazel's Linux sandbox falls back to one that
        # keeps the network, and //tools/hermetic:network_off_test fails.
        configure = re.search(
            r"- name: Configure Bazel\n.*?(?=\n      - )", self.jobs["bazel"], re.DOTALL
        ).group(0)
        no_key = configure[configure.index("else") :]
        self.assertIn('"$RUNNER_OS" = Linux', no_key)
        self.assertIn("sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0", no_key)


class MainTest(unittest.TestCase):
    def run_main(self, stdin, *args):
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(stdin)), contextlib.redirect_stdout(out):
            changes.main(list(args))
        return out.getvalue().splitlines()

    def test_prints_github_output_lines(self):
        lines = self.run_main(VIEWER + "src/app/page.tsx\n", "--event", "pull_request")
        self.assertEqual(len(lines), len(ALL_AREAS))
        self.assertIn("viewer=true", lines)
        self.assertIn("bazel=false", lines)
        self.assertIn("telemetry=false", lines)

    def test_everything_flag(self):
        lines = self.run_main("", "--event", "push", "--everything")
        self.assertEqual(sorted(lines), sorted(f"{a}=true" for a in ALL_AREAS))

    def test_already_tested_flag(self):
        lines = self.run_main("autonomy/ros2/src/x.py\n", "--event", "merge_group", "--already-tested")
        self.assertEqual(sorted(lines), sorted(f"{a}=false" for a in ALL_AREAS))

    def test_already_tested_flag_refuses_other_events(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_main("autonomy/ros2/src/x.py\n", "--event", "pull_request", "--already-tested")

    def test_merge_group_prints_gated_lines(self):
        lines = self.run_main("autonomy/ros2/src/x.py\n", "--event", "merge_group")
        self.assertIn("autonomy=true", lines)
        self.assertIn("bazel=false", lines)


if __name__ == "__main__":
    unittest.main()
