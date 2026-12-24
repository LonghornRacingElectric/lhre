# Writing a C++ node

How every node of the on-car stack is made. The nine nodes that were Python
came out this way in the
[C++ Shell and Core](https://github.com/LonghornRacingElectric/lhre/milestone/5)
milestone, and
[#382](https://github.com/LonghornRacingElectric/lhre/issues/382) removed the
Python versions. The decisions behind it
are in [ADR-020](../../../docs/architecture/020-cpp-node-packages.md); the
worked example is [`lhr_cpp_example`](../../ros2/src/lhr_cpp_example/README.md)
and the helpers are in [`lhr_cpp`](../../ros2/src/lhr_cpp/README.md).

## The rules

- **A change says what it does to the outputs.** A change that keeps the
  outputs the same (preallocated buffers, better data structures, avoiding
  copies) shows it with [parity](../../ros2/src/lhr_cpp/README.md#parity-harness)
  on recorded inputs, within tolerances you state. A change that alters them
  is its own PR, which passes the gate and says what moved.
- **Names are an interface.** Launch files, parameter files and recordings
  depend on the node name, topics, QoS and parameter names, types and defaults.
  Change them on purpose, together with everything that uses them.

## Where the code goes

| Node | Package |
| --- | --- |
| `safety_node`, `ekf_node`, `pursuit_node`, `mission_manager`, `track_builder` | `lhr_safety`, `lhr_state_estimation`, `lhr_control`, `lhr_mission_manager`, `lhr_track_builder` |
| `lidar_cone_detector`, `camera_lidar_fusion`, `camera_color_classifier`, `skidpad_planner` | `lhr_<node>` |
| A new node | A new package, copied from `lhr_cpp_example`, or the package of its lane |
| Code the perception nodes share | `lhr_perception_common` |

## Steps

1. **Core.** Header in `include/<package>/`, source in `src/`, one
   `lhr_add_core` call. A config struct holds the parameters with their
   defaults. The core takes plain C++ types and `std::span` views, never
   ROS messages; `lhr_add_core` refuses ROS anyway. No mutable global or
   `static` state: two nodes in one container share it, and a multi-threaded
   container runs them at once. clang-tidy refuses mutable globals; a
   `static` inside a function is yours to avoid.
2. **Core tests.** Write gtests with
   `lhr_add_gtest`, edges included: limits, empty input, faults, units.
   Linking only the core makes them `core` tests, which CI also runs under
   ThreadSanitizer; a core that starts threads needs tests that exercise them.
3. **Shell.** One `lhr_add_shell` call: `PLUGIN <package>::<Name>`,
   `EXECUTABLE <node name>_cpp`. Declare each parameter from the core
   struct's default, take messages as `ConstSharedPtr`, convert, call the
   core, publish. A default that is a number of the car comes from
   [`lhr_vehicle::load_vehicle()`](../../ros2/src/lhr_vehicle/README.md#c):
   the shell calls it and puts the number in the core's config struct; the core
   never reads files. Validate a message before reading it the way the example's
   `cloud_to_xyz` does: ROS's point-cloud iterators check nothing. No logic
   beyond that. No threads, callback groups or multi-threaded executor in the
   shell, so its callbacks run one at a time in any container; that's why
   TSan can skip it. `lhr_add_shell`'s `<target>_threads` test fails if any
   turn up ([why](../../ros2/src/lhr_cpp/README.md#sanitizers)). Work that
   needs a thread goes in the core.
4. **Shell tests.** Parameter names, defaults and overrides, message
   decoding, and what the node publishes, as in `test_range_count_shell.cpp`.
   Construct the node in the test process; don't start another process or wait
   on discovery.
5. **Binding.** One `lhr_add_binding(<package>_core ...)` call. Arrays come
   in through `py::buffer` with the format, shape and row-major checks from the
   example's `binding.cpp`, never pybind11's NumPy or Eigen headers. Offline
   tools and Python tests use the core through it, so that no logic is written
   twice.
6. **Parity.** Write the adapter (`<package>/parity.py`, like the example's): it
   decodes each input message and feeds the core, with a `tick` if
   the node has a timer. Add a test that writes a small bag and compares the
   outputs with a [golden file](../../ros2/src/lhr_cpp/README.md#golden-files),
   as `test_parity_example.py` does. For a change that must not move the
   outputs, run `ros2 run lhr_cpp parity` on real recordings: the 10/4 Mid-360
   bags for LiDAR nodes, and gate runs' bags with `--sim-time` for the rest.
   Record with the build before the change and compare the build after it.
   Floats match exactly unless a tolerances file loosens a field. Keep that
   file in the package, explain each tolerance in the README, and put the
   harness's summary for the real recordings in the PR
   ([how](../../ros2/src/lhr_cpp/README.md#parity-harness)).
7. **Launch.** Start the node in `gazebo_demo.launch.py` (both perception
   branches) and `mvs_demo.launch.py`, wherever its part of the stack runs. The
   launch tests start the component on the parameters that the launch file
   gives it, with
   [`lhr_cpp.component`](../../ros2/src/lhr_cpp/README.md#component-starter).
8. **Gate and timing.** The default gate passes. Then measure the node on
   jet-sone at stock clocks (`jetperf status` says `stock`):
   - `ros2 run lhr_cpp timing core` with the parity adapter: per-call cost of
     the core.
   - `ros2 run lhr_cpp timing node` with the executable: CPU per input, and
     whether it answered every input.
   For a change, give the report of the build before it as `--baseline`, and
   put both summaries in the PR. A build that's slower anywhere is a
   finding to explain, not to ship
   ([how](../../ros2/src/lhr_cpp/README.md#timing-harness)).
9. **README.** The package README describes the node, its topics and
   parameters, the tolerances, and how to rerun parity and timing.

## Before you push

- `colcon build --symlink-install` and `colcon test` for your package. C++
  changes need a rebuild; Python edits don't.
- `colcon test` runs clang-format and clang-tidy on your C++, with the
  configs in `autonomy/ros2/` (ROS 2 style). `ament_clang_format --reformat
  --config .clang-format src/<package>` from `ros2/` fixes formatting, and
  editors format the same way on save. Fix a clang-tidy finding; a
  `// NOLINT(check-name): reason` on one line needs the reason.
- `scripts/sanitize.sh address,undefined` and `scripts/sanitize.sh thread`
  rebuild your package under the sanitizers and rerun its gtests, as CI
  does. A sanitizer report is a real bug until shown otherwise.
- A new test file in `test/` runs without a CMake change. A new Python
  executable in a CMake package is a launcher in `scripts/` plus an
  `install(PROGRAMS ...)` line.
