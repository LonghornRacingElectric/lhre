# Skill stubs

Each skill lives next to its code, at `docs/skills/<name>/SKILL.md` or
`<area>/docs/skills/<name>/SKILL.md`. Agents do not search the repo for
skills. They load skills from fixed folders. A stub in such a folder copies
the frontmatter of the skill and points to the real `SKILL.md`.

`sync.py` writes one stub for each skill in two folders:

- `.claude/skills/<name>/SKILL.md`, for Claude Code.
- `.agents/skills/<name>/SKILL.md`, for Codex, Gemini CLI, Antigravity,
  Copilot and Cursor.

No one folder works for every agent:

| Agent | Reads skills from | Reads instructions from |
| ----- | ----------------- | ----------------------- |
| Claude Code | `.claude/skills` | `CLAUDE.md`, which imports `AGENTS.md` |
| Codex | `.agents/skills` | `AGENTS.md` |
| Gemini CLI | `.agents/skills` | `GEMINI.md`, which imports `AGENTS.md` |
| Antigravity | `.agents/skills` | `AGENTS.md` and `GEMINI.md` |
| Copilot, Cursor | `.agents/skills` or `.claude/skills` | `AGENTS.md` |

The stub name is the name of the skill folder. The script walks the repo and
skips dot folders, `bazel-*`, `node_modules`, `out`, `site` and submodules
such as `simulation/bobsim`. The script owns both stub folders. It removes each file there that no skill
matches. Do not edit the stubs by hand.

Before it writes or checks a stub, the script checks the skill's frontmatter
against the [Agent Skills spec](https://agentskills.io/specification). An
agent can skip a skill with a bad value and give no warning. The script fails
if:

- `name` is not the same as the folder name.
- `name` has more than 64 characters, or has characters other than
  lowercase letters, numbers and single hyphens between them.
- `description` is missing or empty, or has more than 1,024 characters.

It does not check how well a skill is written.

## Commands

The script finds the repo from its own location, so you can run it from any
folder. It fails, and deletes nothing, if it finds no skill.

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
