# Autonomy: ROS 2 Workspace

Colcon workspace for LHR driverless / autonomy nodes. This file is the **reference**: packages, data flow, topics, parameters.

**New here?** Follow [GETTING-STARTED.md](GETTING-STARTED.md) first.

**Supported platform:** Ubuntu 24.04 (native only, no WSL) + **ROS 2 Jazzy**

## Packages

| Package | Description |
|---------|-------------|
| `lhr_trackgen` | Publishes a synthetic cone track (`/lhr/track/cones`) and cone IDs (left: 0..N-1, right: 10000..10000+N-1) |
| `lhr_stress` | Random courses with random sensor faults, in a fast closed loop of the real cores without ROS and Gazebo. Finds new failures and compares two versions of the stack. No node. See [its README](src/lhr_stress/README.md) |
| `lhr_sensor_sim` | FOV-limited sensor simulation — filters cones by vehicle pose, accumulates detections. `inertial_sim` does the same job for the IMU and wheel speeds |
| `lhr_lidar_sim` | Simulated Livox Mid-360: ray-casts the vendor beam table against cones and ground onto `/lhr/lidar/points`. Kinematic stack only, with `lidar:=true` or `perception:=lidar`. See [its README](src/lhr_lidar_sim/README.md) |
| `lhr_track_builder` | Builds an ordered centerline using nearest-neighbor, one-to-one classified, or Delaunay boundary pairing. Runs as `track_builder_cpp`. See [its README](src/lhr_track_builder/README.md) |
| [`lhr_skidpad_planner`](src/lhr_skidpad_planner/README.md) | Fits the skidpad cone layout and plans the four timed laps in C++ |
| `lhr_sim_kinematic` | Kinematic bicycle-model vehicle simulator (lightweight, no Gazebo needed) |
| `lhr_sim_bobsim` | BobSim's 3 DOF dynamics as the optional kinematic-stack plant (`plant:=bobsim`), behind the same odometry, TF and clock interface as `lhr_sim_kinematic`. See [its README](src/lhr_sim_bobsim/README.md) |
| `lhr_control` | Pure pursuit path-following controller with curvature-adaptive lookahead and speed planning. Runs as `pursuit_node_cpp`. See [its README](src/lhr_control/README.md) |
| `lhr_teleop` | `teleop_bridge`: takes the commands of a remote operator, with a speed cap, a steering rate limit and a stop for old commands. Only for tests. Runs as `teleop_bridge_cpp`. See [its README](src/lhr_teleop/README.md) |
| `lhr_teleop_page` | `teleop_page`: the web page of the remote operator, with the picture of the car, a wheel and pedals. Only for tests. See [its README](src/lhr_teleop_page/README.md) |
| `lhr_mission_manager` | FSAE driverless state machine (Off → Ready → Driving → Finished → Emergency). Runs as `mission_manager_cpp`. See [its README](src/lhr_mission_manager/README.md) |
| `lhr_metrics` | Cross-track error, off-track count, and lap detection (CSV output) |
| `lhr_safety` | `safety_node`: odometry, EKF, command, LiDAR, path, geofence, steering and system clock checks, a heartbeat that stops on any fault, and a latched trip onto `/lhr/mission/emergency`. Runs as `safety_node_cpp`. Gazebo only, off unless `safety:=true`. See [its README](src/lhr_safety/README.md) |
| `lhr_gazebo` | Gazebo Harmonic physics simulation: vehicle with direct joint control, ground-truth odometry, LiDAR sensor, Foxglove viewer topics |
| `lhr_phone_estop` | Draft message format of the phone e-stop: the reference checker for BEVO, fixed test bytes and a test sender. No ROS imports. Gazebo runs it with `phone_estop:=true`. See [its README](src/lhr_phone_estop/README.md) |
| `lhr_perception` | The perception contract, the launch that loads each perception path into its own component container, and the offline tools: `evaluate_recordings` scores recordings and `mount_check` checks the LiDAR mount. No node. See [its README](src/lhr_perception/README.md) |
| `lhr_lidar_cone_detector` | `lidar_cone_detector`: LiDAR pointcloud clustering, timestamp-aligned persistent mapping, and geometry-based track-side inference. See [its README](src/lhr_lidar_cone_detector/README.md) |
| `lhr_camera_lidar_fusion` | `camera_lidar_fusion`: gives the LiDAR cones their measured color from the stereo camera. See [its README](src/lhr_camera_lidar_fusion/README.md) |
| `lhr_camera_color_classifier` | `camera_color_classifier`: outlines the cone-colored regions of an image, to tune the color thresholds. See [its README](src/lhr_camera_color_classifier/README.md) |
| `lhr_perception_common` | The C++ cone-map association, side classification, color segmentation and rigid transforms that the C++ perception nodes share, with a binding for tests and offline tools. See [its README](src/lhr_perception_common/README.md) |
| `lhr_state_estimation` | EKF fusing IMU and wheel speeds into `/lhr/vehicle/odom` + `map → base_link`, replacing ground-truth odometry. Runs as `ekf_node_cpp`. See [its README](src/lhr_state_estimation/README.md) |
| `lhr_demo` | Launch file that starts the full kinematic stack in one command |
| `lhr_jetson` | The Jetson car computer. `car.launch.py` starts the driverless stack of the car. `jetperf` pins its clocks only while a run or a mission needs them, instead of `jetson_clocks` holding them at max (about 4 W) all the time. `car_base.launch.py` gives the car its own ROS domain and a read-only `foxglove_bridge`. See [its README](src/lhr_jetson/README.md) |
| `lhr_vehicle` | Orion's physical parameters (`vehicle/vehicle.yml` and `vehicle/autonomy.yml`) and their Python and C++ loaders, the single source for wheelbase, track, steering limits, masses and sensor mounts. See [its README](src/lhr_vehicle/README.md) |
| `lhr_vehicle_viz` | The Python viewer nodes that draw Orion in Foxglove, for the sims and for bags. Not for the car. See [its README](src/lhr_vehicle_viz/README.md) |
| `lhr_cpp` | Shared CMake helpers for C++ node packages (core, component shell, binding, gtest, lint, sanitizers), the parity harness (`ros2 run lhr_cpp parity`) that shows whether a change moves a core's outputs on recorded data, and the timing harness (`ros2 run lhr_cpp timing`) that measures a node per message. See [its README](src/lhr_cpp/README.md) |
| `lhr_cpp_example` | The template C++ node package: a small range-count node with its core, shell, binding, parity adapter and their tests. Built and tested, never launched on the car. See [its README](src/lhr_cpp_example/README.md) |

## Data flow

### Kinematic sim (run_demo.sh)

```mermaid
flowchart LR
    trackgen["publish_cones"] -- "/lhr/track/cones<br>(ground truth)" --> sensor["sensor_sim"]
    sensor -- "/lhr/sensor/cones_detected<br>(FOV-filtered, accumulated)" --> builder["track_builder"]
    builder -- "/lhr/track/centerline" --> pursuit["pure_pursuit"]
    builder -- "/lhr/track/centerline" --> mission["mission_manager"]
    sensor -- "/lhr/sensor/cones_detected<br>(autocross)" --> mission
    trackgen -- "/lhr/track/cones<br>(scoring reference)" --> metrics["metrics_node"]
    mission -- "/lhr/mission/status<br>/lhr/mission/complete<br>(gate control)" --> pursuit
    pursuit -- "/lhr/vehicle/cmd" --> sim["sim_kinematic"]
    sim -- "/lhr/vehicle/odom" --> sensor
    sim -- "/lhr/vehicle/odom" --> pursuit
    sim -- "/lhr/vehicle/odom" --> mission
    sim -- "/lhr/vehicle/odom" --> metrics
    mission -- "/lhr/mission/status" --> metrics
```

`sensor_sim` needs odometry to place the FOV; `mission_manager` watches the
centerline to leave `OFF`. `metrics_node` never reads the centerline: it
latches the ground-truth cones once and scores against those, so a planner
fault cannot move the line it is graded against.

### Estimated odometry (`estimator:=ekf`)

Both demos take `estimator:=truth|ekf`. `truth` is the default and is the
flow drawn above. Under `ekf` the simulator's ground truth is remapped out
of the way and the EKF takes over the topic and the transform the rest of
the stack already reads — nothing downstream is reconfigured:

```mermaid
flowchart LR
    sim["simulator"] -- "/lhr/vehicle/odom_truth" --> inertial["inertial_sim<br>(noise, bias, scale error)"]
    sim -- "/lhr/vehicle/odom_truth" --> metrics["metrics_node<br>(scores the estimate)"]
    inertial -- "/lhr/imu/data" --> ekf["ekf_node"]
    inertial -- "/lhr/sensor/wheel_speeds" --> ekf
    ekf -- "/lhr/vehicle/odom + TF" --> upper["track_builder · pure_pursuit<br>mission_manager · metrics"]
```

With `plant:=gazebo`, Gazebo bridges its physics IMU and `inertial_sim`
supplies wheel speeds. In the Gazebo launch with `plant:=fmu`, the FMU
publishes both sensor topics directly. Details and the
measured drift figures are in
[`lhr_state_estimation`](src/lhr_state_estimation/README.md). Viz-only topics (`/lhr/sensor/cones_viz`,
`/lhr/sensor/fov_viz`, `/lhr/track/centerline_markers`, `/lhr/control/lookahead`)
and `/lhr/debug/*` are omitted. Full list under [Topics](#topics).

The kinematic launch also supports `perception:=lidar`: ground-truth cones
feed the [Mid-360 caster](src/lhr_lidar_sim/README.md), its point cloud feeds
[lhr_perception](src/lhr_perception/README.md), and unclassified detections
feed boundary planning and pure pursuit. This mode disables `sensor_sim` and
automatically enables the cloud publisher. `lidar:=true` alone is a cloud
preview while `perception:=sim` remains the driving source.

### Gazebo sim (run_gazebo_demo.sh)

**Sim perception (default, `perception:=sim`):**
```mermaid
flowchart LR
    trackgen["publish_cones"] -- "/lhr/track/cones" --> sensor["sensor_sim"]
    sensor -- "/lhr/sensor/cones_detected" --> builder["track_builder"]
    builder -- "/lhr/track/centerline" --> pursuit["pure_pursuit"]
    pursuit -- "/lhr/vehicle/cmd" --> adapter["joint_cmd_adapter"]
    adapter -- "2× steering cmd_pos<br>4× wheel cmd_vel" --> bridge["ros_gz_bridge"]
    subgraph gz["Gazebo: fsae_vehicle"]
        joints["JointPositionController (steering)<br>JointController (wheels)"]
        odo["OdometryPublisher<br>(ground-truth pose)"]
    end
    bridge --> joints
    odo --> bridge
    bridge -- "/lhr/vehicle/odom" --> sensor
    bridge -- "/lhr/vehicle/odom" --> pursuit
```

`mission_manager` subscribes exactly as in the kinematic diagram (omitted
here), and so does `metrics_node`, except that it scores against the world
SDF the launch loaded (`reference_world`) rather than `/lhr/track/cones`,
which nothing publishes under `perception:=lidar`. The IMU is bridged to
`/lhr/imu/data`; the EKF consumes it under `estimator:=ekf` and nothing
reads it otherwise.
With `perception:=sim estimator:=ekf`, `sensor_sim` uses the estimated pose to
decide which cones are visible but publishes their generator-provided map
positions. This mixes pose drift into visibility without applying it to cone
placement, so it is not a realistic model of sensing under EKF drift.

**LiDAR perception (`perception:=lidar`):**
```mermaid
flowchart LR
    subgraph gz["Gazebo: fsae_vehicle"]
        lidar["GPU LiDAR sensor"]
        odo["OdometryPublisher"]
    end
    lidar --> bridge["ros_gz_bridge"]
    odo --> bridge
    bridge -- "/lhr/lidar/points" --> detector["lidar_cone_detector"]
    bridge -- "/lhr/vehicle/odom" --> detector
    bridge -- "/lhr/vehicle/odom" --> pursuit
    detector -- "/lhr/sensor/cones_detected<br>(unclassified, persistent map)" --> builder["track_builder<br>(boundary pairing)"]
    builder -- "/lhr/track/centerline" --> pursuit["pure_pursuit"]
    pursuit -- "/lhr/vehicle/cmd" --> adapter["joint_cmd_adapter"]
    adapter -- "6× joint commands" --> bridge
```

The upper stack (track_builder, control, mission_manager, metrics) is identical in both modes. The `perception` launch argument selects between the sim pipeline and LiDAR-based detection.
MVS LiDAR mapping publishes unclassified orange cones and uses `boundary_graph` pairing
by default. Set `lidar_classify_sides:=true` to infer left/right sides while
retaining geometry-based `boundary_graph` planning. It can start on unknown
cones while labels wait for independent travelled observations. Side inference
remains experimental on autocross.

To bypass the sensor sim and use all cones directly (god-mode), override the cone topic:
```bash
ros2 run lhr_track_builder track_builder_cpp --ros-args -p cone_topic:=/lhr/track/cones
```

## Prerequisites

Machine setup lives in [GETTING-STARTED.md](GETTING-STARTED.md): Ubuntu 24.04 native + ROS 2 Jazzy + Gazebo Harmonic. No WSL.

## Quick start

```bash
# Build once
./scripts/build.sh

# Terminal 1: start the full stack, serving Foxglove on ws://localhost:8765
./scripts/run_demo.sh foxglove:=true

# Terminal 2 (optional): open PlotJuggler for debug signals
./scripts/run_plotjuggler.sh
```

Watch the run in Foxglove, the stack's only viewer: connect to
`ws://localhost:8765` and use the master layout
([Viewing a run](foxglove/README.md#viewing-a-run)).

In PlotJuggler: click **Streaming** → **ROS2 Topic Subscriber** → **Start**, select topics, then drag them onto the plot area. Useful topics: `/lhr/debug/curvature`, `/lhr/debug/v_cmd`, `/lhr/debug/mission_state`, `/lhr/vehicle/cmd`.

Launch arguments can be passed through `run_demo.sh`. Both demo launches
give every argument they forward the receiving node's declared type, so a
whole number like `v_max:=8` or `init_yaw:=0` still arrives as a double
(each package's `test_launch_param_types.py` checks it):

```bash
./scripts/run_demo.sh lookahead_dist:=6.0 seed:=42

# Disable metrics collection (the car still stops after one lap):
./scripts/run_demo.sh enable_metrics:=false

# ...and lap until Ctrl-C:
./scripts/run_demo.sh enable_metrics:=false keep_lapping:=true

# Drive on the EKF estimate instead of ground-truth odometry:
./scripts/run_demo.sh estimator:=ekf

# ...with sensor error dialled in (gyro bias rad/s, rolling-radius scale):
./scripts/run_demo.sh estimator:=ekf gyro_bias:=0.03 wheel_scale_error:=1.03

# Manual go signal (don't auto-start driving):
./scripts/run_demo.sh auto_go:=false
# Then in another terminal, after 5 s in READY:
ros2 run lhr_mission_manager mission_command go
```

## Tests and CI

CI installs `ros_gz_interfaces` for the FMU pose-follower message/service tests.
It skips `ros_gz_sim` and `ros_gz_bridge`, so these unit tests do not launch
Gazebo or need a display. Native FMU and rendered-sensor checks remain opt-in.


```bash
colcon test                     # from ros2/, after a build
colcon test-result --verbose    # prints the failures
```

The package test suites include ament lint, state-estimation and perception
unit tests, and generated-track regressions for the LiDAR centerline. These
regressions use idealized cone visibility; they do not establish that the
vehicle completes a live Gazebo autocross lap.

The packages of the on-car nodes build with `ament_cmake`: each has a C++ core,
a shell and a binding
([ADR-020](../../docs/architecture/020-cpp-node-packages.md)). Their Python is
for tests and offline tools. It installs through `ament_cmake_python`, and with
`--symlink-install` an edit of it needs no rebuild. An edit of the C++ needs one.
`CMakeLists.txt` runs the whole `test/` folder through pytest, so a new Python
test file needs no CMake change. A new gtest needs an `lhr_add_gtest` line.
`lhr_vehicle` builds the same way, for the C++ loader the shells read
vehicle numbers through ([its README](src/lhr_vehicle/README.md#c)).

CI runs the same build and test (the `Autonomy (colcon)` job in
[`.github/workflows/ci.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/workflows/ci.yml))
for every PR that touches `autonomy/`, `vehicle/` or the BobSim pin. It is
part of the required `All checks passed` check. Dependencies come from each
package's `package.xml` through `rosdep`, so declare new ones there. Gazebo
(`ros_gz_*`) is skipped in CI since nothing there launches a simulator.

`Autonomy (colcon)` tests every package but `lhr_sim_bobsim`, whose three
BobSim solver tests are the slowest in the workspace. A separate job,
`Autonomy BobSim tests`, builds `lhr_sim_bobsim` and its dependencies and
runs its tests. It runs at the same time as `Autonomy (colcon)`, always on
GitHub's runner, and `All checks passed` needs it too. In the same way,
`Autonomy (colcon)` leaves out the C++ packages' clang-tidy tests, and
`Autonomy clang-tidy` runs them (see below).
`tools/ci/changes_test.py` checks that each package's tests, and the
clang-tidy tests, run in exactly one of these jobs
([tools/ci](../../tools/ci/README.md#the-autonomy-jobs)).

Every autonomy job runs in the
[autonomy CI image](../../tools/ci/autonomy_image/README.md):
`ros:jazzy-ros-base` with every `rosdep` dependency of `src/` already
installed. `ci.yml` pins it by digest, so a new image never changes a PR's
result without a commit. A dependency that you add to a `package.xml` is
still installed at run time in each job, until a PR moves the pin to a
rebuilt image. That page says how to rebuild the image, move the pin and
change the base image.

`Autonomy (colcon)` runs on a self-hosted runner on hil when hil is up,
with ccache, so most of a run is the tests themselves. Fork PRs, and every
run while hil is down, use GitHub's runner. The
[runbook](../../tools/ci/hil/README.md) covers where a run goes and how to
share hil with sims (`hil-mode`).

The ament linters are stricter than plain flake8. What trips people up:

- Single quotes for strings (`Q000`).
- Google import order (`I100`, `I101`): within a group, `import x` and
  `from x import y` lines interleave alphabetically by module name, and
  names inside a `from` import are sorted. ROS packages, numpy and scipy
  are all one third-party group.
- Multi-line docstrings put the summary on the line after the opening
  quotes (`D213`, the ROS 2 house style). Single-line docstrings stay on
  one line.
- Summary lines end with a period and start with an imperative verb
  (`D400`, `D401`); no blank line after a function docstring (`D202`).
  Max line length 99.

C++ packages also run clang-format and clang-tidy 18 as tests, with the
configs in `autonomy/ros2/`: ROS 2 style (100 columns, `int * p`) and the
checks listed in `.clang-tidy`. From `ros2/`, `ament_clang_format --reformat
--config .clang-format src/<package>` fixes formatting; see
[`lhr_cpp`](src/lhr_cpp/README.md#lint). A local `colcon test` runs both.
In CI, `Autonomy (colcon)` runs clang-format. `Autonomy clang-tidy` runs
clang-tidy at the same time, always on GitHub's runner, in the packages
that `scripts/sanitize.sh --list` prints (below). Any clang-tidy finding
fails that job, and `All checks passed` needs it.

CI also rebuilds the C++ packages under ASan with UBSan and under TSan and
runs their gtests again
(`scripts/sanitize.sh`, [how](src/lhr_cpp/README.md#sanitizers)). The
script takes `lhr_cpp` and the CMake packages that depend on it directly,
and no Python package. `scripts/sanitize.sh --list` prints them. Each
mode is its own job, `Autonomy sanitizers (address,undefined)` and
`Autonomy sanitizers (thread)`. Both run at the same time as
`Autonomy (colcon)`, always on GitHub's runner, and `All checks passed`
needs them too.

## Scripts reference

All scripts live in `scripts/` and should be run from the `autonomy/ros2` directory.

| Script | Description |
|--------|-------------|
| `build.sh` | Builds all packages with `colcon build --symlink-install`. Run after any code change. |
| `sanitize.sh` | Rebuilds the C++ packages under sanitizers and runs their gtests: `address,undefined` or `thread`. `--list` prints the packages it rebuilds, which are also the packages CI's clang-tidy job tests. Run after a build with `install/setup.bash` sourced; CI runs each mode in its own job ([how](src/lhr_cpp/README.md#sanitizers)). |
| `run_demo.sh` | Launches the full kinematic stack (cones + centerline + sim + control + mission manager + metrics) via `ros2 launch`. Accepts launch args, e.g. `./scripts/run_demo.sh seed:=42`. |
| `run_cones.sh` | Runs only the cone publisher (`lhr_trackgen`). |
| `run_centerline.sh` | Runs only the centerline builder (`lhr_track_builder`). |
| `run_sim.sh` | Runs only the kinematic vehicle simulator (`lhr_sim_kinematic`). |
| `run_control.sh` | Runs only the pure pursuit controller (`lhr_control`). The car stays stopped until a mission manager says `DRIVING`. To drive without one, add `-p wait_for_mission:=false`. |
| `car_env.sh` | On the car computer, `source scripts/car_env.sh` puts the shell in the car's ROS network, so that `ros2` commands reach the car. Do not run a simulation in that shell. See [the car network](src/lhr_jetson/README.md#the-car-network). |
| `run_sensor.sh` | Runs only the sensor simulation (`lhr_sensor_sim`). |
| `run_metrics.sh` | Runs only the metrics node (`lhr_metrics`). Prints summary on Ctrl+C and appends to `data/metrics.csv`. |
| `run_plotjuggler.sh` | Opens PlotJuggler for plotting debug signals (curvature, speed, steering). |
| `run_headless.sh` | Runs the kinematic stack with no display and exits non-zero unless the run finished cleanly. Use it for any scripted kinematic run. The MVP gate is not one: it runs the Gazebo stack through `testing/tools/gate/run_gate.sh` (see [gate tools](../testing/tools/gate/README.md)). |
| `check_stability.sh` | Repeats one run `RUNS` times at one `SEED` and fails if the gated metrics drift outside their per-metric bands. Answers whether the gate is trustworthy before you trust a result from it. |
| `check_layout.sh` | Checks the master Foxglove layout against a recorded bag. It marks each topic and frame that the bag lacks, and fails when a panel on the tabs you name has no topic in the bag. A renamed topic otherwise shows up as empty panels, which reads as a broken sim. See [Record and check the layout](foxglove/README.md#record-and-check-the-layout). |
| `generate_gazebo_world.sh` | Generates a Gazebo world SDF from the track generator. Accepts `--seed`, `--style`, `--num-waypoints`, etc. |
| `run_gazebo_demo.sh` | Launches the Gazebo-based stack (physics sim + adapters + upper stack) with `foxglove_bridge` on unless you pass `foxglove:=false`. Takes its own launch args, typed the same way as `run_demo.sh`'s; see [Gazebo simulation](#gazebo-simulation). |
| `src/lhr_gazebo/scripts/generate_vehicle_model.py` | Regenerates the default `model.sdf` and `model_stereo.sdf` from `vehicle/vehicle.yml` and `vehicle/autonomy.yml`. Run after editing either file; commit all four SDFs. |

The individual `run_*.sh` scripts are useful for debugging a single node. For normal use, run the whole stack with `run_demo.sh foxglove:=true` and watch it in Foxglove.

## Gazebo simulation

The `lhr_gazebo` package provides an alternative simulation backend using Gazebo physics. It replaces the kinematic bicycle model (`lhr_sim_kinematic`) with a full physics vehicle while the cone detection pipeline and upper stack remain unchanged.

### Setup

1. Install Gazebo (see prerequisites above)
2. Build: `./scripts/build.sh`
3. Generate a world file from the track generator:
   ```bash
   ./scripts/generate_gazebo_world.sh --seed 1
   ```

### Running

```bash
# Single command: launches Gazebo + the full autonomy stack + foxglove_bridge
./scripts/run_gazebo_demo.sh
```

The script starts `foxglove_bridge` on `ws://localhost:8765`, so Foxglove
with the master layout is the viewer
([Viewing a run](foxglove/README.md#viewing-a-run)). Pass `foxglove:=false`
to leave it off. The launch file on its own defaults to `foxglove:=false`,
which is what the gate and fault runners rely on.

Gazebo also supports `perception:=lidar lidar_source:=mid360`. See
[source selection and viewer setup](src/lhr_gazebo/README.md#mid-360-cloud-source-and-foxglove)
for defaults, headless usage and model limits.

Launch arguments pass through and are typed the same way as `run_demo.sh`'s,
but each launch declares its own set. `ros2 launch` silently ignores a name
the launch does not declare, so `record:=true` does nothing here and
`safety:=true` does nothing in the kinematic stack; `--show-args` on either
launch lists what it takes:
```bash
./scripts/run_gazebo_demo.sh seed:=42 lookahead_dist:=6.0
./scripts/run_gazebo_demo.sh gui:=false          # headless Gazebo (no Gazebo GUI)
./scripts/run_gazebo_demo.sh foxglove:=false     # no foxglove_bridge
./scripts/run_gazebo_demo.sh perception:=lidar   # LiDAR-based cone detection
./scripts/run_gazebo_demo.sh perception:=lidar lidar_classify_sides:=true  # side inference with boundary pairing
./scripts/run_gazebo_demo.sh track_style:=oval   # oval track (also: autocross, simple)
./scripts/run_gazebo_demo.sh track_style:=oval perception:=lidar  # LiDAR on oval (best LiDAR experience)
./scripts/run_gazebo_demo.sh track_style:=acceleration  # 75 m straight, runs the acceleration mission, stops in the exit lane
./scripts/run_gazebo_demo.sh estimator:=ekf      # EKF odometry instead of Gazebo ground truth
./scripts/run_gazebo_demo.sh perception:=lidar estimator:=ekf safety:=true  # trip the mission on stack faults (lhr_safety)
```

The `track_style` argument selects a generator (`oval`, `autocross`, `rules_autocross`, `acceleration` or `simple`) or a fixed layout. The seven [extreme courses](src/lhr_gazebo/worlds/README.md#extreme-autocross-set) are `extreme_narrow`, `extreme_hairpin`, `extreme_decreasing`, `extreme_slalom_chicane`, `extreme_doubleback`, `extreme_500m` and `extreme_combined`. They use seed 1. The imported `amz_fsg` and `amz_fsi` also use seed 1 and require acknowledgement of their envelope flags; see [competition layouts](src/lhr_gazebo/worlds/competition/README.md). The world SDF is auto-resolved from `track_style` + `seed` (e.g. `oval_seed1.sdf`). Pre-generated worlds are installed by colcon from `worlds/*.sdf`: `autocross_seed1` to `seed5` (the MVP gate's seeds), `oval_seed1`, `acceleration_seed1` and one world per extreme and imported layout. The acceleration layout ignores the seed and always runs the acceleration mission; `mission:=acceleration` on any other track is an error. A missing world is an error that names the generate command, never a substitute world. `simple` has no pre-generated world, so run `./scripts/generate_gazebo_world.sh --style simple --seed 1` and rebuild first. Acceleration is Gazebo-only for now: `mvs_demo.launch.py` neither forces the mission nor gives the track builder the course's pairing width ([lhr_demo](src/lhr_demo/README.md)).

The track builder's eight chaining parameters are also launch arguments in
both `perception:=sim` and `perception:=lidar`: `chaining_alg`, `min_step_m`,
`max_step_m`, `max_turn_deg`, `distance_weight`, `heading_weight`, `beam_width`,
and `beam_depth`. Their defaults match the
[track builder parameters](#lhr_track_builder-track_builder). For example:

```bash
./scripts/run_gazebo_demo.sh perception:=lidar \
  chaining_alg:=fixed_width_beam_search min_step_m:=0.3 max_step_m:=4.0 \
  max_turn_deg:=70.0 distance_weight:=1.0 heading_weight:=2.0 \
  beam_width:=5 beam_depth:=20
```

These values are read at node startup. Step limits and score weights apply to
`constrained_greedy` and `fixed_width_beam_search`; `beam_width` and `beam_depth`
apply only to beam search. The `greedy` algorithm ignores those tuning
values. Launch forwarding and node startup are covered for both perception
modes by `lhr_gazebo/test/test_chaining_parameters.py`.

**Launch file architecture:** `gazebo_demo.launch.py` uses `OpaqueFunction` instead of `IfCondition`/`UnlessCondition` for perception mode and world selection. All launch args are declared in `generate_launch_description()`, and nodes are built in the `_launch_setup()` callback which runs at launch time with access to resolved argument values.

### ZED 2i stereo camera

The default vehicle model has no cameras. Enable one ZED 2i with the 2.1 mm
wide lens and a 0.12 m baseline, and its ROS streams:

```bash
./scripts/run_gazebo_demo.sh enable_stereo_camera:=true
```

The option defaults to `false`, which avoids all camera rendering cost, and
is independent of `perception` and `estimator`. When enabled it selects the
generated `model_stereo.sdf` and publishes left/right `image_rect` and `camera_info` under
`/lhr/sensor/zed2i/`, with optical TF frames and preserved simulation timestamps.
Use best-effort sensor-data QoS. Model optics are idealized, initially
1280x720 at 30 simulation Hz with 110-degree horizontal FOV; the physical
mount/calibration still need measurement. Change camera geometry/settings
in `lhr_vehicle`'s YAML and regenerate/rebuild the model.
See [Gazebo stereo usage](src/lhr_gazebo/README.md#stereo-images-in-ros-and-foxglove)
for the topic and frame contract. With `foxglove:=true` the images, and the
classifier's debug image below, also get `/compressed` copies so the master
[Foxglove layout](foxglove/README.md#master-layout) works live.

To label blue/yellow/orange candidate regions in the left image, also pass
`enable_camera_color_classifier:=true`. The master Foxglove layout's
Perception tab shows `/lhr/perception/cone_colors/debug_image` through its
`/compressed` copy.
This opt-in debug classifier does not yet attach colors to the LiDAR map.
See [camera classification](src/lhr_perception/README.md#camera-color-classification)
for HSV thresholds, area filtering, and launch overrides.

### Camera–LiDAR inspection map

The Gazebo stack can attach measured camera colors to a separate copy of the
LiDAR map. After rebuilding, run from this workspace:

```bash
./scripts/run_gazebo_demo.sh perception:=lidar enable_stereo_camera:=true \
  enable_camera_lidar_fusion:=true
```

Fusion defaults off and supports truth/EKF estimation. The master Foxglove
layout's Drive and Perception tabs show `/lhr/perception/cones_fused`.
Cone positions/IDs come from LiDAR; unknown cones remain gray. A second output,
`/lhr/perception/cones_classified`, uses fresh confirmed camera labels with
LiDAR side fallback; it is the planner input, and the same tabs show it.
Fusion mode automatically enables LiDAR side inference for fallback.
`fusion_camera_max_age_sec` (default `0.5`) bounds boundary-color freshness.
The planner reads the classified output with color-aware boundary pairing;
unknown and orange cones retain geometry-based pairing. Physical orange stays
on the inspection map; the planner keeps its LiDAR side/unknown namespace. See the
[perception contract and tuning parameters](src/lhr_perception/README.md#cameralidar-inspection-map)
and [Gazebo usage](src/lhr_gazebo/README.md#cameralidar-inspection-map).
ROS launch/startup and synthetic image-to-planner checks run in Docker.
Celina confirmed manual autocross/EKF visuals; see the
[validation record](src/lhr_gazebo/README.md#fusion-planner-validation-2026-11-01)
for the stationary live check and remaining live-interruption evidence.

### Vehicle model

The FSAE vehicle (`models/fsae_vehicle/model.sdf`) uses STL meshes (`meshes/carBody.stl`, `meshes/carTire.stl`) for visuals with simplified collision geometry. **`model.sdf` is generated**: `scripts/generate_vehicle_model.py` renders `templates/model.sdf.in` from `vehicle/vehicle.yml` and `vehicle/autonomy.yml` ([lhr_vehicle](src/lhr_vehicle/README.md)), so the numbers below are Orion's and shared with the controller, the kinematic sim and perception:

| Parameter | Value | Source |
|-----------|-------|--------|
| Wheelbase | 1.5494 m | BobSim |
| Track width | 1.2122 m | BobSim |
| Wheel radius | 0.2045 m | BobSim |
| Chassis mass | 160.6 kg (no driver) | BobSim |
| Wheel mass | 9.03 kg front, 8.30 kg rear | BobSim |
| Steering limit | ±0.55 rad (~31.5 deg) | assumed until measured |
| Reference point | Rear axle center at ground level | n/a |

Edit either vehicle file, rerun the generator, and commit the YAML and all four generated
SDFs together. `generate_vehicle_model.py --check` (and `lhr_gazebo`'s tests)
check all four models for freshness.

### Joint control architecture

The vehicle does **not** use Gazebo's built-in `AckermannSteering` plugin (which is too sluggish due to physics solver latency). Instead, it uses direct joint controllers for near-instant response:

| Joint | Plugin | Control Mode | Topic |
|-------|--------|-------------|-------|
| `front_left_steering_joint` | `JointPositionController` | Position (velocity commands, no PID) | `.../cmd_pos` |
| `front_right_steering_joint` | `JointPositionController` | Position (velocity commands, no PID) | `.../cmd_pos` |
| `front_left_wheel_joint` | `JointController` | Velocity (direct) | `.../cmd_vel` |
| `front_right_wheel_joint` | `JointController` | Velocity (direct) | `.../cmd_vel` |
| `rear_left_wheel_joint` | `JointController` | Velocity (direct) | `.../cmd_vel` |
| `rear_right_wheel_joint` | `JointController` | Velocity (direct) | `.../cmd_vel` |

The `joint_cmd_adapter` ROS2 node converts `AckermannDriveStamped` commands into 6 individual joint commands:
- **Steering angles** use proper Ackermann geometry (inner wheel turns more than outer)
- **Wheel velocities** account for differential turn radii at each wheel
- All commands are bridged to Gazebo via `ros_gz_bridge` as `Float64` ↔ `gz.msgs.Double`

```mermaid
flowchart LR
    pursuit["pure_pursuit"] -- "/lhr/vehicle/cmd<br>(AckermannDriveStamped)" --> adapter["joint_cmd_adapter<br>(Ackermann geometry)"]
    adapter -- "2× steering cmd_pos" --> bridge["ros_gz_bridge<br>(Float64 ↔ gz.msgs.Double)"]
    adapter -- "4× wheel cmd_vel" --> bridge
    bridge --> steer["2× JointPositionController"]
    bridge --> wheels["4× JointController"]
```

Odometry comes from Gazebo's `OdometryPublisher` system plugin, which reports the vehicle's world-frame pose directly (not wheel encoder integration).

### Architecture comparison

```mermaid
flowchart TB
    subgraph upper["Upper stack: identical in every mode"]
        direction LR
        builder["track_builder"] --> pursuit["pure_pursuit"]
        mission["mission_manager"] --> pursuit
    end
    iface(["/lhr/sensor/cones_detected + /lhr/vehicle/odom in · /lhr/vehicle/cmd out"])
    upper === iface
    m1["Kinematic:<br>publish_cones<br>sensor_sim<br>sim_kinematic"]
    m2["Gazebo · sim perception:<br>publish_cones<br>sensor_sim<br>Gazebo physics + joint_cmd_adapter"]
    m3["Gazebo · LiDAR perception:<br>GPU LiDAR<br>lidar_cone_detector<br>Gazebo physics + joint_cmd_adapter"]
    iface --- m1
    iface --- m2
    iface --- m3
```

| Component | Kinematic | Gazebo (`perception:=sim`) | Gazebo (`perception:=lidar`) |
|-----------|-----------|----------------------------|------------------------------|
| Cone source | `publish_cones` | `publish_cones`, or `world_cones` for imported layouts | Gazebo GPU LiDAR or world-backed Mid-360 caster |
| Perception | `sensor_sim` (FOV filter) | `sensor_sim` (reused) | `lidar_cone_detector` (pointcloud clustering) |
| Physics / vehicle | `sim_kinematic` | Gazebo | Gazebo |
| `track_builder` pairing | boundary (Delaunay) | boundary (Delaunay) | boundary, including side inference and camera fusion |
| Actuation | `/lhr/vehicle/cmd` directly | `joint_cmd_adapter` → 6 joints | `joint_cmd_adapter` → 6 joints |

All paths produce the same ROS 2 topic interfaces. Boundary pairing uses color when available and falls back to geometry for unclassified LiDAR cones.

### World generation

The world generator script (`lhr_gazebo/scripts/generate_world.py`) creates a Gazebo world SDF from `lhr_trackgen` output:
- Accepts `--style` flag to select the track generator: `autocross` (default), `simple`, `oval` or `acceleration`
- Procedural cone placement from Catmull-Rom splines (same geometry as kinematic sim)
- Vehicle spawn position auto-computed on the straightest section of track (avoids loop closure area). For `acceleration` the car is staged instead, nose 0.30 m behind the start line (DD.4.2.2), with the nose taken from the vehicle files
- Orange gate and exit-lane cones use the `cone_orange_large` and `cone_orange_small` models; blue and yellow keep their names, so regenerating an existing world reproduces it
- ODE physics engine at 1 kHz (0.001 s step), real-time factor 1.0
- Ground plane: 200 x 200 m
- Pre-generated worlds (e.g. `worlds/oval_seed1.sdf`) are installed by colcon via `setup.py` `data_files`

### Gazebo-ROS bridge

The bridge config (`config/ros_gz_bridge.yaml`) maps 11 topics:

| Direction | ROS 2 Topic | Gazebo Topic | Type |
|-----------|-------------|--------------|------|
| GZ → ROS | `/lhr/vehicle/odom` | `/model/fsae_vehicle/odometry` | Odometry |
| GZ → ROS | `/tf` | `/model/fsae_vehicle/tf` | TFMessage |
| GZ → ROS | `/clock` | `/clock` | Clock |
| GZ → ROS | `/lhr/imu/data` | `/imu/data` | Imu |
| GZ → ROS | `/lhr/lidar/points` | `/lidar/points/points` | PointCloud2 |
| ROS → GZ | 2x steering `cmd_pos` | (same) | Float64/Double |
| ROS → GZ | 4x wheel `cmd_vel` | (same) | Float64/Double |

The doubled `/points` is not a typo: Gazebo publishes a `gpu_lidar`'s
packed cloud on the sensor's `<topic>` plus `/points`.

## Recording and viewing runs

A run can record itself to MCAP, and a recorded run opens in Foxglove
with no ROS install involved.

```bash
ros2 launch lhr_demo mvs_demo.launch.py record:=true    # writes data/bags/<run_id>
ros2 launch lhr_demo mvs_demo.launch.py foxglove:=true  # live, ws://localhost:8765
```

MCAP is the default rosbag2 storage in Jazzy, so recording needs nothing
installed. The live bridge needs `ros-jazzy-foxglove-bridge`, declared in
`lhr_demo`'s `package.xml` so `rosdep install` provides it.

The bag lands under the same `run_id` the metrics row carries, so a row
reporting a bad number names the recording that explains it, and the bag
itself carries `run_id`, `git_sha`, `scenario` and `seed` as rosbag2
`custom_data`. Recording is off by default: a lap is roughly 6 MiB and
the gate runs many seeds.

Every stack uses the [master Foxglove layout](foxglove/README.md#master-layout),
`foxglove/lhr_master.json`, so everyone looks at the same panels. For
Gazebo, the [Gazebo steps](foxglove/README.md#live-gazebo-run) cover the
viewer-only truth cones, estimated versus true pose, live run metrics and
recording. Those panels expect `estimator:=ekf foxglove:=true`.

For the kinematic demo, the Drive tab shows the track, the cloud, command
against actual speed, steering and mission state. The Perception tab adds
the detected cones and the parameter panel that moves the lidar mount
([kinematic demo](foxglove/README.md#the-kinematic-demo)).

The layout sets **Scene → Mesh up-axis → Z-up** to match Orion's CAD.
For an existing layout, change that setting manually or import the updated
file; Y-up rolls the STL car onto its side.

`./scripts/check_layout.sh <bag> Drive Perception` lists the topics and
frames of each panel on those tabs that the bag does not have. It fails
when a panel has no topic at all in the bag. On a kinematic bag, four
panels always fail: the two ZED images, the color classifier labels and
Safety ([why](src/lhr_demo/README.md#running-until-you-stop-it)). The
check validates topic and frame names, not mesh orientation or rendering.
Verify those in the app. After changing the mesh up-axis, reload the
Foxglove tab if the latched car marker disappears.

**Start recorders, Foxglove and ROS tools before you arm. Start none during a drive.** When a
new process subscribes to a topic, each node that publishes it first checks the new reader. The
node cannot publish during this check. On the Orin with the default settings, 18 of 45 starts of
`ros2 bag record` during a drive failed a safety check, 2.3 s to 4.2 s after the command. The
first one ended the drive.

The [DDS profile](src/lhr_vehicle/README.md#dds-profile) of the workspace makes this check short
(50 ms). With it, 305 starts of a recorder or a bridge in 2 h of driving failed no safety check.
Keep the rule, because the profile helps only when the new process uses it too. When the tools did
not have it, the 17th start ended the drive. Start each tool from a shell that sourced
`install/setup.bash`, or `scripts/car_env.sh` on the car computer.

Which topics get recorded, why the list is explicit rather than `--all`,
and the YAML trap in `run_id` are all in
[lhr_demo/README.md](src/lhr_demo/README.md).

## Simulation clock

Both stacks run on simulated time. Gazebo publishes `/clock` through the
bridge; in the kinematic stack `lhr_sim_kinematic` does it, because that
node is the plant and already integrates a fixed `dt`. Publishing that step
as `/clock` makes every other node advance in exact increments instead of
drifting with host load.

`mvs_demo.launch.py` takes `use_sim_time` (default `true`), which sets
`use_sim_time` on every node and `publish_clock` on the simulator. The
simulator itself stays on wall time and paces the run: a clock source that
waited on its own clock would never tick.

What this buys, measured over repeat runs of one seed: the spread in
`mean_cte` fell from 1.08% to 0.31%. What it does not buy is bit-identical
runs. Each node is its own process with its own executor, so which odom
sample a controller sees before its next timer fires is still up to the OS
scheduler. Repeat runs land within about 0.5%, and `max_cte` is
reproducible exactly. Gate on a tolerance band, not on equality.

## Clocks on the car

On the car `use_sim_time` is false, and the system clock of the computer can
step. A time sync that sets the clock does this, and so does a person. A
timer on that clock stops after a step back, until the clock is at its old
time again. An age on that clock becomes too large or too small. Before
[#611](https://github.com/LonghornRacingElectric/lhre/issues/611), a step of
-5 s stopped every node for 5 s while the car drove on.

So each C++ node with a timer has two clocks
([`NodeClock`](src/lhr_cpp/README.md#node-clock)):

| Use | `use_sim_time` false | `use_sim_time` true |
| --- | --- | --- |
| Timers, ages, timeouts and intervals | A steady clock, which never steps | `/clock` |
| Message headers, and ages of a header stamp | The system clock | `/clock` |

What each node does at a step of the system clock:

| Node | Behavior |
| --- | --- |
| `safety_node` | Trips `CLOCK_STEP` in the next tick after a step of more than 0.05 s ([lhr_safety](src/lhr_safety/README.md#a-step-of-the-system-clock)) |
| `mission_manager`, `pure_pursuit`, `skidpad_planner`, `track_builder` | No change: no time in them comes from a header |
| `ekf_node` | The pose moves on without a jump. Only the stamps step |
| `lidar_cone_detector` | After a step back it drops the poses from before the step, and the first new scan starts an empty cone map |
| `camera_lidar_fusion` | After a step back it withdraws the map until a new one arrives. After a step forward the camera colors are too old, and each cone keeps its LiDAR side until new images arrive |

One bad stamp from a sensor must not stop a node or hide the good messages
after it. `lidar_cone_detector` drops a cloud with no stamp or a negative one.
`camera_lidar_fusion` drops a camera message that is more than 0.1 s ahead of
the clock ([lhr_camera_lidar_fusion](src/lhr_camera_lidar_fusion/README.md)).

With simulated time, a pause of `/clock` stops the timers and the ages
together. No check trips, because no simulated time passes. `use_sim_time`
true on the car, with no `/clock`, starts no timer at all. Then there is no
heartbeat and no command, so the car cannot arm. A node refuses a change of
`use_sim_time` while it runs. Its timers and its stored times cannot move to
the other clock.

### What the stack needs from the time sync

The time sync itself is [#434](https://github.com/LonghornRacingElectric/lhre/issues/434).
The stack needs this from it:

- Set the system clock before the nodes start. At that time a step is free.
- After that, only slew the clock. Do not step it. For chrony, limit
  `makestep` to the first updates after boot.
- Keep the slew under 0.05 s in each tick of `safety_node`, 1 s in each
  second at 20 Hz. chrony's default limit is 0.083 s in each second.
- Keep all computers and sensors that stamp messages on one clock.
  `camera_lidar_fusion` warns when the camera is more than 0.1 s ahead. No
  other node compares the clocks of two computers.
- If the clock must step after the start, do it with the car in `OFF`. In
  `READY` or `DRIVING` the step trips the car. Then do a reset and select the
  mission, as after any other trip.

## Topics

| Topic | Type | Description |
|-------|------|-------------|
| `/lhr/track/cones` | `visualization_msgs/MarkerArray` | Ground-truth physical cone markers: `left_cones` and `right_cones`, plus orange gate/lane cones on acceleration. Imported `world_cones` uses `start_finish` for its orange cones; colors are available as marker metadata |
| `/lhr/sensor/cones_detected` | `visualization_msgs/MarkerArray` | Cones detected by sensor sim (accumulated, FOV-filtered) |
| `/lhr/sensor/cones_viz` | `visualization_msgs/MarkerArray` | All cones: detected = bright, unseen = dim/transparent |
| `/lhr/sensor/fov_viz` | `visualization_msgs/MarkerArray` | Sensor FOV frustum visualization |
| `/lhr/track/centerline` | `nav_msgs/Path` | Ordered centerline path through midpoints |
| `/lhr/track/centerline/cone_map` | `std_msgs/Header` | Latched: the newest cone stamp of the map that the planner has, or 0 for a map without cones. `safety_node` trips on `PERCEPTION_STALE` when it stops |
| `/lhr/track/centerline_markers` | `visualization_msgs/MarkerArray` | Debug: green spheres + line strip |
| `/lhr/vehicle/cmd` | `ackermann_msgs/AckermannDriveStamped` | Steering + speed command, from `pure_pursuit` or, in the teleop mission, from `teleop_bridge` |
| `/lhr/teleop/command` | `ackermann_msgs/AckermannDriveStamped` | Command of the remote operator from `teleop_page`, with the time on their clock ([teleop](src/lhr_teleop/README.md)) |
| `/lhr/teleop/ready` | `std_msgs/Bool` | The operator is there, with the pedal released. The teleop mission needs it for Ready |
| `/lhr/teleop/state` | `std_msgs/String` | What `teleop_bridge` does with the commands ([states](src/lhr_teleop/README.md#states)) |
| `/lhr/vehicle/odom` | `nav_msgs/Odometry` | Vehicle pose and twist — ground truth, or the EKF estimate under `estimator:=ekf` |
| `/lhr/vehicle/odom_truth` | `nav_msgs/Odometry` | Ground truth, published only under `estimator:=ekf` |
| `/tf_truth` | `tf2_msgs/TFMessage` | Ground-truth `map -> base_link`, published only under `estimator:=ekf` |
| `/lhr/sensor/wheel_speeds` | `sensor_msgs/JointState` | Per-wheel speeds (rad/s), names `fl`/`fr`/`rl`/`rr`. From `inertial_sim` or the Gazebo FMU in EKF mode. |
| `/lhr/control/lookahead` | `visualization_msgs/Marker` | Debug: lookahead target point |
| `/lhr/mission/status` | `std_msgs/String` | Driverless system status (`OFF`, `READY`, `DRIVING`, `FINISHED`, `EMERGENCY`) |
| `/lhr/mission/select` | `std_msgs/String` | Position of the mission selector. It selects the mission of the next run, only in Off ([how](src/lhr_mission_manager/README.md#select-a-mission-and-run-again)) |
| `/lhr/mission/selected` | `std_msgs/String` | Every tick: the selected mission, for a display on the car (DO.1.4). Empty with none. On the car, only [the planner of this mission](src/lhr_jetson/README.md#one-planner-for-each-mission) sends a path |
| `/lhr/mission/go` | `std_msgs/Bool` | Go signal: triggers Ready → Driving after `ready_hold_sec` in Ready. Ignored at every other time |
| `/lhr/mission/complete` | `std_msgs/Bool` | Every tick: the mission is complete. The car brakes in Driving until it stops, then goes Finished |
| `/lhr/mission/hold_brake` | `std_msgs/Bool` | Every tick: open the shutdown circuit, so that the emergency brake holds the finished car. From the standstill after the finish until a reset ([the finish](src/lhr_mission_manager/README.md#the-finish)) |
| `/lhr/vehicle/shutdown_closed` | `std_msgs/Bool` | Whether each contact of the shutdown circuit is closed that the stack does not open itself. The car measures it, and in simulation the FMU plant sends it ([what the mission does with it](src/lhr_mission_manager/README.md#the-shutdown-circuit-and-the-brake)) |
| `/lhr/vehicle/brake_applied` | `std_msgs/Bool` | Whether the brakes hold the car. From the same senders |
| `/lhr/sim/remote_stop` | `std_msgs/Bool` | `true` opens the relay of the remote stop in the shutdown circuit of the FMU plant, `false` closes it |
| `/lhr/mission/emergency` | `std_msgs/Bool` | Emergency stop: triggers Ready/Driving/Finished → Emergency. `safety_node` publishes it every tick while tripped. `phone_estop` does the same while the phone does not hold the car |
| `/lhr/safety/heartbeat` | `std_msgs/UInt32` | Counter that advances only while every safety check passes and no trip is latched |
| `/lhr/safety/heartbeat_raw` | `std_msgs/UInt32` | `safety_node`'s own heartbeat under `phone_estop:=true` (Gazebo). The `phone_estop` node passes it on to `/lhr/safety/heartbeat` while the phone holds the car |
| `/lhr/safety/status` | `diagnostic_msgs/DiagnosticStatus` | Safety state: `OK` or the fault name, with code, latch and heartbeat |
| `/lhr/mission/reset` | `std_msgs/Bool` | Reset: triggers Emergency or Finished → Off, ends the selection of the mission, and clears `safety_node`'s latch. The step to Off clears the LiDAR cone map and starts the skidpad planner again. When the car stands still in Off, the steering command is 0 |
| `/lhr/metrics/lap_complete` | `std_msgs/Bool` | Published by the metrics node when it accepts a lap on truth. The gate scores with it. No node that drives the car reads it |
| `/lhr/metrics/outcome` | `std_msgs/String` | Latched: the metrics run's `outcome`, published once when the run ends. The gate and fault runners read it to end a run after an invalid lap. See [run outcome](src/lhr_metrics/README.md#run-outcome) |
| `/lhr/skidpad/layout` | `geometry_msgs/PoseStamped` | Latched skidpad layout pose in `map` (origin on the timing line, yaw along the circle centers), from `skidpad_planner` once its fit is steady; the mission manager counts laps in it |
| `/lhr/skidpad/status` | `std_msgs/String` | JSON: planner phase or route segment, fit support and RMS, laps, progress, CTE, refits, fault, and in `waiting` why there is no layout yet, with the direction to move the car |
| `/lhr/skidpad/layout_markers` | `visualization_msgs/MarkerArray` | Latched fitted lane centerline circles, for Foxglove |
| `/lhr/debug/curvature` | `std_msgs/Float32` | Debug: estimated path curvature at lookahead |
| `/lhr/debug/v_cmd` | `std_msgs/Float32` | Debug: commanded speed after accel limiting |
| `/lhr/debug/mission_state` | `std_msgs/Float32` | Debug: numeric state for PlotJuggler (0=Off, 1=Ready, 2=Driving, 3=Finished, 4=Emergency) |
| `/lhr/imu/data` | `sensor_msgs/Imu` | Gazebo physics IMU, FMU IMU, or the synthetic IMU from `inertial_sim`. Its `frame_id` tells the EKF [which axes it has](src/lhr_state_estimation/README.md#the-axes-of-the-imu) |
| `/lhr/lidar/points` | `sensor_msgs/PointCloud2` | LiDAR point cloud: Gazebo's GPU LiDAR, or `lhr_lidar_sim` in the kinematic stack with `lidar:=true` or `perception:=lidar` |
| `/lhr/perception/debug` | `visualization_msgs/MarkerArray` | LiDAR perception debug visualization |
| `/lhr/lidar/sensor` | `visualization_msgs/MarkerArray` | Latched Mid-360 marker, from `lhr_lidar_sim` |
| `/lhr/scene/clutter` | `visualization_msgs/MarkerArray` | Latched trackside clutter boxes the caster hits, from `lhr_lidar_sim` with `clutter_profile:=trackside` |
| `/lhr/vehicle/body` | `visualization_msgs/MarkerArray` | Latched car body for viewers, from `vehicle_viz` (kinematic stack, and Gazebo `foxglove:=true` on its own plant) |
| `/lhr/vehicle/joint_states` | `sensor_msgs/JointState` | FMU body heave, roll and pitch, front steer, wheel spin and spring travel at every accepted step, at true scale; travel only when the artifact has spring lengths. See [body and wheel motion](src/lhr_sim_fmu/README.md#body-and-wheel-motion) |
| `/lhr/vehicle/scene` | `foxglove_msgs/SceneUpdate` | Latched CAD parts (body, uprights, wheels, suspension links; the driver with `show_driver:=true`) with their meshes embedded, one `orion_*` TF frame each, from `vehicle_scene` (every `plant:=fmu` run, so the gate and fault bags hold it). See [moving parts](src/lhr_vehicle_viz/README.md#moving-parts-in-foxglove) |
| `/lhr/sim/body_pose` | `nav_msgs/Odometry` | FMU truth pose carried by the body's roll, pitch and heave, at every accepted step. Gazebo's sensor rig and the Mid-360 caster ride it. See [body pose](src/lhr_sim_fmu/README.md#body-pose-for-the-sensors) |
| `/lhr/sim/provenance` | `std_msgs/String` | Latched BobSim/vehicle identity; FMU mode also records the artifact manifest |
| `/lhr/sim/fmu_step_timing` | `std_msgs/String` | Accepted FMU call duration, simulation interval and speed |
| `/lhr/sim/fmu_pose_lag` | `std_msgs/String` | Observed Gazebo sensor pose age and match status, one record per rendered frame; the gate records and scores it |
| `/lhr/sim/stuck_tilt` | `std_msgs/String` | Latched count of body tilts the FMU held with the car stopped, and the worst one; the gate records and scores it. See [stuck tilt](src/lhr_sim_fmu/README.md#stuck-tilt) |
| `/lhr/sim/fault` | `std_msgs/String` | Latched fault start and end events (`<edge> <kind> <expect>`) from `fault_injector` (Gazebo, `fault:=<kind>`) |
| `/lhr/sensor/zed2i/{left,right}/image_rect` | `sensor_msgs/Image` | ZED 2i rectified images, best-effort (Gazebo, `enable_stereo_camera:=true`) |
| `/lhr/sensor/zed2i/{left,right}/camera_info` | `sensor_msgs/CameraInfo` | Their calibration, under the same conditions |
| `/lhr/perception/cone_colors/debug_image` | `sensor_msgs/Image` | Color-region labels on the left ZED image (`enable_camera_color_classifier:=true`) |
| `<image topic>/compressed` | `sensor_msgs/CompressedImage` | JPEG copy of each of the three images above when `foxglove:=true` too (Gazebo), for the master Foxglove layout; compressed only while subscribed. See [compressed images](src/lhr_gazebo/README.md#compressed-images-for-foxglove) |
| `/lhr/perception/cones_fused` | `visualization_msgs/MarkerArray` | Camera-colored LiDAR inspection map (`enable_camera_lidar_fusion:=true`), reliable/transient-local; visualization of remembered physical colors |
| `/lhr/perception/cones_classified` | `visualization_msgs/MarkerArray` | Camera-priority side labels with LiDAR fallback; same QoS and enablement as the inspection map; planner input in Gazebo fusion mode |
| `/clock` | `rosgraph_msgs/Clock` | Sim time, from the kinematic stack's plant or bridged from Gazebo. See [Simulation clock](#simulation-clock) |

## TF tree

```mermaid
flowchart LR
    map["map<br>(world/track frame)"] --> base["base_link<br>(vehicle, rear-axle center)"]
    base --> lidar["lidar<br>(Mid-360 mount, kinematic stack with lidar)"]
```

`map -> base_link` is broadcast by the kinematic stack's plant
(`sim_kinematic`, `sim_bobsim` under `plant:=bobsim`, or `sim_fmu` under
`plant:=fmu`). The default Gazebo plant instead uses `OdometryPublisher`,
bridged from `/model/fsae_vehicle/tf` to `/tf`; Gazebo FMU mode uses FMU truth.
Under `estimator:=ekf`, `ekf_node` broadcasts it from the estimate and the
simulator's copy is remapped to `/tf_truth`, so tf never holds two
disagreeing poses for one frame.

`base_link -> lidar` exists only in the kinematic stack, broadcast by
`lhr_lidar_sim` from its own mount pose when `lidar:=true` or
`perception:=lidar`. It goes on `/tf` every frame, not `/tf_static`, on
purpose: the mount is a live parameter (the mount study moves it from
Foxglove's parameter panel), and a static broadcaster would keep
republishing the first pose. It has to exist: a `PointCloud2` stamped in
the `lidar` frame cannot be placed by Foxglove or any tf2 consumer
without it, and the cloud silently fails to draw rather than erroring.
Gazebo publishes no such transform; its detector takes the mount from
`autonomy.yml` (`lidar_sensor_transform_source:=vehicle_config`).

With `enable_stereo_camera:=true`, Gazebo adds static transforms from
`base_link` to `zed2i_link` and on to each camera's frame and optical frame.

## Parameters

The C++ nodes read their parameters only at the start. They refuse a change by
`ros2 param set` and say why. Restart the node with the new value
([why](src/lhr_cpp/README.md#fixed-parameters)).

### lhr_trackgen (publish_cones)

| Param | Default | Description |
|-------|---------|-------------|
| `seed` | `1` | Random seed for track generation |
| `frame_id` | `"map"` | TF frame |
| `track_style` | `"autocross"` | Generator or fixed layout: the seven `extreme_*` styles listed above, `rules_autocross`, `amz_fsg`, `amz_fsi`, `autocross` (Catmull-Rom spline), `simple` (original oval), `oval` (dedicated oval generator), `skidpad` (fixed rules geometry with orange lanes and gates), or `acceleration` (fixed rules layout: 75 m start to finish, 4.9 m clear between cone bases, large orange cones flanking both lines, a 75 m small-orange exit lane; only `cone_spacing_m` applies) |
| `num_waypoints` | `10` | Number of waypoints around the loop (autocross only) |
| `radius_m` | `25.0` | Base radius of the track (autocross only) |
| `jitter_m` | `10.0` | Radial jitter per waypoint (autocross only) |
| `width_m` | `3.5` | Track width in meters |
| `cone_spacing_m` | `2.0` | Distance between cones along the track (autocross only) |
| `start_finish_cones` | `false` | Add four large orange cones around the first centerline pair (namespace `start_finish`); ignored on `acceleration` and `skidpad`, which have their own gates |

The `skidpad` layout is the D.10.1 and DD.4.3 figure eight; its frame,
cone placement and lap count are in
[lhr_trackgen](src/lhr_trackgen/README.md#skidpad). Under Gazebo,
`track_style:=skidpad` runs the skidpad mission with the
[skidpad planner](src/lhr_skidpad_planner/README.md) in place
of `track_builder`; the kinematic `mvs_demo.launch.py` has no skidpad planner
and refuses `track_style:=skidpad` and `mission:=skidpad`.

Cone IDs: left cones use IDs `0..N-1`, right cones use IDs `10000..10000+N-1`. IDs identify markers but do not determine pairing.

### lhr_sensor_sim (sensor_sim)

| Param | Default | Description |
|-------|---------|-------------|
| `fov_deg` | `200.0` | Total field of view (degrees) |
| `max_range_m` | `20.0` | Max detection range (m) |
| `min_range_m` | `0.5` | Min detection range (m) |
| `detection_hz` | `10.0` | Rate at which it looks for new cones (Hz). It publishes only when it sees one |
| `noise_std_m` | `0.0` | Gaussian position noise std-dev (0 = off) |
| `false_negative_rate` | `0.0` | Probability of missing a visible cone (0 = off) |
| `seed` | `1` | Seeds this node's own random stream (see the package README) |

### lhr_sensor_sim (inertial_sim)

Synthesizes the IMU and wheel-speed sensors by degrading ground-truth
odometry — the same trick `sensor_sim` plays on cones. Speed and yaw rate
are differentiated from the truth *pose*, not read from its twist, because
the kinematic sim reports twist in the world frame and Gazebo reports it in
the body frame.

| Param | Default | Description |
|-------|---------|-------------|
| `truth_topic` | `/lhr/vehicle/odom_truth` | Ground-truth odometry input |
| `wheel_topic` | `/lhr/sensor/wheel_speeds` | Wheel-speed output |
| `imu_topic` | `/lhr/imu/data` | IMU output |
| `publish_imu` | `true` | Off in Gazebo, which bridges a physics IMU |
| `wheel_names` | `['fl', 'fr', 'rl', 'rr']` | Joint names on the wheel message |
| `wheel_radius` / `track` | from `vehicle.yml` | Rolling radius and track width (m) |
| `gyro_noise_std` | `0.01` | Gyro noise std-dev (rad/s) |
| `gyro_bias` | `0.0` | Gyro bias (rad/s) — the main driver of heading drift |
| `accel_noise_std` | `0.1` | Accelerometer noise std-dev (m/s²) |
| `accel_bias` | `0.0` | Accelerometer bias (m/s²) |
| `wheel_speed_noise_std` | `0.05` | Wheel-speed noise std-dev (rad/s) |
| `wheel_scale_error` | `1.0` | Rolling-radius scale error (1.0 = exact) |
| `seed` | `0` | RNG seed |

### lhr_state_estimation (ekf_node)

The EKF over `[x, y, yaw, v, yaw_rate]`. Full parameter table, tuning notes
and the measured drift figures are in
[its README](src/lhr_state_estimation/README.md).

### lhr_track_builder (track_builder)

| Param | Default | Description |
|-------|---------|-------------|
| `frame_id` | `"map"` | TF frame |
| `publish_hz` | `5.0` | Publishing rate (Hz) |
| `max_points` | `200` | Cap on published centerline points, applied after chaining all candidates (and, with `boundary` pairing and a sector chainer, after splitting long steps) |
| `pairing_strategy` | `"boundary"` | Pairing strategy: `nearest` (classified nearest-neighbor), `classified` (one-to-one width-gated), or `boundary` (color-aware Delaunay triangulation); `boundary_graph` selects the harness local corridor |
| `chaining_alg` | `"constrained_greedy"` | Midpoint ordering algorithm: `greedy`, `constrained_greedy`, or `fixed_width_beam_search` |
| `min_step_m` | `0.3` | Constrained greedy and beam search: minimum midpoint separation (m) |
| `max_step_m` | `4.0` | Constrained greedy and beam search: maximum step distance (m); with `boundary` pairing, a gap up to twice this is bridged when no step qualifies ([sparse and wide gates](src/lhr_track_builder/README.md#sparse-and-wide-gates)) |
| `max_turn_deg` | `70.0` | Constrained greedy and beam search: sector half-angle from the current heading (degrees) |
| `distance_weight` | `1.0` | Constrained greedy and beam search: normalized distance cost weight |
| `heading_weight` | `1.0` | Constrained greedy and beam search: squared normalized heading-error cost weight |
| `beam_width` | `3` | Beam search: positive integer limit on retained partial paths per depth |
| `beam_depth` | `10` | Beam search: positive integer limit on added points (returns at most depth + 1 midpoints) |
| `track_width` | `3.5` | Expected track width for classified and boundary pairing (m) |
| `track_width_tolerance` | `1.0` | Tolerance around track width for classified and boundary pairing (m); `boundary` also keeps pairs up to two tolerances wide as a chain fallback |
| `planning_horizon_m` | `30.0` | `boundary_graph` only: maximum corridor length (m) |
| `max_path_gap_m` | `4.0` | `boundary_graph` only: maximum gap between corridor midpoints (m) |
| `max_path_turn_deg` | `60.0` | `boundary_graph` only: maximum turn between corridor steps (degrees) |
| `boundary_use_color` | `true` | Boundary pairing: reject known same-color edges; set false for the original geometry-only width filter (the sparse-gate chain rules still apply, with every pair treated as uncolored) |
| `cone_topic` | `"/lhr/sensor/cones_detected"` | Topic to subscribe for cone data |

Cone pairing strategies:
- **nearest**: Pairs each left cone with its nearest unpaired right cone.
- **classified**: Computes a minimum-cost one-to-one left/right assignment within the track-width band, leaving unmatched cones unused. Available on the standalone track builder; the demo launchers retain geometry planning for uncertain LiDAR sides.
- **boundary** (default): Delaunay-triangulates all cone positions independently of color. It rejects blue-blue and yellow-yellow edges, then retains blue-yellow edges and edges involving unknown colors when they are approximately `track_width` (3.5 m +/- `track_width_tolerance`) apart.

Set `boundary_use_color:=false` with `pairing_strategy:=boundary` to use the
original geometry-only Delaunay edge filter, ignoring color labels entirely.
Unclassified cones (`cones` namespace) trigger a warning throttled to five
seconds. Boundary pairing uses geometry for these cones in either mode;
Nearest and classified pairing ignore them; the warning suggests switching to boundary.

All three chaining algorithms are implemented. With odometry,
chaining starts at the midpoint nearest the vehicle; with `boundary` pairing,
at the nearest one within `2 * max_step_m` whose cone pair the vehicle faces
([sparse and wide gates](src/lhr_track_builder/README.md#sparse-and-wide-gates)).
Without odometry, it starts at midpoint zero. Greedy reverses the result to match vehicle heading when
needed. Constrained greedy instead initializes a forward sector from vehicle
yaw (or a separated nearest neighbor without odometry), then moves and rotates
it along the accepted path. It chooses the lowest normalized distance and
squared heading-error cost and stops when no valid candidate remains.
Fixed-width beam search uses the same sector and step score, accumulating costs
over each partial path and keeping the best `beam_width` extensions globally
at each depth. It returns the best prefix after `beam_depth` expansions or when
no retained path can advance. Dead ends drop out when another path can advance;
cost comparisons are always between equal-depth paths. The default depth
returns at most 11 midpoints, and beam search does not reverse the result.
See [Track Builder](src/lhr_track_builder/README.md#chaining) for parameter
validation, tuning, and a startup example.

### lhr_sim_kinematic (sim_node)

| Param | Default | Description |
|-------|---------|-------------|
| `wheelbase` | from `vehicle.yml` | Wheelbase in meters (default: `lhr_vehicle`) |
| `update_hz` | `50.0` | Simulation step rate (Hz) |
| `max_steer` | from `autonomy.yml` | Max steering angle (rad) (default: `lhr_vehicle`) |
| `max_speed` | from `autonomy.yml` | Max speed (m/s) (default: `lhr_vehicle`) |
| `frame_id` | `"map"` | Parent TF frame |
| `child_frame_id` | `"base_link"` | Child TF frame |
| `init_x` | `0.0` | Initial X position (m) |
| `init_y` | `0.0` | Initial Y position (m) |
| `init_yaw` | `0.0` | Initial heading (rad) |
| `publish_clock` | `false` | Publish `/clock` from the fixed step, making this node the sim clock source |

### lhr_mission_manager (mission_manager)

Implements the FSAE driverless state machine (DO.1.1). Controls when the vehicle is allowed to drive.
Both demo launches run it as `mission_manager_cpp`.

| Param | Default | Description |
|-------|---------|-------------|
| `mission` | `"autocross"` | Selected mission: `inspection`, `manual`, `ebs_test`, `acceleration`, `skidpad`, `autocross`, `teleop`. Any other name stops the node at startup |
| `auto_go` | `false` | Start after `ready_hold_sec` with no go. Only for simulation: both demo launches set it to `true` ([why](src/lhr_mission_manager/README.md#go)) |
| `ready_hold_sec` | `5.0` | Seconds in Ready before a go or `auto_go` counts |
| `status_hz` | `10.0` | Status publish rate (Hz) |
| `require_safety_heartbeat` | `false` | Wait for a steady `/lhr/safety/heartbeat` before Ready, and end Ready and Driving when it stops for more than 0.25 s (Gazebo sets it with `safety:=true`) |
| `safety_settle_s` | `2.0` | Seconds the heartbeat must arrive without a gap |
| `require_shutdown_circuit` | `false` | Follow the shutdown circuit and the brake that the car measures ([how](src/lhr_mission_manager/README.md#the-shutdown-circuit-and-the-brake)). Gazebo sets it with `safety:=true plant:=fmu` |
| `autocross_finish_m` | `10.0` | Autocross ends this far ahead of the start pose, after one lap |
| `keep_lapping` | `false` | Never end an autocross run. For fault trials and a viewer |

#### State machine

```mermaid
stateDiagram-v2
    [*] --> OFF
    OFF --> READY: mission selected and centerline path available (and safety settled)
    READY --> DRIVING: go signal or auto_go, after ready_hold_sec
    DRIVING --> FINISHED: mission complete + emergency brake holds the stopped car
    READY --> OFF: safety heartbeat lost
    READY --> EMERGENCY: emergency signal or open shutdown circuit
    DRIVING --> EMERGENCY: emergency signal, open shutdown circuit, safety heartbeat lost, or 30 s standing still
    EMERGENCY --> OFF: reset signal
    FINISHED --> EMERGENCY: emergency signal or open shutdown circuit
    FINISHED --> OFF: reset signal
```

| Transition | Trigger |
|------------|---------|
| Off → Ready | A mission is selected and a centerline path becomes available, for a mission that drives (`manual` and `ebs_test` stay in Off). In `teleop`, a ready operator counts and not a path. `inspection` needs neither. With `require_safety_heartbeat`, the safety heartbeat must also have been steady for `safety_settle_s`, so a sensor that never comes up holds the car in Off rather than tripping it from Ready. With `require_shutdown_circuit`, the shutdown circuit must be closed and the brake must have passed [its check](src/lhr_mission_manager/README.md#the-shutdown-circuit-and-the-brake) |
| Ready → Driving | `ready_hold_sec` in Ready are over, and a go signal arrives or `auto_go` is set. A go before that is ignored |
| Ready → Off | With `require_safety_heartbeat`: no safety heartbeat for more than 0.25 s, or the clock went back. With `require_shutdown_circuit`: the car reports nothing about the circuit or the brake for as long. A go on the same tick is lost |
| Driving → Finished | Mission complete. The controller brakes while `/lhr/mission/complete` is true. After 3 s below 0.5 m/s, `/lhr/mission/hold_brake` asks for the emergency brake. Finished follows after 0.5 s below 0.1 m/s ([the limits](src/lhr_mission_manager/README.md#why-these-limits)) |
| Ready → Emergency | Emergency signal received (straight there, without a tick of Driving). With `require_shutdown_circuit`, also an open shutdown circuit |
| Driving → Emergency | Emergency signal received. With `require_safety_heartbeat`, also a safety heartbeat lost as above, so a dead `safety_node` ends the drive ([why](src/lhr_mission_manager/README.md#lost-safety-heartbeat)). With `require_shutdown_circuit`, also an open shutdown circuit, or no news of it or of the brake for 0.25 s. Also 30 s with no motion, so a path that comes back late does not start the car ([why](src/lhr_mission_manager/README.md#standstill-in-driving)) |
| Finished → Emergency | Emergency signal received. With `require_shutdown_circuit`, also an open shutdown circuit. The emergency brake stays on. A lost safety heartbeat changes nothing here |
| Emergency → Off, Finished → Off | Reset signal received. The run is over. The car stays in Off until a person [selects a mission](src/lhr_mission_manager/README.md#select-a-mission-and-run-again) again |

An emergency that arrives while Off is dropped, and a reset only counts in
Emergency and Finished. That keeps the tail of a cleared trip from stopping the next run;
a supervisor that is still tripped, like `safety_node`, keeps sending the
emergency and trips Ready again.

Mission completion triggers:
- **autocross**: one lap, found from odometry: the car is back at the start pose, 10 m past it, after a full turn and at least 50 m. The cones at the start correct the drift of the pose ([how, and what makes it fail](src/lhr_mission_manager/README.md#autocross))
- **skidpad**: the manager's own count of laps, from odometry in the layout the skidpad planner fitted, reaches 2 right then 2 left; the crossing that ends the fourth lap is the finish line. A reset clears the count and the planner's route together, so the next run starts from the staging spot ([lhr_mission_manager](src/lhr_mission_manager/README.md#skidpad))
- **acceleration**: odometry says the car has gone 75.30 m along the heading it had when it began Driving. The staged nose is 0.30 m behind the start line and the finish is 75 m past it, so that's the moment the nose crosses the finish, whatever the overhang
- **teleop**: none. An emergency or 30 s of standing still ends the run ([teleop](src/lhr_mission_manager/README.md#teleop))
- **inspection**: 24.5 s after the go, so that Finished comes 25 s to 30 s after it ([inspection](src/lhr_mission_manager/README.md#inspection))
- **ebs_test, manual**: none, because they never start ([why](src/lhr_mission_manager/README.md#missions-that-do-not-drive))

The control node (`pursuit_node`) subscribes to `/lhr/mission/status` and `/lhr/mission/complete`. It sends drive commands only while status is `DRIVING` and the mission is not complete; otherwise it commands speed 0. It also commands speed 0 for the [first 3 s of `DRIVING`](src/lhr_control/README.md#the-first-3-s-of-driving), because the rules want a car that stands still then. A stop [holds the last steering angle](src/lhr_control/README.md#steering-while-the-car-stops) until the car stands still in Off. Finished means that the emergency brake holds the car, so the braking after the finish happens in Driving. With no mission manager it drives freely, but only while `wait_for_mission` is false (the node default); both demo launches and `run_control.sh` set it true, so there the car stays stopped until the manager says `DRIVING`.

The control node also commands speed 0 when the last status is [more than 0.6 s old](src/lhr_control/README.md#a-mission-status-that-is-too-old), because the mission manager is then dead or cut off.

#### Sending commands (manual go/emergency/reset)

These commands work for a simulation on your computer. For the car, use a shell on the
car computer and [source `car_env.sh`](src/lhr_jetson/README.md#the-car-network) first.

```bash
# Go signal (when auto_go is false). Send it after 5 s in READY. An earlier go is refused:
ros2 run lhr_mission_manager mission_command go

# Emergency:
ros2 run lhr_mission_manager mission_command emergency

# Reset after an emergency or after the finish:
ros2 run lhr_mission_manager mission_command reset

# Select the mission of the next run, after a reset. In a simulation, only the planner of the
# launched mission runs:
ros2 run lhr_mission_manager mission_command select autocross

# Monitor status:
ros2 topic echo /lhr/mission/status
```

The tool sends until the mission manager acts, and prints the new state. If the command had
no effect in 10 s, it says so and ends with exit code 1. Do not use `ros2 topic pub --once`
for these topics: a recorder or a viewer can get the message in place of the mission manager
([measurements](src/lhr_mission_manager/README.md#commands-from-a-shell)).

### lhr_control (pursuit_node)

Steering uses pure pursuit with **curvature-adaptive lookahead**. On straights the lookahead stays long for stability; on tight curves it shortens to reduce corner-cutting. The formula is:

```
ld = clamp(ld_max - gain * |curvature|, ld_min, ld_max)
```

The gain is sized for the rules' 4.5 m minimum radius, where a 5 m
lookahead becomes 3 m ([why](src/lhr_control/README.md#lookahead-on-the-tightest-turns)).

![Pure pursuit geometry: lookahead circle, goal point, and the resulting steering angle](docs/pure-pursuit.svg)

The goal point is where the centerline crosses the lookahead circle
([between two path points](src/lhr_control/README.md#the-goal-point) if needed). Its
lateral offset in the car frame sets the steering:
`kappa = 2 * y_local / ld^2`, `steer = atan(kappa * L)`, clamped to `max_steer`.

The speed keeps the lateral acceleration at `a_lat_max` or less. The controller
previews its own steering along the path and limits the speed for each place
`s` metres ahead: `v^2 <= a_lat_max / |kappa| + 2 * max_decel * s`
([details](src/lhr_control/README.md#speed-in-corners)). `v` stays between
`v_min` and `v_max`, with acceleration limiting.
On an open path, `v` is also low enough that the car can
[stop at the end of the path](src/lhr_control/README.md#stop-at-the-end-of-an-open-path).
The [measured speed](src/lhr_control/README.md#measured-speed) lowers the command
of a car that follows it late, and a
[steering limit](src/lhr_control/README.md#steering-limit-at-speed) keeps the
lateral acceleration under `1.5 * a_lat_max`.

| Param | Default | Description |
|-------|---------|-------------|
| `lookahead_dist` | `4.0` | Max lookahead distance on straights (m) |
| `lookahead_min` | `2.0` | Min lookahead distance on tight curves (m) |
| `lookahead_curvature_gain` | `9.0` | How aggressively lookahead shortens with curvature (m^2) |
| `max_steer` | from `autonomy.yml` | Max steering angle (rad) (default: `lhr_vehicle`) |
| `wheelbase` | from `vehicle.yml` | Wheelbase for steering calc (m) (default: `lhr_vehicle`) |
| `closed_path` | `true` | Wrap only a complete circuit; Gazebo and MVS LiDAR override to false |
| `path_timeout_sec` | `1.0` | Stop when an open path expires (s) |
| `wait_for_mission` | `false` | Stay stopped until mission status is Driving; both demo launches set it, so the car never moves before the mission manager exists |
| `control_hz` | `20.0` | Control loop rate (Hz) |
| `a_lat_max` | `6.0` | Max lateral acceleration for speed law (m/s^2) |
| `v_min` | `2.0` | Minimum commanded speed (m/s) |
| `v_max` | `12.0` | Maximum commanded speed (m/s) |
| `kappa_eps` | `1e-3` | Epsilon to avoid division by zero in curvature |
| `curvature_window` | `5` | Index offset for 3-point curvature estimation, which sets the lookahead |
| `max_accel` | `2.0` | Max longitudinal acceleration (m/s^2) |
| `max_decel` | `3.0` | Max longitudinal deceleration (m/s^2) |

The Gazebo demo launch overrides some defaults for tuned physics behavior:
- `lookahead_dist=5.0`, `lookahead_min=2.0`, `lookahead_curvature_gain=9.0`
- `a_lat_max=3.0`, `v_min=1.0`, `v_max=5.0`
- `max_accel=1.0`, `max_decel=2.0`

Debug topics: `/lhr/debug/curvature` and `/lhr/debug/v_cmd` (both `std_msgs/Float32`).

### lhr_gazebo

#### joint_cmd_adapter

Converts `AckermannDriveStamped` into 6 individual Gazebo joint commands with proper Ackermann differential steering geometry.

Wheelbase, track width, wheel radius and the steering clamp come from `lhr_vehicle` (`vehicle.yml` and `autonomy.yml`) at startup, the same values the generated `model.sdf` uses, so the adapter and the model cannot disagree.

**Ackermann geometry:** When turning left, the left (inner) wheel steers at a sharper angle than the right (outer) wheel. The adapter computes both angles from the bicycle-model center angle using:
```
R = wheelbase / tan(|steer_center|)
inner = atan(wheelbase / (R - track_width/2))
outer = atan(wheelbase / (R + track_width/2))
```

**Wheel velocity differential:** Each wheel's angular velocity accounts for its distance from the instantaneous center of rotation. Outer wheels travel farther and spin faster than inner wheels in a turn.

**Measured steering:** the model's joint state publisher sends both steering joints' actual angles at 50 Hz (`/lhr/vehicle/steering_joint_states`). The adapter inverts the Ackermann split (tan of the center angle is the harmonic mean of the wheels' tangents) and publishes the one angle the car's steering encoder will report, `/lhr/vehicle/steering_measured`, which `safety_node` checks against the command.

**Command timeout:** Gazebo's joint controllers hold their last target, so a dead controller would otherwise leave the car driving. With no command for `cmd_timeout_s` the adapter sets all four wheel speeds to 0 (steering holds), the way the real car's actuators stop when commands stop. It acts once per dropout and resumes on the next command; a sim clock that jumps backwards counts as a dropout.

**Braking:** the wheel joints follow their speed command with up to 1e6 N·m, so a step to 0 (`pure_pursuit` at the finish, or after a trip) would lock all four wheels and slide the car at about 1 g. The locked front tyres also knock the light steering knuckles off their commanded angle, which `safety_node` reads as `STEER_TRACKING`. A falling speed command therefore ramps down at `autonomy.yml`'s spring-brake deceleration (`brakes.ebs_decel_mps2`, 6 m/s²), whatever caused the stop; speeding up and the controller's own gentler slowing pass straight through. The command timeout above still stops the wheels at once.

**Heartbeat stop:** the adapter stands in for the car's hardware loop when the safety heartbeat stops (#290). Once a `/lhr/safety/heartbeat` has arrived, and while the last `/lhr/mission/status` is `READY` or `DRIVING`, a heartbeat gap longer than `heartbeat_timeout_s` ramps the wheels down at `brakes.ebs_decel_mps2` (6 m/s²) on the adapter's timer. The adapter then ignores the speed command until the mission status is `OFF`. Steering still follows the command. The stop does not act on the safety latch or `EMERGENCY`, which stop the car through `mission_manager` first. See [lhr_gazebo](src/lhr_gazebo/README.md#heartbeat-stop).

| Param | Default | Description |
|-------|---------|-------------|
| `cmd_timeout_s` | `0.3` | Command age (s) after which the wheels stop; `0` disables. Launch argument `adapter_cmd_timeout_s` |
| `heartbeat_timeout_s` | `0.25` | Safety heartbeat gap (s), once armed, after which the wheels ramp down until the mission goes to `OFF`. `0` disables. The node refuses a negative or non-finite value. Launch argument `adapter_heartbeat_timeout_s` |

#### fault_injector

Sim-only, started by `fault:=<kind>` on the Gazebo launch to test `lhr_safety` (#117). See [lhr_gazebo](src/lhr_gazebo/README.md#fault-injection).

| Param | Default | Description |
|-------|---------|-------------|
| `fault` | `""` | Fault kind; launch argument `fault`, empty starts no injector |
| `fault_after_s` | `30.0` | Seconds after the mission first reports `DRIVING` |
| `fault_duration_s` | `0.0` | How long the fault lasts; `0` is until shutdown |
| `fault_min_speed_mps` | `0.0` | Also wait until the plant odometry (`/lhr/sim/plant_odom`, wired by the launch) reads at least this speed; `0` is any speed. NaN, infinite or negative values fail at startup |
| `fault_min_curvature` | `0.0` | Also wait until the plant odometry shows a turn of at least this curvature (1/m); `0` is also on a straight. NaN, infinite or negative values fail at startup |

### lhr_lidar_cone_detector (lidar_cone_detector)

Processes clouds using full scan-time transforms, with height and vehicle
filters in `base_link`. See [perception](src/lhr_perception/README.md). Pipeline: ground removal → range filter → scan-time map registration → bounded cloud stacking → connected-component clustering → cone validation → spatial dedup → [cone map](src/lhr_perception/README.md#cone-map).

A cone enters the map with its second sighting. It leaves the map when beams pass through its place in 10 scans. The map starts again on a mission reset, when another mission is selected and on a jump of the odometry.

Side inference remains opt-in through `lidar_classify_sides:=true`. It uses geometry, not measured cone colour.

| Param | Default | Description |
|-------|---------|-------------|
| `max_range` | `20.0` | Max detection range (m) |
| `min_range` | `0.9` | Min detection range, avoids vehicle self-hits (m) |
| `sensor_transform_source` | `tf` | Scan-time mount TF, or `vehicle_config` for the vehicle YAML mount |
| `height_filter_frame` | `base_link` | Frame for the height cut: `base_link`, or `sensor` with `ground_model` `band` |
| `ground_z_min` | `0.05` | Minimum height above the ground (m) |
| `ground_z_max` | `0.55` | Maximum height above the ground (m) |
| `ground_model` | `plane` | Ground for the height cut: `plane` is fitted to each scan, `band` is the base_link origin. The `ground_fit_*` parameters are in the [perception README](src/lhr_perception/README.md#ground-model) |
| `cluster_radius` | `0.35` | Euclidean clustering radius (m) |
| `min_cluster_points` | `3` | Minimum points for a valid cluster |
| `max_cluster_extent` | `0.5` | Maximum cluster bounding box extent (m) |
| `max_cluster_points` | `500` | Maximum points in a valid cone cluster |
| `dedup_radius` | `0.6` | Merge radius: nearby detections update the existing running average (m) |
| `min_cone_sightings` | `2` | Scans that must see a cone before it enters the map |
| `max_empty_scans` | `10` | Scans that show the place of a cone empty before it leaves the map; 0 turns this rule off |
| `stack_window_sec` | `0.5` | Scan history window (s); 0 disables stacking |
| `stack_max_frames` | `10` | Maximum retained scans |
| `publish_hz` | `10.0` | Output publish rate (Hz) |
| `transform_wait_sec` | `0.5` | Longest wait for a cloud's scan-time transforms before it is dropped (s) |
| `classify_sides` | `true` | Infer track sides; false publishes all cones in the unclassified `cones` namespace |
| `side_vote_max_range` | `7.0` | Maximum range used for side evidence (m) |
| `side_vote_max_forward` | `3.0` | Forward classification corridor (m) |
| `side_vote_max_lateral` | `5.0` | Lateral classification corridor (m) |
| `side_vote_deadband` | `0.5` | Lateral no-vote band around the vehicle axis (m) |
| `side_update_distance` | `1.0` | Travel between independent side updates (m) |
| `side_confirmations` | `2` | Consistent traveled viewpoints to acquire a label; twice this count to reverse |
| `boundary_link_distance` | `3.0` | Direct same-boundary link distance (m) |
| `boundary_gap_distance` | `3.3` | Maximum aligned boundary gap (m) |
| `boundary_gap_angle_deg` | `40.0` | Maximum direction error across a boundary gap (degrees) |

The default LiDAR mode publishes unclassified `cones` (orange). With
`lidar_classify_sides:=true`, it infers track sides from geometry and publishes
`left_cones` (blue) and `right_cones` (yellow), with `cones` (orange) for
unknown sides. LiDAR does not measure cone colour. The side classifier is
experimental. Short links now reject strong opposing component votes; labels
wait for independent travelled viewpoints and can recover with sustained
correction. The earlier live failure locked a sparse initial right-boundary
fragment as left. Regressions cover that mechanism and partial-map replay,
while both launchers retain geometry planning for unknown startup cones. See
[the perception package](src/lhr_perception/README.md) for the pipeline and
its limits.

### lhr_metrics (metrics_node)

| Param | Default | Description |
|-------|---------|-------------|
| `off_track_threshold` | `2.0` | Legacy progress-continuity scale (m); whole-vehicle validity uses truth cone boundaries |
| `start_radius` | `2.0` | Fixed crossing-gate half-width (m) |
| `reference_world` | empty | Generated SDF truth source; MVS otherwise latches complete scene cones, Gazebo selects its actual world |
| `reference_closed` | mission/style dependent in launch | False for acceleration, true for circuits; explicit overrides supported |
| `min_progress_fraction` | `0.98` | Minimum signed reference progress before a crossing |
| `lap_start_speed` | `0.1` | Minimum driving speed to start timing (m/s) |
| `max_odom_gap_sec` | `1.0` | Maximum scored odometry gap (s) |
| `min_lap_time` | `5.0` | Minimum seconds before a lap return is accepted |
| `output_csv` | `"data/metrics.csv"` | Path for CSV output (relative to cwd). Also a launch argument on both demos, so a runner can redirect it |
| `run_id` | `""` | Run identifier; auto-generates timestamp if empty |
| `timeout_sec` | `0.0` | Optional watchdog in sim seconds, ending `hung` if the clock stops that many wall seconds (0 = off); `run_headless.sh` sets 120 s |
| `truth_odom_topic` | `""` | Ground-truth odometry to score `/lhr/vehicle/odom` against; empty leaves the error columns blank |

### Metrics output

The metrics node publishes `/lhr/metrics/lap_complete` (`std_msgs/Bool`) when it accepts a lap. It judges the run and does not end it: the mission manager finds the end of the lap on its own.

Metrics scores distance to fixed truth segments and accepts a lap only after
continuous course progress and a forward crossing of its fixed gate. When
a separate truth odometry topic exists, it alone supplies the scored pose;
estimates only supply estimator-error measurements. Missing
truth, shortcuts, odometry gaps and clock resets cannot produce an accepted
lap. Invalidated runs terminate with `invalid_lap` rather than waiting for
a timeout. See the [scoring contract](src/lhr_metrics/README.md#reference-and-lap-contract).
The mission then stays `DRIVING`, because no lap arrives. The node
publishes its outcome on `/lhr/metrics/outcome`, and the gate and fault
runners end the run from it
([how a run ends](../testing/tools/gate/README.md#how-a-run-ends)).

A run now ends by itself. Metrics finishes on a completed lap, on the
mission reaching `FINISHED` (so missions with no lap, such as
acceleration, still record), on `EMERGENCY`, or on the `timeout_sec`
watchdog. Every ending writes a row, and the metrics process exits 0 only
for `lap` and `mission_finished`. In `mvs_demo.launch.py` the metrics
process exiting tears the whole launch down, so a headless run cannot
hang.

**`ros2 launch` always exits 0.** `LaunchService` returns non-zero only
when launch itself raises, never because a node it managed failed, so the
metrics exit code does not reach the shell. Use
[`scripts/run_headless.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/scripts/run_headless.sh), which reads
`outcome` from the row and exits on that. Anything wiring this into CI
must go through that script, not `ros2 launch` directly. The CI job
`Autonomy (colcon)` drives one lap with it, with the default arguments
([#231](https://github.com/LonghornRacingElectric/lhre/issues/231)).

The CSV records run configuration and outcomes. The following is a subset;
the full schema is in [metrics](src/lhr_metrics/README.md). Fixed reference
identity and scoring settings distinguish rows from historical planner-relative
measurements:

```
run_id, vehicle_sha256, scenario, git_sha,
seed, track_style, num_waypoints, mission, perception, start_finish_cones,
stack_window_sec, min_cluster_points, ground_z_min, start_on_track,
lidar, mount_pitch_rad, elevation_profile, return_profile, fov_deg, max_range_m, noise_std_m, false_negative_rate,
lookahead_dist, a_lat_max, v_min, v_max, max_accel, max_decel,
outcome, duration_s, samples, path_length_m, mean_cte, max_cte,
off_track_count, off_track_dist_m, mean_speed, max_speed, lap_completed,
reference_sha256, reference_source, reference_length_m, lap_progress_m, lap_time_s, lap_invalid_reason
```

`mean_cte` and `off_track_dist_m` are weighted by distance travelled, not
by sample count, so they do not move with the odom publish rate. The
difference is not cosmetic: on one seed 38% of *samples* sit beyond the
off-track threshold while only 2.0% of the *distance* does, because the
car is slowest exactly where it is off line and so reports many samples
while barely moving.

### Is the gate trustworthy?

Repeat runs are close but never identical: each node is its own process
with its own executor, so callback interleaving is the scheduler's call.
Gate on a band, never on equality. Historical planner-relative measurements
over 8 runs at one seed gave the following bands; rebaseline them before
claiming fixed-reference repeatability:

| Metric | Spread | Band |
|--------|--------|------|
| `mean_cte` | 1.03% | 2% |
| `path_length_m` | 0.14% | 1% |
| `max_cte` | 2.46% | 5% |

`max_cte` gets the loose band because it is an extreme-value statistic:
adding runs can only widen its observed spread, so a tight band on it is
a promise that breaks later. Whether `max_cte` is *acceptable* is a
separate, absolute question that belongs in the per-run gate.
`./scripts/check_stability.sh` enforces the table above.

See [lhr_metrics/README.md](src/lhr_metrics/README.md) for what the
provenance fields mean and how to add a column. CSV data accumulates in
`data/metrics.csv` across runs; a file written under an older column set
is moved aside rather than having its fields dropped.

Both Gazebo perception modes and MVS LiDAR mode set `closed_path=false`;
local paths do not wrap at their ends and expire after `path_timeout_sec=1.0`.
Gazebo exposes `path_timeout_sec` as a typed launch argument in both modes.
The three `boundary_graph` path limits do not apply to its current planners. See
[Gazebo](src/lhr_gazebo/README.md#local-path-control) and
[control](src/lhr_control/README.md).

The MVS launcher also accepts `plant:=bobsim` for the optional
[BobSim 3 DOF plant](src/lhr_sim_bobsim/README.md). CI initializes the pinned
BobSim submodule and exercises its acceleration, braking and frame conversion,
in the `Autonomy BobSim tests` job.

Use the [driving study runner](src/lhr_demo/README.md#repeatable-driving-studies)
to compare vehicle plants and perception conditions across seeds and speeds.
Motion distortion and solid trackside clutter are opt-in MVS launch settings.

Estimator error columns (`mean_pos_error`, `max_pos_error`, `mean_yaw_error`)
compare each estimate with truth at the same stamp, exclude the READY hold and
stay blank without a truth topic. Course validity
checks a conservative YAML vehicle envelope against truth boundaries and nominal
cone bases, including a padded translation/yaw sweep between continuous samples.
Rows include `course_sha256`, `footprint_model`, `sweep_step_m`, `cones_hit` and
`cone_hit_ids`; see [metrics](src/lhr_metrics/README.md#footprint-boundaries-and-contacts)
for the contact model and off-track-distance uncertainty.

### lhr_safety (safety_node)

The executable is `safety_node_cpp`, and its node name is `safety_node`.

| Param | Default | Description |
|-------|---------|-------------|
| `rate_hz` | `20.0` | Check, heartbeat and status rate |
| `lidar_topic` | `"/lhr/lidar/points"` | Cloud whose age and returns are checked |
| `monitor_lidar` | `true` | Check the age and the returns of the clouds (the Gazebo launch sets it from `perception`) |
| `monitor_perception` | `true` | Check that the cone map of the planner advances (the Gazebo launch sets it from `perception`) |
| `perception_timeout_s` | `1.0` | Time (s) of arriving clouds with no newer cone map in the planner that counts as stale perception |
| `imu_topic` | `"/lhr/imu/data"` | IMU whose age is checked, and whose gyro the yaw-rate fallback reads |
| `wheel_topic` | `"/lhr/sensor/wheel_speeds"` | Wheel speeds whose age is checked |
| `rear_wheel_names` | `["rl", "rr"]` | The names that a wheel message must have to count as fresh. Give the same names as to `ekf_node` |
| `monitor_imu`, `monitor_wheels` | `true` | Check the EKF's inputs (the Gazebo launch sets both from `estimator`) |
| `lidar_timeout_s` | `0.3` | Time (s) without a fresh cloud, or with only blind clouds, that trips; about three missed frames |
| `odom_timeout_s` | `0.25` | Odometry age (s) that counts as stale |
| `imu_timeout_s` | `0.25` | IMU age (s) that counts as stale; 100 Hz in Gazebo |
| `wheel_timeout_s` | `0.25` | Wheel-speed age (s) that counts as stale; 50 Hz in Gazebo |
| `mission_timeout_s` | `0.5` | Mission-status age (s) that counts as a dead `mission_manager` while the last state was `READY` or `DRIVING`; it publishes at 10 Hz |
| `cmd_timeout_s` | `0.25` | Control command age (s) that counts as stale; the controller publishes at 20 Hz once it has a mission status |
| `path_timeout_s` | `0.6` | Path age (s) that counts as a dead planner; `track_builder` publishes at 5 Hz, `skidpad_planner` at 20 Hz |
| `max_position_std_m` | `0.0` | Largest pose standard deviation (m) before the EKF counts as diverged; 0 is off, the default until GNSS bounds the EKF's covariance |
| `max_speed_factor` | `1.5` | Speed above this multiple of `autonomy.yml`'s top speed counts as diverged |
| `teleop_max_speed_mps` | `1.4` | In the teleop mission: a higher speed command trips, and a measured speed above `max_speed_factor` x this. The Gazebo argument is `teleop_max_speed`, for `teleop_bridge` too |
| `command_publishers` | `1` | How many nodes may publish `/lhr/vehicle/cmd` without a warning. 2 with `teleop_bridge`; not a Gazebo launch argument |
| `geofence_radius_m` | `300.0` | Distance (m) from where the car armed (entered Ready) that trips the geofence. The fence only exists while armed, so a disarm drops it. Holds every legal sim course (see [lhr_safety](src/lhr_safety/README.md)) |
| `steering_measured_topic` | `"/lhr/vehicle/steering_measured"` | Measured steering angle (`sensor_msgs/JointState`, one joint) |
| `steer_lag_s` | `0.1` | How late (s) the steering motor may follow the command. 0 allows no delay ([why](src/lhr_safety/README.md#a-steering-motor-that-is-late)) |
| `steer_angle_tol_rad` | `0.035` | Measured-vs-commanded steering error (rad) that counts, after the actuator's rate limit |
| `steer_angle_window_s` | `0.2` | How long (s) that error must last before it trips |
| `steer_angle_timeout_s` | `0.25` | Measured-angle age (s) that trips, counted from startup until the first one |
| `require_steer_measurement` | `true` | Trip when the measured angle never arrives instead of falling back to the yaw-rate rule; not a Gazebo launch argument |
| `steer_min_speed_mps` | `2.0` | Yaw-rate fallback (`require_steer_measurement` off): speed (m/s) below which it is skipped |
| `steer_yaw_rate_tol` | `0.15` | Yaw-rate fallback: smallest mismatch (rad/s) that counts |
| `steer_rel_tol` | `0.5` | Yaw-rate fallback: mismatch allowed as a fraction of the expected yaw rate |
| `steer_window_s` | `1.0` | Yaw-rate fallback: how long (s) a mismatch must last before it trips |

The Gazebo launch exposes every threshold as `safety_<param>` and starts
the node only with `safety:=true`. `monitor_lidar` follows `perception`,
`monitor_imu` and `monitor_wheels` follow `estimator`, and `rate_hz`, the
topics and `require_steer_measurement` are not launch arguments; the package
README says why. See [lhr_safety](src/lhr_safety/README.md)
for what a trip does.

The MVS launcher also accepts `plant:=fmu` for the optional
[full BobLib vehicle](src/lhr_sim_fmu/README.md). Build its identified artifact
with `make -C simulation fmu`. `fmu_path` selects the artifact and
`fmu_pedal_gain` (0.1) sets the proportional driver gain. The Gazebo launcher
also accepts `plant:=fmu`: the FMU owns motion and Gazebo renders sensors
on a rig that rolls, pitches and heaves with the FMU's body and carries
Orion's CAD body ([the sensor rig](src/lhr_gazebo/README.md#the-sensor-rig)).
`fmu_lockstep:=true` (default in FMU mode) holds Gazebo between accepted
20 ms plant steps. See the [timing setting and Mac measurements](src/lhr_sim_fmu/README.md#gazebo-timing-report).
Startup waits for the world's clock and FMU readiness for at most
`fmu_startup_timeout_sec` (60 wall seconds); subsequent FMU steps have a
separate `fmu_step_timeout_sec` (30 wall seconds). Pose and steady-state
world-control responses use `fmu_pose_timeout_sec` (5 wall seconds).
The launch default stays the Gazebo plant; the gate and fault runners select
`plant:=fmu` through the gate stack
([what a gated run needs](../testing/tools/gate/README.md#what-a-gated-run-needs)).
