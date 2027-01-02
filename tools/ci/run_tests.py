"""Runs a test command in CI and reports each flaky test.

A flaky test fails and then passes with no change to the code. CI runs a
failed test one more time, so a flake does not stop a PR. This script puts
each flake on the summary page of the run, so that somebody fixes it. It
keeps the exit status of the command.

    run_tests.py bazel test //...            # Bazel runs a failed test again (.bazelrc)
    run_tests.py colcon test ...             # colcon does too (--retest-until-pass)
    run_tests.py --retry go test ./pkg/...   # this script runs the command again

Use --retry only for a runner that cannot run a failed test again by itself.
docs/testing.md says which tests CI does not run again.
"""

import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

LOG_LINES = 40
BAZEL_FLAKE = re.compile(r"^(//\S+)\s+FLAKY, failed in ")
COLCON_PACKAGE = re.compile(r"^--- output: (\S+)$")
CTEST_FAILURE = re.compile(r"^\s+\d+ - (.+) \(.+\)$")
# pytest puts " - " and the error after the name. A name in brackets can hold one too.
PYTEST_RESULT = re.compile(r"^(RERUN|FAILED|ERROR) ([^\s\[]+(?:\[.*?\](?= - |$))?)")


def run(command):
    """Runs a command, shows its output as it comes, and returns it too."""
    lines = []
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
        for line in process.stdout:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
            lines.append(line.decode("utf-8", "replace").rstrip("\r\n"))
    return process.returncode, lines


def tail(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").splitlines()[-LOG_LINES:]
    except OSError as error:
        return [f"Cannot read the log of the failed try: {error}"]


def bazel_flakes(lines):
    """Each test that Bazel calls FLAKY, with the end of its first failed log."""
    flakes = {}
    for number, line in enumerate(lines):
        if match := BAZEL_FLAKE.match(line):
            # Bazel indents the paths of the failed logs below the test.
            logs = []
            for below in lines[number + 1 :]:
                if not below.startswith("  "):
                    break
                if below.endswith(".log"):
                    logs.append(below.strip())
            flakes[match[1]] = tail(logs[0]) if logs else []
    return flakes


def colcon_flakes(lines):
    """Each test that failed in one try of its package and not in the next one.

    Needs --event-handlers console_cohesion+, which prints one block for each
    package, and --pytest-args -rRfE, which lists pytest's reruns."""
    package = None
    in_failures = False
    ctest = Counter()
    pytest = {"RERUN": set(), "FAILED": set(), "ERROR": set()}
    for line in lines:
        if match := COLCON_PACKAGE.match(line):
            package = match[1]
        elif line == "---":
            package = None
        elif package is None:
            continue
        elif line == "The following tests FAILED:":
            in_failures = True
            continue
        elif in_failures and (match := CTEST_FAILURE.match(line)):
            ctest[f"{package}: {match[1]}"] += 1
            continue
        elif match := PYTEST_RESULT.match(line):
            pytest[match[1]].add(f"{package}: {match[2]}")
        in_failures = False
    # ctest lists a test once for each try that failed, and CI gives it two.
    once = [name for name, failures in ctest.items() if failures == 1]
    return {name: [] for name in once + sorted(pytest["RERUN"] - pytest["FAILED"] - pytest["ERROR"])}


def report(flakes):
    """A warning for each flake, and its log on the summary page of the run."""
    summary = ["### Flaky tests", "", "These tests failed, and then passed with no change. Fix them.", ""]
    for name, log in flakes.items():
        print(f"::warning title=Flaky test::{name} failed, and then passed on the second try. Fix it.")
        if log:
            summary += [f"<details><summary><code>{name}</code></summary>", "", "````", *log, "````", "</details>", ""]
        else:
            summary += [f"- `{name}`"]
    sys.stdout.flush()
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as page:
            page.write("\n".join(summary) + "\n\n")


def main(args):
    retry = args[:1] == ["--retry"]
    command = args[1:] if retry else args
    if not command or command[0].startswith("-"):
        print("usage: run_tests.py [--retry] <command> [args...]", file=sys.stderr)
        return 2
    status, lines = run(command)
    flakes = {**bazel_flakes(lines), **colcon_flakes(lines)}
    if retry and status != 0:
        print("run_tests.py: the command failed. It runs one more time.", flush=True)
        status, _ = run(command)
        if status == 0:
            flakes[" ".join(command)] = lines[-LOG_LINES:]
    if flakes:
        report(flakes)
    # A command that a signal ended has a negative status here.
    return status if status >= 0 else 128 - status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
