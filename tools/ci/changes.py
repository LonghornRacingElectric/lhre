"""Decides which CI areas a change touches, for the `Changes` job in ci.yml.

Reads the changed paths on stdin, one per line (renamed files' old paths
included), and prints one `<area>=true|false` line per area, the format
GitHub's $GITHUB_OUTPUT takes. See README.md for what each area gates.
"""

import argparse
import os
import re
import sys

# The workflow and this classifier decide what runs, and run_tests.py gives the
# exit status of most test steps. So a change to one of them
# runs every path-gated job and shows the whole effect on its own PR.
_SELF = r"\.github/workflows/ci\.yml$|tools/ci/(changes|run_tests)\.py$"

# The image that only the autonomy jobs run in. A PR moves its digest in
# ci.yml, and that alone cannot change the FMUs. Their job takes 9 minutes.
_AUTONOMY_IMAGE = re.compile(r"[+-] +image: ghcr\.io/longhornracingelectric/autonomy-ci@sha256:[0-9a-f]{64}")
_CI_YML = ".github/workflows/ci.yml"

# Events whose file list can skip a job. Any other event runs every area,
# even with a list, so a new trigger in ci.yml must be added here with a
# test. In the merge queue (merge_group) a wrong skip puts unchecked code
# on main with nobody watching, so this list is explicit.
PATH_GATED_EVENTS = {"pull_request", "push", "merge_group"}

# Area -> paths that make its jobs run, matched from the start of the path.
AREAS = {
    # init_bobsim.sh fetches BobSim for the sim, car and autonomy jobs here.
    # simulation-next.yml lists it in its own PR paths.
    # The BeamNG generator reads vehicle/autonomy.yml through vehicle/loader/,
    # so both run the sim job. FourPost reads neither.
    "sim": r"simulation/|vehicle/|\.gitmodules$|tools/ci/init_bobsim\.sh$",
    "runner": r"apps/job_runner/",
    "car": r"vehicle/(?!autonomy\.yml$|loader/)|simulation/bobsim$|simulation/tools/|simulation/Makefile$|simulation/docker-compose\.yml$|tools/ci/init_bobsim\.sh$",
    # The two FMUs of our car. The builds take minutes, so not all of simulation/.
    "fmu": r"vehicle/(?!autonomy\.yml$|loader/)|simulation/bobsim$|simulation/tools/(build_fmu|compare_fmu|fmu_model|invalidation)\.py$|simulation/Makefile$|simulation/docker-compose\.yml$|tools/ci/init_bobsim\.sh$",
    # The FMU plant loads three files of simulation/tools/ when it starts.
    # Every autonomy job runs the image's install script. No autonomy job reads
    # the iPhone app or the website. A Markdown page alone skips them, because
    # they take about 25 min. Two tests read pages: lhr_phone_estop's reads the
    # protocol page, which still counts, and lhr_mission_manager's
    # test_mission_docs.py also runs in the Docs job.
    "autonomy": r"autonomy/docs/plans/phone-estop-protocol\.md$|autonomy/(?!ios/|website/|.*\.md$)|simulation/bobsim$|simulation/tools/(fmu_model|fmu_tires|private_tire)\.py$|vehicle/(?!.*\.md$)|tools/ci/autonomy_image/install_deps\.sh$|tools/ci/init_bobsim\.sh$",
    # The app's tests also run the Python reference checker and its vectors, and
    # compare the fault names with the list in lhr_safety. The Mac job is slow,
    # and no test reads a page, so a page skips it.
    "ios": r"autonomy/(?:ios|ros2/src/lhr_phone_estop)/(?!.*\.md$)|autonomy/ros2/src/lhr_safety/include/lhr_safety/monitors\.hpp$",
    "bevo": r"apps/BEVO/|apps/telemetry/schema_registry/|lib/spec/|lib/codegen/telemetry/|lib/telemetry/|platforms/|toolchains/|MODULE\.bazel$|MODULE\.bazel\.lock$",
    "docs": r".*\.md$|docs/|tools/docs/|mkdocs\.yml$|pyproject\.toml$|uv\.lock$",
    "telemetry": r"apps/telemetry/|apps/BEVO/|boards/VCU/|lib/spec/|lib/codegen/telemetry/|lib/telemetry/",
    "viewer": r"apps/telemetry/|apps/BEVO/|lib/spec/|lib/codegen/telemetry/|lib/telemetry/",
    "kafka_plugin": r"apps/telemetry/stack/ingest/grafana-kafka-datasource/",
    "logsync": r"apps/telemetry/stack/logsync/",
    "website": r"autonomy/website/",
}

# Areas built by Bazel, which never reads the viewer's npm app.
_BAZEL_AREAS = {"bazel", "telemetry"}

# Bazel ignores these (.bazelignore); every other path is a Bazel input,
# except the root mkdocs.yml, which no target reads. Many new docs pages
# add a nav line there, so that line alone must not run the Bazel jobs.
_OUTSIDE_BAZEL = re.compile(r"(autonomy|simulation)/|mkdocs\.yml$")

# The root docs/ has no Bazel package, and no target globs or names a file
# in it. An ADR or a repo-wide page alone ran both Bazel legs. A BUILD or
# .bzl file there would make a package, so it still counts.
_DOCS = "docs/"
_BAZEL_FILE = re.compile(r".*(/BUILD|/BUILD\.bazel|\.bzl)$")

_VIEWER = "apps/telemetry/analysis/database/viewer_tool/"
# Inside the viewer, Bazel still reads Python (//apps/telemetry/analysis:
# analysis_lib globs **/*.py, which takes in get_schema.py) and would read
# a BUILD or .bzl file, since that changes the package and its globs.
_VIEWER_BAZEL_INPUT = re.compile(r".*(\.py|/BUILD|/BUILD\.bazel|\.bzl)$")


def viewer_only(path):
    """True for a viewer file no Bazel target reads."""
    return path.startswith(_VIEWER) and not _VIEWER_BAZEL_INPUT.match(path)


def docs_only(path):
    """True for a file under the root docs/ that no Bazel target reads."""
    return path.startswith(_DOCS) and not _BAZEL_FILE.match(path)


def moves_only_the_autonomy_image(patch):
    """True if every changed line in ci.yml's patch is the autonomy image's digest.

    GitHub leaves the patch out when it is too large. An empty patch is False.
    """
    changed = [line for line in patch.splitlines() if line[:1] in ("+", "-")]
    return bool(changed) and all(_AUTONOMY_IMAGE.fullmatch(line) for line in changed)


def classify(paths, event, everything=False, already_tested=False, ci_patch=""):
    """Returns {area: bool}. `event` is the GitHub event name.

    `ci_patch` is GitHub's patch of ci.yml, if the change has one.

    `already_tested` is for a queue run whose exact tree passed a PR run
    (tested_tree.py). That run checked every area that this one would, on
    the same files, so this run skips them all.
    """
    if already_tested and event != "merge_group":
        raise ValueError("already_tested is only for merge_group runs")
    paths = [p for p in paths if p]
    # No list means the API answer was odd, not that nothing changed.
    everything = everything or not paths or event not in PATH_GATED_EVENTS
    bazel_paths = [p for p in paths if not viewer_only(p) and not docs_only(p)]
    out = {"bazel": everything or any(not _OUTSIDE_BAZEL.match(p) for p in bazel_paths)}
    for area, pattern in AREAS.items():
        regex = re.compile(f"(?:{pattern}|{_SELF})")
        candidates = bazel_paths if area in _BAZEL_AREAS else paths
        if area == "fmu" and moves_only_the_autonomy_image(ci_patch):
            candidates = [p for p in candidates if p != _CI_YML]
        out[area] = everything or any(regex.match(p) for p in candidates)
    # The weekly run leaves FourPost to simulation.yml's full regeneration.
    if event == "schedule":
        out["car"] = False
    if already_tested:
        out = dict.fromkeys(out, False)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", required=True, help="github.event_name")
    parser.add_argument("--everything", action="store_true", help="run every area")
    parser.add_argument(
        "--already-tested",
        action="store_true",
        help="skip every area: a PR run passed on this queue run's exact tree",
    )
    args = parser.parse_args(argv)
    if args.already_tested and args.event != "merge_group":
        parser.error("--already-tested is only for --event merge_group")
    paths = sys.stdin.read().splitlines()
    areas = classify(paths, args.event, args.everything, args.already_tested, os.environ.get("CI_PATCH", ""))
    for area, on in areas.items():
        print(f"{area}={'true' if on else 'false'}")


if __name__ == "__main__":
    main()
