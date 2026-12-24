# Skidpad Planner

The skidpad planner fits the cone rings to the car's staging pose.
It uses the fitted layout to publish a path through the four timed laps
and the exit lane. The mission manager and planner share the C++ lap counter.

`SkidpadCore` fits the layout, tracks the route, and latches faults.
`SkidpadShell` is the Robot Operating System (ROS) component. It keeps the
Python planner's parameters, topics, and quality of service.
The planner publishes the path and status every 50 ms.
It reports acquisition progress every 5 s.

The first fit starts from the staging rule: the foremost point of the car is
15 m behind the timing line. `SkidpadShell` reads this point from the vehicle
files. It is the front of the body or of the front wheels, whichever is
further forward. The planner rejects a layout that is more than
`fit_max_offset_m` (default 1.5 m) from this position.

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

## Tests

- `test_skidpad_fit` (gtest) covers partial and noisy cones, wrong and
  repeated cones, a large staging error, the limits relative to the prior in
  each direction, the cones and the arc of each circle, cones on each ring,
  cones that do not fix the layout, the error limit, the Jacobian and the color
  check.
- `test_skidpad_route` (gtest) covers the four laps, the timing line, the
  exit, the lap order and the largest distance from the route. A car that
  faces or moves backward must cause a fault, but a small step back of the pose
  must not. The path must stay at the car on the second lap of each circle.
- `test_skidpad_core` (gtest) covers the staging prior, the steady fit, the
  cone range, the color check, the refit steps in position and heading, a
  layout heading near 180 degrees, cones before the first odometry, old
  odometry and the latched emergency, also after the odometry stops. A car past
  the timing line must cause a fault. Each limit refuses zero, negative,
  infinite and NaN values.
- `test_skidpad_shell` (gtest) covers the parameters, the topic names, the
  message conversion and the replay lineage. Each limit must change the
  planner as the same field of `PlannerConfig` does. The test also runs the
  node on its topics, with intra-process messages and sim time:
  - The car drives the complete figure eight in a rotated map. The test
    calculates the route from the dimensions in rule D.10.1 and compares each
    path with it. It also checks the layout, the markers and the order of the
    phases.
  - The car drives the figure eight again in a map that drifts by 2.6 m. The
    cones arrive in each tick. The refits must keep the path and the published
    layout on the cones.
  - Wrong camera colors and old odometry must empty the path without an
    emergency. A car off the route must cause an emergency in each tick, also
    after it comes back.
- `test_executable.py` runs the installed `skidpad_planner_cpp` with a refused
  `refit_gain`. It fails if the executable does not find the node in its
  library, which the build does not check.
- `test_cpp_fit.py`, `test_cpp_route.py` and `test_cpp_planner.py` run the
  Python cases on the C++ core through the binding.
- `test_parity.py` compares both planners on recorded messages.

The file `test_skidpad_shell.cpp` sets `ROS_AUTOMATIC_DISCOVERY_RANGE` to
`OFF`. Two runs on one ROS domain then do not disturb each other.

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

### Orin timing results

The December 14, 2026 run used a Jetson AGX Orin with ROS 2 Jazzy.
Both planners came from [5ed12f57](https://github.com/LonghornRacingElectric/lhre/commit/5ed12f5750ce1d17befbd237519f0a5f8a0bfae4).
The C++ build used Release mode.

`nvpmodel -q` reported MAXN (mode 0).
`jetperf status` reported `clocks: stock (power mode 0000)`.
The GPU clock floor was 306 MHz. The CPU0 clock floor was 729 MHz.

Both tests replayed the same 106.1 s recorded Gazebo skidpad run.
The recording was `hr-data/inputs/gate/runs/skidpad_r1/bag` on the Orin.
The SHA-256 digest of `bag_0.mcap` was
`ac0965712cec15cf46383b83d9b1ebf0cba7213372ca2f40f8c150a701cea4ca`.
The recording contains odometry and LiDAR cones. This replay used no color topic.

The core test retained three passes after one warm-up pass.
The tick row contains 3,906 samples per implementation at a 50 ms simulated period.

| Core operation | Python p50 / p99 | C++ p50 / p99 |
| --- | ---: | ---: |
| Timer tick | 954.8 / 1,002.3 µs | 47.1 / 61.6 µs |
| Cone input | 11,188.4 / 18,766.8 µs | 91.4 / 165.2 µs |
| Odometry input | 1.1 / 2.9 µs | 2.1 / 5.5 µs |

The C++ core took 4.9% of the Python core’s wall time at the median timer tick.

The node test replayed the recording at its original rate for each planner.
It measured process central processing unit (CPU) time above the idle rate.
The harness sent 69,015 messages to each planner and counted 1,302 paths from each.
The replay included clock, odometry, and cone messages.
The node cost per timer tick uses the number of published paths as its denominator.

| Node metric | Python | C++ |
| --- | ---: | ---: |
| CPU above idle per published path | 62.19 ms | 4.09 ms |
| CPU above idle per replayed input | 1.173 ms | 0.077 ms |
| Peak resident memory | 100.0 MiB | 32.0 MiB |

The C++ node used about 93.4% less CPU for the same number of paths.
The per-path figure includes input callbacks between timer ticks.

To repeat both measurements, use the recorded bag on an idle Orin at MAXN.
From `autonomy/ros2`, build and source the workspace in Bash.

```sh
source /opt/ros/jazzy/setup.bash
colcon build --merge-install --packages-up-to lhr_skidpad_planner lhr_track_builder \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
source install/local_setup.bash
export ROS_DOMAIN_ID=129 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export OPENBLAS_NUM_THREADS=1
bag="$HOME/hr-data/inputs/gate/runs/skidpad_r1/bag"
jetperf status
nvpmodel -q

ros2 run lhr_cpp timing core --adapter lhr_skidpad_planner.parity:SkidpadAdapter \
  --bag "$bag" --sim-time --report /tmp/skidpad-core.json
ros2 run lhr_cpp timing node --python lhr_track_builder/skidpad_planner \
  --cpp lhr_skidpad_planner/skidpad_planner_cpp \
  --bag "$bag" --input /clock --input /lhr/vehicle/odom \
  --input /lhr/sensor/cones_detected --output /lhr/track/centerline \
  --report /tmp/skidpad-node.json -- -p use_sim_time:=true
```

## Measure replay lineage

Pass `trace_replay_lineage:=true` to the headroom harness or Gazebo launch.
The default is `false`. The planner then logs, for each centerline that is not
empty, the stamp of the cone map that last updated the layout. A rejected fit
leaves the previous layout and its cone-map stamp in use. See the
[headroom instructions](../../../testing/2026-12-05-orin-headroom/README.md#trace-c-replay-lineage).
