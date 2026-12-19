# Perception tests

Run `colcon test --packages-select lhr_perception` from the ROS workspace,
then `colcon test-result --verbose`. Requires ROS 2 Jazzy and package dependencies.

Checks cover full mount rotation, ground and body rejection, delayed clouds
with an older vehicle and mount pose, missing transforms, and invalid stamps.
The [demo package](../../lhr_demo/README.md) also tests vendor beams through
this detector, boundary planning, and control. These are deterministic tests;
they do not need a display or Gazebo.

`test_stacking.py` checks sparse independent scans under vehicle motion,
duplicate timestamps, empty-scan expiration, replay resets and bounded
history. A transitive-neighbor check confirms clustering joins a chain of
points, not only those within the seed point's radius. These tests
establish registration behavior, not hardware recall.

`test_mount_check.py` checks the IMU mount check with synthetic gravity:
the configured mount, an upright mount, hand-computed up vectors, roll near
180° for the flipped mount, a yaw that has no effect, the 1° limit on roll
and on pitch, a level-built hoop mount, 0.01 g of noise, g and m/s² units,
empty, non-finite or not N x 3 samples, and a zero or non-finite expected
up vector.

`test_ground_plane.py` checks the ground fit without ROS. `ground_scenes.py`
builds seeded scans of cones on ground that the body tilts over: level,
1.5° pitch, 1° roll, both together, and a 2 % grade with a 1 % cross slope.
The fit must find the roll, pitch and offset, and its heights must drop the
ground and keep the cones. On the same scans the fixed band lets thousands of
ground returns through, which shows that the cases bite. Other checks cover
each fallback (too few candidates or inliers, a strip of candidates, too much
tilt or offset), low clutter inside the window, subsampling and parameter
validation. `test_ground_model.py` runs the detector on those scans: with
`ground_model:=plane`, the default, it maps every cone and no ground, and
with `ground_model:=band` the tilted scans give false cones. It also checks
the default (`plane`, with its ground topic), the published fit record, the
fallback to the band, and that a sensor-frame cut needs the band.
Gazebo's `test_ground_model_launch.py` checks that each `lidar_ground_*`
argument reaches the node with the node's default and type.

`test_perception_components_launch.py` checks the Python defaults, container
selection, topic remaps and component options. It verifies the parameter
values in the component load request for both node-specific and wildcard
driver files. The tests use a local component registry without hardware.

`test_recording_evaluator.py` checks complete-frame boundaries, empty
intervals, out-of-order timestamps and stationary gravity alignment. It also
runs the scoring path end to end on a synthetic stationary capture. The
capture holds a cone at the reference, one clutter object and an empty frame.
The test runs it through `evaluate` with each ground model and through the
command line. `test_detector.py` checks the
`last_scan` result that the evaluator reads.

`test_pose_history.py` covers scan-time pose interpolation through angle
wrap, simulation clock resets and sharp-turn reprojection.
`test_cone_map.py` covers nearest-cone, one-to-one map association.
`test_cone_side_classifier.py` covers side voting, boundary gap bridging,
rejected cross-track links (including 2.8/3.0 m widths, partial votes and
aligned gaps) and correction hysteresis. `test_side_recovery.py` checks
stationary startup, duplicate stamps, unsupported confirmations, retained
out-of-view evidence and DELETE/ADD namespace replacement after a correction.
`test_unclassified_mode.py`
checks that `classify_sides:=false` still deduplicates and publishes every
cone. `test_cone_color.py` covers the camera color regions, thresholds and
image decoding; `test_camera_color_classifier.py` checks that the node keeps
the image header and drops malformed frames.

Camera fusion adds ROS-independent projection, region-association and vote tests
in `test_camera_lidar_geometry.py`. `test_camera_lidar_fusion.py` uses actual
ROS camera/map messages and TF to check timing, resets, marker lifecycle, and
late-subscriber behavior. Its ROS checks skip when `rclpy` is unavailable;
a skipped test does not verify integration. Gazebo's
`test_camera_lidar_fusion_launch.py` evaluates defaults/overrides and starts
fusion with those parameters in truth and EKF modes.

Fallback checks distinguish persistent physical-color history from current
camera eligibility. Pure tests cover priority, timeout boundaries, latest-frame
visibility/conflicts and ID generations; ROS tests check the separate classified
output, deletion markers and timer expiration with no new map.
`test_new_lidar_cones_reach_the_planner_however_the_camera_fails` grows the
LiDAR map while the camera stops, sends late or stale frames, or lacks
calibration or TF, and checks that every classified message holds the newest
map, new cones uncolored (the Sim v2 frozen-map stop).

Delayed-image regression checks preserve the map, votes, physical-orange
evidence, and dynamic TF for both small and large image timestamp regressions,
and verify that subsequent fresh frames still process. Map/clock regression
checks separately verify that actual epoch changes discard previous evidence
and dynamic poses while retaining the static mount.

Orange stays orange on the inspection output while the classified output
preserves its LiDAR side/unknown namespace. Gazebo's acceleration regression
uses the generated full course, confirms camera colors, and checks that the
resulting planner path extends past the 75 m finish with both classified and
unclassified orange source cones. This catches the premature stop caused by
excluding the orange finish gate and exit lane.
