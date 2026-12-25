# Lint

```bash
uv run --group lint ruff check          # Python (CI runs this)
uv run --group lint ruff check --fix    # apply the safe fixes
uv run --group lint python tools/lint/slop.py   # copied and unused functions (CI runs this)
uv run --group lint actionlint          # GitHub workflows (CI runs this)
git ls-files -z '*.sh' '*.bash' apps/BEVO/dashd/deploy/labwc-autostart apps/job_runner/deploy/bridge tools/githooks/pre-push ':!autonomy' ':!simulation/bobsim' \
  | xargs -0 uv run --group lint shellcheck --severity=warning   # shell (CI runs this)
```

CI also fails on a switched-off test. The `Lint` job runs
[`no_switched_off_tests.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/lint/no_switched_off_tests.sh),
which also runs in [`tools/check/check.sh`](../check/README.md). It finds
`flaky = True` or `enable_tests = False` in a BUILD file, `DISABLED_` /
`GTEST_SKIP` in C++, or `mark.skip` / `mark.xfail` / `unittest.skip` /
`expectedFailure` in Python, also as a bare `@skip`. `skipif(True, ...)`,
`skipIf(True, ...)` and `__unittest_skip__` are caught too, and so are `skipif(1, ...)`, `skipUnless(False, ...)` and an aliased `@m.skip` or `@m.xfail`. `skipif`,
`skipIf` and `skipUnless` on a real platform condition are fine. Runtime skips
(`pytest.skip()`, `self.skipTest()`) and `tags = ["manual"]` aren't
caught, since both have real uses (a missing optional dependency, Docker
integration suites); a reviewer reads those.
A test that can't pass gets fixed or deleted in its own commit, with the
reason in the PR ([docs/testing.md](../../docs/testing.md)).

Linters for code Bazel doesn't compile, run straight from their own CLIs.
C/C++ formatting lives in [tools/format](../format/README.md), and
`autonomy/` is linted by `ament_lint` in its colcon tests
([ADR-009](../../docs/architecture/009-autonomy-outside-bazel.md)). The
linters are pinned exactly in `pyproject.toml`'s `lint` group, so a linter
upgrade (which can add findings) is a deliberate change, never drift. The
CI `Lint` job always runs; it's seconds.

## Python: ruff

Config is the repo-root
[`ruff.toml`](https://github.com/LonghornRacingElectric/lhre/blob/main/ruff.toml).
The rules catch bugs and unsafe habits, not style: undefined names, unused
imports, mutable default arguments, loop-variable closures, `except
Exception` that swallows everything, `subprocess.run` without `check=`,
requests without a timeout, `shell=True`, `eval`/`exec`, unsafe YAML and
pickle, blocking calls in async code. Formatting is left alone.

## Slop

Slop is code that passes its tests and still costs every later reader. Agents
write it fast, so three checks catch the kinds that a machine can see:

| Check | It fails | It protects | It cannot see |
| ----- | -------- | ----------- | ------------- |
| [`slop.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/lint/slop.py), copies | A Python function of 8 or more statements that is the same as one in another file. New names for the arguments and local variables do not hide a copy. | One thing has one home, so a fix lands once. | A copy with one changed line, a copy named `main`, and copies in C++ or TypeScript. |
| `slop.py`, unused | A Python function, class or method whose name is in no other place in the repo. | Nobody maintains code that nothing runs. | Code that only its own test uses, a function that only calls itself, and a name that a comment or another thing shares. |
| ruff `C901` over 25 | A function with more than 25 paths through it. | A person can review it and a test can cover it. | A long function with few branches. |

They cover the Python files that ruff covers, so not `autonomy/`.

We tried ruff `ERA001` (commented-out code) and left it out. In the newest
PRs that it flagged, the comments were explanations and not old code.

If two copies must stay, for example because two images cannot share a
module, put the reason on the `def` line of the copy: `# copy-ok: <why>`. If
something outside the repo calls a function, or the code finds it with
`getattr`, use `# unused-ok: <why>`. A mark that is no longer needed does not
fail, because the change that made it so can be in a PR about something else.
Code that was there when these checks went on says
`pre-existing when the slop gate went on`. Fix one and delete its comment.

## Shell: shellcheck

Every tracked `.sh`/`.bash` file outside `autonomy/` and BobSim, plus the
one shebang-only script, at warning severity: unquoted expansions that
split, unused variables (usually a typo), `local x=$(cmd)` masking a
failure. A new shebang-only script has to be added to the list in CI.

## Workflows: actionlint

`.github/workflows/*.yml`: unknown keys, `${{ }}` expressions that
reference missing jobs, steps or contexts, and shellcheck on every `run:`
block.

actionlint has a fixed list of runner labels, and a new label of GitHub is an
error until it knows it. Add such a label to
[`.github/actionlint.yaml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/actionlint.yaml).

## Suppressions

There is no baseline file ([ADR-017](../../docs/architecture/017-tests-gate-merges.md)).
A finding is fixed, or suppressed on its own line with the reason after
it: `# noqa: <code> <why>` or `# shellcheck disable=<code> # <why>` on the
line above. Python violations that existed when the gate went on say
`pre-existing when the lint gate went on`; fix one and delete its comment.
RUF100 fails any `noqa` that no longer suppresses anything, so stale ones
can't pile up.
