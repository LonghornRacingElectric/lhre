# Git hooks

Claude Code reads `.claude/settings.json`, but Codex, Cursor, Copilot,
Gemini CLI and people do not. Git hooks run for every one of them, so the
guards that must hold for everyone live here.

Run this once in each clone:

```bash
bash tools/githooks/install.sh
```

It sets `core.hooksPath` to `tools/githooks` for this clone only. If the
clone already has another `core.hooksPath`, it changes nothing and says so.
Claude Code's `SessionStart` hook runs it for you.

## pre-push

Before each push, `pre-push`:

1. Refuses a push that deletes `main`.
2. Refuses a push to `main` that does not contain the remote `main`. That
   is a force push.
3. Runs [`tools/check/check.sh --pre-push`](../check/README.md): the lint
   checks for the files that changed since `origin/main`. They take a few
   seconds. A missing tool is a `SKIP`, so a person without `uv` can
   still push.

`git push --no-verify` skips the hook. Branch protection on `main` is the
real guard. The hook stops a mistake before it reaches GitHub. The hook
does nothing to `gh pr merge`, which does not run a local push.

On Windows, Git for Windows runs the hook with its own bash. You do not
need Git Bash on `PATH`.

`pre_push_test.py` pins the refusals and the call to `check.sh`, with a
fake `git`.
