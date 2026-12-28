# lhr_cpp_example

The template for C++ node packages
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)). A new
node package starts as a copy of this one; a new node in an existing package
copies its pieces. It is built and tested in CI like any package, so the
template can't rot, but nothing launches it on the car.

The node counts the LiDAR points within a range band: small, but it has
every part a node has, from the core to the parity check on recorded clouds.
The steps for a new node are in the
[C++ node guide](../../../docs/plans/cpp-port.md); the helpers are in
[`lhr_cpp`](../lhr_cpp/README.md).

## Layout

| Path | What it is |
| --- | --- |
| `include/lhr_cpp_example/range_count.hpp`, `src/range_count.cpp` | The core: a config struct with the defaults, and `count_in_range()` over a `std::span` of packed x, y, z. Plain C++ and Eigen, no ROS |
| `include/lhr_cpp_example/range_count_shell.hpp`, `src/range_count_shell.cpp` | The shell: node `range_count`, parameters `min_range` and `max_range` declared from the core's defaults, `points` (PointCloud2) in, `count` (UInt32) out. Takes the cloud as a const shared pointer so intra-process delivery can skip the copy |
| `src/binding.cpp` | Module `lhr_cpp_example_core`: the core for Python, with arrays through `py::buffer` and dtype, shape and contiguity checks |
| `lhr_cpp_example/parity.py` | The parity adapter: decodes clouds and feeds the core, for `ros2 run lhr_cpp parity` |
| `launch/range_count.launch.py` | Starts the node |
| `test/test_range_count.cpp` | Core gtests: the band's edges, height, a partial trailing point, an empty cloud, the sensor transform |
| `test/test_range_count_shell.cpp` | Shell gtests: node name, parameter defaults and overrides, decoding clouds whatever the field order, buffer reuse, an empty cloud, and the clouds it must refuse (missing or non-float32 fields, data that isn't whole points). One count comes out for each cloud, over intra-process communication, so nothing waits on discovery |
| `test/test_core.py` | The core's logic through the binding |
| `test/test_parity_example.py`, `test/parity_golden.json` | The parity harness end to end: a bag of seeded clouds it writes itself, the [recorded counts](../lhr_cpp/README.md#golden-files) on every cloud, and a planted drift in the config failing |
| `test/test_binding.py` | The binding's contract: the inputs it must refuse (wrong dtype, shape or memory layout) |
| `test/test_decode.py`, `test/test_launch.py` | The clouds that the adapter's decoder reads and refuses (the same ones as the shell), and the node that the launch file starts |
| `test/test_timing_example.py` | The timing harness's core mode end to end (counts only; the times are the machine's) |
| `CMakeLists.txt` | One call each to `lhr_add_core`, `lhr_add_shell`, `lhr_add_binding`, `lhr_add_lint_tests` and `lhr_add_gtest`, and the Python install. `lhr_add_shell` also adds `range_count_shell_threads`, which fails if the shell starts a thread or makes a callback group |

## Run it

```bash
colcon build --symlink-install --packages-up-to lhr_cpp_example
colcon test --packages-select lhr_cpp_example && colcon test-result --verbose
ros2 launch lhr_cpp_example range_count.launch.py
ros2 run rclcpp_components component_container &          # or in a container
ros2 component load /ComponentManager lhr_cpp_example lhr_cpp_example::RangeCountShell
ros2 run lhr_cpp parity --adapter lhr_cpp_example.parity:RangeCountAdapter \
  --bag ~/bench/replay/bags/cone_05m_level.mcap --record before.json  # its outputs
ros2 run lhr_cpp timing core --adapter lhr_cpp_example.parity:RangeCountAdapter \
  --bag ~/bench/replay/bags/cone_05m_level.mcap         # and its cost
```

On jet-sone, over the three 10/4 Mid-360 replay bags (503 clouds), a 1 cm
drift planted in `max_range` shows up in 114 clouds. The node uses 0.48 ms of
CPU a cloud there at stock clocks. The Python version that it had until
[#382](https://github.com/LonghornRacingElectric/lhre/issues/382) gave the same
counts and used 2.98 ms. The full table and node-mode command are in
the [timing harness](../lhr_cpp/README.md#timing-harness) docs.

## Starting a new package from it

Copy the directory, then rename the package (`package.xml`, `project()`),
the `include/` folder, the namespace, the targets and the plugin class. Name
the executable `<node name>_cpp`, as the other packages do.
