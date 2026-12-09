# Skidpad Planner

The skidpad planner fits the cone rings to the car's staging pose.
It uses the fitted layout to publish a path through the four timed laps
and the exit lane. The mission manager and planner share the C++ lap counter.

`SkidpadCore` fits the layout, tracks the route, and latches faults.
`SkidpadShell` is the Robot Operating System (ROS) component. It keeps the
Python planner's parameters, topics, and quality of service.
The planner publishes the path and status every 50 ms.
It reports acquisition progress every 5 s.

## Run the C++ component

From `autonomy/ros2`, build and test the package in the ROS 2 workspace.

```sh
colcon build --symlink-install --packages-up-to lhr_gazebo
source install/setup.bash
colcon test --packages-select lhr_skidpad_planner lhr_gazebo
colcon test-result --verbose
```

Gazebo uses the C++ component by default in both perception modes.
Select the Python planner with `skidpad_planner_impl:=python`.
The kinematic demo has no skidpad mission.

## Compare the planners

Record both gate variants with the same seed sequence and gate settings.
Run the gate in an isolated environment.
See [the gate instructions](../../../testing/tools/gate/README.md).
The gate records odometry and LiDAR cones by default.
Add the fused cones topic for a replay with the default camera check.

```sh
for impl in python cpp; do
  SEEDS= ACCEL_REPEATS=0 SKIDPAD_REPEATS=3 IMU_SEED=19 \
    RECORD_TOPICS='/lhr/perception/cones_fused /lhr/skidpad/layout /lhr/skidpad/status' \
    OUT="$PWD/data/skidpad-$impl" EXTRA="skidpad_planner_impl:=$impl" \
    ../testing/tools/gate/run_gate.sh
done
```

Set the replay parameters to match the launch.
For the default gate, add `color_topic: /lhr/perception/cones_fused` to the parameter file.
Repeat `--bag` to replay more recordings.
Use `--sim-time` to drive the 50 ms timer from the recorded clock.

```sh
printf '%s\n' 'color_topic: /lhr/perception/cones_fused' > /tmp/skidpad-params.yaml
ros2 run lhr_cpp parity --adapter lhr_skidpad_planner.parity:SkidpadAdapter \
  --bag data/skidpad-python/runs/skidpad_r1/bag --sim-time \
  --params /tmp/skidpad-params.yaml \
  --tolerances src/lhr_skidpad_planner/tolerances.yaml
```

The adapter compares layout positions and yaw, path coordinates, emergency
flags, and individual JSON status fields.
The file allows 0.1 mm of layout position error, 0.1 mrad of yaw error, and
0.3 mm of path coordinate error for differences in floating-point arithmetic.
The rounded status fields allow one unit of their displayed precision.
Phase, lap order, support counts, and fault strings must match exactly.

## Gate results

The December 6, 2026 hardware-in-the-loop (HIL) Gazebo gate passed all
three runs with each planner. The
[gate and replay report](../../../testing/2026-12-06-skidpad-cpp-port/README.md)
lists the configuration, per-run scores, parity results, and rerun instructions.

The crossing cone on each side lies on its own inner ring and the opposite
outer ring. With noise-free cones, floating-point rounding can select a
different ring and change the support counts. See
[#476](https://github.com/LonghornRacingElectric/lhre/issues/476) for the shared
tie-break follow-up.

## Measure execution time

Run the [timing harness](../lhr_cpp/README.md#timing-harness) on the Orin at
MAXN with stock clocks. Use the same bags, parameters, and adapter as parity.

```sh
ros2 run lhr_cpp timing core --adapter lhr_skidpad_planner.parity:SkidpadAdapter \
  --bag data/skidpad-python/runs/skidpad_r1/bag --sim-time \
  --params /tmp/skidpad-params.yaml

ros2 run lhr_cpp timing node --python lhr_track_builder/skidpad_planner \
  --cpp lhr_skidpad_planner/skidpad_planner_cpp \
  --bag data/skidpad-python/runs/skidpad_r1/bag \
  --input /clock --input /lhr/vehicle/odom --input /lhr/sensor/cones_detected \
  --input /lhr/perception/cones_fused --output /lhr/track/centerline \
  -- -p use_sim_time:=true -p color_topic:=/lhr/perception/cones_fused
```

Record `jetperf status` with the timing result.
