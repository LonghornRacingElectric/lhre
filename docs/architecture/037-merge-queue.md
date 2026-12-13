# ADR-037: PRs merge through GitHub's merge queue

- **Status:** Superseded by [ADR-041](041-no-merge-queue.md)
- **Date:** 2026-12

## Context

Before this ADR, a PR merged when it had an approval (or a bypass) and a
green `All checks passed`. A person watched CI and then clicked merge. The
`Presubmits` ruleset does not require a branch to be up to date
(`strict_required_status_checks_policy: false`). So a PR's result came
from main as it was at the time of the PR's last run, not from the main it
merged into. Two PRs could each pass and break main together. From
2026-11-24 to 2026-12-08, 73 PRs merged to main: about 5 a day, with 15 on
2026-11-29.

GitHub's merge queue fixes both problems. A person adds a PR that meets
the rules to the queue. GitHub then makes a merge group commit: main, plus
the PRs ahead in the queue, plus this PR. It runs the required checks on
that commit through the `merge_group` event, and merges the PR when they
pass. Nobody watches CI and then clicks merge.

The queue only works if CI reports on `merge_group` events. If the
required check never reports there, the queue waits until its timeout and
then removes the PR
([GitHub](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue)).

## Decision

PRs to `main` merge through the merge queue. To queue a PR, click
**Merge when ready** or run `gh pr merge <number> --squash --auto`. The
queue squashes every PR, whatever method the PR names.

### CI in the queue

`ci.yml` runs on `merge_group` (`types: [checks_requested]`). A queue run
is path-gated like a PR run. This table gives what each event-dependent
part of `ci.yml` does in a queue run:

| Where | In a queue run |
| ----- | -------------- |
| `concurrency` | `pull_request.number` is empty, so each queue run gets its own group and cancels nothing. Each queue run reports for a different merge group. |
| `Changes` job | Lists the files from `merge_group.base_sha` (the merge group's parent commit) to `merge_group.head_sha` through the compare API, as a push does. 300 files or more runs everything. |
| Bundle check in `Simulation fast checks` | Runs `make check-vehicle` against `merge_group.base_sha`. That commit has every PR merged since this PR's own run, so a `bundle_id` that one of them took fails in the queue, not on main. |
| Wire compatibility in `Telemetry` | The baseline is `merge_group.base_sha`. |
| Autonomy runner (`autonomy_hil`, `tools/ci/hil/route.py`) | As for a push: hil's runner when it is online, else GitHub's. `HEAD_REPO` is empty, and only a `pull_request` run can be a fork's. A fork PR's queue run can run on hil too, because it has an approval. |
| Telemetry secrets check (`FORK`) | Empty. The merge group branch is in this repo, so the run gets the secrets, and a missing secret fails it. |
| Changed-line coverage | PR runs only. It gates nothing. |
| `Publish telemetry releases to GHCR` | Never runs: it needs a manual run with `publish` checked. Promotion also needs `github.ref_name` to be the deploy branch, and a queue ref is `gh-readonly-queue/main/...`. |
| `All checks passed` | `if: always()`, so it reports on every queue run. |

No other workflow reports a required check. CodeQL, `docs.yml`,
`pr-conflicts.yml` and the simulation workflows do not run on
`merge_group`, and none of them runs on a push to a `gh-readonly-queue/`
branch.

The push run on `main` stays. It writes the caches that PRs restore, and it
checks a direct merge by an admin, which skips the queue.

### Path gating in the queue

`tools/ci/changes.py` names the events that can skip a job:
`PATH_GATED_EVENTS = {"pull_request", "push", "merge_group"}`. Any other
event runs every area, even when it gets a file list. A new trigger in
`ci.yml` skips nothing until someone adds it there, with a test.
`changes_test.py` reads `ci.yml` and fails on a trigger that is neither
path-gated nor in its run-everything list.

Path gating in the queue is safe only with the `ALLGREEN` grouping. An area
outside the file list is the same as in the merge group's parent commit.
With `ALLGREEN`, that parent is main or a queue entry that must pass its own
run before anything behind it merges. With `HEADGREEN`, the entries ahead do
not have to pass, so a skipped area would have no green run behind it.

### Ruleset settings

The `Presubmits` ruleset (id 20625509) gets this `merge_queue` rule. The
other rules and the bypass list do not change.

| Setting | Value | Why |
| ------- | ----- | --- |
| `merge_method` | `SQUASH` | The repo squash-merges. |
| `grouping_strategy` | `ALLGREEN` | Every PR's own merge group commit must pass. Path gating needs it (above). |
| `max_entries_to_build` | `5` | Enough for about 5 merges a day and peaks of 15. More parallel builds cost runner time and BuildBuddy remote execution, and are wasted when an entry ahead fails. |
| `max_entries_to_merge` | `5` | The queue can merge up to 5 passed entries in one push. |
| `min_entries_to_merge` | `1` | The queue does not wait for other PRs. |
| `min_entries_to_merge_wait_minutes` | `5` | Applies only to a minimum above 1, so it delays nothing now. |
| `check_response_timeout_minutes` | `120` | Above the longest job limit, `Bazel (Linux)` at 90 minutes, plus `Changes`, `All checks passed` and runner waits. |

Job limits in `ci.yml` on 2026-12-08: `Bazel (Linux)` 90 minutes,
`Bazel (Windows)` 60, `FourPost` 60, `Simulation fast checks` 45,
`Telemetry viewer` 15 and `HIL dashboard` 5. The other jobs have no
`timeout-minutes`, so GitHub's 360-minute limit applies, and in the queue
the 120-minute timeout is their limit. In the last 100 CI runs before this
ADR, the slowest passing job took 28 minutes (`Autonomy (colcon)`) and the
slowest passing run took 29 minutes.

This command adds the rule. `PUT` takes the whole `rules` list, so the
command sends the current rules plus the new one:

```bash
gh api repos/LonghornRacingElectric/lhre/rulesets/20625509 \
  | jq '{rules: (.rules + [{type: "merge_queue", parameters: {
      merge_method: "SQUASH",
      grouping_strategy: "ALLGREEN",
      max_entries_to_build: 5,
      max_entries_to_merge: 5,
      min_entries_to_merge: 1,
      min_entries_to_merge_wait_minutes: 5,
      check_response_timeout_minutes: 120}}])}' \
  | gh api --method PUT repos/LonghornRacingElectric/lhre/rulesets/20625509 --input -
```

To remove the rule again:

```bash
gh api repos/LonghornRacingElectric/lhre/rulesets/20625509 \
  | jq '{rules: [.rules[] | select(.type != "merge_queue")]}' \
  | gh api --method PUT repos/LonghornRacingElectric/lhre/rulesets/20625509 --input -
```

`strict_required_status_checks_policy` stays `false`. The queue tests each
PR on the current main, so "require branches to be up to date" would only
add update-branch work.

### Who can queue a PR

GitHub lets a user with write access add a PR to the queue "once a pull
request has passed all required branch protection checks"
([GitHub](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue)).
A bypass does not count as passing. An admin can instead "directly merge
the pull request by checking **Merge without waiting for requirements to be
met (bypass branch protections)**"
([GitHub](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/incorporating-changes-from-a-pull-request/merging-a-pull-request-with-a-merge-queue)).
The docs do not say more. A user test in September 2026 found that no
bypass actor (`pull_request` mode, `always` mode or the admin role) can
queue a PR that lacks a required approval. GitHub support called that
intended
([community discussion 208718](https://github.com/orgs/community/discussions/208718)).

So for the `Reviews` ruleset (admin role `always`, team `autonomous` in
`pull_request` mode):

- An unapproved PR cannot enter the queue, whoever wrote or queues it.
- An admin can merge it directly with `gh pr merge <number> --squash --admin`.
  That skips the queue and its CI run. Only the push run on main checks it,
  after the merge.
- A member of `autonomous` who is not an admin cannot merge an unapproved
  PR at all. The team's bypass covers `Reviews`, but the `merge_queue` rule
  is in `Presubmits`, which only admins bypass. Before the queue, these
  members could merge their own PRs through the bypass.

If that self-merge matters again, two options are open. Both need a test
on one PR first. `exempt` mode on `Reviews` for the team may let its
members queue an unapproved PR, but it writes no bypass audit entry.
GitHub's REST docs say: "When `bypass_mode` is `exempt`, rules will not be
run for that actor and a bypass audit entry will not be created"
([GitHub](https://docs.github.com/en/rest/repos/rules#update-a-repository-ruleset)).
A `pull_request` bypass on `Presubmits` for the team would let them merge
directly, which skips the queue.

To leave the queue, click **Remove from queue** on the PR.

### A gate for Ultron

Ultron (`lhre-ultron[bot]`) is a review bot. It posts its verdict ("Safe
to merge", "Merge after fixes" and others) as a PR comment, not as a
check. The queue does not wait for it.

Do not make an Ultron check required in the ruleset. A required check must
also report on the merge group commit. A check that Ultron posts only on PR
heads never reports there, so the queue would wait 120 minutes and then
drop every PR.

To make the queue wait for Ultron later:

1. Ultron posts its verdict as a check run named `Ultron` on the PR's head
   commit: `success` for "Safe to merge", `failure` for every other
   verdict. It posts again for each new head commit. A check run carries
   Ultron's app ID, so CI can tell it from a status that another app or
   person sets with the same name.
2. `All checks passed` gets one more step, on `merge_group` runs only, that
   runs when a repository variable (for example `ULTRON_GATE`) is `on`:
   1. Find this run's queue entry: in GraphQL
      `repository.mergeQueue(branch: "main").entries`, the entry whose
      `headCommit.oid` is `merge_group.head_sha`. Its `pullRequest` gives
      the PR number and `headRefOid`. Check this against a real queue run.
   2. Read the `Ultron` check run on `headRefOid`, filtered to Ultron's app
      ID: `GET /repos/{owner}/{repo}/commits/{sha}/check-runs?check_name=Ultron&app_id=<id>`.
   3. Fail, with a message that names the PR, unless the conclusion is
      `success`. If Ultron has not reported yet, wait a fixed time first.

   Put this logic in a script in `tools/ci/` with a unit test, as
   `changes.py` is, and give the job `checks: read`.

This keeps one required check. PR runs do not depend on Ultron, which
matters because a PR's `All checks passed` does not run again when Ultron
posts later. An admin can set the variable to `off` when Ultron is not
running, with no PR and no ruleset change. With `ALLGREEN`, each queue run checks
only its own PR, because the entries ahead have their own runs.

## Alternatives considered

- **Merge by hand with "require branches to be up to date".** Every PR
  would update and run CI again after each merge to main, about 5 times a
  day. A person still waits and clicks merge.
- **`HEADGREEN` grouping.** Fewer runs must pass, but an entry that failed
  can merge inside a passing group, and path gating would be unsafe.
- **Run every job in the queue.** An autonomy-only PR would build Bazel on
  Linux and Windows and run Telemetry and FourPost, for no gain under
  `ALLGREEN`.
- **Ultron posts its check on each merge group commit** (it handles the
  `merge_group` webhook), and the ruleset requires `Ultron` pinned to its
  app ID. lhre then needs no code. But no PR can merge while Ultron is not
  running, and the only off switch is a ruleset change.

## Consequences

- A PR merges only after its exact merge commit passed CI. Nobody watches
  CI to merge.
- A merged PR runs CI up to three times: on the PR, in the queue and on the
  push to main. In the last 100 runs a passing CI run took 16 minutes
  (median) and 24 minutes (90th percentile). That is the wait from queue
  to merge when the queue is empty.
- A queue run of a PR from a fork has the repository secrets, because the
  merge group branch is in this repo. Every file that CI builds or runs
  comes from the PR, `ci.yml` included, so it can change the job
  permissions. The BuildBuddy key in that run can also write the remote
  cache that main reads, and the autonomy job can run on hil's
  self-hosted runner. Review every such file in a fork PR before you
  approve it. The PR gets the same secrets on main after it merges, so the
  queue adds little new exposure.
- An unapproved PR cannot use the queue. Admins merge it directly, without
  the queue's run. Non-admin `autonomous` members cannot merge it.
- Add the `merge_queue` rule only after this ADR's PR is on main. Before
  that, the queue would wait for a check that `ci.yml` does not send.
