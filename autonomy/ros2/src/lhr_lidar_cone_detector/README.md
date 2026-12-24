# LiDAR cone detector in C++

This package is the C++ port of the Python `lidar_cone_detector`
([#372](https://github.com/LonghornRacingElectric/lhre/issues/372)). It
separates cone detection from the ROS 2 component. Shared mapping and side
classification live in
[lhr_perception_common](../lhr_perception_common/README.md).

Build with `colcon build --symlink-install --packages-up-to lhr_lidar_cone_detector`.
Run tests with `colcon test --packages-select lhr_lidar_cone_detector`.
The executable is `lidar_cone_detector_cpp`. Both demo launches accept
`detector_impl:=cpp`, which is the default. Set `detector_impl:=python`
to run the Python node.

The core preserves scan-time filtering, bounded scan stacking, connected
clusters, map association, and side confirmation. The shell retains pending
scans until their transforms arrive. It takes point clouds by shared pointer.
It builds the debug markers on `/lhr/perception/debug` only when the topic
has a subscriber. With each map it publishes the receive time of the scan
behind the map on `/lhr/sensor/cones_detected/scan_received`, as the
Python node does.

## Deskew

The core deskews a cloud with point times, as the Python node does
([deskew](../lhr_perception/README.md#deskew)). The shell reads the float64
`timestamp` field of the Mid-360 driver. It refuses a `timestamp` field of
another type, and it drops a point whose time is not finite. It waits for
the `map <- base_link` poses at the earliest and latest point time. It
drops a cloud with a point time more than 1 s from its stamp. The core
takes the times and the two poses as a `Deskew`. It filters each point in
`base_link` at its own time, then moves the point to `map` with the pose at
that time. A cloud without the field takes the old path.

## Ground model

The core ports the Python node's per-scan ground fit
([lhr_perception](../lhr_perception/README.md)) step for step, in
`ground_plane.hpp`. With `ground_model` `plane`, the default, the core
fits a plane to each scan in base_link. It then cuts the
`ground_z_min`..`ground_z_max` band above that plane, so body roll and
pitch cannot lift the ground into the band. If the fit is rejected, the
core uses the fixed base_link band for that scan. `ground_model` `band`
always uses the fixed band. The plane needs `height_filter_frame`
`base_link`. The node refuses `sensor` with the plane at startup.

The shell declares `ground_model` and the ten `ground_fit_*` parameters
with the Python node's names, types and defaults. In plane mode it
publishes one JSON record for each processed scan on
`/lhr/perception/ground_plane` (`std_msgs/String`, depth 100). The record
has the Python node's keys: `stamp_ns`, `reason`, `roll_rad`, `pitch_rad`,
`offset_m`, `candidates`, `inliers`, `frames` and `fallbacks`. A value
that is not finite is `null`. Band mode has no such publisher. The shell
logs one line every 5 s for each kind of fit (used or rejected), on the
steady clock.

The car's own box comes from the core's `car_box()` of
`lhr_vehicle::load_vehicle()`'s dimensions. Its front is
`body_front_x_m() + 0.25` m. `test_binding.py` checks it against the Python
node's `car_box()`.

The core also keeps `last_scan`: the newest scan's detections and stamp,
before the map merges them. Offline tools such as `evaluate_recordings`
score these on the Python node.

## Parity

`lhr_lidar_cone_detector.parity:DetectorAdapter` feeds both detectors the
recorded clouds, odometry and TF messages. `/tf` is optional. The 10/4
Mid-360 bags have no `/tf`. Their `/tf_static` gives the mount, and their
odometry gives the pose. Each side is the real Python node, made with
`parameter_overrides` in its own rclpy context, so it checks the parameters
as the node does. The adapter replaces only its publishers, clock
and logger. The C++ side replaces the node's algorithms with the core and
keeps the Python node's scan queue and its scan-time transform lookups. On
each timer tick the adapter passes the same point times and poses to both
sides, and compares the cone map, the side labels and votes,
the last scan time, the last scan's detections, the ground record and both
marker outputs.

`parity_tolerances.yaml` allows an absolute error of `1e-12` m on map and
marker positions, and `1e-12` on side votes. NumPy and the C++ core add the
transform products in a different order. On the rotated test bag, positions
differed by up to `3.6e-15` m and votes by up to `2.2e-16`. The votes come
from the positions. One scan's detections in `last_scan` differed by up to
`1.1e-14` m, with the same `1e-12` m limit. The ground fit sums its points in
a different order from NumPy's pairwise mean and `einsum`. On the tilted
test bag, the record's `offset_m` differed by up to `1.3e-15` m, and
`roll_rad` and `pitch_rad` by up to `1.6e-16` rad. Each has a `1e-12` limit.
Counts, side labels, fit reasons and all other fields must match exactly.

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
  --input /lhr/lidar/points --input /lhr/vehicle/odom --input /tf_static \
  --output /lhr/sensor/cones_detected
```

Node mode replays only the `--input` topics. Without `/tf_static`, neither
node gets the mount with the default `sensor_transform_source` `tf`, and both
process 0 clouds. Add `--input /tf` for a bag that has `/tf`.

Run both on jet-sone at stock clocks
([timing harness](../lhr_cpp/README.md#timing-harness)).

Result on jet-sone, 2026-12-19, at stock clocks and MAXN, on the three
10/4 bags (503 clouds):

| Node | Clouds answered | CPU per cloud | Peak RSS |
| --- | --- | --- | --- |
| Python | 435 of 503 | 92 ms | 181 MiB |
| C++ | 503 of 503 | 6.5 ms | 38 MiB |

The Python core tick takes 136 ms at p50, more than the 100 ms scan
period, so the Python node skips clouds. Core mode runs the C++ core inside
the Python node's adapter, so its C++ tick (28 ms at p50) includes the
Python shell. Use node mode for the C++ node's cost.

## Tests

- `test_detector_core` (gtest) covers range and height limits, sensor-frame
  height limits in float32 as NumPy compares them, ranges from the sensor and
  not from `base_link`, the car box and body exclusion, scan stacking and
  history limits, duplicates, transitive clusters, the cluster radius in every
  direction, cone size limits, the merge radius, side confirmations, the
  correction of a wrong side, the boundary gap angle, a scan whose points
  share one time, a turn during the scan of a pitched or rolled car and
  independent detector instances. After a time jump back, the map and the
  sides must start again.
- `test_ground_plane` (gtest) covers the fit's fallbacks (empty, too few
  candidates and inliers, points on a line or a narrow strip, tilt and offset
  at their limits), the trim passes, the candidate ring, window and car box,
  subsampling, heights normal to the plane, each refused threshold and the
  JSON record. It also covers the core with each ground model, the band
  fallback counts and `last_scan`.
- `test_detector_shell` (gtest) covers parameters, topic names and QoS,
  the ground topic and settings, cloud decoding, transforms, the bounded
  pending-scan queue, late and infinite poses, the configured mount, marker
  replacement and the debug markers for a subscriber. The points of a cloud
  can have their times in any order. A cloud without a frame or a stamp must
  not remove the scans that wait before it. The test also runs the node on
  its topics, with intra-process messages and sim time. A car at 12 m/s turns
  between two rows of cones on sloped ground, and its mount moves. Each pose
  arrives one timer tick after its scan. The node must then publish one cone
  map, one receive time and one ground record for each scan. The markers must
  show each cone within 1 mm of its place and with its side.
- `test_executable.py` runs the installed `lidar_cone_detector_cpp` with a
  refused rate. It fails if the executable does not find the node in its
  library, which the build does not check.
- `test_cpp_core.py` runs the 57 Python cases of `test_detector`,
  `test_stacking`, `test_side_recovery`, `test_unclassified_mode`,
  `test_ground_plane` and `test_ground_model` from `lhr_perception` on the
  C++ core through the binding. The ground cases import
  `test/cpp_ground_plane.py` in place of the Python module. It
  gives the same API on the C++ fit, so the cases also check the C++
  defaults and reason names against the Python tables.
- `test_binding.py` checks the buffer and transform checks of the binding.
  It also checks the core's `car_box()` against the Python node's.
- `test_parity.py` writes small bags and runs the parity harness on them.
  One bag has a turning car, tilted mounts and side classification. One has
  a rolled and pitched body, where the default plane fit cuts the heights.
  One has no `/tf`, as the 10/4 bags.
  A drifted C++ core must fail. The binding's defaults must match the
  Python node's parameters.

## Acceptance

C++ became the default after these passed:

1. Parity on the 10/4 Mid-360 bags: 0 differences on all three.
2. The default gate on jet-sone at stock clocks, on main at `d517919f`:
   21 of 21 runs pass with `detector_impl:=cpp`, and 21 of 21 with
   `detector_impl:=python`
   ([results](https://github.com/LonghornRacingElectric/lhre/issues/372#issuecomment-7902129366)).
3. Core and node timing on jet-sone, against the issue #372 targets. See
   [Timing](#timing).

The prototype's timing does not measure this implementation.

## Measure scan processing in replay

Pass `trace_replay_lineage:=true` to the headroom harness or Gazebo launch.
The default is `false`. The detector then logs the stamp of each scan that it
processed and the stamp of the cone map that it published, in nanoseconds:

```text
LHR_HEADROOM_SCAN scan_ns=1000000000 map_ns=2100000000
```

`map_ns` is zero if the detector published no map. The headroom report uses
these stamps to link the scan to drive commands.
See the [headroom instructions](../../../testing/2026-12-05-orin-headroom/README.md#how-to-rerun).
