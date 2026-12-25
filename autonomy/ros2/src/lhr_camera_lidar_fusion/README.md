# Camera-LiDAR fusion in C++

This package holds the `camera_lidar_fusion` node. The node gives the LiDAR
cones the colors that the left ZED camera sees. It publishes two maps, and
neither waits for the camera. `/lhr/perception/cones_fused` shows the measured
colors. `/lhr/perception/cones_classified` gives the planner a side for each
cone. The node has a C++ core and an rclcpp component shell, because it
receives the ZED's 2.76 MB images, the largest messages on the car
([#373](https://github.com/LonghornRacingElectric/lhre/issues/373)). Color
segmentation is shared with the camera color classifier and lives in
[lhr_perception_common](../lhr_perception_common/README.md).

Build with `colcon build --symlink-install --packages-up-to lhr_camera_lidar_fusion`.
Run tests with `colcon test --packages-select lhr_camera_lidar_fusion`.
The executable is `camera_lidar_fusion_cpp`, and the component is
`lhr_camera_lidar_fusion::FusionShell`. `gazebo_demo.launch.py` starts the
node, and the live sensor bench uses the same launch file.
`mvs_demo.launch.py` starts no camera nodes.

The parameters and their defaults are the fields of `FusionConfig` in
`geometry.hpp`. Python code reads them from
`lhr_camera_lidar_fusion.defaults.FUSION_DEFAULTS`, so there is one source. The
timer period is `1 / process_hz`.

## Where the parts live

- **Core** (`fusion_core`, no ROS). `geometry.hpp` has the settings and
  calibration checks, projection, region association, namespace resolution
  and `ColorEvidence`. `fusion.hpp` has the node's logic: the image, camera
  info and map queues (60, 60 and 30 entries), the 2 s history pruning, the
  resets, the image selection of each tick and both output snapshots. It
  returns plain decisions: for each output marker, its source index and
  namespace, and the deletions as (namespace, ID) pairs. It also returns
  warnings, the count of dropped cones, a reset flag and whether it kept the
  map.
- **TF.** The shell owns the `tf2_ros::Buffer` (2 s cache) and its
  listener. The core asks for the map-to-optical matrix through a lookup
  callback, only after the calibration passes its check. When the core
  resets, the shell clears the buffer. `clear()` keeps static transforms.
- **Images.** The shell takes `Image::ConstSharedPtr`. The core queues an
  `ImageView` into the message bytes and keeps the message pointer as its
  owner. Nothing copies the image before segmentation, so the shell can share
  a container with the ZED wrapper (#381).
- **Association.** The core projects one point on the axis of each cone, at
  `sample_height_m`. The point matches each color region with a bounding box,
  grown by `pixel_margin`, that holds it. A stripe divides the color of a small
  cone into two regions, and the two stripes of a large cone make three
  regions. Near the car, one point matches all of them
  ([#616](https://github.com/LonghornRacingElectric/lhre/issues/616)). A cone
  gets a color only under these conditions:
  - All its regions have the same color.
  - No other cone matches one of these regions. So cones of one color that
    touch in the image stay unknown, because the core cannot tell if one of
    them has another color.
  - Together, the regions are not wider than a cone at that distance, plus
    `pixel_margin`. The limit is `kMaxConeWidthM`, 0.403 m, the diagonal of the
    base of a large cone. It refuses wide regions, for example shadows that
    look blue in low sun.
- **Markers.** The shell keeps the last map that the core accepted. It
  builds each output marker as a copy of that source marker, with the
  namespace and color that the core chose and a zero lifetime. Then it puts a
  `DELETEALL` first, because a depth-one subscriber can miss a deletion.
- **Non-finite cones.** `on_map` drops each cone with a NaN or an infinite
  position and keeps the others
  ([#564](https://github.com/LonghornRacingElectric/lhre/issues/564)). A
  dropped cone loses its color votes. If no cone in a snapshot is finite, the
  core keeps the last map and its stamp. The stamp then stands still, so
  `safety_node` can trip on `PERCEPTION_STALE`.
- **Stamps in the future.** The shell drops an image or a camera info with a
  stamp of more than 0.1 s ahead of its clock, and logs a warning. The core
  keeps the newest stamp and drops older images. So one image 3 s ahead turned
  the colors off for 2.6 s, with no warning
  ([#611](https://github.com/LonghornRacingElectric/lhre/issues/611)). The
  limit is 0.1 s for these reasons:
  - A delay makes a stamp old. Only a second clock, for example in the camera
    computer, puts a stamp ahead. With one time sync, two clocks should differ
    by much less than 0.1 s.
  - At 5 m/s, a lead of 0.1 s is an error of 0.5 m in the pose of the camera.
    Colors from a larger lead can go to the wrong cone.
  - A stamp under the limit hides images for at most 0.1 s. The colors stay for
    `camera_max_age_sec`, which is 0.5 s.

  A map with a stamp in the future keeps its cones, because the planner needs
  them with or without colors. Before the first `/clock` message, the shell
  has no time to compare with and drops nothing.
- **Warnings.** The shell logs the warnings of the core through one throttle
  of 5 s on the system clock. The count of dropped cones and the stamps in the
  future have their own throttles of 5 s, so another warning cannot hide them.
- **ID reuse.** An ID that moves more than `id_reset_distance_m` loses its
  votes. The distance uses the algorithm of Python's `math.dist`, which
  corrects its rounding errors. A square root of the summed squares differed
  from it in the last bit on 15% of random pairs.
- **Age limits.** The core compares integer nanoseconds with the map and
  camera age limits exactly, also above 2^53 ns.

The shell does not pass the node to the TF buffer, as in
[lhr_lidar_cone_detector](../lhr_lidar_cone_detector/README.md), so it serves no
`tf2_frames`. The buffer clears its dynamic transforms on any backward jump
of `/clock`. The next tick sees the backward clock, and then the core resets
too. A step back of the system clock does the same through the core alone. The
timer runs on a [steady clock](../../README.md#clocks-on-the-car), so that tick
comes in time. After a step forward of more than `camera_max_age_sec`, the
colors are too old. Each cone then keeps its LiDAR side until new images arrive.

## Parity

`lhr_camera_lidar_fusion.parity:FusionAdapter` feeds the core the recorded
maps, images, camera info and TF messages, and ticks the timer at
`process_hz`. Each output holds both published marker arrays, the warnings, the
color labels and the processed stamp. Use it to show that a change to the core
keeps its outputs: record them before the change and compare after it.
`parity_tolerances.yaml` has no tolerances, so every field must match exactly.

```bash
ros2 run lhr_cpp parity --adapter lhr_camera_lidar_fusion.parity:FusionAdapter \
  --sim-time --bag <gate bag with stereo on> --record before.json
# Change the core and build, then:
ros2 run lhr_cpp parity --adapter lhr_camera_lidar_fusion.parity:FusionAdapter \
  --tolerances "$(ros2 pkg prefix lhr_camera_lidar_fusion)/share/lhr_camera_lidar_fusion/parity_tolerances.yaml" \
  --sim-time --bag <gate bag with stereo on> --reference before.json
```

`FusionReplay` in the same module is the core with a TF buffer and the output
messages, but no node. A test can drive it with ROS messages.

## Timing

```bash
ros2 run lhr_cpp timing core --adapter lhr_camera_lidar_fusion.parity:FusionAdapter \
  --sim-time --bag <gate bag with stereo on> --report before.json
ros2 run lhr_cpp timing node --node lhr_camera_lidar_fusion/camera_lidar_fusion_cpp \
  --sim-time --bag <gate bag with stereo on> \
  --input /lhr/sensor/cones_detected --input /lhr/sensor/zed2i/left/image_rect \
  --input /lhr/sensor/zed2i/left/camera_info --input /tf --input /tf_static \
  --output /lhr/perception/cones_classified
```

Run both on jet-sone at stock clocks, before a change and after it. Give the
report of the first run to the second as `--baseline before.json`
([timing harness](../lhr_cpp/README.md#timing-harness)). The core timing
includes the Python adapter, which converts each message for the binding, so it
does not show the cost of the core alone.
Node mode needs `--sim-time`. On a wall clock, the node prunes every sim
image as older than 2 s and segments nothing.
The node timing is the cost on the car. The node publishes on a timer, not once
for each input. So read the CPU and the number of outputs, not the kept share.

Results on 2026-12-23 on jet-sone, in MAXN at stock clocks. The bag is one
recorded autocross gate run with stereo on (seed 1, 51 s). Two replays of the
node gave these ranges:

| Node, 53 s replay | Result |
| --- | --- |
| CPU time | 26.7 to 27.0 s (0.50 of one core) |
| CPU for each input message | 3.3 ms |
| Maps published | 1006 |
| Peak memory | 75 MiB |

The Python node that this one replaced used 50.4 s of CPU time on the same bag
and missed about 8% of the maps.

## Tests

- `test_geometry` (gtest) covers projection limits, the range in three
  dimensions, every calibration rejection, half-open association bounds, the
  regions of a striped cone, regions that are too wide or hold another cone,
  every settings rejection and its order, `math.dist` and the exact age checks,
  vote windows, ties, ID reuse and the camera age limit.
- `test_striped_cones` (gtest) draws the four kinds of cones with their stripes
  as the car's camera sees them. Each cone must get its color at each distance
  from 3 m to 14.5 m, in steps of 0.5 m. Farther away, the largest region of a
  small cone can have fewer pixels than `min_region_area`.
- `test_fusion_core` (gtest) covers the queue limits and pruning, malformed
  and duplicate maps, NaN and infinite cones, the resets on `DELETEALL`, an
  empty map, map time reversal and clock reversal, stale and future maps, late
  and duplicate images, camera info that does not fit the image, image
  selection order, an invalid image that is newer than a usable one, TF
  retries, camera loss, ambiguous regions and independent cores.
- `test_fusion_shell` (gtest) covers parameters (names, types, defaults,
  overrides and rejections), topic names, QoS and the timer, message decoding
  with each camera info field, the image queue without a copy, TF resets, a
  new map with an older stamp, the clock, the log throttles, marker output and
  a viewer that subscribes late. It also sends a map, images, camera info,
  `/tf` and `/clock` to the running node with intra-process messages. The car
  moves and turns, and the camera has its own mount. Both output topics must
  match the core's result for the same inputs and transform, message for
  message. Two more tests of the running node have expected results that do not
  come from the core. In the first, each of eleven cones depends on one
  setting. Each case changes one parameter, and only the cones of that
  parameter may change. In the second, an image arrives 1.8 s late, after the
  camera turned and the map changed. The node must use the map, the camera info
  and the pose of the image's own time.
- `test_executable.py` runs the installed `camera_lidar_fusion_cpp` with a
  refused vote window. It fails if the executable does not find the node in
  its library, which the build does not check.
- `test_camera_lidar_geometry.py` runs the projection, association and color
  evidence cases on the core through the binding.
- `test_camera_lidar_fusion.py` drives the core with ROS messages and a TF
  buffer through `FusionReplay`.
- `test_binding.py` checks the defaults, type checks, buffer checks and
  `math.dist` of the binding.
- `test_parity.py` replays small bags and compares them with
  `parity_golden.json`, recorded from the Python core before its removal
  ([golden files](../lhr_cpp/README.md#golden-files)).
  One bag has a moving, turning car and a tilted camera mount. The other has
  conflicts, a malformed map, NaN and infinite cones, an unsupported encoding,
  a reset and camera loss. A drifted C++ core must fail.

## Acceptance

C++ replaced the Python node after these passed:

1. Parity with the Python node on gate bags with stereo on: 0 of 1006 outputs
   differ on jet-sone (arm64). On hil (amd64), 0 of 3010 outputs differ on three
   bags.
2. The default gate on hil on 2026-12-23 at `a29cd7ee`: 21 of 21 runs pass. The
   largest cross-track error is 0.353 m, and it was 0.352 m with the Python node.
3. Core and node timing on jet-sone. See [Timing](#timing).
