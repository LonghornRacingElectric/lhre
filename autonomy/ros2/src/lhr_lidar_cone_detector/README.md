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

## Acceptance still required

The detector binding and recorded-bag parity adapter are unfinished.
Do not use this branch on the car. Recorded-data parity, the default gate,
sanitizers, and Orin timing must pass before C++ becomes the default.
The prototype's timing does not measure this implementation.
