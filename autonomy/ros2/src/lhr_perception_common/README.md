# Shared perception core

This package provides cone-map association and geometry-assisted side labels.
It ports the helpers in [lhr_perception](../lhr_perception/README.md).
The core uses plain C++ types. It has no ROS dependency or global mutable state.

`Cone` contains map-frame x and y coordinates in metres, followed by the observation count.
`Point2` contains x and y coordinates in metres.
`Pose2D` contains a timestamp in nanoseconds, position in metres and yaw in radians.
Side labels use `1` for left, `-1` for right and `0` for unknown.

`update_cone_map` updates the supplied map and returns the number of new cones.
Association uses the nearest available pair inside a strict radius.
Each detection and existing cone can match once per scan.
New cones keep detection order. Equal distances use detection and map indices.

`vehicle_relative_side_vote` weights observations inside the vehicle corridor.
`classify_cone_sides` shares votes along connected boundaries.
Fresh votes restrict proposals to currently observed components.
Degenerate triangulations retain direct votes.
`StableSideLabels` requires repeated observations before acceptance.
A reversal needs twice the initial confirmation count.

## Dependencies and use

Eigen computes local boundary tangents.
Qhull computes Delaunay edges with the same options as SciPy: `d Qbb Qc Qz Q12 Qt`.
These options give the same edges as SciPy when the triangulation is unique.
Exactly cocircular cones have no unique triangulation, and the edges can then differ ([Tests](#tests)).
An alternative triangulator could change which boundaries merge.
The reentrant Qhull API keeps state local to each call.

Consumers use this exported target:

```cmake
find_package(lhr_perception_common REQUIRED)
target_link_libraries(your_core PUBLIC lhr_perception_common::perception_common_core)
```

Include `lhr_perception_common/perception.hpp`.
The binding `lhr_perception_common_core` exposes the same helpers to Python tests and tools.
It accepts coordinate sequences and contiguous float64 buffers.
Map updates preserve the Python list and its existing entry objects.

## Tests

Run these commands from `autonomy/ros2/` in the supported ROS environment:

```bash
colcon build --packages-up-to lhr_perception_common --symlink-install
source install/setup.bash
colcon test --packages-select lhr_perception_common --event-handlers console_direct+
colcon test-result --verbose
```

The Python tests rerun the existing map and side cases against the binding.
Seeded random maps compare the Python and C++ labels directly.
Degenerate, duplicate and cocircular maps also compare their labels directly.
A map with several exactly cocircular cells has no unique Delaunay triangulation.
SciPy's bundled Qhull and Ubuntu's `libqhull` can then pick different edges and different labels.
The tests do not compare such maps. Measured cone positions are not exactly cocircular.
The gtests cover association limits, ties, corridor limits, fresh evidence and label persistence.
No tolerance applies to side labels or association counts.
Map-coordinate comparisons allow absolute and relative errors of `1e-14`.
Floating-point coordinates may differ in the last bit between math libraries.
