# Docs nav hook

`nav_hook.py` is an MkDocs hook. At docs build time it generates two lists
that grow in many PRs:

- the Architecture Decision Records (ADRs), `docs/architecture/NNN-*.md`.
- the autonomy testing campaigns, `autonomy/testing/<YYYY-MM-DD>-<name>/README.md`.

Before this hook, each new ADR or campaign added a line at the end of its
list in the `mkdocs.yml` nav, and a row at the end of an index table. Two
open PRs that did this always conflicted. Now a new ADR or campaign
changes only its own files. [ADR-038](../../docs/architecture/038-generated-docs-lists.md)
records the decision.

## What it generates

| Output | Where | Order |
| ------ | ----- | ----- |
| ADR nav entries | in place of `- generated: adrs` in `mkdocs.yml` | by number |
| Campaign nav entries | in place of `- generated: testing-campaigns` | by folder name, so oldest first |
| ADR index table | between the `adr-index` markers in [docs/architecture/README.md](../../docs/architecture/README.md) | by number |
| Campaign index tables | between the `campaign-index` and `simulator-validation-index` markers in [autonomy/testing/README.md](../../autonomy/testing/README.md) | oldest first |

A marker block is `<!-- generated: NAME -->`, then text, then
`<!-- end generated: NAME -->`. The hook replaces the whole block with the
table. GitHub shows the text in the block, which links to the published
table. Keep the blocks in the page.

Titles and columns come from the pages:

- ADR: the number from the file name, the title from the first line
  `# ADR-NNN: Title`, and the status from the first sentence of the
  `- **Status:**` line. [docs/architecture/README.md](../../docs/architecture/README.md#format)
  gives the format.
- Campaign: the date from the folder name, the title from the first `#`
  heading, and the question, status and data link from a `campaign:` front
  matter block. [autonomy/testing/README.md](../../autonomy/testing/README.md#index-fields)
  gives the keys.
- A nav title is the title up to its first colon or semicolon, with no
  date. A campaign entry adds the folder date at the end.
- A `README.md` in a subfolder of a campaign, such as `viewer/README.md`,
  gets a nav entry after its campaign.

## What fails the build

The hook stops `mkdocs build` with a message that names the file and the
fix when:

1. Two ADR files have the same number. This check is here, not in
   [docs_check](../docs_check/README.md), because BobSim and BobLib run
   copies of `docs_check.py` that must stay the same.
2. An ADR file name, heading or Status line breaks the format.
3. A campaign folder has no README, no heading, or no complete
   `campaign:` front matter.
4. A placeholder in `mkdocs.yml` or a marker block in an index page is
   missing, unknown or repeated.

A page that is in no nav entry does not fail the build. MkDocs lists such
pages at `INFO` level and `--strict` ignores them. The generated lists
include every ADR and campaign, so those pages cannot be left out.

## Commands

Run these from the repo root.

```bash
uv run --group docs mkdocs build --strict                  # runs the hook
uv run --group docs python -m unittest tools.docs.nav_hook_test
```

The CI `Docs` job runs both. The tests need PyYAML from the `docs` group,
so they do not run under Bazel.

## Gotchas

- The hook works in `on_config`, on the nav as plain YAML data. MkDocs then
  checks the generated entries like hand-written ones. The module
  docstring says why `on_nav` is worse.
- MkDocs loads the hook file alone, with no package around it. Do not
  import other repo modules from it.
- Do not use `status` or `title` as top-level front matter keys in a
  campaign. MkDocs reads `title` and the Material theme reads `status`.
  The hook keys sit under `campaign:` for that reason.
