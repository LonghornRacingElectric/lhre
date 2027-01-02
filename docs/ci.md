# CI workflows

The unified `ci.yml` checks pull requests, merge queue runs, pushes to
`main`, weekly and manual runs. `All checks passed` aggregates the path-gated
jobs. PR, merge queue and push checks never publish artifacts
([ADR-037](architecture/037-merge-queue.md)).

## The gate

Every check that gates a merge is a job in
[`ci.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/workflows/ci.yml).
`All checks passed` is the only required check. It fails if a job failed
or was cancelled, or if `Changes` failed. A job skips only when `Changes`
says that its paths did not change. If `Changes` fails, every job runs.
[tools/ci](../tools/ci/README.md) has the area map, the merge queue and the
helper scripts. [tools/lint](../tools/lint/README.md) has the `Lint` job.

The other workflows do not gate a merge:

| Workflow | What it does |
| -------- | ------------ |
| `docs.yml` | Publishes the docs site. |
| `cloudflare-deploys.yml` | Records each Cloudflare build of the [autonomous website](../autonomy/website/README.md) as a deployment, so that the GitHub app posts it in Slack. It publishes nothing. |
| `simulation.yml`, `simulation-next.yml` | Run the scheduled simulation jobs. |
| `pr-conflicts.yml` | Labels a PR that conflicts with its base `merge-conflict`, and comments once. It takes the label off when the conflict is gone or the PR merges. It runs after each push to `main`, after a push to a PR that has the label, and every 6 hours. |
| `repin-crates.yml` | Commits the matching `MODULE.bazel.lock` to a Dependabot PR that updates the BEVO crates ([how](../apps/BEVO/README.md)). |
| `autonomy-image.yml` | Builds the image that the autonomy jobs run in. |
| `phone-estop-screens.yml` | Runs the screen tests of the iPhone e-stop app in the simulator, when a PR changes the app. A red run can be a slow Mac, so [look at the failed test](../tools/ci/README.md#the-phone-e-stop-app-job). |
| `codeql.yml` | Runs CodeQL code scanning on every PR in two jobs, `CodeQL scan` and `CodeQL scan (C/C++)`. Its alerts show in the `CodeQL` check. C/C++ needs its own job, because `build-mode: none` takes one language for each job. |

### Read a failure

Open the summary page of the run. `All checks passed` lists the result of
each job. A failed Bazel job lists each failed test with the end of its
log. Flaky tests are on the same page. To run the same checks on your machine, run
[`tools/check/check.sh`](../tools/check/README.md).

### Add a check

1. Add a job to `ci.yml`.
2. If the job is path-gated, add an area for it in `AREAS` in
   `tools/ci/changes.py`, a case in its test, and an output in `Changes`.
3. Add the job to the `needs` of `all-checks`. `All checks passed` fails
   if a job is missing from its `needs`.
4. Put `python3 tools/ci/run_tests.py` in front of a test command, so that a
   [flaky test](testing.md#flaky-tests) gets a second try and a report. Add
   `--retry` if the command is not Bazel or colcon.
5. If `tools/check/check.sh` can run the check in a few minutes on a
   laptop, add it there too.

Keep the names of the existing jobs. Rulesets and people refer to them.

## Action pins

Every `uses:` line in `.github/workflows/` names a full commit SHA, with its
version in a comment. The owner of an action can move a tag to new code, and
that code then runs with our secrets. `//tools/ci:changes_test` fails on a tag.

To add an action, get the commit of its newest exact version:

```bash
gh api repos/actions/checkout/commits/v7.0.1 --jq .sha
```

Then write the line as `uses: actions/checkout@<sha> # v7.0.1`.

[`dependabot.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/dependabot.yml)
opens one PR each month that moves all of the pins. It waits 7 days after a
release before it uses that release.

## Autonomy CI image

`autonomy-image.yml` builds the image that the autonomy jobs in `ci.yml`
run in. It pushes the image to GHCR from `main`, every week and by hand,
and it gates no merge. A PR moves the digest that `ci.yml` pins
([tools/ci/autonomy_image](../tools/ci/autonomy_image/README.md),
[ADR-039](architecture/039-autonomy-ci-image.md)).

## Ready-made Lite FMU

`ready-lite-fmu.yml` builds the Lite FMU of our car for Intel and ARM Linux
when a build input changes on `main`. It gates no merge. It adds the files to
the `lite-fmu` release, but only after a person makes that release. A PR run
builds and checks the FMU and shares nothing
([how it works](../simulation/docs/fmu.md#ready-made-lite-fmu)).

## Deployment releases

Publication requires an explicit **Run workflow → publish** selection. After
verification, that manual run publishes the Bazel-built ARM64 BEVO core, signs
it, and publishes a matching server contract bundle. It fails if it cannot sign. Generated artifacts come from the tested revision, including
executable-only fixes; publication is not conditional on a schema-hash change.
The Telemetry job checks wire compatibility against the PR base, the merge
group's parent commit in the merge queue, or the previous push revision.

The bundle binds the source revision, protobuf descriptor/semantic manifest,
CAN definitions, storage contract, generated additive SQL, wire lock and BEVO
image digest. Both artifacts get `sha-COMMIT` tags. The deployment channel moves
only after publication, only for the configured branch, and only when that
commit is still its head. Publication jobs serialize channel promotion. The
server resolves discovery tags to immutable digests before using them.

An operator publishes a reviewed revision of `main` using **CI → Run
workflow → publish**, or:

```bash
gh workflow run ci.yml --ref main -f publish=true
```

The `publish` job then waits for a reviewer of the `release` environment.
The environment accepts only `main`, so a run on another branch cannot
publish.

`TELEMETRY_DEPLOY_BRANCH` is a repository variable, defaulting to
`main`. Only manual publication on that branch can promote the
deployment channel.
GHCR uploads require `packages: write`; all verification jobs retain read-only
permissions. Registry credentials use `GITHUB_TOKEN` and are removed after the
job. Existing organization packages must grant this repository Actions access.

The job compiles both artifacts on its own runner and does not use BuildBuddy.
PR runs can write to the BuildBuddy cache, and a release must not take a
binary from there.

### Set up the release environment

A repository admin does this once, before the first publication. If the
environment does not exist, GitHub creates it with no rules. The first step of
`publish` reads the rules and fails if there are no required reviewers or no
branch rule.

1. Open **Settings → Environments → New environment** and name it `release`.
2. Select **Required reviewers** and add the `ci-owners` team.
3. Select **Prevent self-review**. The person who starts the run then cannot
   approve it.
4. Clear **Allow administrators to bypass configured protection rules**.
5. Under **Deployment branches and tags**, select **Selected branches and
   tags**, and add the branch `main`. Do not select **Protected branches
   only**. It reads branch protection rules, and this repo uses rulesets.
6. Put each secret that only a release needs in this environment, not in the
   repository secrets.

The environment protects the job, not the packages. A person with write
access can push a branch whose `ci.yml` has no `environment: release`, start
that workflow, and write to the packages with its `GITHUB_TOKEN`. Two things
stop that:

- The [release signature](../apps/BEVO/updater/README.md#signed-releases) that
  the car checks. Its key is the secret `BEVO_RELEASE_SIGNING_KEY` of this
  environment. GitHub gives that secret only to an approved run from `main`.
- Read access for this repository on the GHCR packages `bevo-core` and
  `telemetry-release`, with a write token as a secret of this environment.

Publication does not deploy server software or migrate a database. The
[server catalog](../apps/telemetry/schema_registry/README.md) caches verified
metadata. The selected release is prepared during operator deployment; only
matching running consumers and applied storage become authoritative. BEVO then
selects its release at coordinated startup after modem/network initialization.

The Telemetry job builds and smoke-tests images. It then runs these checks
with disposable Docker services and no deployment credentials:

- Actual VCU firmware frames through Rust BEVO, MQTT, Kafka, Timescale and logger CSVs.
- Query gateway history, live data and Grafana panels.
- Schema routing to accepted and quarantine topics.
- Fault and board-health events through Kafka.
- Additive storage preparation, updater reconciliation and recovery after consumer failure.

The native BEVO and gateway checks each use a fresh stack. The other Docker
tests run sequentially. Each selected run executes the service-backed tests.
Authenticated GHCR downloads and release publication remain manual.

The Telemetry job also runs the deployment integration suite against a
Docker Compose stack. The job makes new database passwords for each run and
deletes the stack at the end. So the suite reads no repository secret, and
fork and Dependabot PRs run it too.
