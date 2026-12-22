# Architecture Decision Records

Numbered, dated records of the decisions that shape this repo — the ones a
new member would otherwise ask "why are we doing it this weird way?" about,
three years after everyone who made the decision graduated.

## Index

<!-- generated: adr-index -->
The docs build generates this table from the ADR files, so it shows only on
the [published site](https://docs.lhre.org/docs/architecture/#index). On
GitHub, open the numbered files in this folder.
<!-- end generated: adr-index -->

## ADRs vs. READMEs

Both exist, on purpose, and they don't overlap:

- **READMEs** (next to the code) are *living how-to docs*: what a directory
  is, how to use its targets, current gotchas. They're rewritten freely as
  the code changes.
- **ADRs** are *decision records*: the context at the time, the options on
  the table, why one won. They are **immutable** — when a decision changes,
  don't edit the old ADR; write a new one and mark the old one
  `Superseded by ADR-NNN`. The old record stays, because "what did we
  believe then, and what changed" is exactly the information turnover
  destroys.

Where a decision already has a long-form why page (e.g.
[build-system.md](../build-system.md)), the ADR stays short and links to it
— the ADR is the durable index entry, not a duplicate.

## When to write one

Write an ADR for decisions that bind the whole repo or outlive one board:
repo layout, build system, a new abstraction layer or enforcement rule, a
convention everyone must follow. Don't write one for local implementation
choices — those belong in the adjacent README or a comment.

These are ADRs, because they bind every area or every contributor:

- [ADR-002](002-bazel.md): Bazel with hermetic toolchains, not CMake.
- [ADR-003](003-lhal.md): app code depends on LHAL interfaces, never ST HAL.
- [ADR-018](018-windows-shell-free.md): Windows builds are shell-free.
- [ADR-037](037-merge-queue.md): PRs merge through the merge queue.

These are not ADRs, because they change one folder and its README holds
the reason:

- The Jetson pins its clocks only for the length of a run, not until
  reboot ([lhr_jetson](../../autonomy/ros2/src/lhr_jetson/README.md#why)).
- The replay viewer builder lives under `apps/telemetry/analysis/`
  ([replay_viewer](../../apps/telemetry/analysis/replay_viewer/README.md)).
- The Claude Code Stop hook lets the third failing stop through
  ([tools/check](../../tools/check/README.md)).

The next number is the next free one on `main` and in open PRs. An open PR
can hold a number that `main` does not show yet:

```bash
for n in $(gh pr list --state open --limit 500 --json number --jq '.[].number'); do
  gh api --paginate "repos/{owner}/{repo}/pulls/$n/files" \
    --jq ".[].filename | select(test(\"^docs/architecture/[0-9]{3}-\")) | \"$n \" + ."
done
```

## Format

Create `docs/architecture/NNN-short-slug.md` with the next free number,
checked against open PRs as above.
Do not edit `mkdocs.yml` or the index. The docs build adds the ADR to the
site nav and to the index table
([tools/docs](../../tools/docs/README.md)). Follow this skeleton:

```markdown
# ADR-NNN: Title stating the decision

- **Status:** Accepted | Superseded by [ADR-MMM](MMM-slug.md)
- **Date:** YYYY-MM

## Context

The problem and the constraints, as they were at the time.

## Decision

What was decided, stated plainly.

## Alternatives considered

Each option that was on the table, and why it lost.

## Consequences

What this makes easy, what it costs, what it commits us to.
```

The docs build reads three things from each ADR, and it fails if one is
missing:

1. The number, from the file name. The name is three digits, a dash and
   a lowercase slug.
2. The title, from the first line, `# ADR-NNN: Title`. The number in the
   heading must match the file name. The nav shows the title up to its
   first colon or semicolon.
3. The status, from the `- **Status:**` line before the first `##`
   section. The index shows the first sentence of that line. Put
   everything that the index must show, such as `Superseded by ADR-MMM`,
   in that sentence.

Two ADRs cannot share a number. Two open PRs can take the same next free
number. The build of the second one to merge then fails and names both
files. Give your ADR the next free number again: rename the file and the
heading.
