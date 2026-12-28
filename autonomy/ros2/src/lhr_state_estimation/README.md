# lhr_state_estimation

The EKF that replaces ground-truth odometry. Everywhere else in the stack,
`/lhr/vehicle/odom` comes from the simulator and is exact; on the car nothing
will hand us that. This package estimates it from sensors instead, so the
upper stack can be exercised against a pose that is wrong in the ways a real
one will be.

Ground truth stays available on `/lhr/vehicle/odom_truth` whenever the
estimator is running, which is what makes the error measurable rather than
merely plausible.

## The filter

State is `[x, y, yaw, v, yaw_rate]`.

| Step | Source | What it does |
|------|--------|--------------|
| Predict | IMU `linear_acceleration.x` | Propagates the pose and speed forward at `publish_hz` |
| Correct | IMU `angular_velocity.z` | Anchors the yaw rate |
| Correct | Rear wheel speeds | Anchors the longitudinal speed |

Prediction runs on the publish timer rather than on IMU arrival, so losing a
sensor degrades the estimate instead of freezing it. The IMU values are in the
axes of the car ([the axes of the IMU](#the-axes-of-the-imu)).

**Nothing measures position.** Without GNSS there is no absolute reference,
so `x` and `y` are dead reckoned and their covariance grows without bound —
that is correct behavior, not a bug, and it is why the position covariance is
published. Gyro bias is not estimated yet, but it is observable without GNSS
when rear-wheel differential speed gives an independent yaw-rate measurement;
standstill also provides a zero-rate check. Slip and standstill detection are
needed before adding those corrections. Absolute position still needs an
external reference.

The wheel conversion uses the rear pair only: they are unsteered, so their
rolling direction is the body x axis and no steering angle enters it. All four
wheel speeds ride on the sensor topic because the real car reports four (USM,
one CAN frame per corner) and slip detection will want them.

## Nodes

`ekf_node` — subscribes `/lhr/imu/data` (`sensor_msgs/Imu`) and
`/lhr/sensor/wheel_speeds` (`sensor_msgs/JointState`, rad/s per wheel),
publishes `/lhr/vehicle/odom` (`nav_msgs/Odometry`, twist in the body frame
per REP-103) and the `map → base_link` transform.

The planar pose (`x`, `y`, `yaw`) and twist (`v`, `yaw_rate`) covariance entries
come from the filter's `P`. This is a 2D estimate: the unmodelled z, roll,
pitch, lateral and vertical velocity entries remain zero in the ROS odometry
covariance arrays and must not be interpreted as measured certainty.

| Param | Default | Description |
|-------|---------|-------------|
| `imu_topic` | `/lhr/imu/data` | IMU input |
| `wheel_topic` | `/lhr/sensor/wheel_speeds` | Wheel-speed input |
| `odom_topic` | `/lhr/vehicle/odom` | Estimated odometry output |
| `publish_hz` | `50.0` | Predict + publish rate, 4 Hz or more ([why](#a-gap-in-the-prediction)) |
| `frame_id` / `child_frame_id` | `map` / `base_link` | TF frames |
| `publish_tf` | `true` | Broadcast `map → base_link` |
| `wheel_radius` | from `vehicle.yml` | Finite, positive rolling radius (m) |
| `rear_wheel_names` | `['rl', 'rr']` | Joint names to read from the wheel message. `safety_node` has the same parameter: give both nodes the same names |
| `init_x` / `init_y` / `init_yaw` | `0.0` | Finite start pose (m, m, rad) |
| `init_pose_topic` | `''` | Seed the start pose from the first message here instead |
| `sigma_accel` | `1.0` | Process noise: linear acceleration (m/s²), 0 or more |
| `sigma_yaw_accel` | `1.0` | Process noise: angular acceleration (rad/s²), 0 or more |
| `speed_variance` | `0.01` | Wheel-speed measurement variance (m/s)², above 0 |
| `yaw_rate_variance` | `0.0004` | Gyro measurement variance (rad/s)², above 0 |

The node does not start with a number that is not finite or not in its range.
The error names the parameter. A variance of 0 is refused too: two corrections
with no prediction between them then divide zero by zero.

`init_pose_topic` stands in for the survey or GNSS fix that will seed the
filter on the car. The kinematic demo passes an explicit start pose because
the launch file sets it; the Gazebo demo seeds from truth because the world
file chooses where the car spawns.

## The axes of the IMU

The filter needs the forward acceleration (m/s²) and the yaw rate (rad/s) in
the axes of the car: x forward, y left, z up. The `frame_id` of a message tells
which axes it has.

| `frame_id` | Source | What the node does |
| --- | --- | --- |
| `livox_frame` | The IMU in the Mid-360, from `livox_ros_driver2` | Turns it with the mount of the LiDAR, `sensors.lidar.rpy_rad` in [`vehicle/autonomy.yml`](../../../../vehicle/README.md) |
| `base_link` | `inertial_sim` | Uses it as it is |
| `imu` | The FMU | Uses it as it is |
| `fsae_vehicle/chassis/imu_sensor` | The IMU of the Gazebo plant. Gazebo makes this name from the model | Uses it as it is |
| Any other name, or none | | Drops the message |

In the design mount, the LiDAR hangs upside down with its nose 7° down. Without
the turn, a left turn reads as a right turn, and a level car at rest reads
-1.2 m/s² of forward acceleration.

A new IMU, or a new name for one, needs a line in `src/inputs.cpp`. A guess
about its axes can give a wrong pose with no fault. A dropped message gives
`IMU_STALE`.

The real IMU is not connected yet. The Mid-360's driver gives the acceleration
in g ([bench session](../../../testing/2026-12-06-bench-session/README.md)), and
this node cannot see the unit of a message. So a node between `/livox/imu` and
`/lhr/imu/data` must change g to m/s². Without it, the filter gets a tenth of
the acceleration.

## Messages that the node drops

One value that is not finite would stay in the state until a new start of the
node. So the node drops these messages and keeps its state:

- An IMU message with a frame that is not known, or with an acceleration or a
  rate that is not finite.
- A wheel message without a finite velocity for each of `rear_wheel_names`.
- A start pose that is not finite. The node then waits for the next one.

It logs a warning for the first message of each kind. `safety_node` reads the
IMU and wheel messages with the same functions (`inputs.hpp`). A dropped message
is not fresh there, so it trips `IMU_STALE` or `WHEEL_STALE` when no good one
comes for 0.25 s ([checks](../lhr_safety/README.md#checks)).

## A push backward

Orion's wheel speed has no sign, so a push backward looks like a drive forward
to the filter. The accelerometer shows the direction only while the speed
changes, and the wheel speed overrules it.

- The speed and the pose move forward. After a push of 5 m backward, the pose is
  5 m in front of the start and not 5 m behind it. The error is two times the
  distance.
- The yaw stays right, because the gyro has a sign.
- No fault trips, and nothing corrects the pose later, because no sensor
  measures the position.

So do not push the car backward after the node starts. If you must, start the
stack again with the car at its start position.

## A gap in the prediction

One tick predicts over the time since the last one. That time is on a steady
clock ([clocks on the car](../../README.md#clocks-on-the-car)), so a step of
the system clock changes only the stamps of the odometry. The pose moves on as
before ([#611](https://github.com/LonghornRacingElectric/lhre/issues/611)).

The interval can still be wrong: the process got no CPU time, or `/clock`
jumped. In the simulator, the node can also start before the first `/clock`
message, and then its first interval starts at 0 s. The filter then does not
know what the car did. So it refuses an
interval that is negative or longer than 0.5 s:

- It keeps the whole state and the covariance, and logs a warning.
- The next interval starts at this tick. The filter keeps the last speed and
  yaw rate, and the next sensor messages correct them.
- It does not coast over the gap. At 5 m/s, a gap of 5 s would move the pose
  by 25 m on one old speed.
- It does not go back to its start pose either. No sensor measures the
  position, so only a new start of the node can do that.

The pose is then wrong by the distance that the car drove in the gap. So
`safety_node` always trips `ODOM_STALE` on such a gap, with the default
`odom_timeout_s` of 0.25 s:

- When only `ekf_node` stands still, it trips 0.25 s after the last odometry.
- When the whole computer stands still, it trips in its next tick
  ([a freeze of the computer](../lhr_safety/README.md#a-freeze-of-the-computer)).
  At 5 m/s the pose is then 3 m behind after 0.6 s, and 15 m after 3 s.

An interval of 0.5 s or less is a late tick, and the filter predicts over it.
`publish_hz` must be 4 Hz or more, so that two periods fit in the limit.

## Running it

Both demos take `estimator:=truth|ekf`. `truth` is the default and changes
nothing.

```bash
./scripts/run_demo.sh estimator:=ekf
./scripts/run_gazebo_demo.sh estimator:=ekf track_style:=oval
```

The `ekf_node_cpp` executable is the node, named `ekf_node`. It runs the
`lhr_state_estimation::EkfShell` component on a single-threaded executor
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)):

| Piece | Files |
|---|---|
| Filter and sensor updates (Eigen, no ROS) | `ekf.hpp`, `src/ekf.cpp` |
| What the filter takes from an IMU or wheel message (no ROS), also for `safety_node` | `inputs.hpp`, `src/inputs.cpp` |
| ROS messages, parameters, clock and transforms | `ekf_shell.hpp`, `src/ekf_shell.cpp` |
| Binding for the Python tests and the parity adapter | `src/binding.cpp` (`lhr_state_estimation_core`) |

Under `ekf` the simulator's ground truth is remapped to
`/lhr/vehicle/odom_truth` and `/tf_truth`, and the estimator takes over
`/lhr/vehicle/odom` and `/tf`. The sensors depend on the plant. In the
kinematic demo
[`lhr_sensor_sim`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_sensor_sim/lhr_sensor_sim/inertial_sim_node.py)'s
`inertial_sim` synthesizes both from truth. On the Gazebo plant, Gazebo
bridges its physics IMU and `inertial_sim` supplies wheel speeds. On
`plant:=fmu`, which the Sim v2 gate runs, the FMU publishes its
[modeled IMU and hub speeds](../lhr_sim_fmu/README.md#modeled-imu-and-wheel-speeds),
wheel slip included. `track_builder`, `pure_pursuit`,
`mission_manager` and the LiDAR detector read the same topic names they
always did, so they run on the estimate. Two consumers move to truth on
purpose: the kinematic demo's `lidar_sim` renders from truth odometry, so
the scene stays put while the estimate drifts, and `metrics` scores
cross-track error, progress and the lap on truth.

Dial in error to see the filter work for its living:

```bash
./scripts/run_demo.sh estimator:=ekf gyro_bias:=0.03 wheel_scale_error:=1.03
```

## Measuring it

`lhr_metrics` scores the estimate against truth when `truth_odom_topic` is
set, which both demos do. Three columns join `data/metrics.csv`:
`mean_pos_error`, `max_pos_error` (m) and `mean_yaw_error` (rad). They are
blank under `estimator:=truth`, since nothing publishes a truth topic then.

Measured on the kinematic autocross lap, default noise: mean 0.03 m,
max 0.24 m. With `gyro_bias:=0.03 wheel_scale_error:=1.03`: mean 5.2 m,
max 16.6 m. Both were measured before #154 moved scoring to truth and #168
compared each estimate with truth interpolated at the estimate's own
stamp, so current rows are not directly comparable.

Cross-track error barely moved between those runs, because it was then
scored from the estimate, the same pose the controller steers by: the
loop stayed self-consistent while the car quietly drove somewhere else.
Under `ekf` metrics now scores CTE, progress and the lap on truth, so
drift shows up there and can fail the run. The position-error columns
still say how much of it the estimate caused.

## Parity and timing

`lhr_state_estimation.parity:EkfAdapter` feeds the core the recorded sensor
messages and returns the odometry and the transform of each tick. Use it to
show that a change to the core keeps its outputs. From `autonomy/ros2`, run
the [gate](../../../testing/tools/gate/README.md) with both sensor inputs in
the bags. The default matrix enables IMU and wheel noise.

```bash
RECORD_TOPICS='/lhr/imu/data /lhr/sensor/wheel_speeds' ../testing/tools/gate/run_gate.sh
```

Set `BAG` to a run's `bag/` directory. Pass each recording with a separate
`--bag`. Record the outputs before the change and compare after it:

```bash
TOL="$(ros2 pkg prefix --share lhr_state_estimation)/config/ekf_parity_tolerances.yaml"
ros2 run lhr_cpp parity --adapter lhr_state_estimation.parity:EkfAdapter \
  --sim-time --bag "$BAG" --record before.json
# Change the core and build, then:
ros2 run lhr_cpp parity --adapter lhr_state_estimation.parity:EkfAdapter \
  --sim-time --bag "$BAG" --reference before.json --tolerances "$TOL"
```

Replay uses the recorded `/clock` and seeds the filter from the first
`/lhr/vehicle/odom_truth` message, as Gazebo does. For recordings with
different settings, pass a ROS parameter file with `--params`.

The replay decoder skips [the messages that the node
drops](#messages-that-the-node-drops), and the report counts them. The node
still publishes odometry. With repeated invalid wheel messages, its speed
estimate depends on acceleration and can drift.

The absolute limits allow differences from floating-point matrix operations.
Timestamps, frame names and fields outside the table must match exactly.
The replay report lists the largest observed differences by field.

| Field | Absolute limit |
| --- | --- |
| Odometry position and transform translation | 1e-8 m |
| Orientation and rotation quaternion components | 1e-9 (unitless) |
| Odometry pose covariance | 1e-8 in each entry's units |
| Longitudinal speed | 1e-9 m/s |
| Yaw rate | 1e-9 rad/s |
| Odometry twist covariance | 1e-9 in each entry's units |

Run both timing measurements on jet-sone at MAXN with stock clocks.
Use the same bags and confirm the clock and power mode in the report.
Use an unused ROS domain with local-only discovery for the node replay.

```bash
ros2 run lhr_cpp timing core --adapter lhr_state_estimation.parity:EkfAdapter \
  --sim-time --bag "$BAG" --report before-core.json
ros2 run lhr_cpp timing node --node lhr_state_estimation/ekf_node_cpp \
  --sim-time --bag "$BAG" --input /lhr/vehicle/odom_truth --input /lhr/imu/data \
  --input /lhr/sensor/wheel_speeds --output /lhr/vehicle/odom \
  --report before-node.json -- -p init_pose_topic:=/lhr/vehicle/odom_truth
```

After the change, run them again with `--baseline before-core.json` and
`--baseline before-node.json`. Core timing lists IMU, wheel and timer calls
separately. For node timing, compare `busy_cpu_ms_per_output` and the number
of odometry messages. The timer publishes at 50 Hz by default, so it
produces fewer messages than the total number of sensor inputs.

### Jetson results for #375

These results, from December 2026, compare this node with the Python node
that it replaced ([#382](https://github.com/LonghornRacingElectric/lhre/issues/382)
removed that one). Jet-sone ran both from commit `ca61227` at MAXN with stock
clocks. That commit has the same estimator package as the rebased port commit
[`d80b8bd`](https://github.com/LonghornRacingElectric/lhre/commit/d80b8bdc756f532de62c0326bb20542bcbf8840a).
The recording was `cpp/runs/autocross_s1_r1/bag` from the paired
noisy Gazebo gate. The vehicle bundle was `orion-baseline-3` and the BobSim
commit was `999dc8438cfebbca277a4c1b231cd6517609f1d5`.

| Core operation | Python p50 / p99 (µs) | C++ p50 / p99 (µs) |
| --- | ---: | ---: |
| IMU correction | 44.545 / 53.441 | 1.408 / 1.856 |
| Wheel correction | 40.224 / 48.448 | 2.688 / 3.488 |
| Prediction and output tick | 45.025 / 54.497 | 11.360 / 13.184 |
| Initial pose input | 0.704 / 0.832 | 2.144 / 2.944 |

The C++ initial pose timing includes a call through the Python binding.
Most initial pose calls arrive after the filter accepts its seed. The C++
executable calls the core directly.

| Node replay | Python | C++ |
| --- | ---: | ---: |
| Input messages | 204,098 | 204,098 |
| Odometry messages | 2,480 | 2,480 |
| Busy CPU per input (ms) | 1.227 | 0.060 |
| Busy CPU per odometry message (ms) | 101.002 | 4.968 |
| Peak resident memory (MiB) | 75.21 | 32.48 |

The C++ node used 20.3 times less busy CPU per odometry message in this
replay. Both implementations passed all 21 Gazebo gate runs on the same
commit. The parity replay compared 105,020 outputs from the 42 bags with
zero differences outside tolerance.

## Tests

The core parity test compares all five state values and every entry in the
5 by 5 covariance matrix across 1,000 ticks. It covers turns, yaw wrap,
acceleration, repeated timestamps, a clock rewind, and a 3 s gap. It checks
them against `parity_golden.json`, recorded from the Python core before its
removal ([golden files](../lhr_cpp/README.md#golden-files)).

The Python tests run the core through its binding, so they need a built
workspace:

```bash
colcon test --packages-select lhr_state_estimation
```

The gtests and `test_executable.py` cover the core and the node:

- The gtest `test_inputs` covers the messages that the EKF drops and the axes of
  the IMU. It has the design mount as directions of the sensor's axes, and it
  compares other mounts with Eigen. A simulated IMU must not turn.
- The gtest `test_ekf_core` drives the core through a left and a right turn,
  so that the yaw wraps in each direction. The car also reverses, and it
  stands still at the end. The test compares each estimate and the full
  covariance with a second filter, which is in the test and uses other
  formulas. A turn at 12 m/s and 1.3 rad/s must agree with the arc that the
  car drives. The default tuning must smooth the wheel noise, follow the start
  of a turn in 0.1 s and hold the wheel speed when the accelerometer reads
  0.5 m/s^2 too much. A value that is not finite must change nothing. A push
  backward must give the pose that [the README tells](#a-push-backward).
- The gtest `test_ekf_shell` checks the parameters, the refused rates and the
  message fields. It also runs the node on its topics, with intra-process
  messages and simulated time. The node must wait for its seed, follow a turn
  and publish once in each period, also at a fractional rate. It must use each
  sample that waited. A message that it drops must change nothing. The same turn
  with the IMU in the mounted LiDAR and with a simulated IMU must give the same
  pose. The node must continue when the clock goes back. One case uses the clocks
  of the car: the first prediction interval must start when the node starts.
- Both gtests step the system clock in each direction and make
  [gaps in the prediction](#a-gap-in-the-prediction). The pose must not jump.
- `test_executable.py` runs the installed `ekf_node_cpp` with a refused
  `publish_hz` and a refused variance. It fails if the executable does not find the node in its
  library, which the build does not check.

They do not measure the DDS delivery or the tuning on real sensors. No test has
data from the real IMU on the car.

## Not done yet

- **GNSS.** The correction that bounds position drift. Needs a sim GNSS
  model first; see [on-car architecture](../../../docs/plans/on-car-architecture.md).
- **IMU lever arm.** The IMU in the Mid-360 sits at the LiDAR, not at
  `base_link`; the centripetal and angular-acceleration terms that implies
  are ignored. The FMU's IMU reads at the chassis origin and says so with its
  `imu` frame, so on `plant:=fmu` the error is in the input, not assumed away.
- **A rear wheel that reads wrong.** One rear corner that fails and reads 0
  halves the speed, with no fault
  ([#613](https://github.com/LonghornRacingElectric/lhre/issues/613)). A limit
  for the difference of the two wheels needs a drive with good wheel speeds.
  Today Orion's rear wheel speed is right only below 3.5 m/s, and its front
  wheel speeds always read 0
  ([#605](https://github.com/LonghornRacingElectric/lhre/issues/605)). The
  recording must have both rear wheels, the motor speed and the yaw rate, with
  tight corners, launches and hard stops up to 10 m/s or more.
- **Front wheels and differential yaw rate.** Both are on the wire and unused.
- **Slip.** Wheel speed is trusted as ground speed. It will not be under
  braking or launch, and on `plant:=fmu` it is not: the FMU's hub speeds slip.
- **Gyro bias.** Not estimated
  ([#87](https://github.com/LonghornRacingElectric/lhre/issues/87)). The Sim v2
  gate runs the FMU IMU with white noise and `imu_startup_bias:=false` until
  this lands; with the startup bias on, a run's drift depends on its
  `imu_seed` draw and reached 23.6 m on 11/29.
