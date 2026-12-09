# CI helpers

Scripts the jobs in
[`ci.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/workflows/ci.yml)
run. They live here, not inline in the workflow, so they can be tested.
The self-hosted runner on hil that runs the autonomy job has its own
runbook: [hil/README.md](hil/README.md). `Changes` also runs
`hil/route.py`, which sets its `autonomy_hil` output: whether that runner
takes the job (runbook, "Automatic fallback").

## `init_bobsim.sh`: fetch BobSim in CI

Simulation fast checks, FourPost and Autonomy (colcon) in `ci.yml` need the
BobSim submodule, and BobLib inside it. So do the scheduled `simulation.yml`
and `simulation-next.yml`. They fetch it with `init_bobsim.sh`, not with
`actions/checkout`'s `submodules` input. `init_bobsim.sh CMD [ARG...]` runs
another command with the same access. `simulation-next.yml` uses it for
`git fetch` and `make bump-bobsim`.

On 2026-12-08 GitHub hid the BobDyn organization from signed-out users, so
an anonymous clone of `github.com/BobDyn` fails. The script uses the
`BOBDYN_READ_TOKEN` repository secret when it is set:

- Git sends the token only for `github.com/BobDyn` URLs, and only in the
  process that the script starts. The script sets git's configuration in
  environment variables and writes no git config file, so the token does
  not stay on a runner.
- Without the secret, the clone is anonymous. Pull requests from forks get
  no secrets, so they fail while BobDyn is hidden.

The token needs read access to the contents of `BobDyn/BobSim` and
`BobDyn/BobLib`, and nothing else. Use a fine-grained token or a GitHub App
token. When BobDyn is visible again, delete the secret. The script then
clones anonymously with no change to the workflow.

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
set of events than `PATH_GATED_EVENTS`.

| Area | Jobs | Runs on |
| ---- | ---- | ------- |
| `bazel` | Bazel (Linux), Bazel (Windows) | anything outside `autonomy/` and `simulation/`, except viewer-only files and the root `mkdocs.yml` |
| `telemetry` | Telemetry | `apps/telemetry/`, `apps/BEVO/`, `boards/VCU/`, `lib/spec/`, `lib/codegen/telemetry/`, `lib/telemetry/`, except viewer-only files |
| `viewer` | Telemetry viewer | `apps/telemetry/`, `apps/BEVO/`, `lib/spec/`, `lib/codegen/telemetry/`, `lib/telemetry/`, including viewer files |
| `sim` | Simulation fast checks | `simulation/`, `vehicle/`, `.gitmodules` |
| `car` | FourPost | `vehicle/`, the BobSim pin, `simulation/tools/`, `simulation/Makefile`, `simulation/docker-compose.yml`; never on the weekly run |
| `autonomy` | Autonomy (colcon) | `autonomy/`, the BobSim pin, `vehicle/` |
| `bevo` | BEVO Pi binaries, BEVO dash frontend | `apps/BEVO/`, `apps/telemetry/schema_registry/`, `lib/spec/`, `lib/codegen/telemetry/`, `lib/telemetry/`, `platforms/`, `toolchains/`, `MODULE.bazel(.lock)` |
| `docs` | Docs | any `.md`, `docs/`, `tools/docs/`, `mkdocs.yml`, `pyproject.toml`, `uv.lock` |
| `runner` | HIL dashboard | `apps/job_runner/` |

VCU changes also select the Telemetry job. Its native integration test runs
actual VCU firmware output through BEVO and the server stack.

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
- **Failures.** If the queue run fails, or reports nothing in
  120 minutes, GitHub removes the PR from the queue. The queue builds the
  PRs behind it again without it.
- **Leave the queue.** Click **Remove from queue** on the PR.
- **Bypass.** An unapproved PR cannot enter the queue, even with a
  bypass. An admin can merge it with
  `gh pr merge <number> --squash --admin`. That skips the queue and its
  CI run.

Ultron's verdict does not gate the queue yet. ADR-037 says how to add it.
Do not add an Ultron check to the ruleset's required checks: it does not
report on merge group commits, so every queued PR would time out.

## `failed_tests_summary.sh`

Run by the Bazel job when a step fails: reads the test step's console log
and writes each failed test with the last 80 lines of its `test.log` to the
run's summary page, so a failure is readable without the full build output.
