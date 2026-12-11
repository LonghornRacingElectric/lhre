# LiDAR cone detector in C++

This package is the in-progress port for issue #372. It separates cone
detection from the ROS 2 component. Shared mapping and side classification
live in [lhr_perception_common](../lhr_perception_common/README.md).

Build with `colcon build --symlink-install --packages-up-to lhr_lidar_cone_detector`.
Run tests with `colcon test --packages-select lhr_lidar_cone_detector`.
The executable is `lidar_cone_detector_cpp`. Both demo launches accept
`detector_impl:=cpp`. Python remains the default.

The core preserves scan-time filtering, bounded scan stacking, connected
clusters, map association, and side confirmation. The shell retains pending
scans until their transforms arrive. It takes point clouds by shared pointer.

## Parity

`lhr_lidar_cone_detector.parity:DetectorAdapter` feeds both detectors the
recorded clouds, odometry and TF messages. It keeps the Python node's scan
queue and its scan-time transform lookups. On each timer tick it compares the
cone map, the side labels and votes, the last scan time and both marker
outputs.

`parity_tolerances.yaml` allows an absolute error of `1e-12` m on map and
marker positions, and `1e-12` on side votes. NumPy and the C++ core add the
transform products in a different order. On the rotated test bag, positions
differed by up to `3.6e-15` m and votes by up to `2.2e-16`. The votes come
from the positions. Counts, side labels and all other fields must match
exactly.

```bash
ros2 run lhr_cpp parity --adapter lhr_lidar_cone_detector.parity:DetectorAdapter \
  --tolerances "$(ros2 pkg prefix lhr_lidar_cone_detector)/share/lhr_lidar_cone_detector/parity_tolerances.yaml" \
  --bag ~/bench/replay/bags/<bag>.mcap
```

Side labels come from a Delaunay triangulation. A map with exactly
cocircular cones has more than one valid triangulation. SciPy and the C++
core can then pick different edges
([details](../lhr_perception_common/README.md#tests)). Measured cones are
not exactly cocircular, so real recordings must match.

## Timing

```bash
ros2 run lhr_cpp timing core --adapter lhr_lidar_cone_detector.parity:DetectorAdapter \
  --bag ~/bench/replay/bags/<bag>.mcap
ros2 run lhr_cpp timing node --python lhr_perception/lidar_cone_detector \
  --cpp lhr_lidar_cone_detector/lidar_cone_detector_cpp --bag ~/bench/replay/bags/<bag>.mcap \
  --input /lhr/lidar/points --input /lhr/vehicle/odom --output /lhr/sensor/cones_detected
```

Run both on jet-sone at stock clocks
([timing harness](../lhr_cpp/README.md#timing-harness)).

## Tests

- `test_detector_core` (gtest) covers range and height limits, body
  exclusion, scan stacking and history limits, duplicates, replay reset,
  transitive clusters, cone size limits, side confirmations and independent
  detector instances.
- `test_detector_shell` (gtest) covers parameters, topic names and QoS,
  cloud decoding, transforms, the bounded pending-scan queue, late poses,
  the configured mount and marker replacement.
- `test_cpp_core.py` runs the 22 Python detector cases from `lhr_perception`
  on the C++ core through the binding.
- `test_binding.py` checks the buffer and transform checks of the binding.
- `test_parity.py` writes small bags and runs the parity harness on them.
  One bag has a turning car, tilted mounts and side classification. A drifted
  C++ core must fail.

## Acceptance still required

Python remains the default. Do not make C++ the default before these pass:

1. Parity on the 10/4 Mid-360 bags.
2. The default gate with `detector_impl:=cpp`.
3. Core and node timing on jet-sone, against the issue #372 targets.

The prototype's timing does not measure this implementation.
