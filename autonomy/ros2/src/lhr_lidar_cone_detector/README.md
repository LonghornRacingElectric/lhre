# LiDAR cone detector

This package is the `lidar_cone_detector` node. It finds cones in LiDAR
clouds and keeps the cone map. It
separates cone detection from the ROS 2 component. Shared mapping and side
classification live in
[lhr_perception_common](../lhr_perception_common/README.md).
[lhr_perception](../lhr_perception/README.md) describes how the node behaves,
with every parameter.

Build with `colcon build --symlink-install --packages-up-to lhr_lidar_cone_detector`.
Run tests with `colcon test --packages-select lhr_lidar_cone_detector`.
The executable is `lidar_cone_detector_cpp`, and the component is
`lhr_lidar_cone_detector::DetectorShell`. Both demo launches start it.

The core preserves scan-time filtering, bounded scan stacking, connected
clusters, [the cone map](#cone-map), and side confirmation. The shell retains pending
scans until their transforms arrive. It takes point clouds by shared pointer.
It builds the debug markers on `/lhr/perception/debug` only when the topic
has a subscriber. With each map it publishes the receive time of the scan
behind the map on `/lhr/sensor/cones_detected/scan_received`.

## Cone map

[The rules](../lhr_perception/README.md#cone-map) say when a cone enters the
map, when it leaves it and when the map starts again. In the core:

- `update_map` matches the detections of a scan with the cones of the map and
  with the candidates in one association. A candidate is a cone with too few
  sightings. The node publishes no candidates.
- `shows_empty` holds the rule for an empty place. `process` keeps a `Beam`
  for each return that can show a place empty. The beam knows its height at
  each distance, and `shows_empty` compares that with the
  [ground](#ground-model) at the place. Each beam starts and ends in `map` at
  its own time, as in [deskew](#deskew). `has_return` finds a return from the
  place, which resets the count.
- `is_old` says whether the car drove too far since the last sighting of a
  cone. `drive_to` counts the distance. `Evidence` holds what speaks against
  each cone since its last sighting.
- `cone_ids` has the ID of each cone. The shell uses it as the marker ID.
- `observe_mission`, `observe_selection` and `observe_odometry` tell the core about
  a reset, a new mission or a jump. Each returns whether it cleared the map. `clear`
  does it directly.

After a clear, the shell drops the scans that wait for a transform and
publishes the empty map. After a jump it also clears the TF buffer, because
tf2 would interpolate between the two origins. Static transforms stay.

## Python modules

The node uses no Python. Launch files, tools and tests use the core through
its binding, `lhr_lidar_cone_detector_core`, and these modules:

- `config.py` builds the core's configuration from the node's parameter names,
  and refuses a name or a type that the node refuses.
- `ground_plane.py` gives the ground fit, its defaults and its checks on NumPy
  arrays.
- `replay.py` holds clouds for their transforms as the node does, on a plain
  tf2 buffer without a node or a clock.
- `parity.py` is the adapter for the [parity](#parity) and
  [timing](#timing) harnesses.

## Deskew

The core deskews a cloud with point times
([deskew](../lhr_perception/README.md#deskew)). The shell reads the float64
`timestamp` field of the Mid-360 driver. It refuses a `timestamp` field of
another type, and it drops a point whose time is not finite. It waits for
the `map <- base_link` poses at the earliest and latest point time. It
drops a cloud with a point time more than 1 s from its stamp. The core
takes the times and the two poses as a `Deskew`. It filters each point in
`base_link` at its own time, then moves the point to `map` with the pose at
that time. A cloud without the field moves with the pose at its stamp.

## A step of the system clock and bad stamps

The shell drops a cloud with no frame, no stamp or a negative stamp, and logs a
warning. The other clouds stay in the queue.

The wait for a pose (`transform_wait_sec`) is on a
[steady clock](../../README.md#clocks-on-the-car), so a step does not drop or
keep a cloud. Poses and clouds match by their stamps. After a step back, the
old poses are in the future of the new clock, and a lookup would mix them with
the new ones. So the shell clears the dynamic transforms when an odometry
stamp goes back. The core starts its cone map again when a scan stamp goes
back.

## Ground model

The core fits the ground in each scan
([steps](../lhr_perception/README.md#ground-model)), in
`ground_plane.hpp` and `ground_relief.hpp`. With `ground_model` `plane`, the
default, the core fits a plane to each scan in base_link. `GroundRelief` then
finds how far the ground is above or below that plane at each place. The core
cuts the `ground_z_min`..`ground_z_max` band above that ground. So body roll
and pitch cannot lift the ground into the band, and neither can a slope ahead
([uneven ground](../lhr_perception/README.md#uneven-ground)). If the fit is
rejected, `GroundRelief` starts from base_link z = 0 for that scan
([too little ground](../lhr_perception/README.md#too-little-ground)).
`ground_model` `band` always uses a fixed band above base_link z = 0. The plane needs
`height_filter_frame` `base_link`. The node refuses `sensor` with the plane at
startup.

`GroundRelief::fit` solves for the 289 knots of its grid with a banded
Cholesky factorization, four times for each scan. The constants are at the top
of `ground_relief.cpp`, with the reason for each. They are not parameters,
because they describe the ground and the noise of the sensor, not the car or
the course.

The shell declares `ground_model` and the ten `ground_fit_*` parameters.
In plane mode it publishes one JSON record for each processed scan on
`/lhr/perception/ground_plane` (`std_msgs/String`, depth 100). The record
has these keys: `stamp_ns`, `reason`, `roll_rad`, `pitch_rad`,
`offset_m`, `relief_m`, `relief_x_m`, `relief_y_m`, `candidates`, `inliers`,
`frames` and `fallbacks`. A value that is not finite is `null`. Band mode has
no such publisher. The shell logs one line every 5 s for each kind of fit
(used or rejected), on the steady clock. It logs a warning, also at most every
5 s, when the ground is more than 0.1 m from an accepted plane at some place.

The car's own box comes from the core's `car_box()` of
`lhr_vehicle::load_vehicle()`'s dimensions. Its front is
`body_front_x_m() + 0.25` m. `test_binding.py` checks each side of it.

The core also keeps `last_scan`: the newest scan's detections and stamp,
before the map merges them. Offline tools such as `evaluate_recordings`
score these.

## Parity

`lhr_lidar_cone_detector.parity:DetectorAdapter` feeds the core the
recorded clouds, odometry, mission status and TF messages. `/tf` and
`/lhr/mission/status` are optional. The 10/4
Mid-360 bags have no `/tf`. Their `/tf_static` gives the mount, and their
odometry gives the pose. `DetectorReplay` holds each scan until its
transforms arrive, as the node does. On each timer tick that processes a scan,
the adapter gives the cone map, the side labels and votes, the last scan time,
the last scan's detections, the ground record and the receive time of the scan
behind the map. Record these with one build and compare them with another
([parity harness](../lhr_cpp/README.md#parity-harness)).

`parity_tolerances.yaml` allows an absolute error of `1e-12` m on map
positions, and `1e-12` on side votes. A change that adds the transform
products in another order moves both in their last bits. The core differed from
the Python node that it replaced by up to `3.6e-15` m on the map of the rotated
test bag, and by up to `2.2e-16` on votes. One scan's detections in `last_scan`
differed by up to `1.1e-14` m. The ground record's `offset_m` differed by up to
`1.3e-15` m, and `roll_rad` and `pitch_rad` by up to `1.6e-16` rad. A build
without vector instructions moves `relief_m` by up to `2.2e-16` m. Each has a
`1e-12` limit. Counts, side labels, fit reasons and all other fields must match
exactly.

```bash
ros2 run lhr_cpp parity --adapter lhr_lidar_cone_detector.parity:DetectorAdapter \
  --tolerances "$(ros2 pkg prefix lhr_lidar_cone_detector)/share/lhr_lidar_cone_detector/parity_tolerances.yaml" \
  --bag ~/bench/replay/bags/<bag>.mcap --record before.json   # then --reference before.json
```

Side labels come from a Delaunay triangulation. A map with exactly
cocircular cones has more than one valid triangulation, so a change in the
triangulation can pick other edges
([details](../lhr_perception_common/README.md#tests)). Measured cones are
not exactly cocircular, so real recordings must match.

## Timing

```bash
ros2 run lhr_cpp timing core --adapter lhr_lidar_cone_detector.parity:DetectorAdapter \
  --bag ~/bench/replay/bags/<bag>.mcap
ros2 run lhr_cpp timing node --node lhr_lidar_cone_detector/lidar_cone_detector_cpp \
  --bag ~/bench/replay/bags/<bag>.mcap \
  --input /lhr/lidar/points --input /lhr/vehicle/odom --input /tf_static \
  --output /lhr/sensor/cones_detected
```

Node mode replays only the `--input` topics. Without `/tf_static`, the
node does not get the mount with the default `sensor_transform_source` `tf`, and
processes 0 clouds. Add `--input /tf` for a bag that has `/tf`.

Run both on jet-sone at stock clocks
([timing harness](../lhr_cpp/README.md#timing-harness)).

Result on jet-sone, 2026-12-19, at stock clocks and MAXN, on the three
10/4 bags (503 clouds), with the Python node that this one replaced:

| Node | Clouds answered | CPU per cloud | Peak RSS |
| --- | --- | --- | --- |
| Python | 435 of 503 | 92 ms | 181 MiB |
| C++ | 503 of 503 | 6.5 ms | 38 MiB |

The Python core tick took 136 ms at p50, more than the 100 ms scan
period, so the Python node skipped clouds. Core mode includes the Python
adapter, which reads each cloud and holds the transforms. Use node mode for
the node's cost.

## Tests

- `test_detector_core` (gtest) covers range and height limits, sensor-frame
  height limits in float32, ranges from the sensor and not from `base_link`,
  the car box and body exclusion, scan stacking and history limits, duplicates,
  transitive clusters, the cluster radius in every direction, cone size limits,
  the merge radius, side confirmations, the correction of a wrong side, the
  boundary gap angle, a scan whose points share one time, a turn during the
  scan of a pitched or rolled car and independent detector instances. After a
  time jump back, the map and the sides must start again.
- `test_map_rules` (gtest) covers [the cone map](#cone-map): a stray return,
  a person who walks past, the beams that show a place empty and those that
  do not, two cones in one cluster, a mission reset, a new selection and a jump of the odometry.
  It also covers the limits of an old cone and a car that waits.
  `test_cone_map_rules.py` in `lhr_gazebo` drives simulated laps with a pose
  that drifts, and checks the planned path at the end.
- `test_ground_plane` (gtest) covers the fit's fallbacks (empty, too few
  candidates and inliers, points on a line or a narrow strip, tilt and offset
  at their limits), the trim passes, the candidate ring, window and car box,
  subsampling, heights normal to the plane, each refused threshold and the
  JSON record. It also covers the core with each ground model, the counts of
  rejected fits and `last_scan`.
- `test_ground_relief` (gtest) covers the ground on rises, falls, a crest, a
  dip, a side slope and a crown. It checks that cones, noise, the car and
  objects far from the plane do not move the ground. With the core, each shape
  must map each cone and no ground, and a cone that is gone must leave the map
  on a rise.
- `test_detector_shell` (gtest) covers parameters, topic names and QoS, the
  ground topic and settings, cloud decoding, transforms, the bounded
  pending-scan queue, late and infinite poses, the configured mount, marker
  replacement and removal, the empty map after a reset or a jump, steps of the
  system clock, the ground record, the warning for uneven ground and the debug
  markers for a subscriber. The
  points of a cloud can have their times in any order. A cloud with no frame, no
  stamp or a negative stamp must not remove the scans that wait before it. The
  test also runs the node on its topics, with intra-process messages and sim
  time. A car at 12 m/s turns between two rows of cones on sloped ground, and
  its mount moves. Each pose arrives one timer tick after its scan. The node
  must then publish one cone map, one receive time and one ground record for
  each scan. The markers must show each cone within 1 mm of its place and with
  its side.
- `test_executable.py` runs the installed `lidar_cone_detector_cpp` with a
  refused rate. It fails if the executable does not find the node in its
  library, which the build does not check.
- `test_detector.py` runs the core on ROS messages: full mount rotation,
  delayed clouds with an older vehicle and mount pose, moving scans with point
  times, missing and infinite transforms, invalid stamps, resets and jumps.
- `test_stacking.py`, `test_side_recovery.py` and `test_unclassified_mode.py`
  cover sparse scans under vehicle motion, duplicates, replay resets, bounded
  history, side evidence and its correction, and `classify_sides:=false`.
- `test_ground_plane.py` and `test_ground_model.py` check the ground fit and
  the detector on it. `ground_scenes.py` builds seeded scans of cones on
  ground that the body tilts over: level, 1.5° pitch, 1° roll, both together,
  and a 2 % grade with a 1 % cross slope. The plane maps every cone and no
  ground. On the same scans the fixed band maps false cones, which shows that
  the cases bite. The same test runs on [uneven
  ground](../lhr_perception/README.md#uneven-ground) and on steps of 9 cm and
  15 cm.
- `test_binding.py` checks the buffer and transform checks of the binding.
  It also checks each side of the core's `car_box()`.
- `test_parity.py` writes small bags and compares the core's outputs with a
  [golden file](../lhr_cpp/README.md#golden-files).
  One bag has a turning car, tilted mounts and side classification. One has
  a rolled and pitched body, where the default plane fit cuts the heights.
  One has no `/tf`, as the 10/4 bags.
  A drifted core must fail. The binding's defaults must match the
  node's parameters.

## Acceptance

C++ became the default after these passed against the Python node, which
[#382](https://github.com/LonghornRacingElectric/lhre/issues/382) removed:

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
