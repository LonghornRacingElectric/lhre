# ADR-032: The autonomy CI job runs on a self-hosted runner on hil

- **Status:** Accepted
- **Date:** 2026-12

## Context

The `Autonomy (colcon)` job was the slowest check in CI: 8 to 20 minutes on
GitHub's 4-vCPU runner (median 11), against a median of about 6 for Bazel
on Windows, and every C++ node port adds build, test and sanitizer time. hil, the
team's HIL machine (48 threads, 60 GB), ran the same `colcon test` in 141 s,
but it also runs gate and fault campaigns whose real-time FMU runs must not
be slowed, and it sits on the team's tailnet. The repo is public, so anyone
can open a PR, and a PR's workflow file is the PR author's.

## Decision

Run the job on a persistent self-hosted runner on hil for pushes, scheduled
and manual runs and PRs from branches of this repo. Fork PRs, and every run
while the repo variable `AUTONOMY_RUNNER` is `github`, stay on
`ubuntu-latest`. The repo requires approval before any outside
contributor's workflow runs.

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

## Consequences

Same-repo PRs get the job in a few minutes, and hil's idle cores do useful
work. A campaign gives up about 11% of hil while a CI job runs beside it.
hil is now on CI's critical path: when it's down, someone sets
`AUTONOMY_RUNNER=github` or autonomy PRs queue. Anyone with write access
can run code on hil through a workflow, inside the fence above, so write
access is now also access to hil's CPUs and the internet from hil. Fork PRs
need a maintainer's approval to run anywhere. The CI image must be rebuilt
by hand on hil when its Dockerfile changes.
