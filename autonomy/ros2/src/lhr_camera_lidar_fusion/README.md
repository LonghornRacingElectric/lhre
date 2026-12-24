# Camera-LiDAR fusion in C++

This package is the C++ port of the `camera_lidar_fusion` node of
[lhr_perception](../lhr_perception/README.md)
([#373](https://github.com/LonghornRacingElectric/lhre/issues/373)). It has a
C++ core and an rclcpp component shell. The Python node used 1.7 Orin cores in
the 11/29 Gazebo campaign. It also receives the ZED's 2.76 MB images, the
largest messages on the car. Color segmentation is shared with the camera
color classifier and lives in
[lhr_perception_common](../lhr_perception_common/README.md).

Build with `colcon build --symlink-install --packages-up-to lhr_camera_lidar_fusion`.
Run tests with `colcon test --packages-select lhr_camera_lidar_fusion`.
The executable is `camera_lidar_fusion_cpp`, and the component is
`lhr_camera_lidar_fusion::FusionShell`. `gazebo_demo.launch.py` accepts
`fusion_impl:=cpp`, which is the default. Set `fusion_impl:=python` to run the
Python node. The live sensor bench takes its fusion node from the same launch
file, so it also runs C++.
`mvs_demo.launch.py` starts no camera nodes, so it has no `fusion_impl` switch.

The shell keeps the Python node's name (`camera_lidar_fusion`), topics, QoS,
parameter names, types and defaults, and its `1 / process_hz` timer.

## Where the parts live

- **Core** (`fusion_core`, no ROS). `geometry.hpp` ports
  `camera_lidar_geometry.py`: settings and calibration checks, projection,
  region association, namespace resolution and `ColorEvidence`.
  `fusion.hpp` ports the node's logic: the image, camera info and map queues
  (60, 60 and 30 entries), the 2 s history pruning, the resets, the image
  selection of `_process` and both output snapshots. It returns plain
  decisions: for each output marker, its source index and namespace, and the
  deletions as (namespace, ID) pairs. It also returns warnings, the count of
  dropped cones, a reset flag and whether it kept the map.
- **TF.** The shell owns the `tf2_ros::Buffer` (2 s cache) and its
  listener. The core asks for the map-to-optical matrix through a lookup
  callback, so it keeps the Python order of checks and warnings. When the
  core resets, the shell clears the buffer. `clear()` keeps static
  transforms, as in Python.
- **Images.** The shell takes `Image::ConstSharedPtr`. The core queues an
  `ImageView` into the message bytes and keeps the message pointer as its
  owner. Nothing copies the image before segmentation, so the shell can share
  a container with the ZED wrapper (#381).
- **Markers.** The shell keeps the last map that the core accepted. It
  builds each output marker as a copy of that source marker, with the
  namespace and color that the core chose and a zero lifetime. Then it puts a
  `DELETEALL` first, as Python does.
- **Non-finite cones.** `on_map` drops each cone with a NaN or an infinite
  position and keeps the others, as the Python node does
  ([#564](https://github.com/LonghornRacingElectric/lhre/issues/564)). A
  dropped cone loses its color votes. If no cone in a snapshot is finite, the
  core keeps the last map and its stamp. The stamp then stands still, so
  `safety_node` can trip on `PERCEPTION_STALE`.
- **Warnings.** The shell logs every warning through one throttle of 5 s on
  the system clock, as rclpy throttles `_warn`. The count of dropped cones has
  its own throttle of 5 s, because Python logs it from its own line.

The Python `Buffer` also gets the node, so it serves `tf2_frames`. The C++
shell does not pass the node to the buffer, as in
[lhr_lidar_cone_detector](../lhr_lidar_cone_detector/README.md). The C++
buffer clears dynamic transforms on any backward clock jump. Python clears
them only on a jump of more than 1 s. The outputs are the same: the next
tick sees the backward clock, resets the core and clears the buffer. No
lookup occurs between the jump and that tick.

## Parity

`lhr_camera_lidar_fusion.parity:FusionAdapter` feeds both versions the
recorded maps, images, camera info and TF messages, and ticks the timer at
`process_hz`. Both versions use an rclpy TF buffer fed from the bag. The C++
side is the Python node with `CppMethods` in front: every callback, queue,
snapshot and reset runs in the C++ core. Each output holds both published
marker arrays, the warnings, the color labels and the processed stamp.

`parity_tolerances.yaml` has no tolerances. Every field must match exactly.
The core gets this result as follows:

- `math.dist` decides when a reused ID resets its color votes. The core ports
  CPython 3.12's algorithm for it. A square root of the summed squares
  differed from `math.dist` in the last bit on 15% of random pairs. The port
  matched on 200,000 pairs.
- Python compares an integer with a float exactly, also above 2^53 ns. The
  core does the same for the map and camera age limits.
- The core builds with `-ffp-contract=off`, so each product is rounded
  before the addition, as in Python.

NumPy computes the projected sample point and its range with BLAS, which can
add the products in a different order. A pixel or a range can then differ in
the last bit. The node does not publish pixels. Only a cone exactly on a
color region's edge or at exactly `max_color_range_m` can change its match.
The parity outputs of the test bags matched exactly. We did not measure the
pixel values themselves.

```bash
ros2 run lhr_cpp parity --adapter lhr_camera_lidar_fusion.parity:FusionAdapter \
  --tolerances "$(ros2 pkg prefix lhr_camera_lidar_fusion)/share/lhr_camera_lidar_fusion/parity_tolerances.yaml" \
  --sim-time --bag <gate bag with stereo on>
```

## Timing

```bash
ros2 run lhr_cpp timing core --adapter lhr_camera_lidar_fusion.parity:FusionAdapter \
  --sim-time --bag <gate bag with stereo on>
ros2 run lhr_cpp timing node --python lhr_perception/camera_lidar_fusion \
  --cpp lhr_camera_lidar_fusion/camera_lidar_fusion_cpp --sim-time --bag <gate bag with stereo on> \
  --input /lhr/sensor/cones_detected --input /lhr/sensor/zed2i/left/image_rect \
  --input /lhr/sensor/zed2i/left/camera_info --input /tf --input /tf_static \
  --output /lhr/perception/cones_classified
```

Run both on jet-sone at stock clocks
([timing harness](../lhr_cpp/README.md#timing-harness)). The core timing
includes the Python adapter, which converts each message for the binding.
Node mode needs `--sim-time`. On a wall clock, both nodes prune every sim
image as older than 2 s and segment nothing.
The node timing is the cost on the car. The node publishes on a timer, not once
for each input. So read the CPU and the number of outputs, not the kept share.

Results on 2026-12-23 on jet-sone, in MAXN at stock clocks. The bag is one
recorded autocross gate run with stereo on (seed 1, 51 s). Two replays of the
node gave these ranges:

| Node, 53 s replay | Python | C++ |
| --- | --- | --- |
| CPU time | 50.4 s (0.95 of one core) | 26.7 to 27.0 s (0.50 of one core) |
| CPU for each input message | 6.3 ms | 3.3 ms |
| Maps published | 922 to 928 | 1006 |
| Peak memory | 242 to 247 MiB | 75 MiB |

Python misses about 8% of the maps, because its thread is full. C++ publishes
all of them.

| Core call through the adapter, p50 / p99 | Python | C++ |
| --- | --- | --- |
| Timer tick | 39.1 / 105.9 ms | 40.4 / 105.4 ms |
| Map | 49.8 / 709 ms | 51.4 / 726 ms |

The core numbers are almost equal because the adapter converts every marker in
Python on both sides. They do not show the cost of the C++ core.

## Tests

- `test_geometry` (gtest) covers projection limits, the range in three
  dimensions, every calibration rejection, half-open association bounds, every
  settings rejection and its order, `math.dist` and the exact age checks, vote
  windows, ties, ID reuse and the camera age limit.
- `test_fusion_core` (gtest) covers the queue limits and pruning, malformed
  and duplicate maps, NaN and infinite cones, the resets on `DELETEALL`, an
  empty map, map time reversal and clock reversal, stale and future maps, late
  and duplicate images, camera info that does not fit the image, image
  selection order, an invalid image that is newer than a usable one, TF
  retries, camera loss, ambiguous regions and independent cores.
- `test_fusion_shell` (gtest) covers parameters (names, types, defaults,
  overrides and rejections), topic names, QoS and the timer, message decoding
  with each camera info field, the image queue without a copy, TF resets, a
  new map with an older stamp and marker output. It also sends a map, images,
  camera info, `/tf` and `/clock` to the running node with intra-process
  messages. The car moves and turns, and the camera has its own mount. Both
  output topics must match the core's result for the same inputs and
  transform, message for message. Two more tests of the running node have
  expected results that do not come from the core. In the first, each of
  eleven cones depends on one setting. Each case changes one parameter, and
  only the cones of that parameter may change. In the second, an image arrives
  1.8 s late, after the camera turned and the map changed. The node must use
  the map, the camera info and the pose of the image's own time.
- `test_executable.py` runs the installed `camera_lidar_fusion_cpp` with a
  refused vote window. It fails if the executable does not find the node in
  its library, which the build does not check.
- `test_cpp_core.py` runs the 41 Python cases of
  `test_camera_lidar_geometry.py` and `test_camera_lidar_fusion.py` (96 with
  their parameters) on the C++ core through the binding.
- `test_binding.py` checks the Python type checks, buffer checks and
  `math.dist` of the binding.
- `test_parity.py` writes small bags and runs the parity harness on them.
  One bag has a moving, turning car and a tilted camera mount. The other has
  conflicts, a malformed map, NaN and infinite cones, an unsupported encoding,
  a reset and camera loss. A drifted C++ core must fail.

## Acceptance

C++ became the default after these passed:

1. Parity on gate bags with stereo on: 0 of 1006 outputs differ on jet-sone
   (arm64). On hil (amd64), 0 of 3010 outputs differ on three bags.
2. The default gate on hil on 2026-12-23, both versions at `a29cd7ee`: 21 of 21
   runs pass with `fusion_impl:=cpp`, and 21 of 21 with `fusion_impl:=python`.
   The largest cross-track error is 0.353 m with C++ and 0.352 m with Python.
3. Core and node timing on jet-sone. See [Timing](#timing).
