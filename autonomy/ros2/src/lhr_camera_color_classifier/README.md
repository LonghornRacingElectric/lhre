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

`gazebo_demo.launch.py` takes `color_classifier_impl:=cpp` (the default) or
`color_classifier_impl:=python`. The switch changes only the package and the
executable. The node name and the parameters stay the same. To run the Python
node:

```bash
./scripts/run_gazebo_demo.sh enable_stereo_camera:=true \
  enable_camera_color_classifier:=true color_classifier_impl:=python
```

Gazebo starts the classifier from one place for both perception branches
(`sim` and `lidar`), so one switch covers both. `mvs_demo.launch.py` starts no
camera nodes, so it has no `color_classifier_impl` switch.

## Where the parts live

- **Core** (`classifier_core`, no ROS). `classifier.hpp` holds the parameters
  in `ClassifierConfig` and ports `annotate_regions`. `debug_image` decodes
  the frame, segments it with `lhr_perception_common`, and draws the boxes and
  labels. It returns packed RGB rows. It throws `std::invalid_argument` with
  Python's message for a frame that the node drops.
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
in C++. jet-sone runs 4.6 in Python and JetPack's 4.8 in C++. These pairs round
saturation differently for some colors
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
  --sim-time --bag <gate bag with stereo on> --input /lhr/sensor/zed2i/left/image_rect \
  --output /lhr/perception/cone_colors/debug_image
```

Run both on jet-sone at stock clocks
([timing harness](../lhr_cpp/README.md#timing-harness)). The core timing
includes the Python adapter, which builds an `Image` message for each output.
The node publishes once for each image, so the answered count applies.

Results on 2026-12-23 on jet-sone, in MAXN at stock clocks, on three recorded
Gazebo runs (1026 images of 1280 x 720):

| Per image | Python | C++ |
| --- | --- | --- |
| Node, CPU | 84.8 ms | 81.9 ms |
| Node, peak memory | 221 MiB | 91 MiB |
| Core, time p50 / p99 | 9.3 / 10.3 ms | 9.6 / 10.2 ms |
| Core, mean CPU | 33.6 ms | 42.3 ms |

**The port saves memory, but almost no CPU.** OpenCV does most of the work in
both nodes, and it divides each frame over all 12 CPU cores, which costs CPU.
On jet-sone, the two versions also use different OpenCV builds: JetPack's 4.8
in C++ and 4.6 in Python. We also measured the calls without the harness, on 60
of the same images (mean of two runs):

| Per image, no harness | Python | C++ |
| --- | --- | --- |
| Decode, classify and annotate, 12 OpenCV threads, time | 11.3 ms | 7.9 ms |
| Decode, classify and annotate, 12 OpenCV threads, CPU | 42.5 ms | 41.0 ms |
| `classify_regions`, 12 OpenCV threads, CPU | 31.7 ms | 40.0 ms |
| Decode, classify and annotate, 1 OpenCV thread, time | 23.2 ms | 17.1 ms |
| Decode, classify and annotate, 1 OpenCV thread, CPU | 22.7 ms | 17.1 ms |

Compare Python and C++ only inside one table: the first covers 1026 images
through the harness and its adapter, and the second covers 60 images with
direct calls and one version in each process.

On one thread, C++ used 25% less CPU. This probably comes from the OpenCV build
and not from the port. In the review, both versions used OpenCV 4.6 on an x86
machine, and C++ used between 6% less and 1% more CPU than Python over three
runs. The higher CPU of `classify_regions` in C++ on 12 threads probably comes
from how the 4.8 build divides the work. We did not test both versions with the
same build on the Orin. The port keeps OpenCV's default threads, because
`cv::setNumThreads` changes the whole process and the node can share a
container.

These node numbers use a Fast DDS shared memory segment of 32 MB, so that every
image arrives. The default segment (0.5 MB) cannot hold one image of 2.76 MB.
The images then go over UDP, and best effort loses some of them: the Python
node answered 68% of the images and the C++ node 79%. To get the larger
segment, write this profile to a file, and set `FASTRTPS_DEFAULT_PROFILES_FILE`
to its path for every process:

```xml
<?xml version="1.0" encoding="UTF-8" ?>
<profiles xmlns="http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles">
  <transport_descriptors>
    <transport_descriptor>
      <transport_id>shm</transport_id>
      <type>SHM</type>
      <segment_size>33554432</segment_size>
      <port_queue_capacity>8192</port_queue_capacity>
    </transport_descriptor>
    <transport_descriptor><transport_id>udp</transport_id><type>UDPv4</type></transport_descriptor>
  </transport_descriptors>
  <participant profile_name="default" is_default_profile="true">
    <rtps>
      <userTransports><transport_id>shm</transport_id><transport_id>udp</transport_id></userTransports>
      <useBuiltinTransports>false</useBuiltinTransports>
    </rtps>
  </participant>
</profiles>
```

## Tests

- `test_classifier_core` (gtest) covers the boxes and labels, a neutral frame,
  all four encodings with row padding, the inclusive area limit, threshold
  overrides, every malformed frame, invalid settings, unknown colors and the
  default settings. For each color, it also checks the pixels of one box and its
  label: the box is on the edge of the region, and the label is above it in the
  same color. A region at the top of the frame keeps its complete label. The
  conversion of the `<color>_hsv` arrays and its order are tested in
  [lhr_perception_common](../lhr_perception_common/README.md).
- `test_classifier_shell` (gtest) covers parameters (names, types, defaults,
  overrides and rejections), topic names and QoS, and the image view without a
  copy. The file sets `ROS_AUTOMATIC_DISCOVERY_RANGE` to `OFF`, so that two
  runs on one ROS domain do not disturb each other. It also sends frames to the
  running node and reads its topic, with intra-process messages. The node is on
  sim time and gets no clock message:
  - A frame that is not square and has padded rows comes back with its header,
    width and height, packed `rgb8` rows, and the bytes of the core's image.
    The next frame has another header and no region, and it comes back white.
  - A changed `min_region_area` or `blue_hsv` changes the image.
  - Four malformed frames after a good one give no image and one warning. The
    next good frame has another size and gives its own image. No test waits
    5 s for the second warning, so a wrong length of the throttle can stay
    hidden.
- `test_executable.py` runs the installed `camera_color_classifier_cpp` with a
  refused `min_region_area`. It fails if the executable has another name or does
  not find the node in its library. The build does not check that.
- `test_binding.py` checks that `debug_image` refuses data that is not
  contiguous, and a reversed array.
- `test_cpp_core.py` runs the 7 cases of `test_cone_color.py` and
  `test_camera_color_classifier.py` on the C++ core through the binding. It
  also compares seeded frames with Python byte for byte, in all encodings.
- `test_parity.py` writes a small bag and runs the parity harness on it. The
  bag has all four encodings, padded rows, an unsupported encoding and a short
  frame. A drifted C++ core must fail.

## Acceptance

C++ became the default after these passed:

1. Parity on Gazebo stereo bags: 0 of 1026 debug images differ on three bags,
   on hil (amd64) and on jet-sone (arm64).
2. A Gazebo run on hil with `enable_camera_color_classifier:=true`. The camera
   sent 1544 images in 51 s (30.3 Hz in sim time) and the C++ node published
   1544 debug images. The Python node published 1522 of 1524. Both runs used
   the 32 MB segment. With the default segment, the recorder received only 88
   (C++) and 87 (Python) debug images, because the transport lost the rest.
3. Core and node timing on jet-sone. See [Timing](#timing).
