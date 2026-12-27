# Changed-line breaks

```bash
uv run --only-group mutation python tools/mutation/mutate.py             # the lines you changed
uv run --only-group mutation python tools/mutation/mutate.py boards/VCU  # only this folder
uv run --only-group mutation python tools/mutation/mutate.py --whole-files tools/ci/changes.py
```

This tool breaks each line that you changed, one small break at a time, and
runs the tests of that file. It lists each break that no test noticed:

```text
Tests caught 11 of 13 breaks in the changed lines.

No test noticed these breaks. Add a test, or skip a break that changes nothing:

- boards/VCU/App/control/launch.cpp:12: `<` -> `<=`
- boards/VCU/App/app/control_loop.cpp:88: `battery_.Update(...)` -> ``
```

[Coverage](../coverage/README.md) says that a test ran a line. It does not
say that the test checks what the line does. A test with no assertion covers
everything and notices nothing.

## Read the report

- **A missed break in a limit, a sign or an output** needs a test. Send the
  code what the car or the user sends it, and check what comes out.
- **Some breaks change nothing.** `<` and `<=` are the same for a value that
  is never equal to the limit. Skip these. Do not write a test for the
  score, and do not aim for a percent.
- **"No test runs these changed files"** is the strongest finding.

| Exit code | Meaning |
| --------- | ------- |
| 0 | The tests caught every break, or the change has no code. |
| 1 | A break was missed, or no test runs a file. |
| 2 | Nothing was missed, but at least one file was not measured. Tests that already fail are not measured, because they would "catch" each break. |
| 3 | The tool crashed. |

## What it breaks and what it runs

The breaks are: `<` and `<=`, `==` and `!=`, and/or, `+` and `-`, `*` and
`/`, a number plus 1, `true` and `false`, a `not` that is gone, an `if` that
is never taken, and a call or an assignment that is gone.

| Code | Tests that run |
| ---- | -------------- |
| C++, Rust, Go and Python in Bazel | Each Bazel test that depends on the file |
| BEVO dash, telemetry viewer, Grafana Kafka plugin | The vitest or jest tests that import the file. Run `npm ci` in the folder first. |
| `apps/job_runner/`, logsync | All their tests |
| `simulation/` | The tests that name the module, in the simulation image. Run `make -C simulation init` first. |
| `autonomy/ros2/src/` | The tests of the same package, without the lint tests. Run `colcon build` and source `install/setup.bash` first. |

One break takes 1 to 30 s, because the tests run again for each one. C++ is
the slowest. So `check.sh` does not run this tool. `--max` and `--minutes`
limit a run, and each line gets one break before any line gets two. The
first run of each file's tests, with no break, counts in `--minutes`.

The tool writes each break into your working tree and puts the file back. If
the tool is killed, its next run restores the file first. Do not edit the
files while it runs. A ROS package with a break in it builds in
`autonomy/ros2/build/mutation/`, so your own `install/` never holds one.

It has run on Linux only. It uses no shell, so it should also work on macOS
and on Windows, except for `simulation/` and `autonomy/`, which need Docker
or ROS.

## In CI

`changed-line-breaks.yml` runs it on each PR and writes the report to the
run's summary page. It gates nothing. It has its own workflow because
`All checks passed` waits for each job in `ci.yml`. It does not measure
`simulation/` and `autonomy/`, which need their own images. Run the tool on
your machine for those.

## Why not mutmut, Stryker or Mull

Each covers one language and one test runner, and none runs Bazel tests.
Four tools would give four reports with four ideas of a break. This tool
uses [tree-sitter](https://tree-sitter.github.io/) for all languages, so it
needs one small function for each test runner.

## Test it

```bash
uv run --only-group mutation python -m unittest discover -s tools/mutation -p '*_test.py'
```

`changed-line-breaks.yml` runs these when a PR changes this folder. They are
not Bazel tests, because they need git and tree-sitter.
