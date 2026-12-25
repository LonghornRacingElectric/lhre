# lhr_perception

Cone detection from `/lhr/lidar/points`, shared by the kinematic Mid-360
simulation and Gazebo. The detector subscribes to clouds and stamped
odometry; it never subscribes to ground-truth cones.

This page describes how the perception nodes behave. Their code is in
[lhr_lidar_cone_detector](../lhr_lidar_cone_detector/README.md),
[lhr_camera_lidar_fusion](../lhr_camera_lidar_fusion/README.md) and
[lhr_camera_color_classifier](../lhr_camera_color_classifier/README.md).
This package holds what they share offline: the
[perception component launch](#perception-component-launch), the
[recording evaluation](#recording-evaluation) and the
[mount check](#mount-check-from-the-imu).

## Coordinates and timing

Each cloud needs a nonzero timestamp and a frame ID. The detector looks
up `base_link <- cloud frame` and `map <- base_link` at that timestamp.
The full stamped odometry pose is also inserted into the TF buffer, so
Gazebo's odometry bridge does not need to provide a duplicate map transform.
The sensor mount must be published through TF; no mount position or
orientation is guessed in the default `sensor_transform_source=tf` mode.
Gazebo explicitly selects `vehicle_config`; that mode reads the mount,
position and rotation, from vehicle YAML and does not require a sensor TF or a
renamed cloud frame. It must not be used for a mount other than vehicle YAML's.

Ground removal and vehicle exclusion operate in `base_link`, whose origin
is at ground level. `ground_z_min` now means height above that origin,
**not sensor-frame z**. `height_filter_frame=sensor` cuts in the sensor frame
instead; its thresholds are not interchangeable with base-frame values, and it
is wrong for a flipped or pitched mount. It also needs `ground_model:=band`.
Changing sensor roll, pitch, yaw, or height therefore changes visibility
without changing the ground threshold. So that body roll and pitch over the
ground cannot move it either, the default `ground_model:=plane` measures
heights above the ground fitted to each scan (see [ground model](#ground-model)). Each filtered scan is transformed into `map` at its own timestamp, including
all three rotation axes, before clustering the accumulated points.

If TF arrives after a cloud, processing retries without blocking ROS
callbacks. After `transform_wait_sec` the cloud is discarded with a warning;
there is no fallback to the latest vehicle pose. Up to five clouds wait for
their TF, and each tick processes the newest one whose TF has arrived and
drops it and every older one. A newer cloud never replaces a pending one
outright: the timer runs apart from the scans, and when it fired just after
each scan, before that scan's pose, a single pending slot dropped every scan
([#402](https://github.com/LonghornRacingElectric/lhre/issues/402)). With
that timing each cloud is now processed one tick late. Nonfinite returns and
clouds without a frame or timestamp are rejected. tf2 discards a pose with a
NaN, and a cloud whose pose has an infinity counts as a cloud with no TF. So a
bad EKF pose cannot put a NaN cone on the cone topic.
The cloud subscription accepts best-effort sensor publishers as well as
reliable publishers.

## Deskew

A Mid-360 frame covers 100 ms. At 10 m/s the car moves 1 m in that time,
and at 1 rad/s it turns about 6°. Without a time for each point, the
detector registers the whole cloud with the pose at its stamp. The returns
of one cone then spread over up to 1 m in `map`, so the cluster fails the
`max_cluster_extent` check or moves.

The detector deskews a cloud that has a `timestamp` field. That is the
field of the real Mid-360 driver (`livox_ros_driver2` with `xfer_format`
0): one float64 for each point, in ns, on the clock of the header stamp.
The driver stamps the header at the first point of the frame.
`lhr_lidar_sim` gives the field in `motion_distortion` mode, where the
stamp is at the last point.

1. The detector reads the earliest and the latest point time. It waits for
   the `map <- base_link` pose at both times, as it waits for the pose at
   the stamp. A driver cloud therefore waits about 100 ms more, until
   odometry passes its last point.
2. The height filter, the car box and the range filter work in `base_link`
   at the time of each point. The car and the ground move with
   `base_link`, so these filters do not change.
3. Each point goes to `map` with the pose at its own time. Between the two
   poses, the pose moves at a constant rate: in a straight line, and about
   one rotation axis.

A cloud without the field is processed as before. A point whose time is
not finite is dropped. A cloud with a point time more than 1 s from its
stamp is dropped with a warning, because its clock does not agree with its
stamp.

Limits:

- Two poses cannot follow a curve. On a 10 m radius at 10 m/s, the straight
  line between the poses at the ends of a frame is up to 1.25 cm from the
  arc at mid-frame.
- The deskew is only as good as the odometry and TF. A pose error during
  the frame goes into each point.
- The gyro is not used. Odometry gives the rotation.
- In the sim, each point has the time of its beam group (10 groups of
  10 ms). The real driver gives a time for each point.

## Pipeline and contract

Base-frame height filter (fixed band or fitted plane) → car exclusion →
horizontal sensor-range filter →
scan-time map registration → bounded cloud history → XY connected-component
clustering → cone-size checks → [cone map](#cone-map).

The car exclusion drops every point in a box around `base_link`: from
0.3 m behind the rear wheels to 0.25 m past the nose of the
[body box](../lhr_vehicle/README.md#body-box) (2.80 m ahead), and 0.12 m
past the outside of the wheels on each side. The Mid-360 sees most of the
car, nose and front wing included, so the box must reach the real nose.
`car_box()` in the detector core (`detector.hpp`) computes the box from the
vehicle files. The live sensor bench's scorer
([bench kit](../../../testing/2026-12-06-bench-session/README.md)) reads the
same function, so it skips the taped cones that the detector drops.

`/lhr/sensor/cones_detected` is a reliable, transient-local `MarkerArray`.
Markers use frame `map`. A cone keeps its ID for its life, and no later cone
gets it. LiDAR measures no
colour, so with `classify_sides:=false` every cone stays in namespace
`cones`. The node default, `true`, moves cones with side evidence into
`left_cones` or `right_cones` (see [side inference](#optional-side-inference)).
Both demo launches pass `false` by default. `mvs_demo` then pairs with the
track builder's `boundary_graph` strategy and Gazebo with `boundary`; both
switch to `classified` when sides are on.
`/lhr/perception/debug` shows the accumulated detections.
A cone that leaves the map gets one `DELETE` marker. When the map becomes
empty, the node publishes one `DELETEALL`.
With each map the node also publishes
`/lhr/sensor/cones_detected/scan_received` (`std_msgs/Header`, same QoS).
Its stamp is the time the node received the scan behind the map, on the
node's clock. The bench scorer uses it to measure scan-to-map latency.

## Cone map

The planner plans from every cone in the map, so one false cone can end the
path or move it
([#609](https://github.com/LonghornRacingElectric/lhre/issues/609)). Four
rules keep the map true.

**In: a second sighting.** A cone enters the map when `min_cone_sightings`
(2) scans saw it. One stray return gives one sighting. A stacked scan repeats
its returns for the whole window, so the second sighting counts only when
the scan of the first one has left the stack.

**Out: beams pass through its place.** A cone leaves the map after
`max_empty_scans` (10) scans that show its place empty. A sighting sets the
count back to 0. So does a return from less than 0.3 m around the middle of
the place, because something stands there. For example, two cones that stand
0.5 m apart can make one cluster, and then only one of them gets a sighting.

A scan shows a place empty when one beam does all of this:

- It passes the middle of the place at 5 cm or less.
- It is 5 cm to 20 cm above the ground there. A small cone is 32.5 cm high.
- It returns from more than 0.3 m behind the middle of the place.
- It passes the place 15 m or less from the sensor, and between `min_range`
  and `max_range`.

A scan with no such beam shows nothing, and it counts neither for nor
against the cone. So a cone stays in the map when another cone or the car
hides it, when it is below the field of view or out of range, and when its
return or the whole scan is lost. A cone that left by mistake comes back
with its next two sightings.

**Out: the car comes back and does not see it.** The pose drifts while the car
drives. At the end of a long lap, the car sees the start cones at another
place of the map. With both sets in the map, the planner joins them into one
path that leaves the course
([#630](https://github.com/LonghornRacingElectric/lhre/issues/630)). So a cone
is *old* when the car drove more than 30 m since its last sighting:

- An old cone that a scan sees again less than 0.3 m from its place did not
  move. It keeps its ID, its side and its average, because the colors belong
  to the ID.
- An old cone that a scan sees again farther away, but less than
  `dedup_radius`, goes to its new place. Its average starts again. It gets a
  new ID and no side, because the drift can put another cone at the old place.
- An old cone leaves the map when the car is less than 15 m from it and the
  scan does not see it.
- All other old cones stay. So the map keeps the far part of the track, and
  the path of a known track can be a closed loop.

The car drives a distance only in steps of 1 m. So the noise of the pose does
not make the cones in front of a car that waits old.

**Clear: the places are no longer valid.** The map starts again:

- when the mission resets, which is the step of `/lhr/mission/status` from
  another state to `OFF`. The crew can move cones or the car before a reset.
- when `/lhr/mission/selected` changes to another mission. The crew can move the
  car between the reset and the selection, also with wheels that do not turn. The
  odometry does not see that. A first message clears nothing.
- when the odometry jumps. That is a step of more than 0.3 m or 0.1 rad on top
  of what its own speed and yaw rate explain. A restart of the EKF alone
  gives such a step.
- when the scan time goes back.

A cone takes its side votes with it. Fusion drops the color votes of an ID
that is no longer in the map.

### Evidence for the map rules

The numbers come from two sources. One is 27 outdoor Mid-360 recordings of
10 s or 20 s, with the sensor 0.63 m above the ground. In 25 of them, one
cone stands at 1.3 m to 17.7 m. The other is the Mid-360 simulator on a lap of
four generated courses with 746 cones, with two sensor models. The clean
model has 2 cm range noise. The noisy model also loses 10 % of the returns
and adds 0.5 % distance drift, 0.5 degrees of yaw drift and 0.8 degrees of
body roll and pitch.

**`min_cone_sightings`.** Eight closed-loop laps for each value, on four courses
with 5 cm range noise, 10 % lost returns and 30 % missed cones:

| Sightings | Laps that pass | False cones at the end | First path | `READY` |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 7 of 8, one hits a cone | 46 | 0.05 s | 0.07 s |
| 2 | 8 of 8 | 2 | 0.25 s | 0.27 s |
| 3 | 8 of 8 | 1 | 0.65 s | 0.47 s |

A third sighting removes one more false cone, and the first path comes later.

**`max_empty_scans`.** In the recordings, no beam passed through the place of
the true cone in any scan. On the simulated laps we counted the empty scans at
each cone of the map, and at 600 made-up places near the lane where no cone
stands:

| Empty scans | True cones that leave, clean | True cones that leave, noisy | False places that go, clean | False places that go, noisy | Median time to go |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 5 | 2 of 745 | 38 of 742 | 599 of 600 | 597 of 600 | 1.0 s |
| 8 | 0 | 1 | 597 | 591 | 1.5 s |
| 10 | 0 | 1 | 595 | 587 | 1.8 s |
| 15 | 0 | 1 | 539 | 507 | 2.4 to 2.5 s |

10 leaves a margin, because the longest run of the other true cones is 7 in
both models. The one cone of the noisy model was no longer at its mapped
place, because the odometry had drifted 0.8 m at the end of the lap. With 10
scans, 90 % of the false places that go are gone in 2.9 s.

In 126 closed-loop laps with the simulator on 14 courses, no true cone left
the map. 98 of them had noise, lost returns, missed cones or drift. One cone
did leave in the laps with one sighting. Two cones 0.8 m apart shared one map
entry there, because `dedup_radius` was 1.5 m. The entry stood in the gap
between them, so beams passed through its place while no scan saw a cone. It
left the map 10.8 m ahead of the car and came back 0.3 s later.

In the recordings, where the sensor stands still, 10 empty scans at a free
place take 1.0 s at the median up to 10 m, and 2.0 s to 3.6 s from 10 m to
15 m.

**The limit of 15 m.** In the recordings, a beam passes through a free place
in all scans at 4 m, in 65 % at 8 m, 36 % at 10 m and 8 % at 15 m. Farther
away the scans show little. An error of 0.2 degrees also moves the beam 5 cm
there. So a false cone at more than 15 m stays until the car comes nearer.

**The 30 m of an old cone.** On the generated courses, the car drove up to
16.5 m between two sightings of a cone that was less than 15 m away. On six
courses with 1168 cones, 15 cones stood behind others for more than 30 m. The
limit must also be shorter than the part of a lap in which the car does not see
the start. On a lap of 158 m, that is about 120 m. Laps with a pose error of 2 m
had the same errors with limits of 20 m, 30 m and 50 m.

The next table has closed-loop laps with colors and a pose error that grows
with the driven distance. The error is sideways or along the direction of the
start. The laps are on two generated courses of 158 m, and with 3 m also on
the FSG and FSI courses:

| Pose error at the end of the lap | Laps that pass without this rule | Laps that pass with it |
| ---: | ---: | ---: |
| 0.5 m | 8 of 8 | 8 of 8 |
| 1 m | 6 of 8 | 8 of 8 |
| 2 m | 8 of 8 | 8 of 8 |
| 3 m | 3 of 12 | 12 of 12 |
| 4 m | 4 of 8 | 5 of 8 |
| 8 m | 5 of 8 | 8 of 8 |

With 1 m, the old and the new place are one cone, and the average keeps the
old place. From 2 m, the map has both.

The limits of the rule:

- With 4 m sideways, 3 of 4 laps fail. Without the rule, all 4 fail. The likely
  cause is the width of the lane, which is 3.5 m. With an error of 3.5 m, 7 to
  9 of 60 start cones are less than 0.3 m from an old cone of the other side.
  They then get the ID and the color of that cone.
- With 12 m, 4 of 4 laps pass. With 16 m, one of 4 laps hits a cone before the
  end of the lap. There the pose moves 1 m in each 10 m, and the average of the
  cones in view cannot follow it.

**The 0.3 m of an old cone.** A lap with no fault has pose errors of up to
0.15 m. The first form of this rule gave each old cone a new ID, so the start
cones lost their colors at the end of each lap. The planner then took a cone
with no color and an orange cone of the start gate on the same side as a pair,
and the path left the lane. Of 6000 random laps with no fault, 18
that passed before failed, 16 of them just after the line. With the limit of
0.3 m, all 18 pass.

**The 15 m of an old cone.** Farther away, more cones stand behind others, so
a scan without a sighting says less. On a clean second lap of a round course of
157 m, a limit of 20 m gave a closed path in only 85 % of the scans. With 15 m,
the path was closed in all of them, and one of 104 cones left and came back.

**The odometry limits.** In 314,309 odometry messages of 108 recorded
simulator runs, the largest step that the speed did not explain was 0.0043 m
and 0.0026 rad.

## Parameters

| Parameter | Default | Meaning |
| --- | --- | --- |
| `sensor_transform_source` | `tf` | Scan-time mount TF; `vehicle_config` selects the YAML mount, position and rotation |
| `height_filter_frame` | `base_link` | Frame for the height band: `base_link` or `sensor` |
| `ground_z_min` | `0.05` | Minimum height in the selected filter frame, metres |
| `ground_z_max` | `0.55` | Maximum height in the selected filter frame, metres |
| `ground_model` | `plane` | `plane` cuts heights above the ground fitted to each scan, `band` above the `base_link` origin ([ground model](#ground-model)) |
| `min_range` | `0.9` | Minimum horizontal distance from sensor, metres |
| `max_range` | `20.0` | Maximum horizontal distance from sensor, metres |
| `cluster_radius` | `0.35` | XY neighbourhood radius, metres |
| `min_cluster_points` | `3` | Minimum points across the retained scans |
| `max_cluster_points` | `500` | Maximum cluster size |
| `max_cluster_extent` | `0.5` | Maximum extent along either map-frame XY axis |
| `dedup_radius` | `0.6` | Merge radius in map, metres |
| `min_cone_sightings` | `2` | Scans that must see a cone before it enters the [map](#cone-map) |
| `max_empty_scans` | `10` | Scans that show the place of a cone empty before it leaves the [map](#cone-map); zero turns this rule off |
| `publish_hz` | `10.0` | Processing timer frequency |
| `stack_window_sec` | `0.5` | Scan-time history window; zero uses only the current scan |
| `stack_max_frames` | `10` | Bound retained scans even at high input rates |
| `transform_wait_sec` | `0.5` | Maximum wait for a pending cloud's transforms |

Use `ros2 launch lhr_demo mvs_demo.launch.py perception:=lidar` to exercise
this path without Gazebo. See [demo launch](../lhr_demo/README.md) and
[tests](test/README.md).

## Ground model

`ground_model` picks the ground that `ground_z_min` and `ground_z_max` are
measured from:

- `plane`, the default, fits a plane to the ground in each scan. It then
  follows the ground where it [leaves the plane](#uneven-ground), and
  measures heights from that ground.
- `band` measures heights from the `base_link` origin.

The detector moves each scan into `base_link` through the fixed sensor mount,
so the scan rolls and pitches with the body. TF is planar: `base_link` does
not roll or pitch over the ground. When the body tilts, the ground in the
scan tilts with it. On one side it rises into the band and clusters into
false cones. At 1° of roll,
ground more than about 8.6 m to the side passes Gazebo's 0.15 m cut. Braking
pitch near 1.5° does the same about 5.7 m ahead. One gate run on draft
[#462](https://github.com/LonghornRacingElectric/lhre/pull/462), which tilts
the Gazebo sensors with the FMU body pose, logged 991 false cones at about 1°
of roll ([#463](https://github.com/LonghornRacingElectric/lhre/issues/463)).
The plane also follows a road grade and a small mount error, and it needs no
IMU.

The fit is in [`ground_plane.cpp`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_lidar_cone_detector/src/ground_plane.cpp),
with no ROS dependency. For each scan, in `base_link`:

1. Take every k-th point, so that at most `ground_fit_max_points` remain.
2. Pick candidates: points from `ground_fit_min_range` to
   `ground_fit_max_range` of horizontal distance from the sensor, outside
   the car exclusion box, and at most `ground_fit_window` above or below
   z = 0.
3. Fit `z = a x + b y + c` to the candidates by least squares.
4. Keep the candidates within `ground_fit_inlier_threshold` of the plane,
   and fit again. Do this `ground_fit_trim_passes` times. The trims remove
   cone and clutter returns that the window let in.
5. Reject the plane if any of these is true:
   - There are fewer than `ground_fit_min_inliers` candidates, or inliers
     after the trims.
   - The inliers lie in a strip narrower than `ground_fit_min_spread`, so
     they cannot fix the tilt across it.
   - The plane tilts more than `ground_fit_max_tilt_deg` from the `base_link`
     x-y plane.
   - The plane is more than `ground_fit_max_offset` from the `base_link`
     origin.
6. Find how far the ground is above or below the plane at each place
   ([uneven ground](#uneven-ground)). After a rejected fit, start from z = 0
   and not from the plane ([too little ground](#too-little-ground)).
7. Keep the returns whose distance above that ground is between
   `ground_z_min` and `ground_z_max`. The next scan fits again.

The fit uses no random sampling, so the same scan always gives the same
plane. It runs on each scan before stacking, so its cost does not grow with
`stack_window_sec`. `plane` needs `height_filter_frame:=base_link`, because
only `base_link` has its nominal ground at z = 0. Startup fails otherwise.
To cut in the sensor frame, set `ground_model:=band` too.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `ground_fit_max_points` | `5000` | Most points the fit uses. It takes every k-th point of a larger scan |
| `ground_fit_min_range` | `1.0` | Inner radius of the candidate ring, horizontal distance from the sensor, metres |
| `ground_fit_max_range` | `15.0` | Outer radius of the candidate ring, metres |
| `ground_fit_window` | `0.3` | Largest candidate distance above or below `base_link` z = 0, metres |
| `ground_fit_inlier_threshold` | `0.08` | Largest distance from the plane that a trim keeps, metres |
| `ground_fit_trim_passes` | `2` | Trims and refits after the first fit |
| `ground_fit_min_inliers` | `200` | Fewest candidates, and fewest inliers after the trims, of the points the fit uses |
| `ground_fit_min_spread` | `1.0` | Smallest standard deviation of the inliers across their narrowest horizontal direction, metres |
| `ground_fit_max_tilt_deg` | `5.0` | Largest tilt of the plane from the `base_link` x-y plane, degrees |
| `ground_fit_max_offset` | `0.15` | Largest distance from the `base_link` origin to the plane, metres |

The window holds ground out to about 17 m at 1° of tilt. The inlier
threshold is about five times the height spread that 2 cm of along-beam range
noise gives near the car. The cases in
[#463](https://github.com/LonghornRacingElectric/lhre/issues/463) tilt the
ground by 1° to 1.5°, well inside the 5° limit. The offset limit allows for
suspension travel and mount error. On synthetic scans the fit finds roll and
pitch within 0.02° and the offset within 3 mm.

Cost of the Python detector that the C++ node replaced, measured on 12/8 with
300 frames of `lhr_lidar_sim`'s Mid-360 model (16,700 points each) at the node
defaults. The C++ node takes less in total
([timing](../lhr_lidar_cone_detector/README.md#timing)):

| | jet-sone (Orin, MAXN, stock clocks) | red-mesa |
| --- | --- | --- |
| Fit and heights, median CPU per scan | 0.69 ms | 0.27 ms |
| Whole scan, `band`, median CPU | 12.4 ms | 5.8 ms |
| Whole scan, `plane`, median CPU | 13.6 ms | 5.9 ms |

The fit alone is the stable number. Two runs of the band on jet-sone gave
medians 0.6 ms apart, so the whole-scan difference is rough. The fit takes
every k-th point, so its cost stays bounded on a larger scan. With 1° of roll
and 1.5° of pitch, the band maps about 5,000 false cones in 30 s of driving,
and its median scan time grows to 656 ms on jet-sone and 330 ms on red-mesa.
The plane maps none and stays at 13 ms and 6 ms.

### Uneven ground

One plane does not fit ground that rises, falls or bends inside the range of
the LiDAR. The plane fit still reports `ok`, because it drops the returns
that are far from the plane. With the plane alone, those returns are high
enough for the cut and become cones
([#610](https://github.com/LonghornRacingElectric/lhre/issues/610)). A rise
of 2 % that starts 10 m ahead is enough. The empty-place rule of the
[cone map](#cone-map) does not remove them, because each scan sees them
again. Behind a crest, the plane is above the ground and hides the cones.

So [`ground_relief.cpp`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_lidar_cone_detector/src/ground_relief.cpp)
fits a second, smooth ground to the heights above the plane. We call it the
relief. It is a grid of heights, 2.5 m apart, up to 20 m on each side of the
sensor. For each scan:

1. Take one sample from each square of 0.5 m: the mean of its lowest returns.
   So a cone counts as little as one ground return.
2. Leave out the car, the first 1 m from the sensor, and returns that are
   more than 0.1 m plus 0.1 m for each metre of distance from the plane.
3. Fit the grid. A bend has a cost. A sample above the ground costs less than
   one below it, because a cone stands on the ground and nothing is below it.
4. Fit once more, only to the samples within 0.05 m of that ground. This
   puts the ground in the middle of the noise.

Where there is no ground return, the relief goes on straight. The same scan
always gives the same relief. The rule for an [empty place](#cone-map)
measures the beam from the same ground. The relief has no parameters. It needs
only heights above some plane, so it also works after a rejected fit.

Results of the C++ core on synthetic Mid-360 scans of 21 shapes of ground:
rises of 2 % to 8 %, falls, a crest, a dip, side slopes, a crown and steps of
9 cm and 15 cm. The return rates of asphalt and cones are those that we
measured on 10/4. The car stands for 1 s, or drives at 5 m/s for 2 s.

| Case | Ground | False cones in a scan | False cones in the map | Missing from the map at 2 to 5 m | At 5 to 10 m | At 10 to 15 m |
| --- | --- | --- | --- | --- | --- | --- |
| Launch settings, standing | Plane only | 24.1 | 44.7 | 0 of 84 | 68 of 252 | 100 of 252 |
| | With the relief | 0.0 | 0.0 | 0 of 84 | 55 of 252 | 113 of 252 |
| Launch settings, driving | Plane only | 26.1 | 95.6 | 0 of 168 | 15 of 168 | 51 of 84 |
| | With the relief | 0.01 | 0.05 | 0 of 168 | 5 of 168 | 47 of 84 |
| Node defaults, standing | Plane only | 13.7 | 8.0 | 0 of 84 | 96 of 252 | 204 of 252 |
| | With the relief | 0.35 | 0.1 | 0 of 84 | 66 of 252 | 175 of 252 |
| Node defaults, driving | Plane only | 16.8 | 24.9 | 7 of 168 | 44 of 168 | 69 of 84 |
| | With the relief | 0.4 | 0.7 | 0 of 168 | 10 of 168 | 63 of 84 |

With the launch settings, the standing car seems to miss more cones at 10 m
to 15 m than before. But with the plane alone, a false cone beside a real one
counts as that cone. The false cones that stay come from the edges of the
steps.

The time of the C++ core on the Orin (MAXN, stock clocks, nothing else
running), for synthetic scans of 16,800 points, one each 0.1 s:

| Median (99th percentile) of a whole scan | Plane only | With the relief |
| --- | --- | --- |
| Flat, launch settings | 2.7 ms (2.8) | 5.9 ms (6.0) |
| Flat, node defaults | 2.7 ms (2.8) | 5.8 ms (5.9) |
| 3 % rise from 5 m, launch settings | 3.6 ms (3.9) | 6.1 ms (6.2) |
| 3 % rise from 5 m, node defaults | 8.7 ms (9.0) | 5.8 ms (5.9) |

With the relief, the plane fit takes 0.2 ms, the relief 2.5 ms and the rest
3.0 ms to 3.2 ms. The node defaults are faster on the rise than before,
because there are no false clusters. With no pause between the scans, flat
ground takes 0.9 ms with the plane only and 1.9 ms with the relief. The
probable reason is that the stock clocks stay low when the load is small.

### Too little ground

Wet or worn asphalt gives back few pulses. With 1 % to 3 % of the measured
returns, or with only a strip of them, the fit rejects most planes. The
detector then has no tilt. Before
[#551](https://github.com/LonghornRacingElectric/lhre/issues/551), it measured
heights from `base_link` z = 0 for such a scan. When the car braked or
cornered, the few ground returns that were left became false cones.

Now the relief runs for these scans too, from z = 0. It needs fewer returns
than the plane, because a bend has a cost. It needs returns in 12 cells of its
grid. With fewer cells, the returns are probably from cones, and the ground
stays flat at z = 0.

Results of the C++ core with the launch settings, on synthetic Mid-360 scans of
a drive. The car stands 5 s on ground with all its returns, and then the
returns go down to this share:

| Drive | Ground returns | False cones in the map, before | Now | Cones found in a scan, before | Now |
| --- | --- | --- | --- | --- | --- |
| Braking | 1 % | 52 | 0 | 92 % | 91 % |
| Corner | 3 % | 85 | 0 | 83 % | 93 % |
| Corner | 1 % | 104 | 0 | 71 % | 85 % |
| Corner | Only a strip along the car | 20 | 0 | 70 % | 74 % |
| 2 % grade | 1 % | 44 | 0 | 100 % | 88 % |
| Standing, body tilted by 4.5° | 1 % | 80 | 0 | Each cone almost twice | 95 % |
| Braking | None | 0 | 0 | 92 % | 82 % |

The 100 % is what the same scans give on the true ground. We ran 55 different
cases, from all the returns to none. Before, 32 of them put false cones in the
map. Now one does, with one false cone: 0.1 % of the returns, while the car
stands with its body tilted. With 10 % of the returns or more, the fit works
and nothing changes.

With almost no ground, the relief takes the feet of some cones for ground. So a
scan can find fewer cones than before. The map misses at most 4 of 46 cones,
and gets them up to 4 m later. A scan with a rejected fit takes at most 1.3 ms
on `hil`, and a scan of the whole ground takes 2.1 ms there.

A plane from the IMU was the first plan for #551. We built it, and it was not
better than the relief alone. The relief alone needs no IMU, no mount of the
IMU and no time to learn an offset, so the detector uses only the LiDAR.

### The record of each scan

With `plane`, the detector publishes one JSON object per scan on
`/lhr/perception/ground_plane` (`std_msgs/String`, depth 100):

| Field | Meaning |
| --- | --- |
| `stamp_ns` | Scan timestamp |
| `reason` | `ok`, or why the detector rejected the plane: `too_few_points`, `too_few_inliers`, `degenerate`, `tilt` or `offset` |
| `roll_rad`, `pitch_rad` | Body roll and pitch over the fitted ground, ROS convention: positive roll lifts the left side, positive pitch puts the nose down |
| `offset_m` | Signed distance from the `base_link` origin up to the plane |
| `relief_m` | The ground's largest distance from the plane, positive above it. After a rejected fit, the distance from `base_link` z = 0. `null` with too few ground returns |
| `relief_x_m`, `relief_y_m` | The place of that ground in `base_link` |
| `candidates`, `inliers` | Counts of the points the fit uses |
| `frames`, `fallbacks` | Scans fitted, and scans with a rejected plane, since startup |

Roll, pitch and offset are `null` after `too_few_points`. Rejected planes keep
them, so the record shows why the detector rejected the plane. The detector
also logs the latest fit at most every 5 s, and a rejected fit as a warning.
If the ground is more than 0.1 m from an accepted plane at some place, it logs
this warning at most every 5 s:

```text
The ground is not one plane: at x 14.8 m, y 2.1 m in base_link it is +0.26 m from the plane
```

The warning is for a person. It does not stop the car, and the detector
continues. At a new site, look at the place that it names. A wall or a parked
car that hides the ground can cause the same warning. So can flat ground with
very few returns, such as wet asphalt: 1 % of the synthetic scans with a tenth
of the measured returns are over the limit. With the measured returns, none of
480 scans is over 0.03 m.

`band` publishes nothing on this topic. To keep the records in a gate run's
bags, add `RECORD_TOPICS=/lhr/perception/ground_plane` to the
[gate runner](../../../testing/tools/gate/README.md#running).

`plane` became the default after a gate on main with `plane` passed 7 of 7
runs, with the same cone maps as `band` and no false cones
([#465](https://github.com/LonghornRacingElectric/lhre/pull/465)). The fit
keeps this order and these details:

- Fit on the scan in `base_link`, before car exclusion and the range filter.
- Centre the candidate ring on the sensor's `base_link` x-y position.
- Use the car exclusion box to drop candidates.
- Take the sums about the means, in double precision.
- Count a candidate as an inlier when its distance to the last fit is at
  most the threshold (`<=`).
- Use the perpendicular distance above the plane as the height, before the
  relief.

Gazebo exposes every parameter in this section as a `lidar_`-prefixed launch
argument with the same default ([LiDAR coordinates](../lhr_gazebo/README.md#lidar-coordinates)).
`mvs_demo` does not expose them: its kinematic plant does not roll or pitch,
so it runs the node default.

### Record a real slope

The results on slopes come from synthetic scans. Ten minutes with the sensor
on a real slope can confirm them. You need the Mid-360 on its stand, a laptop
with the [Livox tools](../../../testing/tools/livox/README.md), three small
cones, a 30 m tape, and a digital level on a straight board of 1 m or more.

The place:

1. Find dry asphalt that is flat for 10 m and then rises 3 % to 5 % (1.7° to
   2.9°) for 15 m or more. An entrance to a car park can work.
2. Keep walls, cars and people 10 m or more from the line up the slope.
3. Measure the slope with the level on the board, each 2.5 m along that line.
   Start 10 m before the rise. Write down each value.

The sensor:

1. Put the sensor as on the car
   ([autonomy.yml](https://github.com/LonghornRacingElectric/lhre/blob/main/vehicle/autonomy.yml)):
   upside down, 1.06 m above the ground, 7° nose down, toward the rise.
2. If the stand cannot do that, put it upright and level at 0.6 m. Write down
   which one you used.
3. Measure the height of the sensor above the ground under it, to 1 cm.

Record 20 s for each run, with nobody in front of the sensor:

| Run | Sensor | Cones |
| --- | --- | --- |
| `slope_5m_empty` | 5 m before the start of the rise | None |
| `slope_5m_cones` | The same place | At 5 m, 10 m and 15 m from the sensor, 1.75 m left, right and left of the line |
| `slope_10m_empty` | 10 m before the start of the rise | None |
| `slope_10m_cones` | The same place | As above |
| `slope_down_cones` | On the slope, 5 m from its start, toward the flat part | As above |
| `flat_cones` | On the flat part, away from the rise | As above |

```bash
uv run livox_mid360.py capture --seconds 20 --out slope_5m_empty.npz
```

Measure the distance from the ground under the sensor to each cone, to 5 cm.
Upload the recordings, the values and one photo of each run as a new campaign
([testing README](../../../testing/README.md)). Never put a recording in git.

Then replay each run through the detector. The change works if all of this is
true:

- The map of an empty run has no cone on the slope.
- The map of each other run has the cones at 5 m and 10 m.
- `relief_m` agrees with the measured slope within 0.05 m at the place that
  the record gives.

## Limits

The band assumes flat ground in the vehicle frame. `plane` also follows a
rise, a crest, a dip and a crown ([uneven ground](#uneven-ground)). It does
not follow the edge of a step, so a kerb can still make a false cone with the
5 cm cutoff. No recording has a slope with cones yet
([record one](#record-a-real-slope)). Three-point clusters can still mistake compact clutter for cones. A 5 cm
cutoff retains more low returns but also admits more ground noise; this is
not a validated terrain filter. The cone map does not correct localization drift, and it does
not see an odometry offset below its [jump limits](#cone-map). A person who stands still is in
the map until they leave. Boundary planning is heuristic, particularly on complex autocross
tracks; this mode is not a claim of validated driving performance.

## Hardware evidence

The [October 4 Mid-360 acceptance test](https://github.com/LonghornRacingElectric/lhre/blob/52fb09e6a71e788323171ac86d29c1fae98e08c3/autonomy/testing/2026-10-04-mid360-acceptance/README.md)
reports intermittent daylight small-cone detections beyond roughly 8 m and
that the 15 cm height cutoff discards many real returns. The updated defaults use a 5 cm cutoff and three-point evidence over a
0.5 second history. These settings have now been evaluated on stationary acceptance captures;
clutter precision and performance during motion remain unvalidated. The recording evaluator below measures stationary reference matches;
clutter annotations and moving bags are still required for full validation. See [acceptance comparison](../lhr_lidar_sim/README.md#acceptance-comparison).

Each scan is registered before accumulation; duplicating one stamped scan
cannot satisfy the point threshold. Empty scans expire old evidence. A
backward scan timestamp clears history and the persistent map for replay
restarts. Stacking compensates motion between scans. A cloud with point
times is also deskewed within the scan (see [deskew](#deskew)). Accuracy
depends on odometry and TF;
the default `estimator:=truth` supplies ground truth, and `estimator:=ekf`
registers scans with the EKF estimate instead.

## Recording evaluation

`evaluate_recordings` replays complete 100 ms frames from the acceptance
NPZs through the production detector. Each scan uses its recorded points;
mean IMU gravity supplies the stationary mount rotation, the session height
supplies mount z, and the vehicle pose is fixed. The tool runs the detector's
C++ core through its Python binding. It starts no ROS node.

```bash
ros2 run lhr_perception evaluate_recordings \
  --raw-dir data/2026-10-04-mid360-acceptance/raw \
  --results src/lhr_lidar_sim/lhr_lidar_sim/patterns/acceptance_results.csv \
  --output data/detector-recordings.json
```

Use repeatable `--run` arguments to select captures, or `--setting stack_3`
to evaluate only the current defaults. `--ground-model band` or
`--ground-model plane` picks the detector's ground model. Without it, the
tool uses the detector's default. Each evaluation records the model it used.
The comparison settings are:

| Name | Ground cutoff | Minimum points | History |
| --- | --- | --- | --- |
| `legacy_evidence` | 15 cm | 1 | Single scan |
| `stack_3` | 5 cm | 3 | 0.5 s |
| `stack_5` | 5 cm | 5 | 0.5 s |

`legacy_evidence` isolates the former height/evidence settings; it retains
the current coordinate handling and connected-component clustering. This
is not a replay of an old software revision. Dense recorded clutter is
clustered using a sparse neighbor graph to avoid per-point Python queries.

The evaluator counts matches within 35 cm of the published reference cone
centroid **before persistent-map merging**. It reads each scan's detections
from the detector's `last_scan`, and sets each setting through the detector's
parameters. Empty frames and startup remain
in the denominator. It reports reference-match rates and centroid errors,
plus unmatched candidates. Other objects are not exhaustively annotated;
unmatched candidates must not be called proven false positives. Hashes of
the captures, the vehicle config and the compiled detector core accompany the
results.

On the representative 10.3 m outdoor run 2, the legacy evidence settings
matched in 26% of frames, `stack_3` in 84%, and `stack_5` in 45%. Median
matched centroid error for `stack_3` was 1.5 cm against the published
centroid. This supports the three-point setting for this experiment;
it does not establish safety or detection performance while driving.
Moving recordings and clutter annotations remain validation work.

Across 21 measured small-cone recordings, the current defaults matched
the outdoor reference in 100% of frames through 7.7 m, 93% at 9.0 m,
78–91% across four 10.3 m repeats, 77% at 11.6 m, 27% at 15.3 m and
2.5% at 17.9 m. These are per-window reference-match rates in the recorded
scenes, not persistent-map coverage. Captures without a measured reference
centroid (including the blind 1.4 m small cone) are excluded from this table.
These rates were measured with the fixed band, before `plane` became the
default.

## Mount check from the IMU

`mount_check.check_mount()` compares the LiDAR mount with gravity
([#479](https://github.com/LonghornRacingElectric/lhre/issues/479)). The
Mid-360 has its own accelerometer on `/livox/imu`. On a still car, the mean
of its samples points up. The function gives the sensor roll and pitch from
that mean. It also gives the angle between that mean and the up vector of
the configured mount. Get that vector with
`gravity_up(*load_vehicle().lidar_rpy_rad[:2])`. The check fails above 1°.
Only the direction counts, so samples in g and in m/s² give the same result.
Yaw has no effect, and the check cannot find a yaw error. Roll is in
-180° to 180° for an upright mount. For an upside-down mount (the car's
hoop mount, roll 180°), roll is in 0° to 360°, so it stays near 180° from
one window to the next. The function raises `ValueError` for an array that
is not N x 3, for a non-finite sample and for a zero or non-finite
expected up vector.

It is valid only on a still car on level ground. Any acceleration of the
car tilts the mean. For example, 1 g of cornering reads as a 45° roll. A
ground slope adds to the error one for one. The ground fit
([Ground model](#ground-model)) handles tilt while the car drives.

The bench kit's
[`measure.py`](../../../testing/2026-12-06-bench-session/README.md#read-the-results)
runs it against the taped mount in `/tf_static`. That is its only caller.
It only warns: its line says WARN, not FAIL, above 1°. Nothing refuses to
start on it. `measure.py` drops non-finite samples, and skips the line when
the sensor was not still.

Evidence from the three 10/4 acceptance bags (Mid-360 on a tripod, set
level, `/tf_static` level):

| Bag | IMU roll, pitch | Check | LiDAR floor roll, pitch | IMU to floor |
| --- | --- | --- | --- | --- |
| `cone_05m_level` | -0.31°, -0.94° | 0.99° | -0.08°, 1.70° | 2.65° |
| `large_out_15p16m_level` | 0.60°, -1.29° | 1.42° | 0.03°, -0.82° | 0.73° |
| `small_out_17p7m_level` | 0.61°, -1.26° | 1.40° | 0.02°, -0.89° | 0.69° |

- Repeatability is good. Successive 3 s windows of one bag agree within
  0.005°. The mean magnitude was 9.72 m/s² (0.99 g), with a spread of
  0.07 to 0.09 m/s² from sample to sample.
- Accuracy is not known yet. A plane fit to the LiDAR floor points gives a
  second tilt in the same frame. It differs from the IMU by 0.7° to 2.7°.
  The difference can come from accelerometer bias, from the alignment of
  the IMU axes to the LiDAR axes, or from the floor. We did not find which.
  The bias alone agrees with this size.
  [vehicle/autonomy.yml](https://github.com/LonghornRacingElectric/lhre/blob/main/vehicle/autonomy.yml#L77)
  assumes a 40 mg accelerometer bias at 3σ. That is about 0.76° of tilt at
  1σ and 2.3° at 3σ.
  We do not know why the `cone_05m_level` floor fit tilts the other way.
- The 12/8 bench folders on jet-sone (`2026-12-08-mid360-live` and
  `-wallpower`) hold only the IMU rate (200 Hz), not samples.

Decision: keep the check as a warning in the bench kit. Do not add it to
the detector startup, and do not refuse to start on it. A 1° limit is
smaller than the 0.7° to 2.7° disagreement above, so the check could give
false alarms. To change this decision, tilt the Mid-360 by known angles on
the bench (for example 0°, 5° and 10° with a digital level). Then measure the
bias and the axis alignment. If the residual is well below 1°, move the
check into a startup node and correct for the bias.

## Optional side inference

Set `classify_sides:=false` to publish unclassified cones. The node default
is `true`; both demo launchers keep it opt-in with
`lidar_classify_sides:=false`. Classification estimates track sides from
geometry, not measured cone colour. Clustering and one-to-one map association
remain active when classification is off.

The detector accumulates a side vote from each cone's lateral position in a
short local corridor beside the car. Short Delaunay edges share those votes
along a boundary. A slightly longer gap is joined only when it follows the
boundary's local direction. Links are considered shortest first and cannot
join fragments with opposing accumulated votes of magnitude at least 0.1
(`MIN_OPPOSING_SIDE_VOTE`, tuned alongside the observation weighting and corridor limits)
on each side, even through an endpoint with no direct vote. Weaker outliers
can still inherit a boundary's majority. This also applies to aligned gaps;
a 3 m link limit cannot silently join the two sides of a 3 m track.
The first pose only anchors the motion check; stationary startup scans do
not seed labels. Side proposals require a fresh scan stamp and at least
`side_update_distance` of travel since the previous viewpoint. A new label
needs `side_confirmations` consistent proposals. Reversing an accepted label
needs twice as many (four by default), so one contradictory glimpse cannot
flip it. Missing or supporting evidence clears a pending reversal.

Each cone's accumulated vote is halved before adding a new direct observation.
Old evidence is bounded and can be corrected; cones outside the current
corridor retain their previous evidence. A connected fragment needs a current
direct side observation to propose any labels, so fresh evidence on a distant
fragment cannot confirm stale votes. Both demo launchers keep geometry-based planning
while sides are unknown, so waiting for independent evidence does not prevent
the initial motion needed to obtain it. Inference-only planning also ignores
side labels when forming geometry, so a bad accepted label cannot stop the
motion needed for correction. Camera fusion retains its color-aware filter.

LiDAR still does not observe cone colour. These labels describe the inferred
track side, not a measured blue or yellow cone. A cone stays in the `cones`
namespace until there is evidence, then moves to `left_cones` or
`right_cones`. A later correction preserves the cone's ID and position and
deletes its previous namespace before adding the replacement, so viewers
and planner snapshots do not retain the old side.

Set `classify_sides:=false` on the node to skip side voting and publish every
mapped cone in the orange `cones` namespace. Scan-time TF registration,
clustering, one-to-one scan association, and position averaging remain active.
The setting is read at startup; restart the node to change it.


| Parameter | Default | Purpose |
| --- | --- | --- |
| `classify_sides` | `true` | Infer left/right track sides; false publishes unclassified cones |
| `side_vote_max_range` | `7.0` | Furthest cone used for side evidence |
| `side_vote_max_forward` | `3.0` | Forward extent of the classification corridor |
| `side_vote_max_lateral` | `5.0` | Lateral extent of the classification corridor |
| `side_vote_deadband` | `0.5` | Lateral region that contributes no side vote |
| `side_update_distance` | `1.0` | Vehicle travel required between independent side proposals |
| `side_confirmations` | `2` | Consistent traveled viewpoints to acquire a label; reversal requires twice this count |
| `boundary_link_distance` | `3.0` | Maximum direct same-boundary link length |
| `boundary_gap_distance` | `3.3` | Maximum aligned boundary-gap link length |
| `boundary_gap_angle_deg` | `40.0` | Largest direction change across a boundary gap |


## Verification

Unit tests cover the ground fit on synthetic tilted scans and its
fallbacks, nearest-cone selection, one-to-one scan
association, motion-gated side voting, correction hysteresis, namespace
replacement and rejection of cross-track links. They are in the packages that
hold the code ([where each test is](test/README.md)). The Gazebo package retains
its progressively discovered generated-course replay with injected pose
error. It also exercises the real detector on seeds 1–5 at 3 m width with
25% discovery probability per in-range cone and two independent laps of
viewpoints, then checks side labels and one-to-one centerline pairing.
Another check carries unknown startup and corrected marker snapshots into
the actual geometry planner.

The previous live failure locked sparse initial right-boundary detections as
left. These regressions cover its link and lock mechanisms, but idealized
replay does not reproduce every LiDAR occlusion or prove physical-car
reliability. Classification remains opt-in outside fusion mode.

```bash
cd autonomy/ros2
colcon test --packages-select lhr_perception lhr_perception_common lhr_lidar_cone_detector
colcon test-result --verbose
```

For the full visual check, run the Gazebo autocross demo with LiDAR perception
and ground-truth odometry. Each physical cone should form one stable blue or
yellow map marker after classification. Orange markers may appear briefly
before the car has enough evidence. The green centerline should contain one
point across each cone pair and should not sprout branches as the car yaws:

```bash
./scripts/run_gazebo_demo.sh track_style:=autocross perception:=lidar estimator:=truth
```

Once that baseline is stable, repeat with `estimator:=ekf` to isolate errors
introduced by state estimation.

## Camera color classification

The node is in
[lhr_camera_color_classifier](../lhr_camera_color_classifier/README.md).

`camera_color_classifier` reads `/lhr/sensor/zed2i/left/image_rect` and
publishes `/lhr/perception/cone_colors/debug_image` (`sensor_msgs/msg/Image`).
The output is an RGB copy with blue, yellow, and orange region boxes and text
labels. It preserves the input timestamp and optical frame ID and uses
best-effort sensor-data QoS for both input and output. RGB8, BGR8, RGBA8, and
BGRA8 inputs are supported, including row padding. Unsupported encodings or
malformed frames are dropped with a throttled warning.

HSV masks find connected color patches; patches below `min_region_area` are
discarded. These are **candidate color regions**, not validated cone objects:
other colored objects can trigger boxes, occlusion can split a cone, and
touching patches can merge. Orange cone sizes are not distinguished. Neutral
and out-of-range pixels remain unclassified, with no box. No ground-truth
labels, stereo depth, LiDAR association, cone-map labels, or track-builder
changes are involved in this first step.

| Node parameter | Default | Gazebo launch argument |
| --- | --- | --- |
| `min_region_area` | `25` pixels | `cone_color_min_region_area` |
| `blue_hsv` | `[100, 100, 50, 130, 255, 255]` | `cone_color_blue_hsv` |
| `yellow_hsv` | `[20, 100, 50, 35, 255, 255]` | `cone_color_yellow_hsv` |
| `orange_hsv` | `[5, 100, 50, 19, 255, 255]` | `cone_color_orange_hsv` |

Each HSV array is `[h_min, s_min, v_min, h_max, s_max, v_max]`, inclusive.
OpenCV hue uses 0–179; saturation/value use 0–255. Bounds must be ordered
integer ranges and area must be positive. Invalid settings fail startup.
Settings are read at startup; restart to change them. Defaults target the
simulated cone materials and require tuning on physical camera recordings.

From `autonomy/ros2`, after building:

```bash
./scripts/run_gazebo_demo.sh enable_stereo_camera:=true \
  enable_camera_color_classifier:=true
```

The classifier is opt-in, default `false`, under either perception mode and
either estimator. Enabling it without `enable_stereo_camera:=true` fails
launch. The master Foxglove layout's Perception tab shows the labels
through the image's `/compressed` copy, which `foxglove:=true` publishes. A
raw subscriber to `/lhr/perception/cone_colors/debug_image` needs Reliability
**Best Effort**. For example, increase the area cutoff and adjust blue bounds:

```bash
./scripts/run_gazebo_demo.sh enable_stereo_camera:=true \
  enable_camera_color_classifier:=true cone_color_min_region_area:=100 \
  'cone_color_blue_hsv:=[95, 80, 40, 135, 255, 255]'
```

Standalone: `ros2 run lhr_camera_color_classifier camera_color_classifier_cpp`.
Use standard ROS topic remapping for other input/output topics.

Tests cover known color patches, neutral pixels, small-region rejection,
threshold/area overrides, supported channel layouts, malformed inputs, debug
annotation, and ROS header preservation. Launch tests evaluate enabled and
disabled settings plus parameter overrides in both perception modes and
estimators and feed the evaluated parameters into node startup. Synthetic
tests do not establish accuracy on live Gazebo frames or physical footage.

## Camera–LiDAR inspection map

The node is in [lhr_camera_lidar_fusion](../lhr_camera_lidar_fusion/README.md).
Gazebo and the live sensor bench run it.

`camera_lidar_fusion` projects the persistent LiDAR map into the raw rectified
left camera image and reuses the HSV region classifier. It publishes a complete
colored `MarkerArray` on `/lhr/perception/cones_fused`, using reliable,
transient-local, depth-1 QoS. The original map remains available. A second output combines camera labels
with inferred LiDAR sides and supplies Gazebo planning in fusion mode (below).
This implements the fusion, fallback and planner-wiring steps of
[#100](https://github.com/LonghornRacingElectric/lhre/issues/100). Live Gazebo
validation and manual visual confirmation are recorded in the
[Gazebo validation notes](../lhr_gazebo/README.md#fusion-planner-validation-2026-11-01).

From `autonomy/ros2`, after rebuilding:

```bash
./scripts/run_gazebo_demo.sh perception:=lidar estimator:=truth \
  enable_stereo_camera:=true enable_camera_lidar_fusion:=true
```

The master Foxglove layout's Drive and Perception tabs show
`/lhr/perception/cones_fused`; hide the original cone topic in the 3D panel to
inspect colors without overlapping markers. Add
`enable_camera_color_classifier:=true` for the independent debug-image view;
fusion works with that view disabled. Both truth and EKF estimation are
supported. Enabling fusion without stereo or with `perception:=sim` fails
launch. Standalone: `ros2 run lhr_camera_lidar_fusion camera_lidar_fusion_cpp`;
remap standard ROS topics for other sources.

Each processed image needs CameraInfo with exactly the same timestamp, optical
frame, and dimensions. Only finite, full-image, undistorted, unbinned rectified
left-pinhole calibration is accepted. Fusion selects the newest map snapshot
at or before the image, within `map_max_age_sec`, and requests map-to-optical
TF at the image timestamp. Missing TF is retried without blocking. There is
no latest-transform or configured-FOV fallback. Histories retain at most two
seconds and 30 maps/60 images/60 calibrations; a timer handles at most one
eligible image per tick. Zero-stamped images are dropped.

Map positions and IDs are preserved. For projection only, the planar map's
z-coordinate is raised by `sample_height_m`, initially half a small simulated
cone's height. This is an assumption, not a LiDAR-measured cone centroid.
Points behind the camera, outside the image, or beyond the 3D range gate are
excluded. A stripe divides a cone into two or three color regions, so a cone can
match more than one expanded color-region box. All its boxes must have one color,
each box must match no other cone, and together they must not be wider than a
cone at that distance. Other matches remain unclassified; boxes are
approximate associations and can still cover unrelated pixels or objects. The
[fusion README](../lhr_camera_lidar_fusion/README.md#where-the-parts-live) has
the details.

The last five accepted votes per ID confirm a color after three agreeing
observations with at least 70% support. Distinct increasing image timestamps
vote once. Conflicting votes can clear or replace a label; missing camera
observations preserve the last label. New cones are gray (`unknown_cones`),
separate from physical orange (`orange_cones`); blue and yellow use
`blue_cones` and `yellow_cones`. LiDAR display colors/namespaces never count as
camera observations. All cones publish even without camera data.

Input is a complete map snapshot in `map`, with ADD markers in `cones`,
`left_cones`, or `right_cones`. Namespace DELETEs beside an ADD are transitions;
absence from the next snapshot removes an ID. Empty snapshots and DELETEALL
clear state. Mixed frames/timestamps and conflicting ADDs for an ID are
rejected atomically. A cone with a NaN or an infinite position is dropped
alone, as in the track builder, and the rest of the snapshot is used
([#564](https://github.com/LonghornRacingElectric/lhre/issues/564)). The node
logs the count at most once in 5 s. A dropped cone loses its color votes, as a
removed ID does. If no cone in a snapshot is finite, fusion keeps the last
map. Its stamp then stands still, so `safety_node` can trip on
`PERCEPTION_STALE` while the car drives. Label changes/removals delete the old output
namespace. Output ADDs retain the source map timestamp, pose, type, and scale;
the timestamp describes map positions, not camera exposure. Images older than
the last received image are dropped without changing the map, votes, orange
exclusions, or TF history. Map timestamp regression or a backward ROS-clock
jump clears queued inputs and evidence.
An ID moving more than `id_reset_distance_m` from its evidence origin also
starts unknown, and queued old snapshots cannot revive the old evidence.
A restart reusing IDs at almost identical positions cannot be distinguished
from a normal map update by this interface.

| Node parameter | Default | Gazebo argument |
| --- | --- | --- |
| `process_hz` | `10.0` | `fusion_process_hz` |
| `map_max_age_sec` | `0.5` (maximum `2.0`) | `fusion_map_max_age_sec` |
| `camera_max_age_sec` | `0.5` | `fusion_camera_max_age_sec` |
| `sample_height_m` | `0.1625` | `fusion_sample_height_m` |
| `max_color_range_m` | `20.0` | `fusion_max_color_range_m` |
| `pixel_margin` | `6.0` | `fusion_pixel_margin` |
| `vote_window` | `5` | `fusion_vote_window` |
| `min_color_votes` | `3` (at most `vote_window`) | `fusion_min_color_votes` |
| `min_color_fraction` | `0.7` (greater than `0.5`, at most `1.0`) | `fusion_min_color_fraction` |
| `id_reset_distance_m` | `0.5` | `fusion_id_reset_distance_m` |

Height and pixel margin may be zero; other numeric settings must be positive
and finite. Counts are integers. Invalid settings fail startup. HSV bounds
and minimum area reuse the classifier parameters and `cone_color_*` arguments
above, even when its debug node is off. Settings are read at startup.

Pure tests cover projection, axes, mount transforms, pixel/range boundaries,
association, HSV overrides, vote correction, and ID generations. ROS tests
cover stamped TF/retries, calibration pairing, map age, malformed snapshots,
marker transitions, reset, bounded queues, and late subscribers; launch tests
evaluate defaults/overrides through node startup in truth/EKF modes. ROS launch/startup and image-to-planner integration checks run in the
isolated Docker environment. A stationary live-stream smoke check also runs;
see [recorded validation](../lhr_gazebo/README.md#fusion-planner-validation-2026-11-01).
Manual autocross/EKF visuals were confirmed. A later seed-2 live camera
interruption check was reported successful by the operator and passed its
course scoring; see the
[development validation](../../../testing/2026-11-08-side-classifier-fixes/README.md#live-camera-interruption).
No automated timestamp-transition trace or scored camera-classification
accuracy was recorded for that check.
The map does not establish physical-camera accuracy or driving improvement;
planar vehicle TF omits physics roll/pitch. See the
[detailed design](../../../docs/plans/camera-lidar-fusion-design.md) for live
inspection acceptance still to run.

### LiDAR side fallback

The same node publishes `/lhr/perception/cones_classified`, a complete
reliable/transient-local `MarkerArray` using the track builder's side
namespaces. It preserves each source ID, position, pose, scale, type, and map
stamp. In Gazebo fusion mode, the track builder subscribes to this topic.

A confirmed blue camera label becomes `left_cones`; yellow becomes
`right_cones`. Orange keeps its source LiDAR namespace (`left_cones`,
`right_cones`, or unclassified `cones`) in the planner output. Camera evidence can override an
opposite LiDAR side only while the latest processed image uniquely matches
that cone to the same confirmed color and the image is no more than
`camera_max_age_sec` old in ROS time. A missing, ambiguous, or contradictory
match uses the latest LiDAR namespace immediately for boundary colors.
An absent/invalid camera stream or missing calibration/TF uses LiDAR once the previous usable image
expires. The processing timer publishes that transition even with no new map.
Each LiDAR snapshot is republished here as soon as it arrives, whatever the
camera does: a stopped, late, stale or unmatched camera never holds back new
cones, which keep their LiDAR namespace.
Duplicate/older images cannot refresh the timeout. A later matching camera
observation can restore camera priority without discarding the vote history.
Physical orange remains recorded on the inspection map, but it never removes
a cone from geometry-based planning. This preserves acceleration finish gates
and the orange exit lane; both large and small orange cones follow the same
source-side policy, including during camera loss.

LiDAR fallback retains `left_cones`, `right_cones`, or unclassified `cones`
from the source map; it never copies marker RGB as measured camera evidence.
The independent inspection topic keeps its remembered physical colors, so
it may still show blue/yellow while the classified output is using LiDAR.
Each published snapshot begins with DELETEALL for its display, then the
complete current map. A depth-one subscriber can miss a transition without
keeping stale markers. Namespace transitions also delete the old marker on
each output independently.
Removing/resetting an ID also revokes its camera eligibility and physical-color history.

Gazebo enables LiDAR side inference automatically in fusion mode, even with
`lidar_classify_sides:=false`, so the fallback is always available. Run:

```bash
./scripts/run_gazebo_demo.sh perception:=lidar \
  enable_stereo_camera:=true enable_camera_lidar_fusion:=true
```

The same tabs show `/lhr/perception/cones_classified`, the planner's input;
hide the other cone topics when comparing it with `/lhr/perception/cones_fused`.
Gazebo selects
color-aware `boundary` pairing on this output, preserving geometry for unknown
and orange cones. Without fusion, the original planner topic and
explicit side-classifier switch keep their existing behavior. The geometry
classifier remains experimental and retains its documented failure modes.

`fusion_camera_max_age_sec:=0.9` changes the timeout, forwarded as a double;
the node's `camera_max_age_sec` must be finite and positive. Pure tests cover
camera priority, timeout boundaries, unknown sides, orange, contradictory and
missing matches, duplicate stamps, and ID replacement. ROS tests cover output
namespace transitions and timer-driven expiration. ROS checks run in Docker;
see the [validation record](../lhr_gazebo/README.md#fusion-planner-validation-2026-11-01)
for manual confirmation and remaining live-interruption evidence.

## Perception component launch

Use this launch to compare the on-car perception paths. It starts the detector
and fusion only. Start odometry and the sensor transforms with the bench stack,
or replay them from the same recording. Without a driver component, both nodes
read the existing ROS topics from separate drivers.

```sh
ros2 launch lhr_perception perception_components.launch.py
```

Set `lidar:=false` or `fusion:=false` to disable that path's node. An optional
`lidar_params` or `fusion_params` file configures it. To load another
component in its place, set its `*_package` and `*_plugin` to the names in the
installed workspace. Run `ros2 component types` to list registered classes.

These two arguments replace `lidar_impl` and `fusion_impl`, which left with the
Python nodes ([#382](https://github.com/LonghornRacingElectric/lhre/issues/382)).
`ros2 launch` ignores an old name without a warning, so an old command with
`fusion_impl:=off` starts the fusion node:

| Old | New |
| --- | --- |
| `lidar_impl:=python` (the default) | None. The default is now `lidar:=true`, the C++ detector |
| `lidar_impl:=cpp` with `lidar_package` and `lidar_plugin` | `lidar:=true`. The package and the plugin have defaults |
| `lidar_impl:=off` | `lidar:=false` |
| `fusion_impl:=python` (the default) | None. The default is now `fusion:=true`, the C++ fusion |
| `fusion_impl:=cpp` with `fusion_package` and `fusion_plugin` | `fusion:=true`. The package and the plugin have defaults |
| `fusion_impl:=off` | `fusion:=false` |

Set both `livox_package` and `livox_plugin` to load the LiDAR driver in the
LiDAR container. Set both `zed_package` and `zed_plugin` to load the camera
driver in the separate fusion container. Use `livox_params` and `zed_params`
for their ROS parameter files. Set `livox_name` or `zed_name` when you
supply the corresponding file. Match the name and namespace in the file's
node key. With no file, an empty name keeps the driver's default name.
Use `livox_namespace` and `zed_namespace` to set the driver namespaces.

This recipe requires an overlay with a registered Livox component.

```sh
ros2 launch lhr_perception perception_components.launch.py \
  fusion:=false \
  livox_package:=livox_ros_driver2 livox_plugin:=livox_ros::DriverNode \
  livox_params:="$LIVOX_PARAMS" livox_name:="$LIVOX_NODE_NAME" \
  livox_points_source:=/livox/lidar
```

Use the driver configuration that publishes `sensor_msgs/msg/PointCloud2`
(`xfer_format=0` for Livox). The camera driver must publish rectified
`sensor_msgs/msg/Image` and matching `sensor_msgs/msg/CameraInfo`.
Set `livox_points_source`, `zed_image_source`, and `zed_info_source` to
remap a loaded driver's native topics. The shared topics are
`lidar_points_topic`, `left_image_topic`, and `left_info_topic`.
They default to the stack's existing topics.

Confirm each vendor component on the installed Orin before using it in a
measurement. Upstream registration identifies a candidate, and the local
installation determines whether it loads and publishes. [Livox registration](https://github.com/Livox-SDK/livox_ros_driver2/blob/master/CMakeLists.txt) ·
[ZED launch](https://github.com/stereolabs/zed-ros2-wrapper/blob/master/zed_wrapper/launch/zed_camera.launch.py)

Leave a driver's package and plugin empty for a separate driver or bag
playback. Set the shared topics to the inputs from that process. Use
`use_sim_time:=true` when replay publishes `/clock`. Replay from a separate
process measures cross-process delivery.

Use `intra_process:=true` or `intra_process:=false` with the same components
and input for both measurements. This flag sets ROS intra-process delivery
for each loaded component. Both containers use `component_container` by
default. Set `container_executable:=component_container_mt` to use a
multi-threaded executor. Keep this setting fixed between measurements.

A separate driver uses cross-process delivery with this launch. The Livox driver
publishes by const reference, so ROS copies the cloud once before
intra-process delivery. An intra-process trace event confirms the transport
path. It does not measure copies inside the publisher.

See the [benchmark procedure](../../../testing/tools/perception_zero_copy/README.md)
for trace capture and the matched whole-stack replay.
