# check.sh

`check.sh` runs the checks that CI runs, on your machine, before you push.
It reads the files that changed since `origin/main` (commits, edits and new
files). It maps them to CI areas with
[`tools/ci/changes.py`](../ci/README.md), the same map that the `Changes`
job uses.

```bash
tools/check/check.sh          # lint, then the local tests of each changed area
tools/check/check.sh --fast   # lint only
tools/check/check.sh --all    # lint, then every area, as if every file changed
tools/check/check.sh boards/VCU simulation   # only these folders
```

A PATH limits the check to those folders or files:

- ruff reads the PATH folders. shellcheck reads the changed scripts in
  them. The switched-off test scan, the shell script scan, the skill stubs
  and the docs references always read the whole repo, because they are fast.
- The areas of each PATH run their tests, even when nothing changed
  there. A folder brings in every area below it.
- Bazel tests only `//PATH/...`, so `check.sh boards/VCU` tests the VCU
  and not the whole repo. A folder with no `BUILD` file at or below it
  tests the package that holds it: the nearest parent with its own `BUILD`
  file. A file at the repo root, or a folder in no package, runs no Bazel
  test. A package with no tests passes.

A PATH is relative to the folder that you run the script from. `.` at the
repo root means the whole repo, also next to other PATHs. A PATH outside
the repo exits 2.

`--hook` is for the Claude Code Stop hook. `--pre-push` is for the
[git pre-push hook](../githooks/README.md), which runs for every agent.
With `--rev <commit>`, `--pre-push` checks the files of that commit
instead of the working tree. It fails if any tracked file has uncommitted
edits, because the checks read files on disk and some read the whole
repo.

It prints `PASS`, `FAIL` or `SKIP` for each check, then the list of
failures. It exits 1 if a check failed. On Windows, run it from Git Bash.

## What it runs

| Mode | Check | CI job |
| ---- | ----- | ------ |
| Every mode | ruff (the whole repo in the default mode and `--all`, the changed Python files in `--fast` and `--hook`), shellcheck on changed scripts, actionlint when a workflow changed | `Lint` |
| Every mode | [no switched-off tests, shell scripts that stop on a failure](../lint/README.md), skill stubs, docs references | `Lint` |
| Default, `--all` | `bazel run //tools/format:check` and `bazel test //...` | `Format`, `Bazel` |
| Default, `--all` | `mkdocs build --strict` and the nav hook test | `Docs` |
| Default, `--all` | `node --test` on the HIL dashboard | `HIL dashboard` |
| Default, `--all` | `node --test` on the teleop page | `Teleop page` |
| Default, `--all` | `logsync_test.py`, which starts the logsync server and calls it | `logsync` |
| Default, `--all` | `make -C simulation test` (smoke, then unit), if Docker runs and `simulation/bobsim` is checked out | `Simulation fast checks` |

`--fast` takes a few seconds once `uv` has installed the lint tools. The
default mode takes as long as Bazel needs. With nothing changed since
`origin/main`, the default mode runs lint only and says so. Use `--all` to
run every area.

The changed files are the ones that differ from the commit where your
branch left `origin/main`, plus new files. A shallow clone may not have that
commit. Then `check.sh` compares with `origin/main` itself, which can list
more files, never fewer. With no `origin/main`, every tracked file counts
as changed, and it prints `WARN`.

`check.sh` does not run the Windows Bazel leg, the sanitizers or coverage.

When a check prints `SKIP`, the last line says that not every check ran.
Run the skipped checks, or say in the PR that you did not.

These areas print `SKIP` and the CI job that checks them: FourPost,
autonomy, the phone e-stop app, the teleop page in Chrome, BEVO images and the dash frontend, the
telemetry stack and the telemetry viewer. They need hil, the autonomy
image, a Mac, Docker Compose, secrets or npm, or they are slow. The
[verify skill](../../docs/skills/verify/SKILL.md) says how to run them by
hand.

When `.bazelrc.user` has no BuildBuddy key and no `--config=local` or
`--config=offline`, Bazel runs with `--config=local`. A missing tool
is a `FAIL` that names the tool. `check.sh` never installs anything.

## The Claude Code Stop hook

[`.claude/settings.json`](https://github.com/LonghornRacingElectric/lhre/blob/main/.claude/settings.json)
runs `check.sh --hook` when Claude Code tries to end its turn.

- With no changed files, it exits at once.
- Otherwise it runs the `--fast` checks. A failure exits 2. That sends the
  output back to Claude, which must fix it before it can stop.
- A missing tool is a `SKIP` in the hook, because the agent cannot fix it.
  `--pre-push` does the same, so a person without `uv` can still push.
- The hook blocks 2 failing stops in a row. The third failing stop goes
  through with a warning, and later stops go through too, until a pass
  resets the count. A check that the agent cannot fix must not loop
  forever. CI still fails on it.
- It lints only the changed Python files, so a stray file elsewhere does
  not block the agent.

The hook runs lint only, so that it does not add minutes to each turn. Run
the default mode before you push.

## Permission rules

The same file has these rules for Claude Code:

- `ask` for `git reset --hard` and `git clean`. Both delete work that git
  cannot bring back.
- `deny` for a `git push` that names `main` as a branch (`main`, `:main`, `+main` or `refs/heads/main`, also after `git -C`), forced or not.
  Branch protection already refuses a direct push to `main`, so this
  takes nothing away. A branch name that only contains `main`, such as
  `arjun/remaining-fixes`, does not match.
- `deny` for reading `.env`, `.env.local` and `.env.production`. Those
  files hold local secrets.

A rule matches the command text only. `sh -c '...'`, `git push origin HEAD`
on `main` or `cat .env*` can get past it. Branch protection on `main` is
the real guard.

## Tests

`check_test.py` runs `check.sh` with a fake `git` and fake lint scripts.
It pins the flags, the hook's exit codes and its limit of tries, the base
in a shallow clone, the Bazel key test and the simulation gate.
