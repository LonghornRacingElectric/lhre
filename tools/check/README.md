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

A PATH limits the check to those folders or files. Lint reads only the
changed files there. The areas of each PATH run their tests even when
nothing changed there. Bazel tests only `//PATH/...`, so
`check.sh boards/VCU` tests the VCU and not the whole repo. Give a PATH
relative to the folder that you run the script from.

`--hook` is for the Claude Code Stop hook. `--pre-push` is for the
[git pre-push hook](../githooks/README.md), which runs for every agent.

It prints `PASS`, `FAIL` or `SKIP` for each check, then the list of
failures. It exits 1 if a check failed. On Windows, run it from Git Bash.

## What it runs

| Mode | Check | CI job |
| ---- | ----- | ------ |
| Every mode | ruff, shellcheck on changed scripts, actionlint when a workflow changed | `Lint` |
| Every mode | [no switched-off tests](../lint/README.md), skill stubs, docs references | `Lint` |
| Default, `--all` | `bazel run //tools/format:check` and `bazel test //...` | `Format`, `Bazel` |
| Default, `--all` | `mkdocs build --strict` and the nav hook test | `Docs` |
| Default, `--all` | `node --test` on the HIL dashboard | `HIL dashboard` |
| Default, `--all` | `make -C simulation unit`, if Docker runs and `simulation/bobsim` is checked out | `Simulation fast checks` |

`--fast` takes a few seconds once `uv` has installed the lint tools. The
default mode takes as long as Bazel needs.

These areas print `SKIP` and the CI job that checks them: FourPost,
autonomy, BEVO images and the dash frontend, the telemetry stack and the
telemetry viewer. They need hil, the autonomy image, Docker Compose,
secrets or npm, or they are slow. The
[verify skill](../../docs/skills/verify/SKILL.md) says how to run them by
hand.

With no `.bazelrc.user`, Bazel runs with `--config=local`. A missing tool
is a `FAIL` that names the tool. `check.sh` never installs anything.

## The Claude Code Stop hook

[`.claude/settings.json`](https://github.com/LonghornRacingElectric/lhre/blob/main/.claude/settings.json)
runs `check.sh --hook` when Claude Code tries to end its turn.

- With no changed files, it exits at once.
- Otherwise it runs the `--fast` checks. A failure exits 2. That sends the
  output back to Claude, which must fix it before it can stop.
- A missing tool is a `SKIP` in the hook, because the agent cannot fix it.
  `--pre-push` does the same, so a person without `uv` can still push.
- After 3 failed tries in one session, the hook lets Claude stop and shows
  a warning. A check that the agent cannot fix must not loop forever. CI
  still fails on it.

The hook runs lint only, so that it does not add minutes to each turn. Run
the default mode before you push.

## Permission rules

The same file has these rules for Claude Code:

- `ask` for `git reset --hard` and `git clean`. Both delete work that git
  cannot bring back.
- `deny` for a force push that names `main`, and for reading `.env`,
  `.env.local` and `.env.production`. Those files hold local secrets.

A rule matches the command text only. `sh -c '...'` or `cat .env*` can get
past it. Branch protection on `main` is the real guard. The force-push
rule also matches a branch name that contains `main`, such as
`arjun/domain-fix`. Rename the branch, or push it yourself.

## Tests

`check_test.py` runs `check.sh` with a fake `git` and fake lint scripts.
It pins the flags, the hook's exit codes and the limit of 3 tries.
