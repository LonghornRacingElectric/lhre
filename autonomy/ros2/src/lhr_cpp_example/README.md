# lhr_cpp_example

The template for C++ node packages
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)). A new
node package starts as a copy of this one; a port into an existing package
copies its pieces. It is built and tested in CI like any package, so the
template can't rot, but nothing launches it on the car.

The node counts the LiDAR points within a range band: small, but it has
every part a port has, from the Python node being replaced to the parity
check that the C++ matches it. Steps for a real port are in the
[porting guide](../../../docs/plans/cpp-port.md); the helpers are in
[`lhr_cpp`](../lhr_cpp/README.md).

## Layout

| Path | What it is |
| --- | --- |
| `lhr_cpp_example/range_count.py`, `range_count_node.py` | The Python node a port replaces: its logic as plain functions with the config's defaults, and the rclpy node, `range_count`, with the same name, topics, QoS and parameters as the shell |
| `include/lhr_cpp_example/range_count.hpp`, `src/range_count.cpp` | The core: a config struct with the defaults, and `count_in_range()` over a `std::span` of packed x, y, z. Plain C++ and Eigen, no ROS |
| `include/lhr_cpp_example/range_count_shell.hpp`, `src/range_count_shell.cpp` | The shell: node `range_count`, parameters `min_range` and `max_range` declared from the core's defaults, `points` (PointCloud2) in, `count` (UInt32) out. Takes the cloud as a const shared pointer so intra-process delivery can skip the copy |
| `src/binding.cpp` | Module `lhr_cpp_example_core`: the core for Python, with arrays through `py::buffer` and dtype, shape and contiguity checks |
| `lhr_cpp_example/parity.py` | The parity adapter: decodes clouds once and feeds both cores, for `ros2 run lhr_cpp parity` |
| `launch/range_count.launch.py` | Starts either version: `range_count_impl:=python` (default) or `cpp` |
| `test/test_range_count.cpp` | Core gtests: the band's edges, height, a partial trailing point, an empty cloud, the sensor transform |
| `test/test_range_count_shell.cpp` | Shell gtests: node name, parameter defaults and overrides, decoding clouds whatever the field order, buffer reuse, an empty cloud, and the clouds it must refuse (missing or non-float32 fields, data that isn't whole points). Nothing spins or waits on discovery |
| `test/test_range_count_both.py` | The node's Python tests run against the Python core and, through the binding, the C++ core, plus a check that both share parameter defaults |
| `test/test_parity_example.py` | The parity harness end to end: a bag of seeded clouds it writes itself, both cores matching on every cloud, and a planted drift in the C++ config failing |
| `test/test_binding.py` | The binding's contract: the inputs it must refuse (wrong dtype, shape or memory layout) |
| `test/test_range_count_node.py`, `test/test_launch.py` | The Python node's parameters and output, the clouds it skips (the same ones the shell refuses), and the launch switch picking each executable |
| `test/test_timing_example.py` | The timing harness's core mode end to end on both cores (counts only; the times are the machine's) |
| `CMakeLists.txt` | One call each to `lhr_add_core`, `lhr_add_shell`, `lhr_add_binding`, `lhr_add_lint_tests` and `lhr_add_gtest`, and the Python install. `lhr_add_shell` also adds `range_count_shell_threads`, which fails if the shell starts a thread or makes a callback group |

## Run it

```bash
colcon build --symlink-install --packages-up-to lhr_cpp_example
colcon test --packages-select lhr_cpp_example && colcon test-result --verbose
ros2 launch lhr_cpp_example range_count.launch.py range_count_impl:=cpp
ros2 run lhr_cpp_example range_count                      # the Python node
ros2 run rclcpp_components component_container &          # or the C++ in a container
ros2 component load /ComponentManager lhr_cpp_example lhr_cpp_example::RangeCountShell
ros2 run lhr_cpp parity --adapter lhr_cpp_example.parity:RangeCountAdapter \
  --bag ~/bench/replay/bags/cone_05m_level.mcap         # Python vs C++ on a recording
ros2 run lhr_cpp timing core --adapter lhr_cpp_example.parity:RangeCountAdapter \
  --bag ~/bench/replay/bags/cone_05m_level.mcap         # and what C++ bought
```

On jet-sone, parity over the three 10/4 Mid-360 replay bags compares 503
clouds with no difference. A 1 cm drift planted in the C++ `max_range` shows
up in 114 of them. On the same bags at stock clocks the C++ core is 1.6x
faster at p50 (40 against 65 µs a cloud) and the C++ node uses 6.3x less CPU
(0.48 against 2.98 ms a cloud); the full table and node-mode command are in
the [timing harness](../lhr_cpp/README.md#timing-harness) docs.

## Starting a new package from it

Copy the directory, then rename the package (`package.xml`, `project()`),
the `include/` folder, the namespace, the targets and the plugin class. Keep
the shell's node name, topics and parameter names identical to the Python
node it replaces, and name the executable `<python executable>_cpp`. A real
port doesn't copy the Python node; it already exists, and stays where it is
until [#382](https://github.com/LonghornRacingElectric/lhre/issues/382).
