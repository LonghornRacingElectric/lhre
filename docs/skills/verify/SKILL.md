---
name: verify
description: Prove that an lhre change works, from a fresh clone, before you commit, push or say that a change is done. Use for every code, config, firmware, simulation, autonomy, telemetry or docs change, when you are asked to test or check a change, and when a Stop hook or CI reports a failure.
---

# Verify a change

A green build does not prove that a change does what the task asked.
Prove it, and show the output. CI runs the same checks again
([ADR-017](../../architecture/017-tests-gate-merges.md)), but CI is slow.
Find the failure on your machine first.

## 1. Run the checks

```bash
tools/check/check.sh          # lint, then the local tests of each area you changed
tools/check/check.sh --fast   # lint only, in seconds
tools/check/check.sh --all    # every area, as if every file changed
tools/check/check.sh boards/VCU   # only this folder, and Bazel tests //boards/VCU/...
```

[tools/check](../../../tools/check/README.md) says what each mode runs and
which CI jobs it leaves to CI. On Windows, run it from Git Bash.

If a tool is missing, `check.sh` names it. Install it, then run again:

- `uv`, for lint and docs: <https://docs.astral.sh/uv/>.
- Bazelisk as `bazel`, for all Bazel code: <https://github.com/bazelbuild/bazelisk>.
  With no `.bazelrc.user`, `check.sh` builds with `--config=local`. The
  first local build downloads every toolchain and takes a long time.
- Docker, for `simulation/` and the telemetry stack.

A `SKIP` line means that a check did not run. Run it by hand from the
table below, or say in your report that it did not run.

## 2. Exercise the changed part

Run the narrowest target that covers your change. Read its output.

| Area | Command |
| ---- | ------- |
| Python in `tools/` or `apps/`, without Bazel | `python3 -m unittest <module>_test`, from the folder that the test's imports start at. For example, `python3 -m unittest tools.skills.sync_test` from the repo root. CI runs it as a `py_test`. |
| Firmware, drivers, `lib/`, Bazel apps | `bazel test //path/to/pkg:target --test_output=errors` |
| One board's firmware | `bazel build //boards/VCU:vcu`. Do not flash. Flashing needs hardware. |
| A board's host simulator | `bazel run --config=local //boards/VCU:vcu_sim` |
| `simulation/` | `make -C simulation init` once, then `make -C simulation test` |
| A study | `make -C simulation study S=<name>` |
| `autonomy/` | `cd autonomy/ros2 && ./scripts/build.sh && colcon test`. Ubuntu 24.04 only. See [autonomy/AGENTS.md](../../../autonomy/AGENTS.md). |
| Telemetry services | See the Tests section of [apps/telemetry](../../../apps/telemetry/README.md). |
| BEVO dash frontend | In `apps/BEVO/dashd/frontend`, run `npm ci`, `npm test` and `npm run build`, as CI does. |
| Telemetry viewer | In `apps/telemetry/analysis/database/viewer_tool`, run `npm ci --ignore-scripts` and `npm rebuild ffmpeg-static`. Then run `npm run typecheck`, `npm run lint`, `npm run build`, `npm run test:driveday` and `npm run test:video-helper`, as CI does. |
| Docs | `uv run --group docs mkdocs build --strict` |

## 3. Show that it can fail

1. Find the test that pins the new behavior.
2. Undo the behavior change, or break it on purpose.
3. Run the test. It must fail.
4. Restore the change. The test must pass.

If the test passes without the change, the test does not pin the change.
Fix the test. For new logic, one break is not enough. This command breaks
each line that you changed, one at a time, and lists the breaks that no test
noticed:

```bash
uv run --only-group mutation python tools/mutation/mutate.py
```

Add a test for each limit, sign and output in the list. Ignore a break that
changes nothing a person or the car can see
([how to read it](../../../tools/mutation/README.md#read-the-report)). CI
puts the same list on the PR's `Changed-line breaks` run. Put the breaks that
you tried and what caught them in the PR.
[#626](https://github.com/LonghornRacingElectric/lhre/pull/626) is an example.

Break what the code can hide:

- **A ROS node:** delete a publisher, swap two topics or empty a callback. A
  test of the core logic does not see these. Send the node a message and check
  the message that it publishes, as
  [test_range_count_shell.cpp](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_cpp_example/test/test_range_count_shell.cpp)
  does.
- **A tool or a script:** take away its input, make a copy fail, or run it from
  the wrong folder. It must exit nonzero and must not report success.
- **Anything with a limit:** give it a value past the limit, a fault or a wrong
  unit. It must refuse it.

## 4. Read your diff as a stranger

Read all of `git diff origin/main...`, code and docs. For each new function,
option, file and paragraph, ask what a reader loses if you delete it. If the
answer is "nothing", delete it. The [design defaults](../../../AGENTS.md#design)
say what to look for.

## 5. Report

- Give the commands that you ran and the result of each.
- Say what you did not run, and why. For example: "No Docker, so I did
  not run `make -C simulation test`."
- Do not say that a change works if you did not run it.
- Put the test that pins the change in the PR's "How it's tested"
  section.
