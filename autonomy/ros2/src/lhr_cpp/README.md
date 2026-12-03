# lhr_cpp

Shared pieces for the C++ ports
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)): CMake
helpers that every node package builds with, and the launch switch that picks
a node's Python or C++ version. Nothing here runs on the car by itself. The
template package that uses all of it is
[`lhr_cpp_example`](../lhr_cpp_example/README.md); the steps for a port are in
the [porting guide](../../../docs/plans/cpp-port.md).

## CMake helpers

`find_package(lhr_cpp REQUIRED)` loads
[`cmake/lhr_cpp-extras.cmake`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_cpp/cmake/lhr_cpp-extras.cmake).
Each helper sets C++20 (no GNU extensions), position-independent code and one
warning set (`-Wall -Wextra -Wpedantic -Wshadow -Wconversion
-Wsign-conversion -Wold-style-cast -Wnon-virtual-dtor -Woverloaded-virtual
-Wdouble-promotion`) with warnings as errors, so no package can relax them.

| Helper | Makes |
| --- | --- |
| `lhr_add_core(<target> SOURCES ... [LINK ...] [INCLUDE_DIR dir])` | The node's logic as a static library. Headers from `include/` unless `INCLUDE_DIR` says otherwise. `LINK` is for non-ROS libraries such as `Eigen3::Eigen` |
| `lhr_add_shell(<target> PLUGIN <class> EXECUTABLE <name> CORE <core> SOURCES ... [LINK ...])` | The rclcpp component around a core, registered with `rclcpp_components` so launch can load `PLUGIN` into any container. `EXECUTABLE` runs it alone on a single-threaded executor. Links `rclcpp` and `rclcpp_components` itself; `LINK` adds message targets |
| `lhr_add_binding(<module> CORE <core> SOURCES ...)` | A pybind11 module of the core, installed on the package's Python path, for parity tests and offline tools |
| `lhr_add_gtest(<name> SOURCES ... [LINK ...])` | A gtest under the same flags. Link the core to test it alone, or the shell to test its parameters and message handling |
| `lhr_add_lint_tests()` | clang-format and clang-tidy tests for the package (see [Lint](#lint)). Required: configure fails if a package with a core builds tests without it |

**A core can't use ROS.** `lhr_add_core` fails the configure step if a core
links anything ROS (`rclcpp`, `rcutils`, `rmw`, `rosidl`, `tf2`, any `_msgs`,
any library under `/opt/ros/`) or has a ROS include directory, either itself
or through any target it links. So a helper library that links `rclcpp`, or a
ROS package such as `cv_bridge` whose name matches nothing on that list,
still fails. It checks when the core is declared and again when the directory
finishes, so a `target_link_libraries()` added later is caught too. With no
ROS include paths, a ROS header in a core doesn't compile either.
`test/cmake/` holds five projects that break the rule (directly, late, and
through a helper) and one with an ordinary dependency that doesn't; the tests
configure each and expect the rule's message, so the check can't silently
stop working.

`-DLHR_WERROR=OFF` turns warnings back into warnings for a local experiment
on a newer compiler. CI builds with the default.

### Gotchas

- **Bindings take arrays as `py::buffer`.** The Docker images run NumPy 2 and
  apt's pybind11 2.11 crashes when its NumPy or Eigen support meets NumPy 2.
  The buffer protocol works with NumPy 1 and 2. Check the format, the shape,
  and that the whole buffer is one row-major block, not only the last stride.
  A column slice like `points[:, :2]` passes a last-stride check and reads
  the wrong memory, and a dense `(N, 2)` array passes everything but the
  shape check and gives a wrong answer. `lhr_cpp_example/src/binding.cpp` has
  the checks to copy.
- `lhr_add_binding` is a macro, not a function. The `PYTHONPATH` hook for the
  installed module has to be registered in the package's own scope, where
  `ament_package()` reads it; registered inside a function it vanished and
  the module couldn't be imported.
- Modules build with pybind11's `NO_EXTRAS`: no link-time optimization or
  stripping, which only slowed the build of a test-and-tools module.

## Lint

Autonomy C++ has one style and one set of static checks
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)), both
configured in `autonomy/ros2/` and installed by this package:

- **`.clang-format`** is ROS 2's style, copied unchanged from
  `ament_clang_format`: Google with 100 columns, braces on their own line for
  classes, functions and namespaces, `int * p`. Editors and clang-format find
  it for any file under `autonomy/ros2/`.
- **`.clang-tidy`** turns on the bugprone, clang-analyzer, concurrency,
  cppcoreguidelines, misc, modernize, performance, portability and
  readability families, with ROS 2 naming, and makes every finding an error.
  The few checks it turns off each have their reason in the file.

`lhr_add_lint_tests()` runs both as `colcon test`s through `ament_clang_format`
and `ament_clang_tidy`, using clang-format and clang-tidy 18 from Ubuntu
24.04's apt, the same binaries locally, on jet-sone, in the Docker image and in
CI. clang-format checks every C++ file in the package. clang-tidy checks the
sources in the build's `compile_commands.json` except `test/`, and reports
findings in the package's own sources and `include/`. It takes about two
minutes per package on the Orin, most of it parsing rclcpp.

```bash
# from ros2/
ament_clang_format --reformat --config .clang-format src/<package>   # fix formatting
colcon test --packages-select <package> --ctest-args -R clang_tidy   # just clang-tidy
```

Fix a clang-tidy finding rather than silencing it. Where a check is wrong
for one line, `// NOLINT(check-name): reason` with the reason. The repo-wide
`bazel run //tools/format` skips `autonomy/`, so these are the only checks on
this code.

## Launch switch

During a port both versions of a node are installed, and `<name>_impl`
(`python` or `cpp`) picks which one launch starts. The C++ shell keeps the
Python node's name, topics and parameter names, so only the package and
executable change:

```python
from lhr_cpp.impl_switch import impl_argument, impl_executable

package, executable = impl_executable(
    'safety', python=('lhr_safety', 'safety_node'), cpp=('lhr_safety', 'safety_node_cpp'))

# in the LaunchDescription:
impl_argument('safety'),  # declares safety_impl, default python
Node(package=package, executable=executable, name='safety_node', parameters=[...]),
```

`impl_argument(name, default='cpp')` flips the default once the port passes.
A package whose launch file uses the switch needs
`<exec_depend>lhr_cpp</exec_depend>`.

## Tests

```bash
colcon build --symlink-install --packages-select lhr_cpp
colcon test --packages-select lhr_cpp && colcon test-result --verbose
```

pytest covers the launch switch and the ament linters, run from the package
source (the linters check their working directory, which under CMake is
otherwise the build folder; `test_lint_scope.py` fails if that regresses).
The `cmake_*` tests are the core-rule projects above, plus
`cmake_core_without_lint`, which must fail because it leaves out
`lhr_add_lint_tests()`. `clang_format` checks this package's own C++ test
fixture.
