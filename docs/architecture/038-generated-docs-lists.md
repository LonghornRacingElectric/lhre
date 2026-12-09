# ADR-038: The docs build generates the ADR and testing campaign lists

- **Status:** Accepted
- **Date:** 2026-12

## Context

Two lists in the docs grow by one entry in many PRs: the ADRs and the
autonomy testing campaigns. Each new entry needed a line in the `mkdocs.yml`
nav and a row in an index table (`docs/architecture/README.md` and
`autonomy/testing/README.md`). Every PR added its line at the end of the
same list, so any two open PRs that added an entry conflicted. In the two
weeks before 2026-12-08, 21 of the 28 commits that changed `mkdocs.yml`
added a line to one of these two lists.

The hand-made lists also drifted. ADR-011 was never in the nav. Twice in
one week, two PRs took the same ADR number, and no check caught it.

## Decision

The docs build generates both lists from the files on disk, with an MkDocs
hook, [tools/docs](../../tools/docs/README.md):

- `mkdocs.yml` keeps one placeholder for each list. The hook replaces it
  with one nav entry for each page: ADRs by number, campaigns oldest first.
- The index tables are generated on the published site. On GitHub, each
  index page keeps its intro and its conventions, and links to the
  published table.
- Each title comes from the page's first heading. An ADR status comes from
  its Status line. The campaign question, status and data link come from
  a `campaign:` front matter block in the campaign README, because the
  README text does not give them in a fixed form.
- The build fails when two ADRs share a number, when a page breaks the
  format, or when a placeholder or a marker is missing.

A new ADR or campaign changes only its own files.

## Alternatives considered

- **Keep the hand-made lists and resolve conflicts.** Each conflict is
  small, but GitHub runs no CI on a conflicted PR, and every open PR that
  adds an entry needs a rebase after each merge.
- **A nav plugin, such as `mkdocs-awesome-pages-plugin`.** It sorts files by
  name and does not make the index tables. Titles would need a `.pages`
  file in each folder. It also adds a dependency for one hook's work.
- **Generate the index tables into the committed READMEs.** GitHub readers
  would see the tables, but every new entry would change the same lines of
  the README again, so the conflicts stay. A CI check that the README is up
  to date would also fail on every PR that is behind `main`.
- **Nav titles from the file slug.** The old nav titles came from the slug,
  for example `ADR-037 Merge Queue`. A slug has no capital letters or
  symbols, so acronyms such as `C++` and names such as `hil` come out
  wrong. The heading is the title that the author wrote.

## Consequences

- PRs that add an ADR or a campaign no longer conflict on `mkdocs.yml` or
  on an index table.
- The nav shows the heading of each ADR, which is longer than the old
  hand-written titles.
- A GitHub reader does not see the index tables. They follow the link to
  the published site or open the files.
- Each campaign README carries `campaign:` front matter. GitHub shows it
  as a small table at the top of the README.
- Other lists in `mkdocs.yml` stay hand-written. A list that starts to
  conflict often can get a placeholder in the same hook.
