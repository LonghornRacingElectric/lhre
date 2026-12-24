# Camera color classifier in C++

This package holds the `camera_color_classifier` node: a C++ core and an rclcpp
component shell ([#374](https://github.com/LonghornRacingElectric/lhre/issues/374)).
The node reads the ZED left image, finds blue, yellow and orange regions, and
publishes a debug image with a labeled box on each region. It does not change
the cone map. The color segmentation is shared with camera-LiDAR fusion and
lives in [lhr_perception_common](../lhr_perception_common/README.md).

Build with `colcon build --symlink-install --packages-up-to lhr_camera_color_classifier`.
Run tests with `colcon test --packages-select lhr_camera_color_classifier`.
The executable is `camera_color_classifier_cpp`, and the component is
`lhr_camera_color_classifier::ClassifierShell`. `gazebo_demo.launch.py` starts
the node with `enable_camera_color_classifier:=true`, for both perception
branches (`sim` and `lidar`):

```bash
./scripts/run_gazebo_demo.sh enable_stereo_camera:=true enable_camera_color_classifier:=true
```

`mvs_demo.launch.py` starts no camera nodes.

The node subscribes to `/lhr/sensor/zed2i/left/image_rect` and publishes
`/lhr/perception/cone_colors/debug_image`. Both use the sensor-data QoS (depth 5,
best effort, volatile). The parameters are:

| Parameter | Type | Default |
| --- | --- | --- |
| `min_region_area` | integer | `25` |
| `blue_hsv` | integer array | `[100, 100, 50, 130, 255, 255]` |
| `yellow_hsv` | integer array | `[20, 100, 50, 35, 255, 255]` |
| `orange_hsv` | integer array | `[5, 100, 50, 19, 255, 255]` |

A bad parameter stops the node at startup with a message that names it.

## Where the parts live

- **Core** (`classifier_core`, no ROS). `classifier.hpp` holds the parameters
  in `ClassifierConfig` and draws the regions with `annotate_regions`.
  `debug_image` decodes the frame, segments it with `lhr_perception_common`, and
  draws the boxes and labels. It returns packed RGB rows. It throws
  `std::invalid_argument` for a frame that the node drops.
- **Images.** The shell takes `Image::ConstSharedPtr` and gives the core a
  view of the message bytes. Segmentation reads those bytes without a copy.
  The one copy is the output buffer, which the shell moves into the published
  message. So the shell can share a container with the ZED wrapper (#381).
- **Warnings.** The shell logs a dropped frame through one throttle of 5 s
  on the system clock.

The shell converts the `<color>_hsv` parameters with `color_thresholds` from
[lhr_perception_common](../lhr_perception_common/README.md), the same code that
[lhr_camera_lidar_fusion](../lhr_camera_lidar_fusion/README.md) uses.

## Parity

`lhr_camera_color_classifier.parity:ClassifierAdapter` feeds the core the
recorded left images. Each output holds the published debug image (header, size,
encoding, step and a digest of each row) and the warnings. Use it to show that a
change to the core keeps its outputs: record them before the change and compare
after it.
`parity_tolerances.yaml` has no tolerances, so every byte must match exactly.

```bash
ros2 run lhr_cpp parity --adapter lhr_camera_color_classifier.parity:ClassifierAdapter \
  --sim-time --bag <gate bag with stereo on> --record before.json
# Change the core and build, then:
ros2 run lhr_cpp parity --adapter lhr_camera_color_classifier.parity:ClassifierAdapter \
  --tolerances "$(ros2 pkg prefix lhr_camera_color_classifier)/share/lhr_camera_color_classifier/parity_tolerances.yaml" \
  --sim-time --bag <gate bag with stereo on> --reference before.json
```

Record and compare on machines with the same OpenCV version. Some versions round
saturation differently for some colors
([details](../lhr_perception_common/README.md)). The default thresholds give the
same masks for every color. A custom saturation bound at some values can change a
region.

## Timing

```bash
ros2 run lhr_cpp timing core --adapter lhr_camera_color_classifier.parity:ClassifierAdapter \
  --sim-time --bag <gate bag with stereo on> --report before.json
ros2 run lhr_cpp timing node \
  --node lhr_camera_color_classifier/camera_color_classifier_cpp \
  --sim-time --bag <gate bag with stereo on> --input /lhr/sensor/zed2i/left/image_rect \
  --output /lhr/perception/cone_colors/debug_image
```

Run both on jet-sone at stock clocks, before a change and after it. Give the
report of the first run to the second as `--baseline before.json`
([timing harness](../lhr_cpp/README.md#timing-harness)). The core timing
includes the Python adapter, which builds an `Image` message for each output.
The node publishes once for each image, so the answered count applies.

Results on 2026-12-23 on jet-sone, in MAXN at stock clocks, on three recorded
Gazebo runs (1026 images of 1280 x 720):

| Per image | Result |
| --- | --- |
| Node, CPU | 81.9 ms |
| Node, peak memory | 91 MiB |
| Core, time p50 / p99 | 9.6 / 10.2 ms |
| Core, mean CPU | 42.3 ms |

The Python node that this one replaced used 84.8 ms of CPU for each image and
221 MiB, so the port saved memory, but almost no CPU. OpenCV does most of the
work, and it divides each frame over all 12 CPU cores, which costs CPU. The
direct calls without the harness, on 60 of the same images (mean of two runs),
show it:

| Decode, classify and annotate | Time | CPU |
| --- | --- | --- |
| 12 OpenCV threads | 7.9 ms | 41.0 ms |
| 1 OpenCV thread | 17.1 ms | 17.1 ms |

The node keeps OpenCV's default threads, because `cv::setNumThreads` changes the
whole process and the node can share a container.

These node numbers use a Fast DDS shared memory segment of 32 MB, so that every
image arrives. The default segment (0.5 MB) cannot hold one image of 2.76 MB.
The images then go over UDP, and best effort loses some of them: the node
answered 79% of the images. To get the larger segment, write this profile to a
file, and set `FASTRTPS_DEFAULT_PROFILES_FILE` to its path for every process:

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
- `test_debug_image.py` runs the boxes and labels, the error messages, the
  defaults and the buffer checks on the core through the binding. It also
  compares seeded frames, in all encodings, with `parity_golden.json`.
- `test_camera_color_classifier.py` gives an `Image` message to
  `ClassifierReplay`, the core with the messages of the shell and no node.
- `test_parity.py` replays a small bag and compares it with
  `parity_golden.json`. The bag has all four encodings, padded rows, an
  unsupported encoding and a short frame. A drifted C++ core must fail.

`parity_golden.json` was recorded from the Python core before its removal
([golden files](../lhr_cpp/README.md#golden-files)).

## Acceptance

C++ replaced the Python node after these passed:

1. Parity with the Python node on Gazebo stereo bags: 0 of 1026 debug images
   differ on three bags, on hil (amd64) and on jet-sone (arm64).
2. A Gazebo run on hil with `enable_camera_color_classifier:=true`. The camera
   sent 1544 images in 51 s (30.3 Hz in sim time), and the node published 1544
   debug images. The run used the 32 MB segment. With the default segment, the
   recorder received only 88 debug images, because the transport lost the rest.
3. Core and node timing on jet-sone. See [Timing](#timing).
