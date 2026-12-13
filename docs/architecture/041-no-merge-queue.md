# ADR-041: No merge queue, and no merge before `All checks passed`

- **Status:** Accepted. Supersedes [ADR-037](037-merge-queue.md).
- **Date:** 2026-12

## Context

[ADR-037](037-merge-queue.md) put `main` behind GitHub's merge queue on
2026-12-09. It named two real problems:

1. **Hidden conflicts.** The `Presubmits` ruleset does not require a branch
   to be up to date. So two PRs can each pass on an old `main` and break
   `main` together, with no git conflict to warn anyone.
2. **Merges before CI.** A person had to wait for a green `All checks passed`
   and then click merge. If they did not wait, a PR could merge before its
   own CI finished.

We checked both problems against lhre's own history from 2026-11-10 to
2026-12-13: 131 merges, 950 `ci.yml` runs, the jobs of every completed run
and the ruleset's rule-suite log for `main`.

| Question | Result |
| -------- | ------ |
| Merges before the queue (2026-11-10 to 2026-12-08) | 118. About 4 a day, 5 on a day with merges, 17 at the peak. |
| Merges that landed after `main` moved since their last PR run | 30% of them, up to 9 merges behind. |
| `main` breaks from two PRs that each passed alone | 0, before and after the queue. |
| Red push runs on `main` | 2 of 131. Both were infrastructure or a flaky test: a BobSim submodule clone that failed (#465) and a Kafka timeout in `data_flow_test` (#477). #477 went through the queue. |
| Weekly runs of every area (2026-11-16, 11-23, 11-30, 12-07) | All green. |
| Merges before their own PR run finished | 30 of 118. 2 of them (#254, #273) never got a green run. |
| How those 30 merged | Admins merged all of them. The rule-suite log covers 11 of them, and each one bypassed `required_status_checks` through the admin bypass on `Presubmits`. The other 19 are older than the log. |
| PR CI time, green runs | Median about 8.5 minutes, 90th percentile about 20 minutes. Slowest jobs: `Autonomy (colcon)` (median 9 minutes), `Bazel (Windows)` (7 minutes), `Telemetry` (6 minutes). |
| Time the queue adds, from **Merge when ready** to merge | Median about 13 minutes, from 3 to 22 minutes, over 12 queued PRs. |

So problem 1 did not happen at this team's rate of merges. The queue cost
about 13 minutes and one more CI run for each PR to prevent it. It also
took the time of the merge away from the author.

Problem 2 did happen, but the queue did not fix it. The required check
already stopped everyone but admins. Every early merge in the log used the
admin bypass, and the queue keeps that bypass (`--admin` skips the queue).

## Decision

1. There is no merge queue. The `merge_queue` rule leaves the `Presubmits`
   ruleset (id 20625509).
2. The author merges by hand, at the time they choose, with
   `gh pr merge <number> --squash` or the **Squash and merge** button.
   GitHub's auto-merge (`--auto`) is optional, for a PR that the author
   wants to merge as soon as it is ready. It is not the default.
3. `All checks passed` stays the only required check, and nobody bypasses
   it. The admin role leaves the bypass list of `Presubmits`. Admins keep
   their bypass on `Reviews`, so a stalled review can still go through.
4. `strict_required_status_checks_policy` stays `false`. "Require branches
   to be up to date" would make 30% of PRs update their branch and run CI
   again, to prevent a break that did not happen. An author does not need
   to merge `main` into a branch unless it has a git conflict.
5. The push run on `main` catches a hidden conflict after the merge. It
   runs the areas that the merge changed. The weekly run checks every area.
6. The bundle check in `Simulation fast checks` also runs on a push to
   `main`. It compares with the commit before the push. ADR-037 ran it only
   in the queue, so without this step two PRs could take the same
   `bundle_id` and nothing would fail.

This command makes the ruleset change for items 1 and 3:

```bash
gh api repos/LonghornRacingElectric/lhre/rulesets/20625509 \
  | jq '{rules: [.rules[] | select(.type != "merge_queue")], bypass_actors: []}' \
  | gh api --method PUT repos/LonghornRacingElectric/lhre/rulesets/20625509 --input -
```

Check it with
`gh api repos/LonghornRacingElectric/lhre/rulesets/20625509 --jq '[.rules[].type], .bypass_actors'`.
It must list `deletion`, `non_fast_forward`, `pull_request` and
`required_status_checks`, and an empty bypass list.

If CI itself is broken and a fix cannot get a green run, an admin can put
the bypass back for that one merge, then remove it again. GitHub logs
both ruleset changes.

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
  each PR, and the queue picks the time of the merge. It did not stop
  early merges, because the admin bypass skips it.
- **Require branches to be up to date.** It prevents hidden conflicts too.
  It makes the author update the branch and wait for CI again each time
  `main` moves, which happened for 30% of PRs.
- **Make auto-merge the default.** It stops a person from merging before
  CI only if they use it. The authors want to choose when a PR merges, and
  the required check with no bypass already stops an early merge.
- **Keep the admin bypass on `Presubmits`.** This was the state before
  ADR-037. It let 30 PRs merge before their own CI finished.

## Consequences

- A PR merges when its author clicks merge, after one CI run. There is no
  13-minute wait in a queue.
- Nobody can merge a PR before `All checks passed` is green. An author who
  stacks PRs waits for each PR's own run before merging it.
- A hidden conflict, if one happens, breaks `main`. The push run shows it,
  and the next PR fixes it. A queue would have stopped it before the merge.
- ADR-037's plan to make the queue wait for Ultron's verdict does not
  apply. Ultron's verdict stays a PR comment that gates nothing.
- Nothing in this repo sends an alert when `main` goes red. By default,
  GitHub tells the person who merged when their push run fails. The GitHub
  app in Slack can also post each push run on `main` and its result. To
  turn that on, run this command in the Slack channel. It changes no file
  in this repo:
  `/github subscribe LonghornRacingElectric/lhre workflows:{name:"CI" event:"push" branch:"main"}`
