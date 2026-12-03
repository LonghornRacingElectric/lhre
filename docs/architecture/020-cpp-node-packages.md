# ADR-020: On-car autonomy nodes are C++ cores in component shells, one package per node

- **Status:** Accepted
- **Date:** 2026-12

## Context

Every node on Orion's autonomy stack is Python on rclpy. On the Jetson AGX
Orin that costs too much: `lidar_cone_detector` uses about 107 ms of one core
per 10 Hz Mid-360 scan
([#351](https://github.com/LonghornRacingElectric/lhre/issues/351)), and
`camera_lidar_fusion` used 1.7 cores in the 11/29 Gazebo campaign
([#363](https://github.com/LonghornRacingElectric/lhre/issues/363)). rclpy
also copies every message into Python, and a Python node can't share a
process with the C++ Livox and ZED drivers, so zero-copy hand-off of clouds
and images is out of reach. A throwaway C++ port of the detector's core
matched the Python core on all 747 recorded scans at 0.27 ms per scan on the
Orin.

The VMS meeting approved porting every on-car node on 12/2 (milestone
[C++ Shell and Core](https://github.com/LonghornRacingElectric/lhre/milestone/5)).
This records the shape of that code and how it is packaged.

## Decision

- **Shell and core.** Each on-car node is a plain C++ core that holds the
  logic, an rclcpp component shell that does topics, parameters, timers and
  TF, and a pybind11 binding of the core for Python tests and tools. A core
  is a CMake target that doesn't link ROS, so a ROS header in a core fails to
  compile. Shells are registered with `rclcpp_components`, so launch can load
  them into any container.
- **One package per node.** `lhr_safety`, `lhr_state_estimation`,
  `lhr_control`, `lhr_mission_manager` and `lhr_track_builder` (track builder)
  keep their names and build with `ament_cmake`, their Python installed
  through `ament_cmake_python` until it is removed. New packages:
  `lhr_lidar_cone_detector`, `lhr_camera_lidar_fusion`,
  `lhr_camera_color_classifier`, `lhr_perception_common` (code the perception
  nodes share), `lhr_skidpad_planner` and `lhr_vehicle_interface`.
  `lhr_perception` holds the Python perception nodes until they are removed.
  Compiler flags and the core, shell and binding helpers live in one shared
  CMake package that every node package uses.
- **Toolchain.** ROS 2 Jazzy's own: Ubuntu 24.04's GCC 13.3, C++20 without
  modules or coroutines, Eigen 3.4 and pybind11 2.11 from apt, strict
  warnings as errors. Checked 12/3 on jet-sone and the x86 dev image: the
  Jazzy, Eigen and pybind11 headers build clean under those flags.
- **Formatting and static analysis.** Autonomy C++ uses ROS 2's style, the
  config `ament_clang_format` ships, unchanged. It is checked by clang-format
  and clang-tidy 18 from Ubuntu 24.04's apt, run as `ament_clang_format` and
  `ament_clang_tidy` tests in `colcon test`, so a check fails the same way
  locally and in CI. The repo-wide `tools/format` skips `autonomy/`, so one
  formatter judges these files. This replaces
  [ADR-009](009-autonomy-outside-bazel.md)'s expectation that the repo
  `.clang-format` and `//tools/format:check` would cover autonomy C++; the
  rest of ADR-009 stands.
- **Bindings take arrays through the buffer protocol** (`py::buffer`), not
  pybind11's NumPy or Eigen headers. The Docker images run NumPy 2 while
  native installs and CI run NumPy 1.26, and apt's pybind11 2.11 crashes when
  its NumPy support meets NumPy 2 (reproduced 12/3). The buffer protocol works
  with both.
- **Threading.** Each component runs on its own single-threaded executor
  (`component_container_isolated`). Reentrant callback groups, the
  multi-threaded executor and experimental executors need a reason in the PR.
  A core that needs threads owns them explicitly and its tests run under
  ThreadSanitizer.
- **Port rule.** A port is straight: its outputs match the Python node's on
  recorded inputs and the gate, within tolerances the port states. Changes
  that keep outputs the same belong in the port; changes that alter them get
  their own issue and land after. Python stays the default behind a per-node
  launch switch until the port passes, then the default flips, and the Python
  nodes are removed at the end
  ([#382](https://github.com/LonghornRacingElectric/lhre/issues/382)).

## Alternatives considered

- **Keep Python and optimize it.** Still a copy into Python on every message
  and no way to share a process with the drivers, so zero-copy stays out of
  reach.
- **Rust cores or nodes.** Discussed 12/2. The ROS 2 Rust client libraries
  aren't at 1.0, still copy messages, and the TensorRT bindings are immature.
  In the detector bake-off Rust was as quick to write as C++ and slightly
  slower on the Orin (0.31 against 0.27 ms per scan).
- **One package per lane**, with every node of a lane in one package. Four
  fewer packages and shared perception code stays private, but nodes in one
  package can include each other's internals unnoticed, carry each other's
  dependencies (the detector would need the camera libraries) and break each
  other's builds.
- **A ROS package and a ROS-free core package per lane.** The strongest
  boundary, and the cores build without ROS, but every change touches two
  packages and nothing outside ROS uses the cores. Splitting a node package
  that way later is mechanical.
- **The repo's Google style through `tools/format`.** Already enforced, but
  only with the clang-format version Bazel pins, which autonomy contributors
  working in colcon don't run, so a format failure would show up only in CI.
  Google's 80 columns also wrap rclcpp's long type names constantly.

## Consequences

- Eleven packages hold the on-car nodes, each with its own README and tests,
  plus the shared CMake package. A package's dependencies are its node's
  only, so a LiDAR-only build leaves out the camera stack.
- The five single-node packages build with CMake from now on. Each Python
  executable is a launcher in `scripts/` installed by `CMakeLists.txt`
  instead of a `setup.py` entry point, the whole `test/` folder still runs
  through pytest, and with `--symlink-install` a Python edit needs no
  rebuild.
- Until a node's port passes, its Python and C++ versions are both built and
  tested in CI, and the launch switch picks one.
- Zero-copy comes from putting the shells in the same container as the
  drivers at launch
  ([#381](https://github.com/LonghornRacingElectric/lhre/issues/381)); the
  package layout doesn't decide it.
