# Git hooks

Claude Code reads `.claude/settings.json`, but Codex, Cursor, Copilot,
Gemini CLI and people do not. Git hooks run for every one of them, so the
guards that must hold for everyone live here.

Run this once in each clone:

```bash
bash tools/githooks/install.sh
```

It sets `core.hooksPath` to `tools/githooks` for this clone only. It changes
nothing, and says why, when:

- `core.hooksPath` already has another value, in any git config scope.
  A local value would hide a global one, such as a secret scanner.
- `.git/hooks` has hooks of your own.
- `git config lhre.noHooks true` is set. Use this to opt out. It also
  turns off hooks that are already installed.

Claude Code's `SessionStart` hook runs it for you.

## pre-push

Before each push, `pre-push`:

1. Refuses a push that deletes `main`.
2. Refuses a push to `main` that does not contain the remote `main`. That
   is a force push.
3. Runs [`tools/check/check.sh --pre-push --rev <commit>`](../check/README.md)
   for the branch that you push: the lint checks for the files that the
   commit changed since `origin/main`. They take a few seconds. A missing
   tool is a `SKIP`, so a person without `uv` can still push. Tracked
   files must have no uncommitted edits, because the checks read the files
   on disk and some read the whole repo. Stash your other work first.

It lints only a branch that is checked out. For any other branch, a tag or
a delete, it prints a note and lets CI lint it.

`git push --no-verify` skips the hook. Branch protection on `main` is the
real guard. The hook stops a mistake before it reaches GitHub. The hook
does nothing to `gh pr merge`, which does not run a local push.

On Windows, Git for Windows runs the hook with its own bash. You do not
need Git Bash on `PATH`.

`pre_push_test.py` pins the refusals, the refs that it lints and the call
to `check.sh`, with a fake `git`. It also pins that `install.sh` fails when git
cannot write the config.
