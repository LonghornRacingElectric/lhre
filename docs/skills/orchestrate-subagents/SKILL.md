---
name: orchestrate-subagents
description: Split lhre work into parts that run in parallel on subagents, then check and combine their results. Use for any task with two or more parts that do not depend on each other, in any area of the repo. Examples are reviews or audits across folders, research across many files, studies and sweeps, doc sweeps, and a change plus an independent review of it. Also use when someone says "team", "subagents", "parallelize" or "spawn agents".
---

# Orchestrate subagents

A coordinator agent splits the work, gives each part to a subagent, and
puts the results together. Fit the team to the task. There is no fixed
team.

## Rules

1. **Parallelize by default.** If a task has parts that do not depend on
   each other, run them on subagents at the same time. Do not do them one
   after the other.
2. **Size the team to the usage.** People on the team have different AI
   plans and limits. If your tool shows the person's usage, read it.
   Otherwise start with two or three subagents and say so in one line.
   Ask before you start a team of more than five. When usage is low, tell
   the person the plan and the expected cost before you start.

    | Usage left | Team |
    | ---------- | ---- |
    | Low | No subagents, or one for a read-only search or review. Do the rest yourself. |
    | Medium | Two or three subagents on parts that do not depend on each other. |
    | High | One subagent for each independent part, plus an independent reviewer. |

3. **Choose roles for this task.** Do not copy a team from an earlier task.
   Pick only the roles the work needs. Common roles:
    - area reviewer: reviews one folder or subsystem for bugs. Read-only.
    - test reviewer: finds tests that prove nothing and behavior with no
      test. Read-only.
    - first-principles reviewer: checks physics or a model against hand
      calculations. Read-only.
    - simplifier: finds code, cases and text to cut without changing the
      result. Read-only.
    - writer: writes one README, note or doc.
    - skeptic: argues the other side of a result and lists what was not
      checked.
4. **Run one heavy job at a time.** A simulation run, a full Bazel build or
   a Docker stack uses the whole machine. The coordinator runs it. A
   subagent runs one only when its brief says so. On a team machine, start it
   with [`lhre`](../run-on-team-machines/SKILL.md), which puts heavy jobs in line.
5. **Give each file one owner.** Reviewers do not edit. Each writer owns
   its files. Work for a separate PR goes on its own branch and worktree.
6. **Write a complete brief.** A subagent sees none of the conversation.
   Each brief states:
    - the decision the work informs.
    - the files to read and the files it may change.
    - the skills to load, by name. Write "load these first". A subagent can
      skip a skill that the brief only mentions. Ask the report to name the
      rules that it applied.
    - the rules: writing style, no attribution, and any area rules (for
      example, BobSim is a black box).
    - the output: format, length limit, and what "done" means.
    - what you already ruled out, so it does not repeat your work.
7. **Check what comes back.** A subagent report is a claim, not evidence.
   Check each finding against the files or a run before you act on it or
   report it. Agreement between agents is not validation.
8. **Keep integration with the coordinator.** The coordinator applies
   fixes, runs heavy jobs, merges branches and reports to the person.
9. **Report short.** Give the top findings in one line each, with what you
   checked. Do not paste subagent reports.

## Method

1. Write the decision and list the parts of the work.
2. Mark which parts depend on others. Only independent parts run in
   parallel.
3. Size the team (rule 2).
4. Write the briefs. Start the subagents in one message so they run at the
   same time.
5. While they run, do the coordinator work: start a heavy job, or prepare
   the integration.
6. Check each result (rule 7). Apply the fixes. Run the job again if a fix
   changes it.
7. Report to the person.

## Checks before you report

- Independent parts ran in parallel.
- No two subagents changed the same file.
- Each finding you report was checked against a file or a run.
- Only one heavy job ran at a time.
- Each brief named the skills to load, and each report named the rules it
  applied.
- The report is short and names what was checked.
