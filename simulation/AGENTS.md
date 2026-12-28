# Agent instructions: simulation/

This tree is an exception to the root [AGENTS.md](../AGENTS.md). It is not
a Bazel package tree
([ADR-012](../docs/architecture/012-simulation-outside-bazel.md)).
`simulation` is in `.bazelignore`. Do not add `BUILD.bazel` files here.

## Before you start

1. Read [README.md](README.md) for the targets and the container.
2. Use the skill for your task. Agents load these skills by their
   descriptions. The table lists them.

| Task | Skill |
| ---- | ----- |
| Add a study, or update one | [study](docs/skills/study/SKILL.md) |
| Run a BobSim evaluation, envelope or sweep | [run-bobsim-target](docs/skills/run-bobsim-target/SKILL.md) |
| Change a vehicle parameter | [edit-vehicle](docs/skills/edit-vehicle/SKILL.md) |
| Move the BobSim pin | [bump-bobsim](docs/skills/bump-bobsim/SKILL.md) |
| Use, patch or question BobSim from lhre code | [bobsim-boundary](docs/skills/bobsim-boundary/SKILL.md) |
| Write or fix a test | [write-tests](../docs/skills/write-tests/SKILL.md) |
| Plan and run study work as a team of subagents | [orchestrate-subagents](../docs/skills/orchestrate-subagents/SKILL.md) |

When you start an agent, name its skills in its brief. The skills in
this repo are enough for every task here. Skills from outside the repo can add
context, but a study must not depend on them. If a study uses a rule from
outside the repo, write the rule and its reason in the study `README.md`.

## Build, test, verify

- Run every command through `make` from `simulation/`. Every target runs in
  Docker. Do not run BobSim with a host Python.
- `make test` must pass before you finish. From the repo root,
  `tools/check/check.sh simulation` lints `simulation/` and runs
  `make test` when Docker runs and `bobsim/` is checked out
  ([tools/check](../tools/check/README.md)). If you also changed files
  outside `simulation/`, run `tools/check/check.sh` with no PATH too.
- If Docker is not running, start it or tell the user. Do not say a change
  works if you did not run it.
- On Windows, run `make` from Git Bash. Do not pass absolute container paths
  such as `/lhre/...` to `docker` from Git Bash. Git Bash changes them to
  Windows paths. Use paths relative to `simulation/`, or set
  `MSYS_NO_PATHCONV=1`.

## Rules

- The vehicle is `vehicle/vehicle.yml` at the repo root. Do not make a
  second vehicle file. A study that needs a changed vehicle writes a copy
  under `out/<study>/`.
- Do not edit `bobsim/`. It is a submodule. Make BobSim changes in
  [BobDyn/BobSim](https://github.com/BobDyn/BobSim), then bump the pin.
- Do not copy BobSim code into this repo. BobSim is GPL-3.0 and lhre is MIT.
  Import BobSim instead.
- `beamng/` is the one GPL-3.0 folder
  ([ADR-040](../docs/architecture/040-gpl-beamng-folder.md)). Code in it may
  adapt BobSim code. Do not import `beamng` from code outside it.
- Do not edit Modelica `.mo` files with regular expressions. Change
  `vehicle.yml`.
- A study is a record of one question, and only the newest record stays.
  Make one with `make new-study S=<name>`. See
  [what a good study is](docs/studies.md#what-a-good-study-is).
- Do not commit `out/`. Commit the study files and at most two small
  figures.
- Keep each study in its own folder. Do not import one study from another.
  Put code that more than one study needs in `tools/`. Treat BobSim as a
  black box: do not change it for a study.
- Files are LF. On Windows, check new files before you commit.

## Comments

- Do not add a comment unless the code cannot work without the reader
  knowing it. This applies to every file: Python, Makefiles, compose files,
  CI workflows, `BUILD.bazel`, `.gitignore`, YAML and `mkdocs.yml`.
- Do not add header comments or docstrings that say what a file or function
  does. The name and the README say that.
- Put the reason for a decision in the README, the docs or the PR
  description, not in a comment.
- If a comment is necessary, keep it to one line.
- If you change code under an existing comment, keep the comment true. Do
  not delete other people's comments without a reason.

## Writing

Write docs, comments and study results in Simplified Technical English.
The root [AGENTS.md](../AGENTS.md#writing) and the
[simple-technical-english](../docs/skills/simple-technical-english/SKILL.md)
skill have the rules. Here, also say which vehicle and BobSim SHA gave
each number.
