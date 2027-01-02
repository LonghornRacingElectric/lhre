# Testing

More of this repo's code and reviews are written by agents. A reviewer
can't re-derive every line, so CI has to catch what a reviewer would have.
This page is the contract: what every change must ship with, what "a good
test" means here, and which gate catches what.
[ADR-017](architecture/017-tests-gate-merges.md) records why.

## What every change ships with

- **A behavior change ships with a test that fails without it.** Bug fixes
  get a regression test; new logic gets tests for its edges (limits,
  saturation, faults, units), not only the happy path.
- **Changed lines run under a test.** No percent is enforced, but aim for
  nearly every line a PR adds or changes to be covered; CI reports the
  number on every PR ([coverage](../tools/coverage/README.md)), and a
  reviewer asks about a low one.
- **Big overhauls go tests first.** Land a PR that pins today's behavior
  with tests, then the refactor on top, so the refactor's diff shows
  whether behavior moved.
- **Tests are never weakened to get green.** Don't delete, skip, loosen a
  tolerance, widen a size budget, add `flaky = True`, or add a lint
  suppression to make CI pass. If a test is wrong, fix it in its own
  commit and say why in the PR.
- **Tests are hermetic.** See below. A test that passes on your machine
  and fails on CI (or the other way round) is a broken test.

## Hermetic tests

A hermetic test gives the same answer on every machine, every run, with
no network. Concretely:

- **No network.** Unit tests never reach the internet or a service. Fake
  the boundary (LHAL host fakes for firmware, synthetic files for
  simulation tools). Bazel enforces it: tests run in a sandbox with only
  loopback, and [`//tools/hermetic:network_off_test`](../tools/hermetic/README.md)
  fails if that ever stops being true. Tests that truly need a service
  (the telemetry integration suite) are tagged `manual` + `local` and run
  in their own CI job.
- **No wall clock.** Inject time. Firmware code takes ticks from LHAL;
  Python takes a clock argument or a fixed timestamp.
- **No unseeded randomness.** Seed it, and put the seed in the test.
- **No absolute or home paths.** Read inputs from runfiles (Bazel) or the
  test's own directory; write only to the test's temp dir
  (`TEST_TMPDIR`, pytest's `tmp_path`).
- **Pinned inputs.** Dependencies come from lockfiles
  (`MODULE.bazel.lock`, `requirements_lock.txt`, `uv.lock`), never from a
  fetch at test time.

## Flaky tests

A flaky test fails and then passes with no change to the code. CI runs a
failed test one more time. If it passes, the job passes, and the summary page
of the run lists the test under **Flaky tests**. If it fails again, the job
fails.

You get this with no change to your test, because each runner's shared config
has it:

| Runner | Where the second try is set |
| ------ | --------------------------- |
| Bazel | `test:ci` in `.bazelrc` |
| `colcon test` (gtest and pytest) | `--retest-until-pass` in `ci.yml` |
| Vitest, Playwright | `retry` or `retries` in the config file of the app |
| Simulation pytest | `--reruns` in `simulation/Makefile`, with `COVERAGE=1` as in CI |
| `unittest`, `node --test`, Go, jest | [`run_tests.py --retry`](../tools/ci/README.md#run_testspy-report-the-flaky-tests) in `ci.yml` |

These tests get one try, because a result that changes there is a bug in the
code and not in the test:

- **Firmware**: everything in `boards/`, `drivers/` and `lib/codegen/cpp/`.
  These tests use fakes for time and hardware, so they give the same result
  each time.
- **Sanitizers**: UBSan, ASan and TSan, in Bazel and in autonomy. A data race
  that shows once is real. So each autonomy gtest also runs once with no
  second try.
- **The iPhone e-stop app's logic tests.**

Your machine does not run a failed test again, so you see a flake when you
write it. To look for one, run `bazel test --runs_per_test=50 <target>`.

A second try keeps a flake from stopping other people. It does not fix the
test. A flake is a sign that the test needs work, so make the test better:

- Find what changes between two runs. It is usually the wall clock, the order
  of threads or processes, a shared port or topic, or a random number. Control
  it in the test, or wait for the event and not for a time.
- If the product gives the wrong result, and not the test, fix the product. Do
  not loosen the test.
- Do not add a special rule for the test. That is a retry or `flaky = True` on
  it, a skip, a longer sleep, or a CI rule for its name. Do not add to the list
  of tests with one try.

If your PR's summary page lists a flaky test that you cannot fix now, open an
issue.

## Gates

`All checks passed` is the one required check; every gate below feeds it
except coverage, which is reported, not enforced.

| Gate | What it catches | Run it locally |
| ---- | --------------- | -------------- |
| Bazel build + test (Linux, Windows) | Broken builds, failing unit tests, firmware over its flash/RAM budget | `bazel test //...` |
| Network off in tests | A unit test that reaches the internet or a service | `bazel test //tools/hermetic:network_off_test` |
| Changed-line coverage (report only) | How many firmware lines a PR adds or changes run under a host test, on the run's summary page | `bazel coverage //boards/... //drivers/...`, then diff-cover ([how](../tools/coverage/README.md)) |
| UBSan | Undefined behavior in host C++ (overflow, bad shifts, misaligned access) | `bazel test --config=ubsan //boards/... //drivers/... //lib/codegen/cpp/...` |
| ASan | Memory errors in host C++ (out of bounds, use after free, leaks) | `bazel test --config=asan //boards/... //drivers/... //lib/codegen/cpp/... //tools/asan:overflow_test` |
| Firmware warnings as errors | Shadowed variables, `float` silently widened to `double` (slow on the M4F), unchecked format strings, fallthrough, `#if` on undefined macros, in app and longhorn code ([list](../tools/firmware/README.md#warnings)) | part of `bazel build //...` |
| Format | Unformatted C/C++ outside `autonomy/` (autonomy's runs in `colcon test`, [how](../autonomy/ros2/src/lhr_cpp/README.md#lint)) | `bazel run //tools/format:check` |
| Autonomy build + test (`Autonomy (colcon)`) | Broken autonomy builds, ament lint and clang-format failures, failing unit and regression tests. | from `autonomy/ros2/`: `colcon build`, then `colcon test` ([how](../autonomy/ros2/README.md#tests-and-ci)) |
| Autonomy clang-tidy | clang-tidy findings in the autonomy C++ packages. `Autonomy (colcon)` leaves these tests out. | from `autonomy/ros2/`, after `colcon build`: `colcon test --packages-select $(scripts/sanitize.sh --list) --ctest-args -L clang_tidy` (a plain `colcon test` runs them too, [how](../autonomy/ros2/src/lhr_cpp/README.md#lint)) |
| Autonomy sanitizers (`address,undefined`, `thread`: one job each) | Memory errors and undefined behavior in autonomy C++ gtests, and data races in its core gtests | from `autonomy/ros2/`, after `colcon build` and `source install/setup.bash`: `scripts/sanitize.sh address,undefined`, then `thread` ([how](../autonomy/ros2/src/lhr_cpp/README.md#sanitizers)) |
| Lint: Python (ruff) | Undefined names, unused imports, swallowed exceptions, unchecked subprocesses, unsafe calls. Stale `noqa` fails. | `uv run --group lint ruff check` |
| Lint: shell (shellcheck) | Word splitting, unused variables, masked failures in scripts | see [tools/lint](../tools/lint/README.md) |
| Shell scripts stop on a failure | A script with no `set -e` and no reason, and `command \| tee` without `pipefail` | `bash tools/lint/shell_stops_on_failure.sh` |
| No switched-off tests | `flaky = True` or `enable_tests = False` in BUILD files, `DISABLED_` or `GTEST_SKIP` in C++, unconditional skips in Python | see [tools/lint](../tools/lint/README.md) |
| Skill stubs | Agent skill stubs in `.claude/skills` and `.agents/skills` that differ from the skills they point to | `python3 tools/skills/sync.py --check` |
| Lint: workflows (actionlint) | Broken expressions and job references in CI, shellcheck on `run:` blocks | `uv run --group lint actionlint` |
| Simulation fast checks | lhre's simulation tools and vehicle bundle (BobSim itself is tested in BobDyn), and a study with no rule, no source for an assumption, or a record that does not match its run ([the study gate](../simulation/docs/tests.md#the-study-gate)) | `make -C simulation test`. A PR also runs `make -C simulation check-vehicle BASE=origin/<base>`. The merge queue runs it with `BASE=<merge group parent SHA>`. |
| Lite FMU | A Lite FMU of our car that differs from the legacy FMU, or that comes close to the end of its suspension travel | `make -C simulation fmu fmu-legacy fmu-compare` ([how](../simulation/docs/fmu.md#comparison)) |
| Simulation coverage (report only) | How much of `simulation/tools/` the unit tests run, on the run's summary page | `make -C simulation unit COVERAGE=1` ([how](../simulation/docs/tests.md#coverage)) |
| BEVO dash frontend | The kiosk UI's Vitest tests (driver messages from the trackside site, first render, the built page), a type-check and the build | `cd apps/BEVO/dashd/frontend && npm ci --ignore-scripts && npm test && npm run build` |
| Telemetry viewer | A type-check of the app, the drive-day viewer's vitest suite (session conversion, timeline, laps, sectors) and the video helper | see the [viewer README](../apps/telemetry/analysis/database/viewer_tool/README.md#tests) |
| Grafana Kafka plugin | Type and lint errors, failing jest and Go tests, and a frontend or backend that does not build | in `apps/telemetry/stack/ingest/grafana-kafka-datasource`: `npm ci --ignore-scripts`, `npm run test:ci`, `npm run build`, `go test ./pkg/...` |
| logsync | A server that does not start or answer correctly over HTTP, and a transfer that loses bytes when the link drops. The SSH connection to the car is not tested. | see the [logsync README](../apps/telemetry/stack/logsync/README.md#test) |
| Autonomous website | A page that does not build | see the [website README](../autonomy/website/README.md#build-it) |
| Team machines | The load and its owner, the queue and its rules with a real systemd where one is there, the server with its sign-in, the bot, the `lhre` command, and the pages of the site | `cd apps/machines && python3 -m unittest discover -p "*_test.py"`; `node --test lhre_machines/web/*.test.mjs` |
| Team machines (Windows) | The program for the Beam machine: who has the computer, its records and its config. Real windows and input are not tested | `apps/machines/beam/build.ps1 -Test`, then `out\beam-test.exe` |
| Docs | Broken links and nav entries to missing files. The [nav hook](../tools/docs/README.md) and its tests catch a shared ADR number, a broken ADR or campaign format, and a missing placeholder. A page in no nav entry is only logged. | `uv run --group docs mkdocs build --strict`; `uv run --group docs python -m unittest tools.docs.nav_hook_test` |

## No baselines

Gates have no grandfather lists. An existing violation is fixed, or
suppressed on its own line (`# noqa: <code>`, `# shellcheck disable=<code>`)
with the reason next to it, so every exception sits where a reviewer sees
it. A suppression that no longer matches anything fails lint. Coverage is
reported on the lines a PR changes, not on whole files.
