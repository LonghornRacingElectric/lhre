# Skill stubs

Each skill lives next to its code, at `docs/skills/<name>/SKILL.md` or
`<area>/docs/skills/<name>/SKILL.md`. Agents do not search the repo for
skills. They load skills from fixed folders. A stub in such a folder copies
the frontmatter of the skill and points to the real `SKILL.md`.

`sync.py` writes one stub for each skill in two folders:

- `.claude/skills/<name>/SKILL.md`, for Claude Code.
- `.agents/skills/<name>/SKILL.md`, for Codex, Gemini CLI, Antigravity,
  Copilot and Cursor.

No one folder works for every agent. The
[Skills section of AGENTS.md](../../AGENTS.md#skills) lists which agent
reads which folder.

The stub name is the name of the skill folder. The script walks the repo and
skips dot folders, `bazel-*`, `node_modules`, `out`, `site` and submodules
such as `simulation/bobsim`. The script owns both stub folders. It removes each file there that no skill
matches. Do not edit the stubs by hand.

## Commands

Run these from the repo root.

1. After you add, rename or remove a skill, or change its frontmatter, write
   the stubs:

   ```bash
   python3 tools/skills/sync.py
   ```

2. To check the stubs, run the same check as CI:

   ```bash
   python3 tools/skills/sync.py --check
   ```

   The check writes nothing. It prints one error for each stale, missing or
   extra stub, and exits 1. It ignores the difference between CRLF and LF
   line endings. The script always writes LF.

The tests are in `sync_test.py`: `bazel test //tools/skills:sync_test`, or
without Bazel, `python3 -m unittest tools.skills.sync_test`.
