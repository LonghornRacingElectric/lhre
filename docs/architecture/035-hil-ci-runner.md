# ADR-035: The autonomy CI job runs on a self-hosted runner on hil

- **Status:** Accepted
- **Date:** 2026-12

## Context

The `Autonomy (colcon)` job was the slowest check in CI: 8 to 20 minutes on
GitHub's 4-vCPU runner (median 11), against a median of about 6 for Bazel
on Windows, and every C++ node port adds build, test and sanitizer time. hil, the
team's HIL machine (48 threads, 60 GB), ran `colcon test` in 141 s on 11/29,
but it also runs gate and fault campaigns whose real-time FMU runs must not
be slowed, and it sits on the team's tailnet. The repo is public, so anyone
can open a PR, and a PR's workflow file is the PR author's.

## Decision

Run the job on a persistent self-hosted runner on hil for pushes, scheduled
and manual runs and PRs from branches of this repo. Fork PRs stay on
`ubuntu-latest`. The repo requires approval before any outside
contributor's workflow runs.

Before each run, the `Changes` job asks GitHub's API whether hil's runner is
online, with a one-hour token from a GitHub App that has only
Administration (read) on this repo. If the runner is offline, or the token
or the API call fails, the job runs on `ubuntu-latest`. The repo variable
`AUTONOMY_RUNNER` (`github` or `hil`) overrides the check.

On hil the runner is its own user with rootless Docker, and its whole
systemd manager runs in a top-level `ci.slice` with a 16 GB memory cap and
CPU weight 12 against the campaign containers' 100. CI takes every idle
thread, and under a campaign that wants them all it keeps a guaranteed
share of about 11%, so jobs finish without anyone switching anything. A
`hil-mode quiet` command confines CI to the second socket for official gate
campaigns and timing runs. A per-user nftables
rule keeps the runner and its containers off the tailnet, the LAN and hil's
own services. The job uses an image with its dependencies baked in, served
from a registry only hil can reach. The
[runbook](../../tools/ci/hil/README.md) has the details.

## Alternatives considered

- **Larger GitHub-hosted runners:** billed per minute, a recurring cost the
  team doesn't carry today, while hil's cores sit idle most of the time.
- **Ephemeral runner (re-registered per job):** the cleanest isolation, but
  re-registering needs a repo-admin credential stored on hil, which is a
  worse risk than a persistent runner whose jobs each get a fresh container
  and a wiped workspace.
- **The HIL job service (ADR-019):** runs fixed workload templates with no
  network; CI needs a checkout, package mirrors and GitHub's job protocol.
  One scheduler for campaigns, CI and the job service is a larger, separate
  project.
- **Rootful Docker or the `docker` group:** either makes a job's root hil's
  root.
- **Hard CPU split (CI on fixed cores):** wastes hil's idle cores whenever
  nothing else runs, which is most of the time. `hil-mode quiet` keeps a
  hard split for the runs that need it.
- **CI on idle cycles only (`cpu.idle`) during campaigns:** protects a
  campaign completely, but the first job on hil, beside an 8-worker fault
  campaign, built in 15 minutes and hit its 40-minute timeout in the tests.
  Sending jobs to GitHub by hand for every long campaign was the
  alternative; a fixed share that campaigns can afford won.
- **Fallback only by hand (`AUTONOMY_RUNNER=github`):** needs a repo admin
  to notice hil is down. Until then, jobs wait in GitHub's queue for up to
  a day. It stays as the override.
- **Reading runner status with `GITHUB_TOKEN`:** not possible. The runners
  endpoint needs Administration (read), and `GITHUB_TOKEN` has no such
  permission.
- **A fine-grained personal access token:** the same permission, but it
  belongs to one person and expires. When that person leaves, or the token
  expires, every job quietly moves to GitHub. The app belongs to the
  organization, and its tokens last an hour.
- **A heartbeat from hil to a public status page:** needs no GitHub
  credential, but adds an outside service, and hil's view of itself is not
  GitHub's. GitHub's runner status is what decides whether a job starts.
- **A scheduled workflow that sets `AUTONOMY_RUNNER`:** needs write access
  to variables, reacts only every few minutes or later, and fights the
  manual override. Jobs already sent to hil still wait.

## Consequences

The job got somewhat faster. Measured 12/7, it took 11.5 minutes on hil
with a warm ccache and 18.6 with an empty one, against 14.6 on GitHub's
runner. The baked image and ccache cut install, build and sanitizers to
about 3.5 minutes. The rest is tests, and hil's older cores run each test
slower than GitHub's runner does. The slowest package, `lhr_sim_bobsim`,
runs its three solver tests in parallel: 293 s on hil, 560 s when serial.
With them serial (12/6), the job took 15.5 and 22.9 minutes on hil, against
16 to 18 on GitHub. A campaign gives up little: an 8-run gate
batch ran 5% longer beside a CI job, with the same laps, cross-track error,
EKF error and pose lag ([runbook](../../tools/ci/hil/README.md#sharing-hil-with-sims-hil-mode)).
When hil's runner goes offline, new jobs move to GitHub's runner with no
one acting. The check can't see a runner that is online but broken: jobs
still go there until someone sets `AUTONOMY_RUNNER=github`. The app's key is
an Actions secret, so anyone with write access can read it. It gives only
read access to this repo's settings. Without the app, every job runs on
GitHub's runner. Anyone with write access
can run code on hil through a workflow, inside the fence above, so write
access is now also access to hil's CPUs and the internet from hil. Fork PRs
need a maintainer's approval to run anywhere. The CI image must be rebuilt
by hand on hil when its Dockerfile changes.
