# Porting a node to C++

How every port in the
[C++ Shell and Core](https://github.com/LonghornRacingElectric/lhre/milestone/5)
milestone is done, so all nine come out the same way. The decisions behind it
are in [ADR-020](../../../docs/architecture/020-cpp-node-packages.md); the
worked example is [`lhr_cpp_example`](../../ros2/src/lhr_cpp_example/README.md)
and the helpers are in [`lhr_cpp`](../../ros2/src/lhr_cpp/README.md).

## The rules

- **Straight port.** The C++ node's outputs match the Python node's on
  recorded inputs and the gate, within tolerances you state. Changes that keep
  outputs the same belong in the port: Eigen, preallocated buffers, better data
  structures, avoiding copies. Changes that alter outputs get their own issue,
  linked from the port issue, and land after it. If the Python design isn't
  worth porting as it is, make the case on the issue before you start; Gray
  decides.
- **Bench Prep keeps moving.** While your port is open, a behavior change to
  your node goes into the port, or lands in Python and parity makes the C++
  catch up.
- **Same names.** The shell keeps the Python node's node name, topics, QoS and
  parameter names, types and defaults. Launch files and parameter files then
  work unchanged, and the launch switch only swaps the executable.

## Where the code goes

| Node | Package |
| --- | --- |
| `safety_node`, `ekf_node`, `pursuit_node`, `mission_manager`, `track_builder` | Its existing package (`lhr_safety`, `lhr_state_estimation`, `lhr_control`, `lhr_mission_manager`, `lhr_track_builder`), already CMake |
| `lidar_cone_detector`, `camera_lidar_fusion`, `camera_color_classifier`, `skidpad_planner` | A new package named `lhr_<node>`, copied from `lhr_cpp_example`. The Python node stays where it is until it is removed |
| Code the perception nodes share | `lhr_perception_common` |

## Steps

1. **Core.** Header in `include/<package>/`, source in `src/`, one
   `lhr_add_core` call. A config struct holds the parameters with the Python
   node's defaults. The core takes plain C++ types and `std::span` views, never
   ROS messages; `lhr_add_core` refuses ROS anyway. No mutable global or
   `static` state: two nodes in one container share it, and a multi-threaded
   container runs them at once. clang-tidy refuses mutable globals; a
   `static` inside a function is yours to avoid.
2. **Core tests.** Port the cases of the node's Python tests to gtest with
   `lhr_add_gtest`, edges included: limits, empty input, faults, units.
   Linking only the core makes them `core` tests, which CI also runs under
   ThreadSanitizer; a core that starts threads needs tests that exercise them.
3. **Shell.** One `lhr_add_shell` call: `PLUGIN <package>::<Name>`,
   `EXECUTABLE <python executable>_cpp`. Declare each parameter from the core
   struct's default, take messages as `ConstSharedPtr`, convert, call the
   core, publish. Where the Python node takes a default from
   `lhr_vehicle.load_vehicle()`, the shell calls
   [`lhr_vehicle::load_vehicle()`](../../ros2/src/lhr_vehicle/README.md#c)
   and puts the number in the core's config struct; the core never reads
   files. Validate a message before reading it the way the example's
   `cloud_to_xyz` does: ROS's point-cloud iterators check nothing. No logic
   beyond that. No threads, callback groups or multi-threaded executor in the
   shell, so its callbacks run one at a time in any container; that's why
   TSan can skip it. `lhr_add_shell`'s `<target>_threads` test fails if any
   turn up ([why](../../ros2/src/lhr_cpp/README.md#sanitizers)). Work that
   needs a thread goes in the core.
4. **Shell tests.** Parameter names, defaults and overrides, and message
   decoding, as in `test_range_count_shell.cpp`. Construct the node and call
   functions directly; don't spin an executor or wait on discovery.
5. **Binding.** One `lhr_add_binding(<package>_core ...)` call. Arrays come
   in through `py::buffer` with the format, shape and row-major checks from the
   example's `binding.cpp`, never pybind11's NumPy or Eigen headers.
6. **Parity.** Two parts, both in the example.
   - Parametrize the node's Python tests over the Python core and the C++
     core through the binding, as `test_range_count_both.py` does, so the C++
     passes the same cases. A node with several test files can instead rerun
     them on the binding unchanged, as `lhr_safety`'s and
     `lhr_mission_manager`'s `test_cpp_core.py` do. Files rerun that way
     build their objects with plain helpers, not pytest fixtures: a copied
     case looks its fixtures up in the module that collects it, and two
     files' fixtures can share a name.
   - Write the parity adapter (`<package>/parity.py`, like the example's): it
     decodes each input message once and feeds both cores, with a `tick` if
     the node has a timer. Add a test that writes a small bag and runs
     `lhr_cpp.parity` on it, as `test_parity_example.py` does. Then run
     `ros2 run lhr_cpp parity` on real recordings: the 10/4 Mid-360 bags for
     LiDAR nodes, and gate runs' bags with `--sim-time` for the rest.
   Floats match exactly unless a tolerances file loosens a field. Keep that
   file in the package, explain each tolerance in the README, and put the
   harness's summary for the real recordings in the PR
   ([how](../../ros2/src/lhr_cpp/README.md#parity-harness)).
7. **Launch switch.** In `gazebo_demo.launch.py` (both perception branches)
   and `mvs_demo.launch.py`, wherever they start the node, declare
   `impl_argument('<name>')` and build the node with the package and
   executable from `impl_executable`, leaving its parameters and remappings
   as they are. Inside `gazebo_demo`'s `_launch_setup`, which already has the
   launch context, read `<name>_impl` from it and pick the executable name
   directly, as the safety node and the mission manager do: the launch tests
   read `node_executable` as a plain string. `mvs_demo` has no launch context
   at that point, so its executable stays `impl_executable`'s substitution,
   and `lhr_demo`'s `test_launch_param_types.py` resolves it with `_exe`.
   Add `lhr_cpp` to the launch package's `exec_depend`s.
8. **Gate and timing.** The default gate passes with `<name>_impl:=cpp`, no
   worse than Python on the same commit. Then measure both versions on
   jet-sone at stock clocks (`jetperf status` says `stock`) on the same
   recordings as parity:
   - `ros2 run lhr_cpp timing core` with the parity adapter: per-call cost of
     the two cores.
   - `ros2 run lhr_cpp timing node` with both executables: CPU per input of
     the two nodes, and whether each answered every input.
   Put both summaries in the PR. A C++ version that's slower anywhere is a
   finding to explain, not to ship
   ([how](../../ros2/src/lhr_cpp/README.md#timing-harness)).
9. **Flip.** `impl_argument('<name>', default='cpp')`. The Python node stays
   installed until
   [#382](https://github.com/LonghornRacingElectric/lhre/issues/382).
10. **README.** The package README describes the C++ node, the switch, the
    tolerances, and how to rerun parity and timing.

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
