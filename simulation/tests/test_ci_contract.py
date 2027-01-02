import importlib.util
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

SIM = Path(__file__).resolve().parents[1]
WORKFLOWS = SIM.parent / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
WORKFLOW = WORKFLOWS / "simulation.yml"
FAST_JOB = "sim-fast"
# run_tests.py reports a test that passed only on its second try.
UNIT_COMMAND = "python3 ../tools/ci/run_tests.py make unit"
SMOKE_STEP = "Check that BobSim loads the vehicle"
FAST_MAKE_TARGETS = {"build", "smoke", "unit", "check-vehicle"}
CAR_JOBS = ("four-post", "full-regeneration")
CAR_MAKE_TARGETS = {"build", "car", "four-post-acceptance"}
STANDARD_EVALS = {
    "standard-eval-ramp-steer",
    "standard-eval-steady-state",
    "standard-eval-transient",
    "standard-eval-four-post",
    "standard-eval-all",
}
CAR_INPUTS = ["vehicle/vehicle.yml", "simulation/bobsim", "simulation/tools/car.py", ".github/workflows/ci.yml"]
FMU_INPUTS = ["vehicle/vehicle.yml", "simulation/bobsim", "simulation/tools/build_fmu.py", "simulation/tools/compare_fmu.py",
              "simulation/tools/fmu_model.py", "simulation/tools/invalidation.py", ".github/workflows/ci.yml"]
NOT_CAR_INPUTS = ["simulation/docs/bobsim.md", "simulation/studies/front-ackermann/README.md", "simulation/bobsim.md"]


def _dry_run(target, *args):
    result = subprocess.run(  # noqa: PLW1510 pre-existing when the lint gate went on
        ["make", "-n", target, "COMPOSE=compose", *args], cwd=SIM, capture_output=True, text=True
    )
    assert result.returncode == 0, f"make -n {target} failed:\n{result.stderr}"
    return result.stdout


@pytest.mark.parametrize("target", ["init", "bump-bobsim"])
def test_submodule_checkouts_keep_lf_and_long_paths(target):
    commands = _dry_run(target, "REF=HEAD").splitlines()
    update = max(i for i, line in enumerate(commands) if "submodule update" in line)
    assert any(
        "submodule foreach --recursive" in line and "core.autocrlf false" in line and "core.longpaths true" in line
        for line in commands[update + 1:]
    ), (
        f"make {target} gets nested submodules but does not set core.autocrlf false and "
        "core.longpaths true in them. Plain git then reports BobLib as changed on Windows."
    )


def _make_calls(job):
    return [
        (target, args.strip())
        for step in job["steps"]
        for target, args in re.findall(r"\bmake\s+(\S+)([^\n]*)", step.get("run", ""))
    ]


def _step_index(job, text):
    matches = [index for index, step in enumerate(job["steps"]) if text in step.get("run", "")]
    assert matches, f"No step runs {text!r}."
    return matches[0]


@pytest.fixture(scope="module")
def workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ci_jobs():
    return yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]


@pytest.fixture(scope="module")
def jobs(workflow, ci_jobs):
    assert not set(workflow["jobs"]) & set(ci_jobs), "simulation.yml and ci.yml share a job id."
    return {**workflow["jobs"], **ci_jobs}


@pytest.fixture(scope="module")
def fast_job(ci_jobs):
    assert FAST_JOB in ci_jobs, f"{CI.name} has no {FAST_JOB} job. It has {sorted(ci_jobs)}."
    return ci_jobs[FAST_JOB]


def test_make_smoke_only_loads_the_vehicle():
    commands = _dry_run("smoke")
    assert "tools/check_vehicle.py" in commands
    assert "pytest" not in commands


def test_make_unit_checks_bobsim_after_the_tests():
    commands = _dry_run("unit")
    assert "pytest" in commands
    assert "LHRE_REQUIRE_GIT" in commands
    assert "git -C bobsim status" in commands
    assert commands.index("pytest") < commands.index("git -C bobsim status")



def _unit_run(coverage):
    """The shell that make unit runs in the container, for COVERAGE=coverage."""
    result = subprocess.run(  # noqa: PLW1510 the returncode is asserted below
        [
            "make", "-s", "--no-print-directory", "COMPOSE=compose", f"COVERAGE={coverage}",
            "--eval", "print-unit-run: ; @printf '%s\\n' '$(UNIT_RUN)'", "print-unit-run",
        ],
        cwd=SIM, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


# Stand-ins for uv and python, so the recipe runs here without coverage.py.
# PYTEST_STATUS is what the tests return; REPORT_FAILS makes the report die
# after writing half a table.
_FAKE_UV = """#!/bin/sh
exit "${UV_STATUS:-0}"
"""
_FAKE_PYTHON = """#!/bin/sh
case "$*" in
  *"coverage report"*)
    echo "| partial"
    [ -z "$REPORT_FAILS" ] || exit 1
    echo "| tools | 92% |" ;;
  *"coverage combine"*) ;;
  *) exit "${PYTEST_STATUS:-0}" ;;
esac
"""


def _run_unit_recipe(tmp_path, *, uv_status=0, pytest_status=0, report_fails=False, stale_report=True):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("uv", _FAKE_UV), ("python", _FAKE_PYTHON)):
        path = bin_dir / name
        path.write_text(body)
        path.chmod(0o755)
    out = tmp_path / "out"
    out.mkdir()
    if stale_report:
        (out / "coverage.md").write_text("| stale | 10% |\n")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "UV_STATUS": str(uv_status),
        "PYTEST_STATUS": str(pytest_status),
        "REPORT_FAILS": "1" if report_fails else "",
    }
    result = subprocess.run(  # noqa: PLW1510 callers assert on the returncode
        ["sh", "-c", _unit_run(1)], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    report = out / "coverage.md"
    return result, report.read_text() if report.exists() else None, sorted(p.name for p in out.iterdir())


def test_make_unit_without_coverage_runs_plain_pytest():
    script = _unit_run("")
    assert "pytest" in script
    assert "coverage" not in script
    assert "--reruns" not in script, "A local run must show a flake, not run it again."


def test_make_unit_with_coverage_runs_a_failed_test_once_more():
    assert "--reruns 1 -raR;" in _unit_run(1), "run_tests.py finds a flake only in the list that -rR prints."


def test_make_unit_with_coverage_writes_a_whole_report_and_keeps_the_tests_status(tmp_path):
    result, report, files = _run_unit_recipe(tmp_path, pytest_status=3)
    assert result.returncode == 3, "the tests' status is lost behind the report"
    assert report == "| partial\n| tools | 92% |\n"
    assert "coverage.md.tmp" not in files


def test_make_unit_leaves_no_report_when_the_report_fails(tmp_path):
    result, report, files = _run_unit_recipe(tmp_path, report_fails=True)
    assert result.returncode == 0, "a failed report must not fail the tests"
    assert report is None, f"CI would publish this as current coverage: {report!r}"
    assert "coverage.md.tmp" not in files


def test_make_unit_without_the_wheel_drops_the_old_report(tmp_path):
    result, report, _ = _run_unit_recipe(tmp_path, uv_status=1, pytest_status=2)
    assert result.returncode == 2
    assert report is None, "a report from an earlier run would read as this run's"


def test_fast_job_runs_make_unit_with_coverage_and_publishes_the_report(fast_job):
    steps = [step for step in fast_job["steps"] if step.get("run", "").strip() == UNIT_COMMAND]
    assert len(steps) == 1
    assert str(steps[0].get("env", {}).get("COVERAGE")) == "1", "CI runs make unit without coverage."
    unit = fast_job["steps"].index(steps[0])
    published = [
        index for index, step in enumerate(fast_job["steps"])
        if "out/coverage.md" in step.get("run", "") and "GITHUB_STEP_SUMMARY" in step.get("run", "")
    ]
    assert published and published[0] > unit, "No step after make unit puts out/coverage.md on the summary."
    assert "cancelled()" in str(fast_job["steps"][published[0]].get("if", "")), (
        "The report must publish when the tests fail too."
    )


def test_make_test_runs_smoke_then_unit():
    commands = _dry_run("test")
    assert "tools/check_vehicle.py" in commands
    assert "pytest" in commands
    assert commands.index("tools/check_vehicle.py") < commands.index("pytest")


def test_fast_job_runs_smoke_and_unit_as_separate_steps(fast_job):
    runs = {step.get("name"): step.get("run", "").strip() for step in fast_job["steps"]}
    assert runs.get(SMOKE_STEP) == "make smoke"
    unit_steps = [name for name, run in runs.items() if run == UNIT_COMMAND]
    assert len(unit_steps) == 1 and unit_steps[0] != SMOKE_STEP


def test_fast_job_runs_only_fast_make_targets(fast_job):
    targets = {
        target
        for step in fast_job["steps"]
        for target in re.findall(r"\bmake\s+(\S+)", step.get("run", ""))
    }
    assert targets <= FAST_MAKE_TARGETS, f"The fast job runs {sorted(targets - FAST_MAKE_TARGETS)}."


def test_fast_job_fails_when_git_checks_cannot_run(fast_job):
    assert str(fast_job.get("env", {}).get("LHRE_REQUIRE_GIT")) == "1"


def _check_vehicle_step(fast_job):
    steps = [step for step in fast_job["steps"] if re.search(r"\bmake\s+check-vehicle\b", step.get("run", ""))]
    assert len(steps) == 1, "The fast job does not run make check-vehicle, so CI never checks bundle_id immutability."
    return steps[0]


def test_pull_requests_check_bundle_immutability_against_the_base_branch(fast_job):
    step = _check_vehicle_step(fast_job)
    assert "github.event_name == 'pull_request'" in str(step.get("if", ""))
    run = step["run"]
    assert re.search(r"\bBASE=\S*GITHUB_BASE_REF", run), "make check-vehicle needs BASE set to the base branch."
    fetch = re.search(r"\bgit fetch\b.*GITHUB_BASE_REF", run)
    assert fetch and fetch.start() < run.index("make check-vehicle"), "The step must fetch the base branch first."


def _check_vehicle_branches(run):
    # One branch for each event, in this order, so a swapped test fails.
    branch = re.search(
        r'if \[ "\$GITHUB_EVENT_NAME" = pull_request \]; then\n(.*?)\n\s*'
        r'elif \[ "\$GITHUB_EVENT_NAME" = merge_group \]; then\n(.*?)\n\s*'
        r'elif \[ "\$GITHUB_REF" = refs/heads/main \]; then\n(.*)\n\s*fi\s*\Z',
        run,
        re.S,
    )
    assert branch, "The step must choose the base by event: pull_request, then merge_group, then a push to main."
    return branch.group(1), branch.group(2), branch.group(3)


def test_merge_queue_checks_bundle_immutability_against_the_merge_group_parent(fast_job):
    # The parent commit has every PR merged since this PR's own run, so a
    # bundle_id that one of them took fails in the queue, not on main.
    step = _check_vehicle_step(fast_job)
    assert "github.event_name == 'merge_group'" in str(step.get("if", "")), "The merge queue skips the bundle check."
    assert step.get("env", {}).get("QUEUE_BASE") == "${{ github.event.merge_group.base_sha }}"
    pr, queue, push = _check_vehicle_branches(step["run"])
    check = re.search(r'\bmake\s+check-vehicle\s+BASE="\$QUEUE_BASE"', queue)
    assert check, "In the merge queue, make check-vehicle needs BASE set to the merge group's parent commit."
    fetch = re.search(r'\bgit fetch\b[^\n]*"\$QUEUE_BASE"', queue)
    assert fetch and fetch.start() < check.start(), "The step must fetch the merge group's parent commit first."
    assert "GITHUB_BASE_REF" in pr and "QUEUE_BASE" not in pr and "PUSH_BEFORE" not in pr
    assert "GITHUB_BASE_REF" not in queue and "PUSH_BEFORE" not in queue


def test_pushes_check_bundle_immutability_against_the_commit_before(fast_job):
    # An admin merge skips the merge queue, so two PRs can each pass and take
    # the same bundle_id. The push run of the second one must fail on main.
    # Only main blocks force-pushes, so only there does the commit before a
    # push exist. If an admin force-push loses it, the step warns and skips.
    step = _check_vehicle_step(fast_job)
    assert "github.event_name == 'push'" in str(step.get("if", "")), "Pushes skip the bundle check."
    assert step.get("env", {}).get("PUSH_BEFORE") == "${{ github.event.before }}"
    _, _, push = _check_vehicle_branches(step["run"])
    check = re.search(r'\bmake\s+check-vehicle\s+BASE="\$PUSH_BEFORE"', push)
    assert check, "On a push, make check-vehicle needs BASE set to the commit before the push."
    fetch = re.search(r'\bgit fetch\b[^\n]*"\$PUSH_BEFORE"', push)
    assert fetch and fetch.start() < check.start(), "The step must fetch the commit before the push first."
    assert "GITHUB_BASE_REF" not in push and "QUEUE_BASE" not in push
    lost = re.search(r'if ! git fetch\b[^\n]*"\$PUSH_BEFORE"; then\n(.*?)\n\s*fi', push, re.S)
    assert lost and "::warning::" in lost.group(1) and "exit 0" in lost.group(1), (
        "A lost commit before the push must give a warning, not fail main."
    )


def test_make_car_and_the_acceptance_have_targets():
    assert "tools/car.py" in _dry_run("car", "T=standard-eval-four-post")
    acceptance = _dry_run("four-post-acceptance", "T=standard-eval-four-post")
    assert "tools/four_post_acceptance.py out/car/standard-eval-four-post" in acceptance
    candidate = _dry_run("four-post-acceptance", "VEHICLE=out/stiff/vehicle.yml")
    assert "-e BOBSIM_VEHICLE=out/stiff/vehicle.yml " in candidate
    assert "tools/four_post_acceptance.py out/car/standard-eval-four-post--stiff" in candidate


def test_four_post_job_runs_make_car_then_the_acceptance(jobs):
    job = jobs["four-post"]
    calls = _make_calls(job)
    assert {target for target, _ in calls} <= CAR_MAKE_TARGETS, calls
    assert ("car", "T=standard-eval-four-post") in calls
    assert ("four-post-acceptance", "T=standard-eval-four-post") in calls
    assert _step_index(job, "make car") < _step_index(job, "make four-post-acceptance")


def _changes_classifier():
    """tools/ci/changes.py, which the Changes job runs to set its outputs."""
    path = SIM.parent / "tools" / "ci" / "changes.py"
    spec = importlib.util.spec_from_file_location("lhre_ci_changes", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_four_post_job_runs_only_when_the_car_inputs_change(jobs):
    job = jobs["four-post"]
    assert job["needs"] == "changes"
    assert "needs.changes.outputs.car != 'false'" in job["if"]
    assert "tools/ci/changes.py" in "".join(step.get("run", "") for step in jobs["changes"]["steps"])
    classify = _changes_classifier().classify
    for path in CAR_INPUTS:
        assert classify([path], "pull_request")["car"], f"The four-post job does not run when {path} changes."
    for path in NOT_CAR_INPUTS:
        assert not classify([path], "pull_request")["car"], f"The four-post job runs when only {path} changes."


def test_lite_fmu_job_builds_both_fmus_then_compares_them(jobs):
    job = jobs["lite-fmu"]
    assert [target for target, _ in _make_calls(job)] == ["fmu-source", "fmu", "fmu-legacy", "fmu-compare"]
    assert "--vehicle" not in _dry_run("fmu")
    assert "--vehicle assembled" in _dry_run("fmu-legacy")
    assert "tools/compare_fmu.py" in _dry_run("fmu-compare")
    assert job["needs"] == "changes"
    assert "needs.changes.outputs.fmu != 'false'" in job["if"]
    classify = _changes_classifier().classify
    for path in FMU_INPUTS:
        assert classify([path], "pull_request")["fmu"], f"The lite-fmu job does not run when {path} changes."


def test_lite_fmu_job_uploads_only_the_comparison(jobs):
    # An FMU holds the restricted tire coefficients.
    uploads = [step for step in jobs["lite-fmu"]["steps"] if "upload-artifact" in step.get("uses", "")]
    assert [step["with"]["path"] for step in uploads] == ["simulation/out/fmu-compare.json"]


@pytest.mark.parametrize("name", CAR_JOBS)
def test_car_jobs_upload_the_run_record_but_no_tire_file(jobs, name):
    uploads = [step for step in jobs[name]["steps"] if "upload-artifact" in step.get("uses", "")]
    assert len(uploads) == 1
    assert "!cancelled()" in uploads[0]["if"]
    paths = uploads[0]["with"]["path"].split()
    for wanted in ("identity.json", "vehicle.yml", "run.log", "manifest.json", "*metrics*"):
        assert any(path.endswith(wanted) for path in paths), f"{name} does not upload {wanted}."
    assert "!simulation/out/car/**/*.tir" in paths
    assert not [path for path in paths if path.endswith(".tir") and not path.startswith("!")]


def test_full_regeneration_runs_only_standard_evaluations_on_a_schedule_or_by_hand(workflow, jobs):
    triggers = workflow.get("on", workflow.get(True))
    assert triggers["schedule"], f"{WORKFLOW.name} has no schedule."
    assert triggers["workflow_dispatch"]["inputs"]["full_regeneration"]["default"] is False
    job = jobs["full-regeneration"]
    assert "pull_request" not in job["if"] and "push" not in job["if"]
    assert "schedule" in job["if"] and "inputs.full_regeneration" in job["if"]
    calls = _make_calls(job)
    assert {target for target, _ in calls} <= CAR_MAKE_TARGETS, calls
    evals = {args.removeprefix("T=") for target, args in calls if target == "car"}
    assert evals and evals <= STANDARD_EVALS, evals
    text = yaml.safe_dump(job)
    for forbidden in ("opt-", "envelope", "make study", "lap-eval", "sweep"):
        assert forbidden not in text, f"full-regeneration runs {forbidden}."


def test_only_the_car_jobs_run_bobsim_targets(jobs):
    for name, job in jobs.items():
        if name in CAR_JOBS:
            continue
        targets = {target for target, _ in _make_calls(job)}
        assert not targets & {"car", "bobsim", "records"}, f"{name} runs {sorted(targets)}."
