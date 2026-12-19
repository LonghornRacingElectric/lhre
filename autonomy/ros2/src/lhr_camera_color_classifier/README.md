# Camera color classifier in C++

This package ports the `camera_color_classifier` node of
[lhr_perception](../lhr_perception/README.md) to a C++ core and an rclcpp
component shell (issue #374). The node reads the ZED left image, finds blue,
yellow and orange regions, and publishes a debug image with a labeled box on
each region. It does not change the cone map. The color segmentation is shared
with camera-LiDAR fusion and lives in
[lhr_perception_common](../lhr_perception_common/README.md).

Build with `colcon build --symlink-install --packages-up-to lhr_camera_color_classifier`.
Run tests with `colcon test --packages-select lhr_camera_color_classifier`.
The executable is `camera_color_classifier_cpp`, and the component is
`lhr_camera_color_classifier::ClassifierShell`.

The shell keeps the Python node's name (`camera_color_classifier`), its topics
and their sensor-data QoS (depth 5, best effort, volatile), and its parameters:

| Parameter | Type | Default |
| --- | --- | --- |
| `min_region_area` | integer | `25` |
| `blue_hsv` | integer array | `[100, 100, 50, 130, 255, 255]` |
| `yellow_hsv` | integer array | `[20, 100, 50, 35, 255, 255]` |
| `orange_hsv` | integer array | `[5, 100, 50, 19, 255, 255]` |

Bad parameters stop the node at startup with the Python node's messages.

## The launch switch

`gazebo_demo.launch.py` takes `color_classifier_impl:=python` (the default) or
`color_classifier_impl:=cpp`. The switch changes only the package and the
executable. The node name and the parameters stay the same:

```bash
./scripts/run_gazebo_demo.sh enable_stereo_camera:=true \
  enable_camera_color_classifier:=true color_classifier_impl:=cpp
```

Gazebo starts the classifier from one place for both perception branches
(`sim` and `lidar`), so one switch covers both. `mvs_demo.launch.py` starts no
camera nodes, so it has no `color_classifier_impl` switch.

## Where the parts live

- **Core** (`classifier_core`, no ROS). `classifier.hpp` holds the
  parameters in `ClassifierConfig`, converts the `<color>_hsv` arrays, and
  ports `annotate_regions`. `debug_image` decodes the frame, segments it with
  `lhr_perception_common`, and draws the boxes and labels. It returns packed
  RGB rows. It throws `std::invalid_argument` with Python's message for a
  frame that the node drops.
- **Images.** The shell takes `Image::ConstSharedPtr` and gives the core a
  view of the message bytes. Segmentation reads those bytes without a copy.
  The one copy is the output buffer, which the shell moves into the published
  message. So the shell can share a container with the ZED wrapper (#381).
- **Warnings.** The shell logs a dropped frame through one throttle of 5 s
  on the system clock, as rclpy does.

The shell converts the `<color>_hsv` parameters with `color_thresholds` from
[lhr_perception_common](../lhr_perception_common/README.md), the same code that
[lhr_camera_lidar_fusion](../lhr_camera_lidar_fusion/README.md) uses.

## Parity

`lhr_camera_color_classifier.parity:ClassifierAdapter` feeds both versions
the recorded left images. The Python side runs the original node's
`_image_cb`. The C++ side is the same node with `CppMethods` in front, so
the callback runs in the C++ core. Each output holds the published debug
images (header, size, encoding, step and every byte) and the warnings.

`parity_tolerances.yaml` has no tolerances. Every byte must match exactly.
The dev Docker image runs pip's OpenCV 4.14 in Python and Ubuntu's OpenCV 4.6
in C++. The two round saturation differently for some colors
([details](../lhr_perception_common/README.md)). The default thresholds give
the same masks for every color. A custom saturation bound at some values can
change a region. With the two versions, the seeded test frames matched byte
for byte, labels and boxes included.

```bash
ros2 run lhr_cpp parity --adapter lhr_camera_color_classifier.parity:ClassifierAdapter \
  --tolerances "$(ros2 pkg prefix lhr_camera_color_classifier)/share/lhr_camera_color_classifier/parity_tolerances.yaml" \
  --sim-time --bag <gate bag with stereo on>
```

## Timing

```bash
ros2 run lhr_cpp timing core --adapter lhr_camera_color_classifier.parity:ClassifierAdapter \
  --sim-time --bag <gate bag with stereo on>
ros2 run lhr_cpp timing node --python lhr_perception/camera_color_classifier \
  --cpp lhr_camera_color_classifier/camera_color_classifier_cpp \
  --bag <gate bag with stereo on> --input /lhr/sensor/zed2i/left/image_rect \
  --output /lhr/perception/cone_colors/debug_image
```

Run both on jet-sone at stock clocks
([timing harness](../lhr_cpp/README.md#timing-harness)). The core timing
includes the Python adapter, which builds an `Image` message for each output.
The node publishes once for each image, so the answered count applies.

Numbers pending: jet-sone (MAXN, stock clocks), before and after.

## Tests

- `test_classifier_core` (gtest) covers the boxes and labels, a neutral frame,
  all four encodings with row padding, the inclusive area limit, threshold
  overrides, every malformed frame, invalid settings, unknown colors and
  parameter conversion order.
- `test_classifier_shell` (gtest) covers parameters (names, types, defaults,
  overrides and rejections), topic names and QoS, the image view without a
  copy, the output header and layout, padded rows and dropped frames.
- `test_cpp_core.py` runs the 7 cases of `test_cone_color.py` and
  `test_camera_color_classifier.py` on the C++ core through the binding. It
  also compares seeded frames with Python byte for byte, in all encodings.
- `test_parity.py` writes a small bag and runs the parity harness on it. The
  bag has all four encodings, padded rows, an unsupported encoding and a short
  frame. A drifted C++ core must fail.

## Acceptance still required

Python remains the default. Do not make C++ the default before these pass:

1. Parity on Gazebo stereo bags, with `--sim-time`.
2. A Gazebo run with `enable_camera_color_classifier:=true` that publishes at
   the camera rate.
3. Core and node timing on jet-sone (MAXN, stock clocks), before and after,
   recorded in this README.
