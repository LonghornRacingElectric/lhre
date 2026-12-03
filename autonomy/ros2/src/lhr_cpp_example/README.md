# lhr_cpp_example

The template for C++ node packages
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)). A new
node package starts as a copy of this one; a port into an existing package
copies its pieces. It is built and tested in CI like any package, so the
template can't rot, but nothing launches it on the car.

The node counts the LiDAR points within a range band: small, but it has
every part a port needs. Steps for a real port are in the
[porting guide](../../../docs/plans/cpp-port.md); the helpers are in
[`lhr_cpp`](../lhr_cpp/README.md).

## Layout

| Path | What it is |
| --- | --- |
| `include/lhr_cpp_example/range_count.hpp`, `src/range_count.cpp` | The core: a config struct with the defaults, and `count_in_range()` over a `std::span` of packed x, y, z. Plain C++ and Eigen, no ROS |
| `include/lhr_cpp_example/range_count_shell.hpp`, `src/range_count_shell.cpp` | The shell: node `range_count`, parameters `min_range` and `max_range` declared from the core's defaults, `points` (PointCloud2) in, `count` (UInt32) out. Takes the cloud as a const shared pointer so intra-process delivery can skip the copy |
| `src/binding.cpp` | Module `lhr_cpp_example_core`: the core for Python, with arrays through `py::buffer` and dtype, shape and contiguity checks |
| `test/test_range_count.cpp` | Core gtests: the band's edges, height, a partial trailing point, an empty cloud, the sensor transform |
| `test/test_range_count_shell.cpp` | Shell gtests: node name, parameter defaults and overrides, decoding clouds whatever the field order, buffer reuse, an empty cloud, and the clouds it must refuse (missing or non-float32 fields, data that isn't whole points). Nothing spins or waits on discovery |
| `test/test_binding.py` | The binding against a pure-Python reference on 5,000 seeded random points, plus the inputs it must refuse (wrong dtype, shape or memory layout): the shape of a parity test |
| `CMakeLists.txt` | One call each to `lhr_add_core`, `lhr_add_shell`, `lhr_add_binding`, `lhr_add_lint_tests` and `lhr_add_gtest` |

## Run it

```bash
colcon build --symlink-install --packages-up-to lhr_cpp_example
colcon test --packages-select lhr_cpp_example && colcon test-result --verbose
ros2 run lhr_cpp_example range_count_cpp                  # alone
ros2 run rclcpp_components component_container &          # or in a container
ros2 component load /ComponentManager lhr_cpp_example lhr_cpp_example::RangeCountShell
```

## Starting a new package from it

Copy the directory, then rename the package (`package.xml`, `project()`),
the `include/` folder, the namespace, the targets and the plugin class. Keep
the shell's node name, topics and parameter names identical to the Python
node it replaces, and name the executable `<python executable>_cpp`.
