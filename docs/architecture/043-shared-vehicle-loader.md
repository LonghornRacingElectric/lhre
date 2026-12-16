# ADR-043: The car loaders live in vehicle/loader, with no ROS

- **Status:** Accepted
- **Date:** 2026-12

## Context

[ADR-042](042-one-vehicle-folder.md) put the car files in `vehicle/`:
`vehicle.yml` and `autonomy.yml`. The Python and C++ loaders for those
files stayed in the `lhr_vehicle` colcon package, in `autonomy/ros2/`. A
package outside autonomy that wanted the car numbers had to depend on a
ROS package or copy the parsing.

Most of each loader does not use ROS. Only two functions do. Python
`config_path()` and C++ `config_path()` find the installed `autonomy.yml`
through the ament index.

Everything outside `autonomy/` builds with Bazel
([ADR-002](002-bazel.md)). Only `autonomy/` builds with colcon
([ADR-009](009-autonomy-outside-bazel.md)).

Simulation reads `vehicle.yml` through BobSim's own loader, by path
(`BOBSIM_VEHICLE`). That loader belongs to BobSim, which takes the car from
outside its repo.

## Decision

- `vehicle/loader/python/vehicle_loader` holds the Python loader, and
  `vehicle/loader/cpp` holds the C++ loader, namespace `vehicle_loader`.
  Neither imports or links ROS.
- `lhr_vehicle` stays the colcon package that autonomy depends on. It
  compiles the shared C++ source into `lhr_vehicle::vehicle` and installs
  `vehicle_loader` as a Python package. It adds only the ament lookup and
  the `lhr_vehicle` names.
- This is an exception to [ADR-002](002-bazel.md). `vehicle/loader/` is
  outside `autonomy/`, but colcon builds it and Bazel does not. Bazel has
  no target for it until a Bazel package needs the car numbers.
- No node changes its imports. `from lhr_vehicle import load_vehicle` and
  `lhr_vehicle::load_vehicle()` still work.
- The shared C++ uses the repo's `.clang-format`, because it is outside
  `autonomy/`.
- A change in `vehicle/loader/` runs the autonomy CI job and not the BobSim
  jobs.

## Alternatives considered

- **Leave the loaders in `lhr_vehicle`.** This works for autonomy, but the
  car stays tied to a ROS package.
- **A second colcon package in `vehicle/`.** colcon would need a new base
  path in the dev container and in CI, and the autonomy image would need
  its `package.xml` for rosdep. It gives nothing that the source in
  `lhr_vehicle`'s build does not give.
- **Bazel targets for the loaders.** Bazel has no PyYAML and no yaml-cpp.
  Add them when a Bazel package needs the car numbers.
- **Simulation reads the car through `vehicle_loader`.** BobSim has its
  own loader and reads `vehicle.yml` only. A second loader in lhre would
  not change what BobSim reads.

## Consequences

- Any lhre package can read the car numbers without ROS.
- `lhr_vehicle`'s build needs `vehicle/loader/` beside the car files. CMake
  fails with a message that names the missing folder.
- `lhr_vehicle`'s cross-language test still holds the two shared loaders to
  the same numbers and the same refusals.
