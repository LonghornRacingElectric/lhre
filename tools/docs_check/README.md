# Docs check

`docs_check.py` fails when a Markdown doc names something that does not
exist. Docs drift when code moves, because nothing fails. `mkdocs build
--strict` finds broken links between `.md` files. It does not find a dead
path in backticks or a removed `make` target. This check finds them.

It reads every Markdown file that git lists and reports:

1. A relative link to a file that does not exist.
2. A repo path in backticks, such as `tools/skills/sync.py`, that matches
   no file or folder.
3. A `make <target>` in code that matches no target in any makefile. It
   reads `-C <dir>` and other options.

The script uses only the Python standard library and git. It needs no
network.

## Commands

Run these from the repo root.

```bash
python3 tools/docs_check/docs_check.py
python3 -m unittest tools.docs_check.docs_check_test   # or bazel test //tools/docs_check:docs_check_test
```

The CI `Lint` job runs the first command on every PR.

## What it skips

A doc names many paths that are correct but are not in git. To keep false
alarms low, the check skips:

- Paths with a placeholder: `<name>`, `*`, `{a,b}`, `$VAR`, `...`.
- Paths that `.gitignore` covers, such as `out/`. Those are run outputs.
- A bare folder name such as `raw/`. That is usually an output folder.
- Paths inside a submodule. When a submodule is not checked out, as in the
  `Lint` job, the check also skips paths that do not start at a top-level
  folder of lhre.
- A path given from inside a package, such as `pipeline/generator.py`. It
  passes if some file in the repo ends with it.
- Commands in fenced code blocks, except `make` targets. Shell comments
  (`# ...`) are skipped. A `#`, `;`, `|` or `&&` in quotes is part of a
  value.

## .docs-check-ignore

If a doc names a missing path on purpose, add a glob for it to
`.docs-check-ignore` at the repo root. Write a comment above each entry that
says why. A `doc: <glob>` line skips whole files, for example ADRs. A
`make <glob>` line allows a `make` target that no makefile here defines. ADRs do
not change after they merge, so they keep old paths.

Do not add an entry only to get CI green. A "known stale" entry is debt.
Fix the doc, then delete the entry.

## Copies

[BobSim](https://github.com/BobDyn/BobSim/blob/main/bobsim/build/docs_check.py) and
[BobLib](https://github.com/BobDyn/BobLib/blob/main/Tools/docs_check.py) run
the same script. Keep the copies the same.
