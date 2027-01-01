# lhr_cpp

Shared pieces for the C++ nodes
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)): CMake
helpers that every node package builds with, the [clock](#node-clock) of every
shell, the parity harness that shows
whether a change moves a core's outputs, the timing harness that measures what
a change costs, and the component starter for launch tests. Nothing here runs
on the car by itself. The
template package that uses all of it is
[`lhr_cpp_example`](../lhr_cpp_example/README.md); the steps for a new node
are in the [C++ node guide](../../../docs/plans/cpp-port.md).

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
| `lhr_add_shell(<target> PLUGIN <class> EXECUTABLE <name> CORE <core> SOURCES ... [LINK ...])` | The rclcpp component around a core, registered with `rclcpp_components` so launch can load `PLUGIN` into any container. `EXECUTABLE` runs it alone on a single-threaded executor. Links `rclcpp`, `rclcpp_components` and the [node clock](#node-clock) itself; `LINK` adds message targets. Adds the test `<target>_threads` (see [Sanitizers](#sanitizers)) |
| `lhr_add_binding(<module> CORE <core> SOURCES ...)` | A pybind11 module of the core, installed on the package's Python path, for parity tests and offline tools |
| `lhr_add_gtest(<name> SOURCES ... [LINK ...])` | A gtest under the same flags. Link the core to test it alone, or the shell to test its parameters and message handling. A test that reaches no ROS is labeled `core` and also runs under TSan (see [Sanitizers](#sanitizers)). `colcon test` and `ctest` run it with `ROS_AUTOMATIC_DISCOVERY_RANGE=OFF`: packages are tested at the same time on the same topic names, and a test must not find the nodes of another one. Nodes in one process still connect |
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

**Optimized unless told otherwise.** `colcon build`, `scripts/build.sh` and
CI pass no `CMAKE_BUILD_TYPE`, and CMake then compiles at `-O0`. Built that
way, the example's C++ core took 14 ms a cloud on jet-sone against NumPy's
74 µs, and its node used 13x the Python node's CPU. So a package using these
helpers builds `RelWithDebInfo` (`-O2 -g`, asserts off) unless a build type is
given, which still wins (`--cmake-args -DCMAKE_BUILD_TYPE=Debug` for a
debugger session). The `cmake_build_type_*` tests pin both.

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

## Node clock

The system clock of the car can step
([why](../../README.md#clocks-on-the-car)). `lhr_cpp/node_clock.hpp` gives a
shell a clock that does not
([#611](https://github.com/LonghornRacingElectric/lhre/issues/611)):

```cpp
// A member after the node base class: lhr_cpp::NodeClock clock_{*this};
timer_ = clock_.create_timer(50ms, [this]() { tick(); });
const auto now = clock_.now();
core_.tick(now.elapsed_ns);        // ages, timeouts and intervals
command.header.stamp = now.stamp;  // message headers
```

- `elapsed_ns` is on a steady clock. With `use_sim_time` it is `/clock`, and
  `stamp` is the same read.
- The zero of `elapsed_ns` is arbitrary. Compare it only with another
  `elapsed_ns` of the same node, and never put it in a message.
- Compare `stamp` only with other stamps. Such an age can be wrong after a
  step, so the core must handle a negative one.
- Do not use `Node::create_timer`. It runs on the node's own clock.
- `NodeClock` refuses a later change of `use_sim_time`.

`lhr_cpp/test_clock.hpp` steps the clocks in a gtest, without a wait. Each
shell takes a second constructor argument, which replaces the steady clock:

```cpp
const auto steady = lhr_cpp::make_test_clock(0);
Shell shell(rclcpp::NodeOptions{}, steady);
lhr_cpp::set_test_clock(*shell.get_clock(), 100'000'000'000);  // the system clock
```

`first_timer_follows` checks that the first timer of a node ignores a step of
the system clock. Add that check for each new node with a timer.

## Fixed parameters

A shell reads its parameters only in its constructor. ROS does not know this:
`ros2 param set` reported success and `ros2 param get` gave the new value, but
the node kept the old one
([#620](https://github.com/LonghornRacingElectric/lhre/issues/620)). A person
could then believe that the speed limit or the geofence changed.

So each shell has this member (`lhr_cpp/fixed_parameters.hpp`):

```cpp
lhr_cpp::FixedParameters fixed_parameters_{*this};
```

The node then refuses each new value. The command prints `Setting parameter
failed` and "restart the node to change it", but its exit code is still 0.
Give the value at the start: as a launch argument, in a parameter file or with
`-p`. The same value again passes, because it changes nothing.

Add the member to each new shell, and this test
(`lhr_cpp/test_parameters.hpp`). It tries to change each parameter of the node:

```cpp
EXPECT_EQ(lhr_cpp::changeable_parameters(shell), std::vector<std::string>{});
```

## Test a Python node through its topics

`lhr_cpp.topic_test` runs a Python node beside a peer that only knows the
topics. A test that calls a callback and puts a fake in place of a publisher
still passes when a topic name, a message type or a QoS is wrong. This one
does not:

```python
from lhr_cpp.topic_test import running

with running(SimKinematic, {'update_hz': 100.0}) as graph:
    odom = graph.listen(Odometry, '/lhr/vehicle/odom')
    graph.publish(AckermannDriveStamped, '/lhr/vehicle/cmd', command)
    graph.wait_for(lambda: odom)
```

`listen` and `publish` fail when the node has no matching topic. Add
`<test_depend>lhr_cpp</test_depend>` to the package. The
[kinematic simulator's test](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_sim_kinematic/test/test_topics.py)
is a full example.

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
colcon test --packages-select <package> --ctest-args -L clang_tidy   # just clang-tidy
colcon test --ctest-args -LE clang_tidy                              # all but clang-tidy
```

A plain `colcon test` runs both. CI splits them, so that clang-tidy does
not hold up the other tests. `ament_clang_tidy` gives its test the ctest
label `clang_tidy`. `Autonomy (colcon)` leaves that label out, and
`Autonomy clang-tidy` runs only that label, at the same time, in the
packages that `scripts/sanitize.sh --list` prints (see
[tools/ci](../../../../tools/ci/README.md#the-autonomy-jobs)). Any finding
fails that job. The `lint_labels` test checks the label that the split
depends on (see [Tests](#tests)).

Fix a clang-tidy finding rather than silencing it. Where a check is wrong
for one line, `// NOLINT(check-name): reason` with the reason. The repo-wide
`bazel run //tools/format` skips `autonomy/`, so these are the only checks on
this code.

## Sanitizers

`-DLHR_SANITIZE=address,undefined` or `-DLHR_SANITIZE=thread` builds every
`lhr_cpp` target with those sanitizers: no recovery, so the first report
fails the test, and frame pointers for readable stacks. ASan and TSan can't
share a build. `scripts/sanitize.sh` does both the way CI does: it rebuilds
`lhr_cpp` and the C++ packages that use it into `build-san-<mode>/` on top
of the normal install, then runs their gtests.

```bash
# from ros2/, after colcon build and source install/setup.bash
scripts/sanitize.sh address,undefined   # ASan + UBSan: every gtest
scripts/sanitize.sh thread              # TSan: tests labeled core
scripts/sanitize.sh --list              # the packages both modes rebuild
```

The script selects `lhr_cpp` and every CMake package that depends on it
directly. colcon gives each package's build type, so a new C++ port that
declares `lhr_cpp` in its `package.xml` is in the selection with no change
here. Python packages are not selected, even when they depend on
`lhr_cpp`. `lhr_demo` and `lhr_gazebo` name it as a `test_depend`, for the
component starter. They compile nothing, and colcon would run their whole
pytest suites in each pass, outside any sanitizer. Those suites run once,
in the normal `colcon test`. `test/test_sanitize_script.py` checks the
selection on this workspace: no Python package, and every package whose
CMake finds `lhr_cpp` or calls `lhr_add_gtest`. CI's clang-tidy job tests
the same selection, so the test also checks that it takes every package
whose CMake calls `lhr_add_lint_tests` or `ament_clang_tidy`.

The script counts the tests its label selects before running them and fails
on zero, so a broken label can't pass a mode that tested nothing.

CI runs each mode in its own job, `Autonomy sanitizers (address,undefined)`
and `Autonomy sanitizers (thread)`, at the same time as `Autonomy (colcon)`.
Each job first builds what `--list` prints and everything it depends on,
in place of the full `colcon build` (see
[tools/ci](../../../../tools/ci/README.md#the-autonomy-jobs)).

Only gtests run under a sanitizer. The bindings can't load a sanitizer
runtime into Python. TSan runs only the gtests `lhr_add_gtest` labels `core`,
the ones that reach no ROS through what they link: rclcpp and DDS aren't
built with TSan, so a shell test would show races inside them that aren't
ours. A core that starts threads is therefore exactly what the TSan pass
covers.

A library that starts its own threads has the same problem inside a core
test. OpenCV runs `cvtColor` and `connectedComponentsWithStats` on a TBB
thread pool, and neither `libopencv` nor `libtbb` is built with TSan. TSan
cannot see TBB wait for its workers, so it reports false races inside
OpenCV. A core test that reaches OpenCV calls `cv::setNumThreads(1)` before
its cases run, through a gtest global environment
(`lhr_perception_common`'s `test_cone_color.cpp` shows how). OpenCV then
works on the test thread, and TSan checks our code completely. Production
code does not change the setting: it is process-wide, and OpenCV keeps its
thread pool on the car, as Python's `cv2` does. TSan does not check
OpenCV's own threading, as it does not check rclcpp's.

Shells skip TSan because their code runs on one thread, and
`lhr_add_shell` holds them to that: its `<target>_threads` test fails if the
shell's sources, or the package headers they include, start a thread
(`std::thread`, `std::jthread`, `std::async`, `pthread_create`), make a
callback group or use a `MultiThreadedExecutor`. A shell's callbacks then all
sit in the node's default group, which runs one at a time in any executor or
container, so they never race each other. Any extra group counts, not only a
reentrant one: a multi-threaded container runs two groups at once. Headers
the core's sources include aren't checked, since a core may start threads.
Comments and what's inside string literals are skipped (a `"/lhr/*"` starts
no comment), and the failure names each file and line. It matches
patterns, so it catches the ordinary ways in, not every way. There is no
suppression: work that needs a thread goes in the core, where TSan sees it.

The three `sanitize_*` tests build a small core with a planted heap
overflow, signed overflow and data race, and expect each sanitizer to report
its bug and pass a clean run, so the flags can't silently stop working.

### Gotchas

- Sanitizer builds don't use `-Werror`. GCC's manual warns that sanitizers
  produce false warnings, and one turned up in pybind11's headers at `-O2`.
  The normal build still holds every target to `-Werror`.
- On kernels with high mmap randomization (`vm.mmap_rnd_bits` above 28, as
  on some recent Ubuntu x86 kernels) GCC 13's sanitizer runtimes often fail
  to start: "unexpected memory mapping", or a silent segfault, before any of
  our code runs. TSan is hit hardest: in the hil dev image it failed 28 of 40
  starts, while ASan started every time. Running without ASLR
  (`setarch -R`) fixes it completely, and the script and tests use it
  wherever it's allowed, but Docker's default seccomp profile refuses it.
  There the `sanitize_*` tests retry a run that failed to start, up to 20
  times (a run that started is judged as is), and skip if it never starts:
  in the hil image, 8 of 10 runs passed and 2 skipped. CI sets
  `LHR_REQUIRE_SANITIZERS`, which turns that skip into a failure.
  `scripts/sanitize.sh` doesn't retry its gtests, since at a 70% failure
  rate per start no retry count makes them reliable. Before building it
  starts a one-line program under the same sanitizer ten times, the way the
  tests will run (`vm.mmap_rnd_bits` itself is readable only by root). If any
  start fails and `LHR_REQUIRE_SANITIZERS` is set, it stops there, so CI
  breaks every time with the fix named instead of at random. Otherwise it
  warns and runs, and says afterwards when a failure was the runtime not
  starting. jet-sone is at 18 and unaffected. For TSan in Docker, start the
  container with `--security-opt seccomp=unconfined`: with it, 5 of 5 runs
  passed in the hil image.
- **CI's autonomy containers run with seccomp unconfined** for that reason:
  `Autonomy (colcon)`, whose `sanitize_*` tests need it, and both sanitizer
  jobs. GitHub's runner randomizes mmap highly, and with the default profile
  the start check got TSan running only 0 to 3 times in 10 (12/3). The jobs
  already have root on a throwaway VM, so the profile protected little there.
  `Autonomy clang-tidy` runs no sanitizer, so it keeps the default profile.

## Second publisher warning

`lhr_cpp::PublisherWatch` (`publisher_watch.hpp`) gives a warning when a topic that
commands the car has more than one publisher
([#612](https://github.com/LonghornRacingElectric/lhre/issues/612)). The node that
reads the topic uses it:

```cpp
// A member of the shell, before the subscriptions. Link lhr_cpp::publisher_watch.
lhr_cpp::PublisherWatch publisher_watch_{*this};

create_subscription<Bool>(
  "/lhr/mission/go", 10, callback, publisher_watch_.watch("/lhr/mission/go"));
```

The warning has the topic, the number of publishers and the names of their nodes. It
comes as soon as the second publisher connects, and at most once each 10 s for each
topic while it stays. In the first warning, the name of a new node can be
`_NODE_NAME_UNKNOWN_`, because DDS sends the name later.

It is a warning and not a fault. DDS keeps a killed node for up to 20 s, so a node
that restarts looks like two publishers for that time. A false emergency stop is worse
than a warning.

Some topics have more than one publisher by design. With
[teleop](../lhr_teleop/README.md), both `pure_pursuit` and `teleop_bridge` can send
`/lhr/vehicle/cmd`, each in its own missions. Give the expected number to `watch`, and the
warning comes only above it:

```cpp
publisher_watch_.watch("/lhr/vehicle/cmd", expected);
```

It cannot see one wrong publisher alone. If no node on the car publishes
`/lhr/mission/go`, a go from another computer gives no warning. The
[car network](../lhr_jetson/README.md#the-car-network) keeps that computer out.

## Cone map stamp

`lhr_cpp::ConeMapStamp` (`cone_map_stamp.hpp`) tells `safety_node` which cone map
a planner has
([#353](https://github.com/LonghornRacingElectric/lhre/issues/353)). Each planner
uses it:

```cpp
// A member of the shell. Link the targets of std_msgs and visualization_msgs.
lhr_cpp::ConeMapStamp cone_map_stamp_{*this, active_};

// In the callback of the cone map, for each map, also while another mission is selected.
cone_map_stamp_.publish(*msg);

// In the callback of the selected mission.
cone_map_stamp_.set_active(active_);
```

It publishes a `std_msgs/Header` on `/lhr/track/centerline/cone_map` with the newest
stamp of the cones in the map. For a map without cones, it sends the stamp 0.
The topic is latched, so a `safety_node` that starts late gets the last stamp.

Only the planner of the selected mission sends stamps. At its selection, it sends the
stamp of the map that it has. When another mission or none is selected, it sends the
stamp 0, because an old map is no fault while the car waits for a mission.

The stamp has its own topic because the header of the path is the time at which the
planner made the path, and the run scorers read it as that.

## Component starter

`lhr_cpp.component` starts a package's component in the test process, so a
launch test can run the real C++ node on the parameters that the launch file
gives it:

```python
from lhr_cpp import component

node = component.start('lhr_control', params, remappings=[('/lhr/vehicle/odom', '/other')])
assert node.parameters['lookahead_dist'] == 3.0
assert '/other' in node.subscriptions
```

It makes the node, reads back its name, parameters and topics, and closes it.
No executor runs, so the node handles no message, and the test waits for no
process and no discovery. A parameter of the wrong type raises `RuntimeError`,
as the node refuses it at launch. A parameter that the node does not declare
raises `ValueError`. rclcpp itself ignores such a parameter, so a misspelled
name in a launch file would change nothing and show nothing. A package that
uses it needs `<test_depend>lhr_cpp</test_depend>`.

## Parity harness

`lhr_cpp.parity` shows whether a change to a C++ core changes its outputs on
recorded data. A small adapter in the node's package feeds the core from bag
messages through the binding. Record every output with one build, then compare
another build with that recording, field by field:

```bash
ros2 run lhr_cpp parity --adapter lhr_cpp_example.parity:RangeCountAdapter \
  --bag ~/bench/replay/bags/cone_05m_level.mcap --record before.json
# change the core and build again
ros2 run lhr_cpp parity --adapter lhr_cpp_example.parity:RangeCountAdapter \
  --bag ~/bench/replay/bags/cone_05m_level.mcap --reference before.json
```

```text
PASS: 101 outputs compared from 101 messages and 0 timer ticks in 1 bag(s), 0 differ
```

Floats also get a line each with the largest difference seen per field.

- **Deterministic.** Every message goes to the core in record order, and
  a node's timer ticks at simulated times, between
  messages, as it would fire. Nothing waits on wall-clock time or DDS.
  `--sim-time` uses the bag's `/clock` instead of its record times, as a node
  with `use_sim_time` sees a gate bag: messages carry the latest clock, and
  the timer ticks when the clock passes its deadline.
- **Exact unless stated.** Floats must match exactly unless the tolerances
  file loosens a field. Field paths are dict keys joined by dots and list
  indices as `[*]`, and the longest matching path wins:

  ```yaml
  default: {abs: 0.0}
  fields:
    cones: {abs: 1.0e-6}         # every float under cones
    cones[*].observations: {}    # but this one exact
  ```

- **Loud on nothing.** A bag that won't open or lacks one of the adapter's
  topics is an error (exit 2, never 1, which means a mismatch), and a run
  where no output was compared fails, so a wrong topic name can't pass.
  `--topic name=/other` reads an input from another topic. An adapter can
  name inputs in `optional_inputs`. A bag can lack their topics, as a
  recording without `/tf` can for a node that also reads `/tf_static`. A bag
  that has none of the inputs is an error.
- **Shows where.** A failure names the bag, the output, its time, the field
  and both values, and the summary gives the largest difference per field.
  `--report out.json` writes all of it.

The adapter is a class with `inputs` (input name to bag topic),
`tick_period_ns` (the node's timer, or None), `node_name` (optional, see
`--params` below), `decode(name, msg)` turning a message into core input,
and `core()` returning a new core with `feed(name, data,
stamp_ns)` and, with a timer, `tick(stamp_ns)`. Each returns that step's
output as plain data, or None. The recording holds every output, so give a
digest for a large one such as an image, as
`lhr_camera_color_classifier/parity.py` does. `decode` is Python, so the
comparison covers the core; the shell's gtests cover decoding, so make the
Python decoder refuse the same messages the shell does, as the example's
`cloud_to_xyz` does. `decode` raises ValueError for a message the node would
skip; the harness skips it too, goes on with the bag, and reports how many it
skipped and the first one's bag, time and reason. Equal values match across
NumPy and Python types (`np.bool_` and `bool`, `np.str_` and `str`). The module
docstring has the details, and `lhr_cpp_example/parity.py` is a complete
adapter.

`--params` takes a ROS parameter file as is, with `/**` merged under the
node's own block. Give the adapter a `node_name` and it takes that node's
block, under any namespace, so a whole stack's file works, and refuses a
file with no block for it. Without one, a file with blocks for several nodes
is refused. Running on another node's values, or on defaults, could pass on
the wrong configuration.

A crash in a core or the adapter also exits 2 with its traceback, so exit 1
always means outputs differed.

Recordings never go in git. The 10/4 Mid-360 bags and gate runs' bags live
on SharePoint (_VMS_ > Autonomous > Test Data), and copies of the Mid-360
bags are on jet-sone in `~/bench/replay/bags/`. A package's tests run the
harness on small bags they write themselves with `lhr_cpp.bags.write_messages`,
as `lhr_cpp_example/test/test_parity_example.py` does. A PR that must not
change a core's outputs reports the harness on real recordings.

### Golden files

A package's `test/test_parity.py` keeps the outputs of its small bags in
`test/parity_golden.json`. `parity.check_golden(path, name, outputs)` compares a
run with the entry `name`. A golden file does not hold every value. It holds this
for each output field:

- the number of values
- a weighted sum for each 32 floats, in the order of the run
- a hash of everything else, such as text, integers, NaN and the keys of a dict

One wrong value moves the sum of its 32 floats, and the values of the rest of the
run do not hide it. Half of the weights are negative, so a path that is too wide
on both sides, or two ticks that change places, also move the sums. A sum may move
by what the tolerance of each of its values allows. The tolerance is at least
`1e-9`, absolute and relative, because the math library of another machine can
round the last bit the other way. An error of more than 64 times the tolerance in
one value always shows. For this reason, give the tolerances that the small bags
need, not those of a comparison of two builds on whole recordings.

The Python nodes wrote the first golden files, at commits of `main` that had both
versions ([#382](https://github.com/LonghornRacingElectric/lhre/issues/382)),
and the C++ cores matched them there. So these tests still hold the cores to the
behavior of the Python nodes. Each entry says in `recorded` which code wrote it.
The tests of a golden file fix the numbers of `vehicle/` that they use, so an edit
of the vehicle does not change a golden file.

When a change must move the outputs, write the file again and explain the change
in the PR. Name the code and the commit that you run:

```bash
LHR_RECORD_GOLDEN="C++ at 1234abcd" python3 -m pytest test/test_parity.py   # from the package's folder
```

## Timing harness

`lhr_cpp.timing` measures what a node costs, per message, on
recordings. Numbers for a PR come from jet-sone at stock clocks: no
`jetperf` hold, the board's own governor. Every report records `jetperf
status` and the `nvpmodel` mode and says when the clocks weren't stock,
since pinned and stock runs aren't comparable
([lhr_jetson](../lhr_jetson/README.md)).

```bash
# the core, through the parity adapter
ros2 run lhr_cpp timing core --adapter lhr_cpp_example.parity:RangeCountAdapter \
  --bag ~/bench/replay/bags/cone_05m_level.mcap --report before.json
# the executable, replayed to at the recorded rate
ros2 run lhr_cpp timing node --node lhr_cpp_example/range_count_cpp \
  --bag ~/bench/replay/bags/cone_05m_level.mcap \
  --input /lhr/lidar/points --output /count -- -r points:=/lhr/lidar/points
```

To see what a change costs, keep the `--report` of the build before it, and give
it to the build after it as `--baseline before.json`.

- **`core`** decodes the bag once, then times every core call, for three passes
  after a warm-up pass (`--repeats`). It reports wall time per call (p50, p90,
  p99, max) and mean CPU per call, which shows above wall for a core that starts
  threads. This is the logic alone, binding call included.
- **`node`** starts the executable as its own process, waits until it
  subscribes to every `--input`, measures its idle CPU for 2 s, then
  publishes the bag's messages as recorded at `--rate` times real time
  (reliable and transient-local, which matches any subscription, such as
  tf2's `/tf_static` or a latched cone map). It counts the `--output`
  messages that come back and reads the node's CPU from its threads'
  scheduler counters (nanoseconds; the 10 ms ticks of `/proc/<pid>/stat` are
  too coarse for a short replay). Per input it reports CPU above idle, and
  how many inputs got an output. That's the cost on the car, message
  conversion and publishing included, measured the way the 12/2 detector
  replay did. Arguments after `--` go to the node.
- **`node --sim-time`** is for a sim bag and a node that compares its clock
  with the message stamps. Without it, such a node sees sim stamps on a wall
  clock, drops every message as stale, and reads as almost free. The replay
  follows the bag's `/clock`, so `--rate 1` has the car's timing however
  slowly the sim ran. It sends `/clock` at 100 Hz and sets `use_sim_time` on
  the node. The clock messages are not in the input count, but the node
  pays to receive them.
- **Slower reads as slower.** A build that lost ground on the baseline prints
  `4.0x SLOWER`, not a ratio below one.

The example on jet-sone, the three 10/4 Mid-360 bags (503 clouds), stock
clocks, MAXN, with the Python version that it had until #382:

| Mode | Python | C++ |
| --- | --- | --- |
| core, p50 / p99 per cloud | 64.7 / 106.3 µs | 40.1 / 68.6 µs (1.6x faster) |
| node, CPU per cloud above idle | 2.98 ms | 0.48 ms (6.3x less) |
| node, clouds answered | 503 / 503 | 503 / 503 |
| node, peak RSS | 68 MiB | 30 MiB |

Node numbers move about 10% from run to run: a second run gave 3.18 and
0.42 ms (7.6x), while the core numbers repeated within 1%. Compare runs made
back to back on the same machine, not against an old table.

A node costs more than its core: it takes each message in, converts it and
publishes. Put both numbers in the PR.

### Gotchas

- **Node mode needs the node's real topic names.** The harness publishes on
  the bag's topics and waits for the node to subscribe; a node that listens
  elsewhere times out naming the topic. Remap with `-- -r name:=/bag/topic`.
- **A node that publishes per input** gives a clean "answered" count. One on
  a timer answers at its own rate, so read only the CPU column for it.
- **Node mode isn't in CI.** It needs DDS between processes, and no autonomy
  test waits on discovery. Its pieces (CPU and memory readers, the replay
  schedule, the report) are tested on fake `/proc` files; the whole run is
  checked on jet-sone.

## Tests

```bash
colcon build --symlink-install --packages-select lhr_cpp
colcon test --packages-select lhr_cpp && colcon test-result --verbose
```

`test_publisher_watch.cpp` covers the second publisher warning, and
`test_cone_map_stamp.cpp` the stamp of a planner's cone map. pytest covers the
parity harness (on fake adapters and
bags it writes, including timer ticks on record and sim time), the timing
harness (on a fake clock and fake `/proc` files, so every number is exact),
the component starter (on a small component that the tests build),
`scripts/sanitize.sh` (against stub colcon, ctest, cc and setarch,
`test_sanitize_script.py`) and the ament linters, run from the package
source (the linters check their working directory, which under CMake is
otherwise the build folder; `test_lint_scope.py` fails if that regresses).
The `cmake_*` tests are the core-rule projects above, plus
`cmake_core_without_lint`, which must fail because it leaves out
`lhr_add_lint_tests()`, `cmake_gtest_labels`, which checks that only a
gtest reaching no ROS is labeled `core` (not one linking ROS directly,
through a library, or through an imported target only its name gives away)
and that discovery is off for each gtest,
and the two `cmake_build_type_*` cases. The `shell_threads_*` tests run a
shell's `<target>_threads` test the way a port's `colcon test` does: it must
fail a shell that starts a thread, makes a callback group (two headers down)
or uses a `MultiThreadedExecutor`, naming the file and line, and pass one
that only includes a core that starts threads. The `sanitize_*` tests are the
planted bugs, and
`sanitizer_started` pins how they tell a run that started from one that
didn't, on canned results. `lint_labels` configures a core with a planted
clang-tidy finding through the installed extras, then runs its tests the
two ways CI does. `-LE clang_tidy` must select `clang_format` alone, and
`-L clang_tidy` must run `clang_tidy` alone and fail it on the finding. So
CI's split can't silently drop clang-tidy or stop it from failing.
`clang_format` checks this package's own C++ files, and `clang_tidy` the
component starter's binding.
