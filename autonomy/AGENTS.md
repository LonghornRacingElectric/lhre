# Agent instructions: autonomy/

This tree is the exception to the root [AGENTS.md](../AGENTS.md). It is a
ROS 2 workspace, not a Bazel package tree
([ADR-009](../docs/architecture/009-autonomy-outside-bazel.md)).
`autonomy` is in `.bazelignore`, so `bazel test //...` builds and tests
nothing here. Do not add `BUILD.bazel` files.

## Build, test, verify

- Supported environment: Ubuntu 24.04 native, ROS 2 Jazzy, Gazebo Harmonic
  ([GETTING-STARTED](ros2/GETTING-STARTED.md)). macOS uses the Docker image
  ([ros2/docker](ros2/docker/README.md)). No WSL.
- Build: `cd ros2 && ./scripts/build.sh` (colcon). Test: `colcon test`
  from `ros2/` (ament lint plus unit and generated-track regression tests).
- Before you write a test, read the
  [write-tests](../docs/skills/write-tests/SKILL.md) skill.
- CI: the `Autonomy (colcon)` job in the repo's `.github/workflows/ci.yml`
  runs the same build and `colcon test`. It runs when a PR touches
  `autonomy/`, `vehicle/`, the BobSim pin or
  `simulation/tools/fmu_model.py`. A Markdown page alone does not run it
  ([why](../tools/ci/README.md#pages-that-autonomy-tests-read)). If it fails, the required
  `All checks passed` check fails. PRs that touch only `autonomy/` skip the
  Bazel jobs. The job runs on hil's self-hosted runner while it is online.
  Fork PRs, and every run while hil is offline, use GitHub's runner
  ([runbook](../tools/ci/hil/README.md)). [ros2/README.md](ros2/README.md#tests-and-ci) lists the lint
  rules that the job enforces. Run them locally before you push, if you can.
- The iPhone app in `ios/` is not part of the ROS 2 workspace. The CI job
  `Phone e-stop app (iOS)` builds it on a Mac and tests its logic. It also runs
  when you change `lhr_phone_estop`, because the app's tests run that package
  ([app README](ios/phone_estop/README.md#test-it)). The screen tests run in
  their own workflow, which gates no merge. Look at a red run of it. When you add a fault to
  `lhr_safety`, add its sentence to `Screen.faults` in the app.
- From the repo root, `tools/check/check.sh autonomy` runs the docs
  checks, the scans for switched-off tests and for shell scripts that hide a
  failure, and ruff with the few rules in `autonomy/ruff.toml`. shellcheck
  skips `autonomy/`, and `check.sh` does not run colcon, so `colcon test` (with
  `ament_lint`) stays the real check here. CI runs it
  ([tools/check](../tools/check/README.md)).
- The autonomy jobs run in a prebuilt image with every `rosdep` dependency,
  pinned by digest in `ci.yml`. A dependency that you add to a
  `package.xml` still installs at run time, but costs every job time until
  a PR moves the pin
  ([tools/ci/autonomy_image](../tools/ci/autonomy_image/README.md#when-a-new-dependency-lands)).
- PRs that touch `autonomy/` need an approving review from a member of the
  `autonomous` GitHub team. `.github/CODEOWNERS` requests them, and the
  `main` ruleset requires the code-owner approval.
- Title every autonomy PR `Autonomous: <summary>`. The prefix tells other
  teams which PRs are ours.
- CodeRabbit does not review files in `autonomy/`. `.coderabbit.yaml` at the
  repo root sets this. It reviews the other files that an autonomy PR
  changes.
- Every demo script needs a ROS install. A default `run_gazebo_demo.sh`
  opens the Gazebo GUI, which needs a display. Do not run it that way in CI
  or from a headless agent. `run_demo.sh` opens no window. Headless runs use
  `scripts/run_headless.sh` (kinematic) or `run_gazebo_demo.sh gui:=false`.
  The second needs Gazebo, which CI does not install.
- Foxglove is the only viewer
  ([ADR-036](../docs/architecture/036-foxglove-only-viewer.md)). Do not add
  RViz configs, nodes or arguments. Put new panels in the master layout
  ([ros2/foxglove](ros2/foxglove/README.md#master-layout)).
  `run_gazebo_demo.sh` starts `foxglove_bridge` by default, which needs no
  display; the launch files leave it off unless `foxglove:=true`.
- Without a ROS install (any Windows machine, most agents) you can edit and
  reason about the code but cannot build or run it. Say so instead of
  claiming a change was verified.
- jet-sone is the Jetson AGX Orin that goes on Orion, and the team shares
  it, so its runs are measurements. Before running anything heavy there,
  check nobody else is (`who`, and `pgrep -af` for `gz sim`, `ros2 launch`,
  `run_gate` and `colcon`); never stop someone else's run. Its clocks stay
  at stock. To pin them for one run, wrap it in `jetperf run -- <cmd>`, or
  set `CLOCKS=full` for a gate campaign
  ([lhr_jetson](ros2/src/lhr_jetson/README.md)). Never run `jetson_clocks`
  by hand, and report `jetperf status` with any timing result: pinned and
  stock numbers are not comparable.

## Rules that bite

- Everything is LF. `autonomy/.gitattributes` enforces it for tracked
  files. On Windows, run `sed -i 's/\r$//' <file>` on anything new before
  you commit.
- `ros2/build`, `ros2/install`, `ros2/log` and `ros2/data` are gitignored
  build/run outputs. Never commit them. `ros2/data` holds metrics CSVs
  and recorded MCAP bags, which get large fast.

- Hardware test recordings (MCAP, `.npz`, ROS 2 bags) never go in git. They
  live on SharePoint under _VMS_ > Autonomous > Test Data. Only the
  writeup, results table, chosen figures and scripts go in `testing/`
  ([testing/README.md](testing/README.md)).
- Vehicle numbers live only in the repo's `vehicle/` folder
  ([vehicle/README.md](../vehicle/README.md)). Wheelbase, track, wheel
  radius and masses come from `vehicle/vehicle.yml`, the file that BobSim
  and the FMU also read. Steering limits, the body box, brakes and sensor
  mounts are in `vehicle/autonomy.yml`. Nodes read both through `lhr_vehicle.load_vehicle()`, and C++ shells through
  `lhr_vehicle::load_vehicle()`. Never hardcode them. The parsing lives in
  the shared `vehicle/loader/`, which has no ROS. `lhr_vehicle` adds the
  ament lookup.
- `lhr_gazebo/scripts/generate_vehicle_model.py` generates four models
  from those files. The models live in `lhr_gazebo/models/fsae_vehicle/`.
  Gazebo dynamics use `model.sdf` without cameras and `model_stereo.sdf`
  with cameras. The sensor-only FMU plant uses `model_fmu.sdf` without
  cameras and `model_fmu_stereo.sdf` with cameras.
  Edit `vehicle/autonomy.yml`, `vehicle/vehicle.yml` or the templates in
  `lhr_gazebo/templates/`. Run the generator again. Commit the edited files
  and all four generated SDFs.
  The `lhr_gazebo` tests fail if any committed model is stale.
- Packages map to software lanes (table in [README.md](README.md)). Keep a
  change inside the owning lane's packages where possible.
- Docs go next to code, as in the root rule. If you change behavior, change
  the adjacent README in the same change. [`ros2/README.md`](ros2/README.md)
  is the reference (packages, topics, parameters, state machine).
  [`docs/plans/`](docs/plans/README.md) are working docs for contributors
  and agents, not onboarding material.
- These pages are on the published site with the rest of the repo. A new
  page needs a `nav` entry in the root `mkdocs.yml`, except a testing
  campaign. The docs build adds each campaign to the nav and to the index
  tables. Give its README the `campaign:` front matter that
  [testing/README.md](testing/README.md#index-fields) describes. From the repo root,
  `uv run --group docs mkdocs build --strict` must pass. It fails on broken
  links.
- When you add or rename a node parameter that the Gazebo stack uses,
  expose it in `ros2/src/lhr_gazebo/launch/gazebo_demo.launch.py` in the
  same change. The
  [expose-launch-parameter](docs/skills/expose-launch-parameter/SKILL.md)
  skill has the steps.
- The live plan, timeline, and hardware decisions are in Notion (VMS /
  Autonomous). If a doc here disagrees with Notion, Notion wins.
