# CI helpers

Scripts the jobs in
[`ci.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/workflows/ci.yml)
run. They live here, not inline in the workflow, so they can be tested.
The self-hosted runner on hil that runs the autonomy job has its own
runbook: [hil/README.md](hil/README.md). `Changes` also runs
`hil/route.py`, which sets its `autonomy_hil` output: whether that runner
takes the job (runbook, "Automatic fallback"). The other three autonomy
jobs never use hil. The image that all four autonomy jobs run in has its
own page: [autonomy_image/README.md](autonomy_image/README.md).

## The autonomy jobs

An autonomy change runs four jobs at the same time. All four run in the
[autonomy CI image](autonomy_image/README.md), on either runner. `ci.yml`
pins it by digest, and the image already has every `rosdep` dependency. Each job still runs its install step,
`autonomy_image/install_deps.sh`, which installs only what a PR added
since the image was built. Each job except Autonomy clang-tidy fetches
BobSim.

| Job | Runner | Steps |
| --- | ------ | ----- |
| Autonomy (colcon) | hil or `ubuntu-latest`, from `autonomy_hil` | `colcon build`, then `colcon test` of every package, less the tests labeled `clang_tidy`. Then one lap of the kinematic demo with `run_headless.sh` |
| Autonomy sanitizers (address,undefined) | `ubuntu-latest` | builds what `sanitize.sh` needs, then runs `scripts/sanitize.sh address,undefined` |
| Autonomy sanitizers (thread) | `ubuntu-latest` | the same, with `scripts/sanitize.sh thread` |
| Autonomy clang-tidy | `ubuntu-latest` | builds what `sanitize.sh` needs, then runs only the tests labeled `clang_tidy` in the packages that `sanitize.sh --list` prints |

A run waits only for the slowest of the four jobs. Each test that a plain
`colcon test` runs is in exactly one job. Autonomy (colcon) leaves out the
`clang_tidy` label that Autonomy clang-tidy runs alone. `changes_test.py` checks that no
package or label is dropped and none runs twice. The sanitizer jobs run
the gtests again, in their own builds.

Until December 2026 the sanitizers were the last step of Autonomy (colcon).
In the 38 passing runs on GitHub's runner on 12/7 and 12/8, that step took
5.7 to 10 minutes (median 7.5) of the job's 14.9 to 28.1 minutes (median
19.6). Now they run beside the build and test. The sanitizer jobs set
`fail-fast: false`, so a failure in one mode does not cancel the other.

`sanitize.sh` rebuilds `lhr_cpp` and the CMake packages that depend on it
directly, on top of a normal install. `scripts/sanitize.sh --list` prints
them. Each sanitizer job first builds that selection and all of its
dependencies (`colcon build --packages-up-to`), 6 of the 19 packages.
Until December 2026 the selection also took the Python packages `lhr_demo`
and `lhr_gazebo`. Then each sanitizer job built 18 packages, and each pass
ran their pytest suites outside any sanitizer.

Each C++ package runs clang-tidy as one of its `colcon test`s
([`lhr_cpp`](../../autonomy/ros2/src/lhr_cpp/README.md#lint)). On 12/8,
in the Test step of Autonomy (colcon) on GitHub's runner, clang-tidy took
73 to 188 s per package. colcon tests a package only after the packages it
depends on. So the slowest chain in that step was `lhr_cpp` (25 s), then
`lhr_vehicle` (102 s, of which clang-tidy took 73 s), `lhr_safety` (132 s,
of which clang-tidy took 128 s) and `lhr_gazebo` (94 s). Now Autonomy
clang-tidy runs those tests:

- `ament_clang_tidy` gives its test the ctest label `clang_tidy`. Autonomy
  (colcon) passes `--ctest-args -LE clang_tidy`, which leaves that label
  out. Autonomy clang-tidy passes `--ctest-args -L clang_tidy`, which runs
  only that label.
- The tests, their config and their failure rule do not change. Any
  finding fails the job. A local `colcon test` still runs clang-tidy.
- The job tests the packages that `scripts/sanitize.sh --list` prints, so
  CI tidies a new C++ port with no change to `ci.yml`. clang-tidy reads
  each package's `compile_commands.json` and every header that its sources
  include. So the job builds that selection and its dependencies, as the
  sanitizer jobs do. It does not need BobSim.
- ctest passes a label filter that matches nothing. So the job first
  counts the tests labeled `clang_tidy`, and fails if there are none.
- `lhr_cpp`'s `lint_labels` test checks that the label selects the
  clang-tidy test and nothing else, and that a finding fails that test.
  Its `test_sanitize_script.py` checks that `--list` prints every package
  with a clang-tidy test.

The runbook says why the four jobs other than Autonomy (colcon) never use
hil.

## The phone e-stop app job

Phone e-stop app (iOS) builds and tests the
[iPhone app](../../autonomy/ios/phone_estop/README.md) on `xcode-27`,
GitHub's Mac runner with Xcode 27. It is a standard runner, so it is free
for this public repo. The job does these steps:

1. It runs the logic tests (`swift test`), also against the Python
   reference checker in `lhr_phone_estop`. A change to that package runs
   this job too. So does a change to the list of faults in `lhr_safety`,
   because the app must have a sentence for each fault.
2. It builds the app for a phone, with no signing.
3. It builds the screen tests, but does not run them.

The workflow `phone-estop-screens.yml` runs the screen tests in the
simulator, when a PR changes the app or when a person starts it. It takes
about 30 minutes and **gates no merge**. GitHub's Mac is slow, and the tests
need answers within seconds. In two runs on 2026-12-25, different tests
failed there, and all of them passed on a faster Mac. So a failed test runs
again, at most three times in total. If the run is still red, look at the
failed test before you merge. The run keeps the result bundle for 7 days,
with a picture of each failure. To be sure, run the tests
[on your own Mac](../../autonomy/ios/phone_estop/README.md#test-it).

Both workflows pin the Xcode version, and the second one also pins the
simulator. The runner image removes old Xcode versions. If a job says that
Xcode or the simulator is missing, read the [image's list](https://github.com/actions/runner-images/blob/main/images/macos/xcode-27-arm64-Readme.md)
and move all pins together.

No job installs the app on a phone, sign it or send it to
TestFlight.

## `init_bobsim.sh`: fetch BobSim in CI

Simulation fast checks, FourPost, Lite FMU and the autonomy jobs other than
Autonomy clang-tidy need the BobSim submodule, and BobLib inside it. So do
the scheduled `simulation.yml` and `simulation-next.yml`. They
fetch it with `init_bobsim.sh`, not with
`actions/checkout`'s `submodules` input. `init_bobsim.sh CMD [ARG...]` runs
another command with the same access. `simulation-next.yml` uses it for
`git fetch` and `make bump-bobsim`.

On 2026-12-08 GitHub hid the BobDyn organization from signed-out users, and
an anonymous clone of `github.com/BobDyn` failed. On 2026-12-14 an anonymous
read of both repos works again. The script uses the `BOBDYN_READ_TOKEN`
repository secret when it is set:

- Git sends the token only for `github.com/BobDyn` URLs, and only in the
  process that the script starts. The script sets git's configuration in
  environment variables and writes no git config file, so the token does
  not stay on a runner.
- Without the secret, the clone is anonymous. Pull requests from forks get
  no secrets, so they fail while BobDyn is hidden.

While BobDyn is visible, delete the secret. The script then clones
anonymously with no change to the workflow. Any writer can read a repository
secret from a branch, so do not keep one that no job needs.

If GitHub hides BobDyn again, make a new fine-grained token. Give it read
access to the contents of `BobDyn/BobSim` and `BobDyn/BobLib`, and nothing
else. Set an expiry of 90 days or less.

## `changes.py`: which jobs a change runs

The `Changes` job lists the files a PR, push or merge queue run touches
(renamed files' old paths included) and pipes them to `changes.py`, which
prints one `<area>=true|false` line per area into `$GITHUB_OUTPUT`. Each
path-gated job skips only when its area is `false`.

| Event | Files listed |
| ----- | ------------ |
| `pull_request` | the PR's files |
| `push` | `before...after`, through the compare API |
| `merge_group` | `merge_group.base_sha...merge_group.head_sha` (the merge group's parent commit to the merge group), through the compare API |
| `schedule`, `workflow_dispatch` | none: every area runs |

Only the events in `PATH_GATED_EVENTS` (`pull_request`, `push`,
`merge_group`) can skip a job. Any other event runs every area, even with
a file list. A new trigger in `ci.yml` skips nothing until you add it there
and add a case to `changes_test.py`. That test also reads `ci.yml`. It
fails if the `merge_group` trigger is gone, if a trigger is neither
path-gated nor in its run-everything list (`schedule`,
`workflow_dispatch`), or if the `Changes` job lists files for a different
set of events than `PATH_GATED_EVENTS`. It also fails in these cases:

- A job is missing from the `needs` of `all-checks` or `publish`.
- The sanitizer jobs or Autonomy clang-tidy gate on a different condition than Autonomy (colcon).
- An autonomy package's `colcon test` runs in no job, or in two jobs.
- The tests labeled `clang_tidy` run in no job, or in two jobs.
- `publish` is not behind the `release` environment, or another job in
  `ci.yml` has `packages: write`.
- `publish` uses the BuildBuddy cache.
- The Telemetry job reads a database secret.
- An action in any workflow is not pinned to a commit
  ([why](../../docs/ci.md#action-pins)).

| Area | Jobs | Runs on |
| ---- | ---- | ------- |
| `bazel` | Bazel (Linux), Bazel (Windows) | anything outside `autonomy/` and `simulation/`, except viewer-only files, files in the root `docs/` and the root `mkdocs.yml` |
| `telemetry` | Telemetry, Telemetry stack tests, Telemetry stack tests (routing and recovery) | `apps/telemetry/`, `apps/BEVO/`, `boards/VCU/`, `lib/spec/`, `lib/codegen/telemetry/`, `lib/telemetry/`, except viewer-only files |
| `viewer` | Telemetry viewer | `apps/telemetry/`, `apps/BEVO/`, `lib/spec/`, `lib/codegen/telemetry/`, `lib/telemetry/`, including viewer files |
| `sim` | Simulation fast checks | `simulation/`, `vehicle/`, `.gitmodules`, `tools/ci/init_bobsim.sh`. The BeamNG generator tests read `vehicle/autonomy.yml` through `vehicle/loader/`, so a change to either runs this job |
| `fmu` | Lite FMU | `vehicle/` except `vehicle/autonomy.yml` and `vehicle/loader/`, the BobSim pin, `simulation/tools/build_fmu.py`, `simulation/tools/compare_fmu.py`, `simulation/tools/fmu_model.py`, `simulation/tools/invalidation.py`, `simulation/Makefile`, `simulation/docker-compose.yml`, `tools/ci/init_bobsim.sh` |
| `car` | FourPost | `vehicle/` except `vehicle/autonomy.yml` and `vehicle/loader/`, the BobSim pin, `simulation/tools/`, `simulation/Makefile`, `simulation/docker-compose.yml`, `tools/ci/init_bobsim.sh`; never on the weekly run |
| `autonomy` | Autonomy (colcon), Autonomy sanitizers (address,undefined), Autonomy sanitizers (thread), Autonomy clang-tidy | `autonomy/` except `autonomy/ios/` and `autonomy/website/`, the BobSim pin, `simulation/tools/fmu_model.py`, `simulation/tools/fmu_tires.py`, `simulation/tools/private_tire.py`, `vehicle/`, all except `.md` files ([one page counts](#pages-that-autonomy-tests-read)). Also `tools/ci/autonomy_image/install_deps.sh`, `tools/ci/init_bobsim.sh` |
| `ios` | Phone e-stop app (iOS) | `autonomy/ios/` and `autonomy/ros2/src/lhr_phone_estop/`, except their `.md` files. Also `lhr_safety`'s `monitors.hpp`, which has the list of faults |
| `bevo` | BEVO Pi binaries, BEVO dash frontend | `apps/BEVO/`, `apps/telemetry/schema_registry/`, `lib/spec/`, `lib/codegen/telemetry/`, `lib/telemetry/`, `platforms/`, `toolchains/`, `MODULE.bazel(.lock)` |
| `docs` | Docs | any `.md`, `docs/`, `tools/docs/`, `mkdocs.yml`, `pyproject.toml`, `uv.lock` |
| `runner` | HIL dashboard | `apps/job_runner/` |
| `kafka_plugin` | Grafana Kafka plugin | `apps/telemetry/stack/ingest/grafana-kafka-datasource/` |
| `logsync` | logsync | `apps/telemetry/stack/logsync/` |
| `website` | Autonomous website | `autonomy/website/` |

Every autonomy job runs `install_deps.sh`, so a change to it runs them.
Every job that fetches BobSim runs `init_bobsim.sh`, so a change to it
runs the sim, car, fmu and autonomy areas. `simulation-next.yml` also runs on
a PR that changes it.
The image's other files change no job until a PR moves the pin in
`ci.yml`. That PR runs every area except `fmu`, because only the autonomy
jobs use the image. The `Changes` job passes GitHub's patch of `ci.yml` to
`changes.py` in `CI_PATCH`. If any other line of `ci.yml` changes, or GitHub
gives no patch, `fmu` runs too.

VCU changes also select the Telemetry jobs. The native integration test in
Telemetry stack tests runs actual VCU firmware output through BEVO and the
server stack.

Telemetry and the two Telemetry stack tests jobs run side by side. Before
Dec 2026 one Telemetry job ran every step in series. It took a median of
11 min and was the slowest job in 36 of 60 PR runs. Telemetry stack tests
runs the query gateway script, which loads the images once for its two
tests. Telemetry stack tests (routing and recovery) runs schema routing,
fault processing and updater recovery. In one job, the two steps took 7 to
8 min. `changes_test.py` fails if:

- A Telemetry stack tests job gates on a different condition than
  Telemetry.
- A Docker test step runs in two jobs, or in none.
- A telemetry job has no `timeout-minutes`.

The Docs job also runs on pushes to `main` when documentation changes.
[`docs.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/workflows/docs.yml)
builds and publishes the site separately.

A **viewer-only** file is one under
`apps/telemetry/analysis/database/viewer_tool/` that Bazel never reads: the
viewer is an npm app outside Bazel, so a change to it alone runs only the
viewer's own job (and Docs for its Markdown). Python there still counts
for Bazel, because `//apps/telemetry/analysis:analysis_lib` globs
`**/*.py` and so takes in `get_schema.py`, and so does a `BUILD` or `.bzl`
file, which would change the package.

The root `docs/` has no Bazel package, and no target reads a file in it.
So an ADR or a repo-wide page alone runs only Docs, not the two Bazel
jobs. A `BUILD` or `.bzl` file there still runs Bazel, because it would
make a package. A `docs/` folder deeper in the tree is not affected.

A change to `ci.yml` or `changes.py` itself runs every area, so the PR
that changes what runs shows the full result. So do weekly and manual
runs (`--everything`, except FourPost on the weekly run, which
`simulation.yml` covers), pushes and queue runs too large for the compare
API to list (300 files or more), and an empty file list. If `Changes`
fails, every job runs and `All checks passed` still fails.

To move a path between areas, change `AREAS` and add the case to
`changes_test.py`: `bazel test //tools/ci:changes_test`, or without Bazel,
`python3 -m unittest tools.ci.changes_test` from the repo root.
`simulation/tests/test_ci_contract.py` also checks the `car` area.

### Pages that autonomy tests read

The autonomy jobs take about 25 minutes, and a Markdown page changes nothing
that they compile. So a page alone under `autonomy/` or `vehicle/` skips
them. Two tests read pages:

- `test_packets.py` in `lhr_phone_estop` compares the code with
  `autonomy/docs/plans/phone-estop-protocol.md`. That page runs the autonomy
  jobs.
- `test_mission_docs.py` in `lhr_mission_manager` reads every page under
  `autonomy/`. It needs no ROS, so the Docs job also runs it.

If you write a third such test, do one of these two things for it. Otherwise
a page can break the test, and only the next code change shows it.

## The autonomy compiler cache

Every autonomy job compiles through `ccache`. Without it, each of the four
jobs compiled the same C++ for about 8 minutes, and the sanitizer jobs then
compiled most of it again with their own flags.

On GitHub's runner, a job restores the newest store that `main` saved and
compiles only what differs. There are three stores, of 500 MB at most each:

| Store | Saved by | Restored by |
| ----- | -------- | ----------- |
| `plain` | Autonomy clang-tidy | Autonomy clang-tidy, Autonomy (colcon) on GitHub's runner |
| `asan` | Autonomy sanitizers (address,undefined) | the same job |
| `tsan` | Autonomy sanitizers (thread) | the same job |

Autonomy (colcon) saves none, because on hil it uses
[hil's own store](hil/README.md#whats-on-hil).

- **Who saves.** Runs on `main`, weekly and manual runs. A PR or a queue run
  saves nothing, because no other PR can read its cache. So each push to a PR
  that changes a header in `lhr_cpp` compiles its users again.
- **The key** is the hash of the C++ sources, the CMake files and `ci.yml`,
  which pins the image. A merge that changes none of them saves nothing.
- **A wrong result.** `ccache` compares the compiler, the flags and every file
  that a source includes. An old store costs time and does not give an old
  object.

`ccache --show-stats` prints the hits in each job's log. To start from
nothing, delete the `autonomy-ccache-` entries in the repo's Actions caches.

## The Windows Bazel cache

`Bazel (Windows)` builds on the runner, not on BuildBuddy's executors. To
skip toolchain downloads, it saves Bazel's output root to the GitHub Actions
cache and restores it on the next run. Runs on `main` write the cache, and
PR and queue runs read it. The key is the hash of the files that pin external
dependencies, so most runs restore an exact match.

The output root is `D:/_bzl`, on the runner's work drive. The cache is about
1.6 GB. Unpacking it onto `C:`, the system drive, took 4 to 5 min of each run
in Dec 2026. `changes_test` checks that the cache path and the output root
are the same directory.

A change to the path changes the cache's version, so the first run after it
starts cold. The next push to `main` writes a new cache.

## The merge queue

PRs to `main` merge through GitHub's merge queue.
[ADR-037](../../docs/architecture/037-merge-queue.md) records why, the
ruleset settings and who can queue a PR.

- **Queue a PR.** Run `gh pr merge <number> --squash --auto`, or click
  **Merge when ready**. Before the PR has its approval and a green
  `All checks passed`, this enables auto-merge, and GitHub queues the PR
  when it is ready. The queue always squashes.
- **What runs.** GitHub makes a merge group commit: `main`, the PRs ahead
  in the queue, and this PR. `ci.yml` runs on it through the
  `merge_group` event, path-gated as in the table above. The bundle check
  and the wire compatibility check compare with the merge group's parent
  commit. Coverage runs on PRs only, and nothing publishes. When
  `All checks passed` succeeds, GitHub merges the PR. The push run on
  `main` runs after that, as before.
- **Already tested.** Each PR run uploads an artifact named
  `tested-tree-<tree>`, with the tree of the commit it tests: the PR
  merged into its base. If `main` did not move since that run, the merge
  group commit has the same tree. `Changes` then finds the artifact with
  [`tested_tree.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/tested_tree.py).
  If that PR run passed, came from this repo and was not Dependabot's,
  `Changes` skips every area. The queue run then takes about as long as
  `Format`. The run summary names the PR run that it reused.
  [ADR-041](../../docs/architecture/041-skip-repeated-queue-runs.md) records
  why this is safe.
- **Failures.** If the queue run fails, or reports nothing in
  120 minutes, GitHub removes the PR from the queue. The queue builds the
  PRs behind it again without it.
- **Leave the queue.** Click **Remove from queue** on the PR.
- **Bypass.** An admin can merge with
  `gh pr merge <number> --squash --admin`. That skips the queue and its
  CI run. [CONTRIBUTING.md](../../CONTRIBUTING.md) says who can queue a PR
  with no approval.

Ultron's verdict does not gate the queue yet. ADR-037 says how to add it.
Do not add an Ultron check to the ruleset's required checks: it does not
report on merge group commits, so every queued PR would time out.

## `cloudflare_deploy.py`: post website deploys in Slack

Cloudflare publishes the
[autonomous website](../../autonomy/website/README.md) after a merge, and
reports the build to GitHub only as a check. The GitHub app posts
deployments in Slack, but not checks. So
[`cloudflare-deploys.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/workflows/cloudflare-deploys.yml)
runs this script when a Cloudflare check ends. The script creates a GitHub
deployment on the commit that Cloudflare built, with the result and a link
to the build log. It ignores cancelled builds and builds of other branches.

A job with an `environment` would also create a deployment, but on the
newest commit of `main`, which can be a later one. To add a site, add the
name of its Cloudflare check to `SITES`, and a case to
`cloudflare_deploy_test.py`.

## `pr_conflicts.py`: keep the `merge-conflict` label true

[`pr-conflicts.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/workflows/pr-conflicts.yml)
runs this script. After a push to `main` it looks at each open PR. After a
push to a PR that has the label, it looks at that PR only. If GitHub has no
answer after 50 seconds, the label stays as it is until the next run.

## `failed_tests_summary.sh`

Run by the Bazel job when a step fails: reads the test step's console log
and writes each failed test with the last 80 lines of its `test.log` to the
run's summary page, so a failure is readable without the full build output.

## `run_tests.py`: report the flaky tests

CI runs a failed test one more time
([flaky tests](../../docs/testing.md#flaky-tests)). `run_tests.py` runs a
test command, and keeps its output and its exit status. For each test that
failed and then passed, it writes a warning and a line on the run's summary
page. For Bazel, the page also has the end of the failed log.

- For Bazel, colcon and the simulation tests, the runner does the second try. The script only reads
  the output.
- With `--retry`, the script does the second try: it runs the whole command
  again. This is for `unittest`, `node --test`, Go and jest. The report then names the command and has the end of its first
  output.
- Vitest and Playwright do the second try and the report by themselves, so
  they do not use the script.

## `retry_fetch.sh`: run again after a fetch error

The first Bazel command of a job fetches the external repositories. Go
modules come from proxy.golang.org, and a network error there fails the
job. In the merge queue, it also removes the PR. A TLS timeout on one Go
module removed #512 from the queue (Dec 2026).

`retry_fetch.sh` runs a command and keeps its log. If the command fails and
the log shows a fetch error, the script writes a warning, waits 15 s and runs
the command one more time. A fetch error is a Bazel line that starts with
`ERROR: ` and names a failed fetch. A failed download of Bazel itself also
counts: a broken stream there removed #796 from the queue (Jan 2027).
A `WARNING:` line for a download that Bazel retried does not count. Neither does the same text in a test's output. Any other failure is not run again, and keeps its
exit status. Bazel does not keep a failed fetch, so the second run fetches
again. This script does not run a failed test again. `run_tests.py` is for that.

These steps use it:

- Bazel: **Build everything**, on Linux and Windows.
- Telemetry: **Build all telemetry images**.
- Both Telemetry stack tests jobs: the step that runs their tests.

`changes_test.py` fails if one of these steps does not use the script.
`retry_fetch_test.py` tests the script. It is Linux only, because it runs
bash and Windows builds are shell-free.

The external repositories are not kept in the GitHub cache. That cache has a
10 GB limit, which the Bazel caches already use. Bazel fetches HTTP archives
through the BuildBuddy remote downloader (`.bazelrc`), which keeps them.
