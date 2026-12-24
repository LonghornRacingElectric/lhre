# Perception tests

Run `colcon test --packages-select lhr_perception` from the ROS workspace,
then `colcon test-result --verbose`. Requires ROS 2 Jazzy and package dependencies.

These tests cover the launch file and the offline tools of this package. The
tests of a node are in the package that holds the node:

- [lhr_lidar_cone_detector](../../lhr_lidar_cone_detector/README.md#tests):
  transforms, scan queue, stacking, sides and the ground fit.
- [lhr_perception_common](../../lhr_perception_common/README.md#tests): map
  association, side classification and color regions.
- [lhr_camera_lidar_fusion](../../lhr_camera_lidar_fusion/README.md#tests):
  projection, color votes, fallback and resets.
- [lhr_camera_color_classifier](../../lhr_camera_color_classifier/README.md#tests):
  the debug image and malformed frames.

The [demo package](../../lhr_demo/README.md) also tests vendor beams through
the detector, boundary planning, and control. These are deterministic tests;
they do not need a display or Gazebo.

`test_mount_check.py` checks the IMU mount check with synthetic gravity:
the configured mount, an upright mount, hand-computed up vectors, roll near
180° for the flipped mount, a yaw that has no effect, the 1° limit on roll
and on pitch, a level-built hoop mount, 0.01 g of noise, g and m/s² units,
empty, non-finite or not N x 3 samples, and a zero or non-finite expected
up vector.

`test_perception_components_launch.py` checks the default nodes, the switch of
each path, topic remaps and component options. It verifies the parameter
values in the component load request for both node-specific and wildcard
driver files. The driver tests use a local component registry without hardware.

`test_recording_evaluator.py` checks complete-frame boundaries, empty
intervals, out-of-order timestamps and stationary gravity alignment. It also
runs the scoring path end to end on a synthetic stationary capture. The
capture holds a cone at the reference, one clutter object and an empty frame.
The test runs it through `evaluate` with each ground model and through the
command line. `test_detector.py` of
[lhr_lidar_cone_detector](../../lhr_lidar_cone_detector/README.md#tests) checks
the `last_scan` result that the evaluator reads.
