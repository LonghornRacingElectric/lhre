---
name: study
description: Add or update a simulation study, the record that answers one vehicle dynamics question about the car. Use when someone says "update this study", asks if an old study answer still holds, asks what a parameter change does, or asks to compare setups.
---

# Add or update a study

[studies.md](../../studies.md#what-a-good-study-is) says what a good study
is. Read that section first. Run every command from `simulation/`.

Look in `simulation/studies/` for the question. If a study asks it already,
[update](#update-a-study) that study. If not, [add](#add-a-study) one.

## Update a study

"Update this study" is the full request. Do not ask for more.

1. Run `make stale S=<name>`. If it prints `CURRENT`, the record holds. Stop
   and say so. After `STALE` or `UNKNOWN`, `make` also prints an error line.
   That is normal.
2. Read `study.yml` and `README.md`. Do not change `question`, `rule`, the
   limits that the rule uses or the method. If one of them is wrong now,
   tell the user and leave it.
3. Run `make study S=<name>` with no other change. Then you know what the
   car, BobSim and BobLib did to the answer.
   - If a BobSim name moved, fix only that. The table in
     [bobsim.md](../../bobsim.md#old-to-new-names) maps the old names.
   - If a check in `run.py` fails, find the cause. A failed check is a
     result. Do not remove or loosen the check.
   - Then check each assumption. If the vehicle file or a named source now
     has the number, use that, delete the assumption and run again.
4. Read the last line. `Same answer` and `THE ANSWER CHANGED` compare with
   the record in your working tree. After more than one run, use
   `git diff README.md` in the study folder, which compares with the
   committed record.
5. Read every sentence in the record against the new numbers. Change each
   one that is no longer true. Do not keep old numbers next to new ones.
6. Read **Can it decide?** again. An input that is settled now, or that moved,
   can change it.
7. If the answer changed, find the input that moved it. `make stale` listed
   the changed inputs before the run. Say in the PR what moved it, or say
   that you did not find it.
8. Commit the whole study folder. Do not commit `out/`. Put this in the PR:
   the old and the new answer, the old and the new versions, and `Same
   answer` or `The answer changed. A person must read this.` If it changed,
   say so in the PR title too.

If you cannot run the study, change nothing in the record. Say why it did
not run.

## Add a study

1. Write one question, the choice that it informs, and the rule. List the
   inputs that can move the answer, and how settled each one is
   ([Can it decide?](../../studies.md#can-it-decide)). Get the user to confirm
   them before the first run. If an unsettled input can flip the answer, say
   so first. Name what to settle, and ask if a screening result still helps.
2. Pick the fastest tier that can answer the question. See
   [bobsim.md](../../bobsim.md#tiers).
3. Run `make new-study S=<name>`. Use a short kebab-case name. The question
   is the title, so the name does not repeat it.
4. Fill `study.yml` first, then `run.py`, then `README.md`. See
   [studies.md](../../studies.md#studyyml). Replace every `TODO` and the
   example checks. If the study solves many independent cases, use
   `tools.parallel.map_cases`.
5. Run `make study S=<name>`. Read the outputs in `out/<name>/`. Check signs,
   units and order of magnitude against a hand calculation.
6. Commit the study folder. Say in the PR which hand calculation you did.

## Checks before you finish

- `make test` passes.
- `make study S=<name>` ran on the files that you commit.
- The record does not say more than the result shows, or more than its least
  settled input allows.
