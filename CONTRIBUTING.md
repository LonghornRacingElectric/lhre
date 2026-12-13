# Contributing

Stuck on something the happy path doesn't cover (dependencies, vendoring,
missing targets)? Check the [cookbook](docs/cookbook.md) first.

Working in `autonomy/`? That tree is a ROS 2 workspace with its own setup
and rules — start at [autonomy/ros2/GETTING-STARTED.md](autonomy/ros2/GETTING-STARTED.md)
and [autonomy/AGENTS.md](autonomy/AGENTS.md). The formatting, IDE, and
debugging sections below apply to the Bazel/firmware tree only; the
[Workflow](#workflow) and [Documentation](#documentation) sections apply
everywhere.

## Workflow

- After you clone, run `bash tools/githooks/install.sh` once. Git then
  lints your changes before each push and refuses a force push of `main`
  ([tools/githooks](tools/githooks/README.md)). Run
  `tools/check/check.sh` before you open a PR
  ([tools/check](tools/check/README.md)).
- Branch from `main`: `<your-name>/<short-description>` (e.g.
  `dhairya/vcu-can-heartbeat`).
- Open a PR; the `main` ruleset requires one approving review from someone
  other than the author and a green `All checks passed` check before merge. No direct
  pushes to `main`.
- PRs merge through GitHub's merge queue
  ([ADR-037](docs/architecture/037-merge-queue.md)). Run
  `gh pr merge <number> --squash --auto`, or click **Merge when ready**.
  You can do this before the approval and the checks are done. GitHub
  queues the PR when they are. The queue then tests the PR on top of
  `main` and the PRs ahead of it, and merges it when `All checks passed`
  succeeds there. If `main` did not move since your PR's last passed run,
  the queue reuses that run and merges in about a minute. You do not need
  to watch CI. If the queue run fails, GitHub removes the PR from the
  queue. Fix it, then queue it again. To leave the queue, click
  **Remove from queue**.
- Reviews are routed by `.github/CODEOWNERS`: a PR touching `autonomy/`
  automatically requests the `@LonghornRacingElectric/autonomous` team,
  and the approving review must come from one of its members (code-owner
  review is required). `vehicle/` belongs to
  `@LonghornRacingElectric/vehicle-modeling`. Either that team or
  `autonomous` can approve `vehicle/autonomy.yml` and `vehicle/loader/`.
  `@LonghornRacingElectric/telemetry` owns `apps/telemetry/` and
  `apps/BEVO/`. LAPDOG (Trackside Retro) has its own owners, and they
  share Trackside Live with the telemetry team. The CI gates and the
  testing contract (workflows, lint and coverage tooling, `.bazelrc`,
  `docs/testing.md`) are owned by
  `@LonghornRacingElectric/ci-owners`. Paths without an owner can be
  approved by anyone with write access.
- GitHub requests code owners from the PR's diff at the time of the
  request. A stale diff requests teams for files that the PR does not
  change. Two cases cause most of these false requests:
  - A stacked PR. The PR below it is squash-merged, and GitHub moves the
    stacked PR's base to `main`. Its diff then holds the commits of the
    merged PR again. Open a stacked PR as a draft, because GitHub requests
    no owners for a draft. When the PR below it merges, run
    `git rebase --onto origin/main <old-base-branch>` and force-push. Then
    mark the PR ready for review.
  - A branch that is far behind its base. Merge or rebase its base in
    before you open the PR or mark it ready.
- Repository admins can bypass these rules (the ruleset lists the admin
  role as a bypass actor); every bypass is logged and shown on the PR, so
  use it for stalled reviews, not as the normal path. A bypass cannot put
  an unapproved PR in the merge queue. An admin merges it directly with
  `gh pr merge <number> --squash --admin`, which skips the queue and its
  CI run. Members of the `autonomous` team can bypass the review rule, but
  not the queue, so they cannot merge an unapproved PR.
- CodeRabbit reviews every PR automatically, except autonomy's: PRs whose
  title contains `Autonomous:` are skipped, and `autonomy/` files are left
  out of every review. Its repo settings live in
  [`.coderabbit.yaml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.coderabbit.yaml);
  everything else follows the org's CodeRabbit settings.
- Every PR, every merge queue run, pushes to `main` and `vms/telemetry-pdr`,
  and a weekly run use
  [`ci.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/workflows/ci.yml).
  Its `Changes` job finds which areas the change touches. Each area's job
  runs only when its paths changed: Bazel build and test on Linux and
  Windows, simulation, FourPost, autonomy (colcon, outside Bazel per
  [ADR-009](docs/architecture/009-autonomy-outside-bazel.md)), BEVO, docs,
  telemetry (images and Docker Compose integration tests) and the
  telemetry viewer. A change to the viewer's npm app alone runs only the
  viewer's job. The format check always runs. Which paths run which job is
  in [tools/ci](tools/ci/README.md).
- `All checks passed` is the one required check. It fails if any job failed or
  was cancelled, or if `Changes` failed. Its run page shows a table of
  every job's result.
- A PR that conflicts with its base gets no CI run at all, so no
  `All checks passed` either. A bot labels it `merge-conflict` and
  comments
  ([`pr-conflicts.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/workflows/pr-conflicts.yml));
  merge or rebase `main` in to get checks back.
- Every change follows the testing contract in
  [docs/testing.md](docs/testing.md): behavior changes ship with a test,
  tests stay hermetic, and tests are never weakened to get green. That
  page lists every gate and how to run it locally.
- Run `tools/check/check.sh` before you push. It runs the format check,
  `bazel test` and the lint checks for what you changed
  ([tools/check](tools/check/README.md)).

## Formatting

clang-formatted code is a **requirement** for every push and PR — CI
runs `bazel run //tools/format:check` and fails on any unformatted file.
Before pushing, run:

```bash
bazel run //tools/format
```

which rewrites every tracked C/C++ file with the hermetic clang-format.
Autonomy C++ is the exception: it follows ROS 2's style and `colcon test`
checks it (see [lhr_cpp](autonomy/ros2/src/lhr_cpp/README.md#lint)).
Generated code under `boards/*/Core/` is excluded — never hand-format (or
hand-edit) it.

## IDE setup (fixing red squiggles)

C++ code intelligence (clangd, VS Code, CLion) is driven by the checked-out
`compile_commands.json`. If highlighting is broken — red squiggles, errors
like "Unknown type name 'uint32_t'", missing headers — regenerate it:

```bash
bazel run //:refresh_ide
```

This is the reliable option: it builds `//...` first so every generated
header the compile commands reference actually exists on disk, then extracts.
It's slow. When you know the build outputs are already present (you've been
building locally) there's a fast path that only re-extracts, without building
intermediate files:

```bash
bazel run //:refresh_compile_commands
```

See [tools/ide](tools/ide/README.md) for what each one does and why.

## Debugging on hardware (VS Code)

Breakpoints, stepping, live variable watch, FreeRTOS thread views, and the
peripheral-register viewer — over an ST-Link, from VS Code, on any OS:

1. Open the repo in VS Code and install the recommended **Cortex-Debug**
   extension when prompted (it pulls in the RTOS/peripheral/memory viewers).
2. Plug in the board over ST-Link.
3. Run and Debug panel → **Debug \<board\> (ST-Link)** → F5.

That builds the firmware, flashes it, resets the MCU, and stops at
`main()`. The **Attach** variant inspects a board that's already running,
without reflashing or resetting it.

There is nothing else to install: the gdb client, the OpenOCD gdb server,
and the SVD register definitions are all fetched hermetically by Bazel and
staged under `bazel-bin/` before every launch. How that works — and
troubleshooting (Linux udev rules, dangling paths) — is in
[tools/debug](tools/debug/README.md). The launch configs and tasks in
`.vscode/` are generated per board by the `new_board` scaffolder (see
[Adding a new board](#adding-a-new-board)); don't hand-edit the generated
entries — rerun the scaffolder with `--vscode-only` instead.

To flash without starting a debug session:

```bash
bazel run //boards/VCU:openocd
```

## Documentation

Docs live **next to the code they describe**: drop a `README.md` (or any
`.md`) in the directory it documents. CI builds the whole tree into a site
with MkDocs ([mkdocs.yml](https://github.com/LonghornRacingElectric/lhre/blob/main/mkdocs.yml)) and publishes it to GitHub Pages on
every merge to `main`; `README.md` renders as that directory's index page.

You can also embed docs in source files — a comment block starting with
`/** md` (until `**/`) or lines starting with `// md` (until `// end md`)
is extracted as a page next to the file.

Preview locally:

```bash
uv run --group docs mkdocs serve
```

PRs that touch docs run `mkdocs build --strict`, so broken links between
pages fail CI. Links to *code* files (BUILD files, configs) don't
exist on the site — use a full GitHub URL for those.

CI also runs `python3 tools/docs_check/docs_check.py`. It fails when a doc
names a path, a link or a `make` target that does not exist, so fix the
docs in the same PR when you move or rename code.

Add a new page to the `nav` in `mkdocs.yml`. ADRs and autonomy testing
campaigns are the exception. The docs build generates their nav entries
and index tables from the files ([tools/docs](tools/docs/README.md)), so
do not add them by hand.

Decisions that bind the whole repo — layout, build system, a new
abstraction or convention — get an Architecture Decision Record in
[docs/architecture](docs/architecture/README.md); that page has the format
and the when-to-write-one rules.

## Adding a new board

Two steps, then iterate ([boards/VCU](boards/VCU/README.md) is the worked
example of where you're heading):

1. Create the CubeMX project (`<name>.ioc`) at the board root
   (`boards/<Name>/`) with **"Generate peripheral initialization as a pair
   of .c/.h files per peripheral"** enabled, targeting a Makefile
   toolchain, and generate code. Generated code lands in `Core/`; keep the
   chip's `.ld` and `startup_*.s` at the board root under their ST names.
2. Run the scaffolder (the `--` separates Bazel's options from the
   script's):

   ```bash
   bazel run //tools:new_board -- boards/<Name>/<Name>.ioc
   ```

That's a working board. The scaffolder reads the MCU and middleware from
the `.ioc` and creates everything `firmware_project` can't derive:

- **`BUILD.bazel`** — the minimal `firmware_project` call. The macro
  derives the rest (device define, linker script, startup file, HAL
  wiring) and synthesizes targets from file names: `App/**/*.cpp` form the
  `<name>_app` library, each `App/**/*_test.cpp` becomes a host test, each
  `App/**/*_sim.cpp` a host simulator (see
  [tools/firmware](tools/firmware/README.md)).
- **Starter `App/` and `Board/` files** that compile, pass their test, and
  blink an LED as-is: `App/<name>_app.{hpp,cpp}` (application logic,
  LHAL-only so it runs on the host), `App/<name>_app_test.cpp` (gtest
  against the LHAL host fakes), `App/<name>_sim.cpp` (host simulation),
  and `Board/main.cpp` (bring-up and LHAL adapter wiring — fix its
  status-LED TODO for your pinout). Existing files are never overwritten,
  so re-running is safe. Don't want the host test or sim? `--no-test` /
  `--no-sim` skip those starters, and `enable_tests = False` /
  `enable_sims = False` in the `firmware_project` call turn existing ones
  off without deleting the files (see
  [tools/firmware](tools/firmware/README.md)).
- **VS Code debug setup** — the board's launch configs and build/flash
  tasks in `.vscode/`, and the device's SVD pin in
  `tools/debug/svd_lock.bzl` (this one step needs the network once).

Prove it works before writing any code:

```bash
bazel test //boards/<Name>:<name>_app_test
```

```bash
bazel run --config=local //boards/<Name>:<name>_sim
```

and with the board on an ST-Link, `bazel run //boards/<Name>:openocd`
flashes the blinker. From there, follow the scaffolder's printed next
steps: grow the app in `App/` (new `*_test.cpp` / `*_sim.cpp` files become
targets automatically), wire real peripherals in `Board/main.cpp`, add
`:release` to `//boards:all_firmware`, and write the board README.

## Regenerating CubeMX code safely

`Core/` is 100% CubeMX-owned; `Board/` is 100% ours. That split is what makes
"Generate Code" safe:

1. Edit the `.ioc` in CubeMX and generate. Keep
   `ProjectManager.NoMain=true` (Project Manager → Code Generator → "Do
   not generate the main()"): the generated `main.c` then only supplies
   `SystemClock_Config()` and `Error_Handler()`, which the firmware
   compiles and `lhal::stm32::InitCore()` calls, so clock-tree changes
   apply with no hand transcription. Our entry point is `Board/main.cpp`.
2. Build and diff: only `Core/` (and `USB_Device/`) files should have
   changed, and `USER CODE` sections must survive.

## Season policy

`main` is always the current car. Years live in git, not in directory names:

- Tag milestones: `season/2027/comp-michigan`, `season/2027/final`.
- When work on the next car starts, cut a `season/<year>` maintenance branch
  from the final tag. Fixes for the running old car land there and are
  cherry-picked to `main` if still relevant.
- When hardware is scrapped, delete its `boards/` directory on `main` —
  history and the season branch keep it.
