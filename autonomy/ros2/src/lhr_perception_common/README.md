# Shared perception core

This package provides cone-map association, geometry-assisted side labels,
camera color segmentation and rigid transforms.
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

## Color segmentation

`cone_color.hpp` ports `validate_config`, `decode_image` and `classify_regions`
from `lhr_perception/cone_color.py`.
The camera-LiDAR fusion node and the camera color classifier use it.
`annotate_regions` only draws debug boxes, so it lives in
[lhr_camera_color_classifier](../lhr_camera_color_classifier/README.md), its only C++ user.

- `ImageView` points at the bytes of a ROS image and does not copy them.
  It accepts the `rgb8`, `bgr8`, `rgba8` and `bgra8` encodings and a padded row step.
- `validate_color_config` and the image checks throw `std::invalid_argument` with Python's messages.
  The C++ types make Python's type checks unnecessary. The binding runs them.
- `default_color_thresholds` keeps Python's order: blue, yellow, then orange.
  `classify_regions` returns regions in threshold order, then in OpenCV label order.
- `decode_image` returns packed RGB bytes, for callers that need an owned copy.
- `color_thresholds` converts the `<color>_hsv` integer arrays of a node's parameters.
  A wrong length fails at the point where `validate_config` fails, so both nodes keep Python's message order.

`classify_regions` reads the caller's bytes through a `cv::Mat` header.
OpenCV converts BGR input with `COLOR_BGR2HSV` and skips the alpha byte of four-channel input.
Python reverses the channels and drops alpha first.
A gtest converts all 2^24 colors both ways and gets the same HSV pixel for each.

## Rigid transforms

`transforms.hpp` ports `rigid_transform_matrix` from `lhr_perception/transforms.py`.
It takes an x, y, z, w quaternion and a translation in metres, and returns a 4 x 4 matrix.
It normalizes the quaternion. A zero or non-finite quaternion and a non-finite translation throw.

## Dependencies and use

Eigen computes local boundary tangents.
Qhull computes Delaunay edges with the same options as SciPy: `d Qbb Qc Qz Q12 Qt`.
These options give the same edges as SciPy when the triangulation is unique.
Exactly cocircular cones have no unique triangulation, and the edges can then differ ([Tests](#tests)).
An alternative triangulator could change which boundaries merge.
The reentrant Qhull API keeps state local to each call.
OpenCV (`core` and `imgproc`) converts colors to HSV, applies the bounds and labels connected regions.
These are the same functions that the Python helpers call.

Consumers use this exported target:

```cmake
find_package(lhr_perception_common REQUIRED)
target_link_libraries(your_core PUBLIC lhr_perception_common::perception_common_core)
```

Include `lhr_perception_common/perception.hpp`, `cone_color.hpp` or `transforms.hpp`
from the same directory.
The binding `lhr_perception_common_core` exposes the same helpers to Python tests and tools.
It accepts coordinate sequences and contiguous float64 buffers.
Map updates preserve the Python list and its existing entry objects.
`classify_regions` accepts a contiguous uint8 buffer of shape (H, W, 3) and Python's threshold dictionary.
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

The Python tests rerun the existing map, side and color cases against the binding.
Seeded random maps compare the Python and C++ labels directly.
Degenerate, duplicate and cocircular maps also compare their labels directly.
A map with several exactly cocircular cells has no unique Delaunay triangulation.
SciPy's bundled Qhull and Ubuntu's `libqhull` can then pick different edges and different labels.
The tests do not compare such maps. Measured cone positions are not exactly cocircular.
The gtests cover association limits, ties, corridor limits, fresh evidence and label persistence.
No tolerance applies to side labels or association counts.
Map-coordinate comparisons allow absolute and relative errors of `1e-14`.
Floating-point coordinates may differ in the last bit between math libraries.

`test_cone_color_parity.py` compares the color helpers with Python directly.
It uses seeded random images and thresholds, 480 x 640 frames, every encoding with padded rows,
single pixels, all-zero images and regions at the area cutoff.
Region lists must match exactly, in order. Error messages must match too.
The C++ core matches Python exactly when both use the same OpenCV build.
The builds differ by machine:

| Machine | Python | C++ |
| --- | --- | --- |
| CI and Ubuntu 24.04 | 4.6 (apt `python3-opencv`) | 4.6 (Ubuntu) |
| Docker image | 4.14 (pip wheel) | 4.6 (Ubuntu) |
| jet-sone (Orin) | 4.6 (apt `python3-opencv`) | 4.8 (JetPack) |

OpenCV 4.6 rounds saturation differently from 4.8 and 4.14 for 6582 of the 2^24 colors.
Saturation then differs by 1, and only when V is 2, 4, 14, 18, 118 or 209.
The default thresholds give the same masks for every color.
A custom saturation bound at one of these values can change a region.
`test_saturation_rounding_follows_the_opencv_build` checks for exact parity when the versions agree.
When they differ, it checks for this one known difference instead.
Before a parity run on another machine, compare `cv2.__version__` with `lhr_perception_common_core.OPENCV_VERSION`.

`test_cone_color` runs OpenCV on one thread so that TSan checks only this package's code.
OpenCV's TBB thread pool otherwise gives false TSan reports
([why](../lhr_cpp/README.md#sanitizers)). The core itself keeps OpenCV's default threads.

Transform translations must match exactly.
Rotation entries may differ by up to `4e-15`.
NumPy's `norm` sums the quaternion squares in its BLAS order, and that order depends on the CPU.
200,000 seeded quaternions on arm64 gave a largest difference of `1.6e-15`.
