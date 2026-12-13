# ADR-041: PRs merge by auto-merge, with no merge queue

- **Status:** Accepted. Supersedes [ADR-037](037-merge-queue.md).
- **Date:** 2026-12

## Context

[ADR-037](037-merge-queue.md) put `main` behind GitHub's merge queue on
2026-12-09. It named two real problems:

1. **Hidden conflicts.** The `Presubmits` ruleset does not require a branch
   to be up to date. So two PRs can each pass on an old `main` and break
   `main` together, with no git conflict to warn anyone.
2. **Watching CI.** A person had to wait for a green `All checks passed`
   and then click merge. If they did not wait, a PR could merge before its
   own CI finished.

We checked both problems against lhre's own history from 2026-11-10 to
2026-12-13: 131 merges, 950 `ci.yml` runs and the jobs of every completed
run.

| Question | Result |
| -------- | ------ |
| Merges before the queue (2026-11-10 to 2026-12-08) | 118. About 4 a day, 5 on a day with merges, 17 at the peak. |
| Merges that landed after `main` moved since their last PR run | 30% of them, up to 9 merges behind. |
| `main` breaks from two PRs that each passed alone | 0, before and after the queue. |
| Red push runs on `main` | 2 of 131. Both were infrastructure or a flaky test: a BobSim submodule clone that failed (#465) and a Kafka timeout in `data_flow_test` (#477). #477 went through the queue. |
| Weekly runs of every area (2026-11-16, 11-23, 11-30, 12-07) | All green. |
| Merges before their own PR run finished | 30 of 118. 2 of them (#254, #273) never got a green run. |
| PR CI time, green runs | Median about 8.5 minutes, 90th percentile about 20 minutes. Slowest jobs: `Autonomy (colcon)` (median 9 minutes), `Bazel (Windows)` (7 minutes), `Telemetry` (6 minutes). |
| Time the queue adds, from **Merge when ready** to merge | Median about 13 minutes, from 3 to 22 minutes, over 12 queued PRs. |

So problem 1 did not happen at this team's rate of merges. The queue cost
about 13 minutes and one more CI run for each PR to prevent it. Problem 2
did happen, but auto-merge fixes it without a second CI run.

## Decision

PRs to `main` merge by GitHub's auto-merge. There is no merge queue.

1. Run `gh pr merge <number> --squash --auto`, or click
   **Enable auto-merge**. GitHub merges the PR when it has its approval and
   a green `All checks passed`. Nobody watches CI.
2. `All checks passed` stays the only required check.
3. `strict_required_status_checks_policy` stays `false`. "Require branches
   to be up to date" would make 30% of PRs update their branch and run CI
   again, to prevent a break that did not happen.
4. The push run on `main` catches a hidden conflict after the merge. It
   runs the areas that the merge changed. The weekly run checks every area.
5. The bundle check in `Simulation fast checks` also runs on a push. It
   compares with the commit before the push. ADR-037 ran it only in the
   queue, so without this step two PRs could take the same `bundle_id` and
   nothing would fail.

The `merge_queue` rule leaves the `Presubmits` ruleset (id 20625509). This
command removes it:

```bash
gh api repos/LonghornRacingElectric/lhre/rulesets/20625509 \
  | jq '{rules: [.rules[] | select(.type != "merge_queue")]}' \
  | gh api --method PUT repos/LonghornRacingElectric/lhre/rulesets/20625509 --input -
```

`ci.yml` keeps its `merge_group` trigger and the queue branches of its
steps. They are tested, and they cost nothing while no ruleset sends
`merge_group` events. If we turn the queue on again, ADR-037's command adds
the rule and nothing else has to change.

## When to look again

Turn the queue on again, with a new ADR, if one of these happens:

- `main` breaks because two PRs that each passed alone merged together.
  One break is enough to look. Two in a month is a reason to change.
- The rate of merges grows so much that `main` often moves while a PR's CI
  runs. At 30% of PRs it did not cause a break.

Change the ruleset to "require branches to be up to date" only for the
same reasons, and only if the queue is not an option.

## Alternatives considered

- **Keep the merge queue.** It prevents hidden conflicts, but none happened
  in 118 merges without it. It adds about 13 minutes and one more CI run to
  each PR. It also stops a member of the `autonomous` team who is not an
  admin from merging their own PR (ADR-037, "Who can queue a PR").
- **Require branches to be up to date.** It prevents hidden conflicts too.
  It makes the author update the branch and wait for CI again each time
  `main` moves, which happened for 30% of PRs.
- **Click merge by hand.** This was the state before ADR-037. It let 30 PRs
  merge before their own CI finished.

## Consequences

- A PR merges about 13 minutes sooner after its approval and green CI.
  Each PR runs CI once, not twice.
- A hidden conflict, if one happens, breaks `main`. The push run shows it,
  and the next PR fixes it. A queue would have stopped it before the merge.
- An admin can still merge a PR with no green run, through the bypass on
  `Presubmits`. Auto-merge is the convention, and the bypass is for a
  stalled review or a broken `main`.
- A member of the `autonomous` team can again merge their own PR through
  the bypass on `Reviews`.
- ADR-037's plan to make the queue wait for Ultron's verdict does not
  apply. Ultron's verdict stays a PR comment that gates nothing.
- Nothing in this repo sends an alert when `main` goes red. By default,
  GitHub tells the person who merged when their push run fails. The GitHub
  app in Slack can also post each push run on `main` and its result. To
  turn that on, run this command in the Slack channel. It changes no file
  in this repo:
  `/github subscribe LonghornRacingElectric/lhre workflows:{name:"CI" event:"push" branch:"main"}`
