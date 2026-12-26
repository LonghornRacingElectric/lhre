# Shared perception core

This package provides cone-map association, geometry-assisted side labels,
camera color segmentation and rigid transforms.
The LiDAR detector, the camera-LiDAR fusion node and the camera color classifier use it.
The core uses plain C++ types. It has no ROS dependency or global mutable state.

`Cone` contains map-frame x and y coordinates in metres, followed by the observation count.
`Point2` contains x and y coordinates in metres.
`Pose2D` contains a timestamp in nanoseconds, position in metres and yaw in radians.
Side labels use `1` for left, `-1` for right and `0` for unknown.

`update_cone_map` updates the supplied map and returns the number of new cones.
Association uses the nearest available pair inside a strict radius.
Each detection and existing cone can match once per scan.
New cones keep detection order. Equal distances use detection and map indices.
`match_detections` does the same association and adds no cone.
It returns the index of the matched cone for each detection, so its caller can choose what enters the map.

`vehicle_relative_side_vote` weights observations inside the vehicle corridor.
`classify_cone_sides` shares votes along connected boundaries.
Fresh votes restrict proposals to currently observed components.
Degenerate triangulations retain direct votes.
`StableSideLabels` requires repeated observations before acceptance.
A reversal needs twice the initial confirmation count.
`erase` forgets one cone, and the cones after it move up one index.

Two boundary fragments with opposing votes of 0.1 or more never join.
A cone 7 m away gives a vote of about 0.12, so weak noise can merge and real sides stay apart.

## Color segmentation

`cone_color.hpp` checks the HSV settings, decodes ROS image bytes and finds the colored regions.
The camera-LiDAR fusion node and the camera color classifier use it.
`annotate_regions` only draws debug boxes, so it lives in
[lhr_camera_color_classifier](../lhr_camera_color_classifier/README.md), its only user.

- `ImageView` points at the bytes of a ROS image and does not copy them.
  It accepts the `rgb8`, `bgr8`, `rgba8` and `bgra8` encodings and a padded row step.
- `validate_color_config` and the image checks throw `std::invalid_argument`.
  The message names the bad color or image property.
- `default_color_thresholds` gives blue, yellow, then orange.
  `classify_regions` returns regions in threshold order, then in OpenCV label order.
- `decode_image` returns packed RGB bytes, for callers that need an owned copy.
- `color_thresholds` converts the `<color>_hsv` integer arrays of a node's parameters.
  The first bad entry gives the message, in the order of the colors.

`classify_regions` reads the caller's bytes through a `cv::Mat` header.
OpenCV converts BGR input with `COLOR_BGR2HSV` and skips the alpha byte of four-channel input.
A gtest converts all 2^24 colors this way and through packed RGB, and gets the same HSV pixel for each.

## Rigid transforms

`rigid_transform_matrix` takes an x, y, z, w quaternion and a translation in metres.
It returns a 4 x 4 matrix.
It normalizes the quaternion. A zero or non-finite quaternion and a non-finite translation throw.
`rpy_quaternion` gives the x, y, z, w quaternion of a ROS roll, pitch, yaw rotation in radians.

## Dependencies and use

Eigen computes local boundary tangents.
Qhull computes Delaunay edges with the same options as SciPy: `d Qbb Qc Qz Q12 Qt`.
Exactly cocircular cones have no unique triangulation, so another Qhull build can pick other edges.
Measured cone positions are not exactly cocircular.
An alternative triangulator could change which boundaries merge.
The reentrant Qhull API keeps state local to each call.
OpenCV (`core` and `imgproc`) converts colors to HSV, applies the bounds and labels connected regions.

Consumers use this exported target:

```cmake
find_package(lhr_perception_common REQUIRED)
target_link_libraries(your_core PUBLIC lhr_perception_common::perception_common_core)
```

Include `lhr_perception_common/perception.hpp`, `cone_color.hpp` or `transforms.hpp`
from the same directory.
The binding `lhr_perception_common_core` gives the same helpers to launch files, Python tests and tools.
It accepts coordinate sequences and contiguous float64 buffers.
Map updates preserve the caller's list and its existing entry objects.
`DEFAULT_THRESHOLDS` is a dictionary of six HSV bounds for each color.
`classify_regions` accepts a contiguous uint8 buffer of shape (H, W, 3) and such a dictionary.
`decode_image` returns a `memoryview` of shape (H, W, 3).
`rigid_transform_matrix` takes an object with `rotation` and `translation` fields, such as a `geometry_msgs` `Transform`.
It returns the matrix rows as lists.

## Tests

Run these commands from `autonomy/ros2/` in the supported ROS environment:

```bash
colcon build --packages-up-to lhr_perception_common --symlink-install
source install/setup.bash
colcon test --packages-select lhr_perception_common --event-handlers console_direct+
colcon test-result --verbose
```

The gtests cover association limits, ties, corridor limits, fresh evidence and label persistence.
The Python tests run the map, side, color and transform cases on the binding.

The seeded cases compare with `test/parity_golden.json`.
It holds the outputs of the Python helpers that this core replaced (#382).
Labels, counts and region lists must match exactly, in order.
Floats may differ by the least tolerance of the [golden files](../lhr_cpp/README.md#golden-files).
Record the file again only after an intended change of behavior.

The seeded maps include degenerate, duplicate and cocircular cones.
A map with several exactly cocircular cells has no unique Delaunay triangulation.
The tests do not use such maps, because two Qhull builds can give different labels for them.

The seeded images include 480 x 640 frames, every encoding with padded rows and random HSV bounds.
The result can depend on the OpenCV build:

| Machine | OpenCV of the C++ nodes |
| --- | --- |
| CI, Ubuntu 24.04 and the Docker image | 4.6 (Ubuntu) |
| jet-sone (Orin) | 4.8 (JetPack) |

OpenCV 4.6 rounds saturation differently from 4.8 and 4.14 for 6582 of the 2^24 colors.
Saturation then differs by 1, and only when V is 2, 4, 14, 18, 118 or 209.
The default thresholds give the same masks for every color.
A custom saturation bound at one of these values can change a region.
`test_saturation_rounding_follows_the_opencv_build` pins this one known difference.
`lhr_perception_common_core.OPENCV_VERSION` gives the linked version.
The golden file comes from OpenCV 4.6.

`test_cone_color` runs OpenCV on one thread so that TSan checks only this package's code.
OpenCV's TBB thread pool otherwise gives false TSan reports
([why](../lhr_cpp/README.md#sanitizers)). The core itself keeps OpenCV's default threads.
