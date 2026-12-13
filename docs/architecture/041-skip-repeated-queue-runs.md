# ADR-041: A queue run skips its areas when a PR run passed on the same files

- **Status:** Accepted
- **Date:** 2026-12

## Context

[ADR-037](037-merge-queue.md) put `main` behind GitHub's merge queue on
2026-12-09. Each queued PR gets a second CI run on its merge group commit,
and GitHub merges the PR when that run passes.

We measured the queue from 2026-12-09 to 2026-12-13:

| Question | Result |
| -------- | ------ |
| Time from **Merge when ready** to merge | Median about 13 minutes, from 3 to 22 minutes, over 12 queued PRs. |
| Where that time goes | The queue run itself. The slowest job of a queue run was `Telemetry` (10 to 14 minutes) or `Autonomy (colcon)` (12 to 21 minutes). |
| Queue runs that failed | 0 of 13. |

We also measured the 118 merges from 2026-11-10 to 2026-12-08, before
the queue:

| Question | Result |
| -------- | ------ |
| Merges where `main` had moved since the PR's last run | 30%. |
| `main` breaks from two PRs that each passed alone | 0. |

So for about 70% of PRs, `main` does not move between the PR's last run
and the merge. For such a PR, the merge group commit has the same files as
the commit that the PR run tested: the PR merged into its base. The queue
run checks the same files with the same `ci.yml` a second time, and it
cannot find a new failure, except a flaky one.

## Decision

A queue run skips every path-gated area when a passed PR run tested the
same tree. A Git tree is the hash of every file in a commit. Equal trees
mean equal files.

1. In a PR run, the `Changes` job uploads an artifact named
   `tested-tree-<tree>`. `<tree>` is the tree of the commit that the run
   tests. The artifact is kept for 7 days.
2. In a queue run, `Changes` runs
   [`tools/ci/tested_tree.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/tested_tree.py)
   with the tree of the merge group commit. The script lists the artifacts
   with that name. It accepts the run of an artifact only if all of these
   are true:
   - The run is a `pull_request` run of `.github/workflows/ci.yml`.
   - The run is complete and its conclusion is `success`.
   - The run came from a branch of this repo, not a fork.
   - Dependabot did not start the run.
3. If the script accepts a run, `changes.py --already-tested` sets every
   area to `false`. Every path-gated job skips. `Format` and `Lint` still
   run. `All checks passed` names the reused PR run in its summary.
4. If the script finds no run, or any step fails, the queue run checks its
   touched areas as before. The three steps of this shortcut have
   `continue-on-error`, so a failure in them never fails `Changes`.
5. The `Changes` job gets `actions: read`, to list artifacts.

The ruleset does not change.

### Why this is safe

- **Same files.** Equal trees mean the merge group commit and the PR run's
  commit have the same files, `ci.yml` and every test included.
- **Same checks.** The PR run's `Changes` job listed the PR's files. The
  queue run lists the files from the merge group's parent commit, which
  are the same PR's changes. So the same areas run.
- **Secrets.** A fork's or Dependabot's PR run has no repository secrets.
  It skips the telemetry integration tests, which a queue run must run.
  So the script does not accept those runs.
- **Groups.** When a PR is behind another PR in the queue, its merge group
  commit includes the PR ahead. No PR run has that tree, so the queue run
  checks its touched areas.
- **Forged artifacts.** Only a workflow run in this repo can upload an
  artifact here, and the script does not accept a fork's run. A branch of
  this repo can change `ci.yml` to upload a false artifact. But `ci.yml` is
  in the tree, so a queue run of a tree with that `ci.yml` already runs the
  changed `ci.yml`. The shortcut gives that branch nothing it did not have.

### What does not change

- The admin bypass stays. `gh pr merge <number> --squash --admin` still
  merges directly and skips the queue.
- Merges stay in the hands of the author: **Merge when ready** or
  `gh pr merge <number> --squash --auto`.
- `strict_required_status_checks_policy` stays `false`.
- The job names do not change.

### Also in this change

The bundle check in `Simulation fast checks` also runs on a push to
`main`. It compares with the commit before the push. An admin merge skips
the queue, so before this change nothing compared its `bundle_id`s with
`main`. Other branches skip it on a push, because a force-push can remove
the commit before the push.

## Alternatives considered

- **Remove the queue.** No PR broke `main` with another PR in 118 merges
  without the queue. But the queue also stops a PR from merging before its
  CI finishes, and the team wants to keep it.
- **Run only the fast jobs in the queue.** A queue run where `main` moved
  is the only run that tests the real merge. If it skips the slow jobs,
  those jobs never run on that merge before `main` has it.
- **Skip when the merge group's parent commit is the PR run's base.** This
  needs the base that the PR run tested, and `ci.yml` does not record it.
  The tree is in the run's own commit, and equal trees prove more than
  equal bases.
- **Lower `check_response_timeout_minutes` from 120.** No queue run came
  near the limit. `Bazel (Linux)` can take 90 minutes on a cold cache, so a
  lower limit can drop a PR that would pass.

## Consequences

- A PR whose base did not move since its last passed run merges about
  1 to 2 minutes after it enters the queue, not about 13 minutes.
- A PR whose base moved still gets a full queue run of its touched areas.
- A flaky test that passed in the PR run does not get a second try in the
  queue. The push run on `main` still runs it after the merge.
- Each PR run stores one small artifact for 7 days.
