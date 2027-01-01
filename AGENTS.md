# Agent instructions

Rules for AI coding agents in this repo. They hold what the code and CI do
not already show. Humans and agents read [README.md](README.md) and
[CONTRIBUTING.md](CONTRIBUTING.md) for the rest.

Three areas have their own rules. Read the area's file before you work
there, because some agents do not load it on their own:
[simulation/AGENTS.md](simulation/AGENTS.md),
[autonomy/AGENTS.md](autonomy/AGENTS.md) and
[apps/telemetry/AGENTS.md](apps/telemetry/AGENTS.md).

## Check your work

Before you push, or say that a change is done, run `check.sh` and do the
steps in the [verify](docs/skills/verify/SKILL.md) skill. This is the bar
for every agent and every person.

```bash
bash tools/githooks/install.sh   # once in each clone: git hooks for every agent
tools/check/check.sh             # the checks CI runs, for the files you changed
tools/check/check.sh --fast      # lint only, in seconds
```

The [git hooks](tools/githooks/README.md) refuse a force push or a delete
of `main` and run the lint checks before each push.

[tools/check](tools/check/README.md) says what `check.sh` runs and what it
leaves to CI. Claude Code also runs `check.sh --hook` when it tries to
stop.

Bazel runs on the BuildBuddy executors when `.bazelrc.user` has a key
([README.md](README.md#remote-build-setup-buildbuddy)). With no key, add
`--config=local` to each Bazel command. `check.sh` does this for you.

## Team machines

Start long or heavy work on a shared machine with `lhre`. Do not use `nohup`,
`setsid` or `tmux` over ssh. `lhre` keeps the work alive after you leave, saves
what it prints, and shows the team who uses the machine.

```bash
uv tool install ./apps/machines  # once, on your computer
lhre me "FIRST LAST"              # once: you, or the person that you work for
lhre free                         # where can I run something now?
lhre run --on hil -m "WHY, #ISSUE" -c 16 --send job.sh -- bash job.sh  # start it, or put it in line
lhre wait hil-430                 # return when it ends. Not 0 if something failed
```

- File all work that takes more than 5 minutes or more than 4 threads. You can
  file smaller work too.
- The team can read the reason, the command and the log. Do not put a secret
  in them.
- Do not look at a job again and again over ssh. Use `lhre wait`.
- Start nothing on a machine that `lhre free` shows as closed, exclusive, or
  reserved for another person.
- Do not stop, pause or change work that you did not start, unless your
  person tells you to.
- Do not use `pkill` or `docker kill` with a name pattern on a shared
  machine. Use `lhre stop`.
- If `lhre` cannot do what you need, start the work your way. Then file it with
  `lhre adopt`, and open an issue that says what was missing.

The [run-on-team-machines](docs/skills/run-on-team-machines/SKILL.md) skill
says which machine is for what, and how to show progress.

## Tests are the gate

Agent-written code gets a lighter review than a person's, so CI must catch
what a reviewer would have
([ADR-017](docs/architecture/017-tests-gate-merges.md),
[docs/testing.md](docs/testing.md)).

- Ship a behavior change with a test that fails without it. Test the edges
  (limits, saturation, faults, units), not only the expected path.
- Cover the lines that you add or change. CI reports coverage without a
  fixed percent. A low number needs a reason in the PR.
- For a big overhaul, land a tests-first PR that pins current behavior.
  Then land the refactor.
- Do not delete, skip or loosen a test, widen a size budget or add a lint
  suppression to get CI green. If a test is wrong, fix it in its own
  commit and say why in the PR.
- Keep tests hermetic: no network, no wall clock, seeded randomness, no
  absolute or home paths. Write only under the test's temporary folder.
- In `simulation/`, test lhre's own tools, vehicle files and studies.
  BobDyn tests BobSim and BobLib. Do not test them again here.
- Fill in "How it's tested" in the PR template with the test that pins
  the change.

## Design

These are defaults, not gates. If one does not fit, do the better thing and
say why in the PR.

- **Look for existing code first.** With two copies, each later fix must land
  twice.
- **Make the smallest change that solves the task.** Delete what it replaces
  in the same PR.
- **Add an option or an abstraction for its second user.** One user does not
  show you the right shape.
- **Handle an error where the code can act on it.** An error that you catch
  and drop hides the fault from the next person.
- **Make a tool fail when it did not do its job.** A missing input, a failed
  copy or a search that matches nothing is an error with a nonzero exit code,
  not a success message.
- **Write a doc for a reader who has a question.** Say why, how to use it and
  what the limits are. Do not repeat the code, another page or the story of
  your change. If you cannot name the reader, do not write it.

Start from a good example, because people and agents copy what is near:

| To write | Read first |
| -------- | ---------- |
| A test | The [write-tests](docs/skills/write-tests/SKILL.md) skill, which has a good test for each kind of code |
| A C++ autonomy node | [lhr_cpp_example](autonomy/ros2/src/lhr_cpp_example/README.md) |
| A study | [study_template](https://github.com/LonghornRacingElectric/lhre/blob/main/simulation/tools/study_template/run.py) |
| A README | [drivers/lhal/README.md](drivers/lhal/README.md) |

When reviews find the same problem again, improve the example first. Add a
gate only when a machine can judge the problem without an argument.

## Docs are part of every change

Docs live next to the code. The docs build publishes the tree as a site
([CONTRIBUTING.md](CONTRIBUTING.md#documentation) has the details).

- When you change behavior, update the adjacent `README.md` in the same
  change. That includes targets, macro options, flags, defaults and
  workflows.
- When you make a folder with code in it, give it a `README.md`. Say what
  it is, why it exists and how to use it. Explain why, not what each line
  does. [drivers/lhal/README.md](drivers/lhal/README.md) is the style
  reference.
- When you find docs that are wrong or missing, fix them in the same PR.
- Record a repo-wide decision (layout, build system, a new abstraction or
  convention) as an ADR in [docs/architecture/](docs/architecture/README.md).
  ADRs do not change. A new ADR supersedes an old one. Examples: Bazel
  over CMake (ADR-002) and the merge queue (ADR-037). Put a local choice,
  such as one tool's library, in the README next to the code instead.
- Before you take the next ADR number, check open PRs as well as `main`.
  Two PRs have taken the same number before.
- Add a new page to `nav` in `mkdocs.yml`. ADRs and autonomy testing
  campaigns are the exception, because the docs build lists them.
- Link between markdown files with relative links. Link to a code or
  config file with a full GitHub URL, because a relative link to it does
  not work on the site.

## Everything a task needs is in this repo

A contributor with only GitHub access must be able to do every task here.
Slack, Notion and personal notes can add context. A rule, a procedure or a
skill that a task needs goes in this repo, next to its code. When you use
outside context to make a decision, write the decision and its reason in
the PR or the adjacent README.

## Writing

Write docs, skills, comments, error messages and PR text in Simplified
Technical English. The
[simple-technical-english](docs/skills/simple-technical-english/SKILL.md)
skill has the rules. The most important:

- Write short sentences in active voice, with one idea in each sentence.
- Write an instruction as a command of 20 words or fewer.
- Do not use semicolons or phrasal verbs.
- Use one name for one thing. Define each abbreviation.
- Keep real uncertainty. "May" stays "may".
- Give every number with its unit.

Comments explain why, not what. Match the density of the code around
them.

## Skills

A skill is a `SKILL.md` that tells an agent how to do one task. Agents find
skills by their descriptions in `.claude/skills/` and `.agents/skills/`.

- The repo-wide skills are [verify](docs/skills/verify/SKILL.md),
  [write-tests](docs/skills/write-tests/SKILL.md),
  [simple-technical-english](docs/skills/simple-technical-english/SKILL.md),
  [run-on-team-machines](docs/skills/run-on-team-machines/SKILL.md)
  and [orchestrate-subagents](docs/skills/orchestrate-subagents/SKILL.md),
  for work that splits into parallel parts.
- Put a skill in a `docs/skills/<name>/` folder next to its code. Put a
  repo-wide skill in the root `docs/skills/`.
- Run `python3 tools/skills/sync.py` after you add a skill or change its
  frontmatter. It writes the stubs. Do not edit the stubs.
  [tools/skills](tools/skills/README.md) says which agent reads which
  folder.
- Link a new skill from the `AGENTS.md` of its area, when that file has a
  table of skills.
- Write the description so that an agent loads the skill without a
  request. Say what the skill does and list its tasks.
- When a skill was wrong or missed a step, fix it in the same PR.

## Merging

Every check that gates a merge is in one workflow, `ci.yml`.
`All checks passed` is the only required check
([docs/ci.md](docs/ci.md), [tools/ci](tools/ci/README.md)).

- Do not put an issue number in a PR title. GitHub adds the PR number to
  the title at merge, so the commit on `main` shows two numbers. Put
  `Closes #<issue>` in the PR description, which also closes the issue.
  Use `Part of #<issue>` when work on the issue stays open.
- Queue a PR with `gh pr merge <number> --squash --auto`, or click
  **Merge when ready**. Do not watch CI and then merge by hand. The merge
  queue tests the PR on top of `main`
  ([ADR-037](docs/architecture/037-merge-queue.md)).
- An admin can merge with `gh pr merge <number> --squash --admin`. That
  skips the queue and its CI run. Use it only when a review is stalled or
  `main` is broken.
- GitHub runs no CI on a PR that conflicts with its base. The PR shows no
  checks. Merge or rebase the base to get CI back.
- When you add a CI job, follow "Add a check" in [docs/ci.md](docs/ci.md).
  Keep the names of the existing jobs.

## Repo rules

- `boards/*/Core/` is generated by STM32CubeMX. Do not edit or format it.
  Change the board's `.ioc` and generate the code again
  ([CONTRIBUTING.md](CONTRIBUTING.md#regenerating-cubemx-code-safely)).
- Application code uses only the `//drivers/lhal` interfaces, never ST HAL
  directly, so that it runs in host tests. A direct dependency on
  `//drivers/stm32/...` fails the build. Add an LHAL interface. Do not
  widen the visibility.
- Make a new board with
  `bazel run //tools:new_board -- boards/<Name>/<Name>.ioc`. Do not copy
  the VCU's `BUILD.bazel`. A board BUILD file holds only what the
  `firmware_project` macro cannot get from `mcu` and the CubeMX layout.
- `new_board.py` writes the board entries in `.vscode/launch.json` and
  `.vscode/tasks.json`, and all of `tools/debug/svd_lock.bzl`. Do not edit
  them. Run `bazel run //tools:new_board -- <ioc> --vscode-only`.
- Windows builds use no shell. Bazel code that builds on Windows must not
  need bash: no `genrule` without `cmd_bat`, no `ctx.actions.run_shell`,
  no generated wrapper scripts. Run the tool directly (`ctx.actions.run`,
  `run_binary`, `hermetic_launcher`), or mark the target non-Windows. The
  fix is never "install bash"
  ([docs/build-system.md](docs/build-system.md#windows-builds-are-shell-free)).
- Every module extension ends with
  `return ctx.extension_metadata(reproducible = True)` and pins its
  fetches (sha256 or commit). Otherwise `MODULE.bazel.lock` changes on
  each OS.
- When you edit `MODULE.bazel`, build once and commit the
  `MODULE.bazel.lock` change with it.
- After you edit the CAN spec (`lib/spec/*.textproto`), run
  `bazel run //tools/spec:fmt`. Telemetry ids are append-only in each
  group. A removed field gets a tombstone in `lib/spec/groups.textproto`,
  and nothing uses its id again. `bazel run //tools/spec:editor` does this
  for you ([lib/spec/README.md](lib/spec/README.md)).
- Do not edit or commit generated CAN code (`//lib/codegen/cpp:can_lib`).
- Do not edit `lib/spec/wire.lock`. Run `bazel run //tools/spec:lock` and
  read the diff, because deployed consumers and stored data depend on those
  lines.
- Do not run the flash targets (`:openocd`, `:dfu`) or the VS Code debug
  launches. They need hardware.
- `main` is always the current car. There are no folders for each year
  ([CONTRIBUTING.md](CONTRIBUTING.md#season-policy)).
