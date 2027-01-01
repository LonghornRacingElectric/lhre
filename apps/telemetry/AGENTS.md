# Agent instructions: apps/telemetry/

The root [AGENTS.md](../../AGENTS.md) applies here. This file adds what the
telemetry code does not show. [README.md](README.md) has the targets.

## Check your work

- Run `tools/check/check.sh apps/telemetry` from the repo root. It runs the
  repo lint and `bazel test //apps/telemetry/...`. Those tests need no
  services. A folder also brings in the viewer and stack areas, which print
  `SKIP` ([tools/check](../../tools/check/README.md)).
- The Docker Compose tests are manual. The `Telemetry`, `Telemetry stack
  tests` and `Telemetry stack tests (routing and recovery)` CI jobs run
  them. To run them yourself, follow the Tests section of
  [README.md](README.md#tests).
- The viewer is an npm project outside Bazel. Its steps are in the
  [verify](../../docs/skills/verify/SKILL.md) skill.
- The server images and the integration targets do not build on native
  Windows. On Windows, say which checks you did not run.

## Rules

- Do not read, print or commit the repo-root `.env`. It holds the
  credentials of the local stack. To run the integration tests, `source`
  it in the shell and pass each value with `--test_env`, as the README
  shows. Do not copy a value from it into a file, a log or a message.
- A telemetry field starts in the CAN spec (`lib/spec/`). Follow the root
  rules for the spec and `wire.lock`. Do not hand-edit generated code.
- `.github/CODEOWNERS` gives the LAPDOG and Trackside Live viewer paths
  their own reviewers. A change there waits for one of them.

## Skills

| Task | Skill |
| ---- | ----- |
| Write or fix a test | [write-tests](../../docs/skills/write-tests/SKILL.md) |
| Make a GoPro video of a drive day with telemetry drawn on it | [drive-day-overlay-video](docs/skills/drive-day-overlay-video/SKILL.md) |
