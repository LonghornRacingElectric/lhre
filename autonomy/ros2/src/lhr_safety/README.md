# lhr_safety

The software half of the safety loop from the PDR: `safety_node` watches the
stack and stops the car when it stops being trustworthy. The hardware half
(pit-phone heartbeat, BEVO timer, VCU watchdog, relay chain, front-circuit
valve) is the 12/2 bench rig's job; this node is what that loop will listen
to.

The rule it follows is the PDR's: software may only ever keep the stop loop
from firing by actively saying all is well; it can never block a stop. The
heartbeat only advances while every check passes and nothing is latched, so
a fault, a crash or a hang all look the same to whatever is listening.
`mission_manager` already listens: with `safety:=true`, READY waits for
`safety_settle_s` (2.0 s) of heartbeat with no gap over 0.25 s. After that, a
gap over 0.25 s ends READY (back to OFF) and DRIVING (to EMERGENCY)
([lost heartbeat](../lhr_mission_manager/README.md#lost-safety-heartbeat)).

## Checks

| Fault | Trips when | Reads |
|---|---|---|
| `CLOCK_STEP` | The system clock moved more than 0.05 s against the steady clock between two ticks ([below](#a-step-of-the-system-clock)) | the clocks of the computer |
| `ODOM_STALE` | No odometry for `odom_timeout_s` (the EKF or bridge died or hung), or no tick for that time ([below](#a-freeze-of-the-computer)) | `/lhr/vehicle/odom` |
| `EKF_DIVERGED` | Any non-finite field, speed over `max_speed_factor` x the car's top speed from `autonomy.yml`, or (once enabled) position standard deviation over `max_position_std_m` | `/lhr/vehicle/odom` |
| `IMU_STALE` | No IMU sample that the EKF uses for `imu_timeout_s` (only with `monitor_imu`). The EKF predicts on its own timer, so after the IMU dies its odometry stays fresh and finite and `ODOM_STALE` never fires; the pose drifts on the last yaw rate and acceleration instead | `/lhr/imu/data` |
| `WHEEL_STALE` | No wheel message that the EKF uses for `wheel_timeout_s` (only with `monitor_wheels`), for the same reason | `/lhr/sensor/wheel_speeds` |
| `MISSION_STALE` | No mission status for `mission_timeout_s` while the last one was `READY` or `DRIVING`: `mission_manager` (10 Hz) died with the car armed, so nothing would act on an emergency | `/lhr/mission/status` |
| `CMD_STALE` | No `/lhr/vehicle/cmd` for `cmd_timeout_s`. Once it has a mission status, `pure_pursuit` publishes at 20 Hz, so silence means the controller died while the actuators hold its last command | `/lhr/vehicle/cmd` |
| `CMD_INVALID` | A command with a steering angle or a speed that is not finite. The Gazebo adapter would clamp such an angle to full lock, and no speed limit works on such a speed | `/lhr/vehicle/cmd` |
| `LIDAR_STALE` | No fresh cloud for `lidar_timeout_s` (only with `monitor_lidar`). A cloud is fresh when its stamp is at most 0.5 s from the clock ([below](#an-old-cloud)) | `/lhr/lidar/points` |
| `LIDAR_BLIND` | For `lidar_timeout_s`, each fresh cloud had fewer than 1000 returns from 0.8 m to 20 m (only with `monitor_lidar`): the window is covered, or the driver sends pieces of a frame ([below](#a-lidar-that-sees-nothing)) | `/lhr/lidar/points` |
| `PATH_STALE` | No path for `path_timeout_s` (0.6 s): the planner died or hung, and the controller still drives its last path ([below](#a-dead-planner)) | `/lhr/track/centerline` |
| `PERCEPTION_STALE` | The cone map that the planner has did not advance for `perception_timeout_s` (1.0 s) of arriving clouds (only with `monitor_perception`). The path is built from that map, so the car would drive a stale path to its end. A map without cones is a fault only while `DRIVING` ([below](#a-cone-map-that-stops-before-the-start)) | `/lhr/track/centerline/cone_map` from the planner, `/lhr/lidar/points` |
| `SPEED_CAP` | Only in the missions teleop and inspection: a speed command above the cap of the mission, or a measured speed above `max_speed_factor` x that ([below](#teleop-and-inspection)) | `/lhr/mission/selected`, `/lhr/vehicle/cmd`, `/lhr/vehicle/odom` |
| `GEOFENCE` | Further than `geofence_radius_m` from where the car armed (entered `READY`). The fence only exists while armed: a status other than `READY` or `DRIVING` drops it, and the next arming centres a new one where the car is ([#395](https://github.com/LonghornRacingElectric/lhre/issues/395)). If no pose came before the car armed, the first pose is the centre | `/lhr/vehicle/odom` |
| `STEER_TRACKING` | The measured steering angle differs from the command by more than `steer_angle_tol_rad` for `steer_angle_window_s`, after allowing the actuator `autonomy.yml`'s rate limit and `steer_lag_s` to get there ([below](#a-steering-motor-that-is-late)); or the measured angle stops arriving, or never arrives, for `steer_angle_timeout_s`. The yaw-rate fallback below runs only with `require_steer_measurement` off | `/lhr/vehicle/cmd`, `/lhr/vehicle/steering_measured` (for the fallback, the gyro on `/lhr/imu/data` with `monitor_imu`, else `/lhr/vehicle/odom`, and the forward speed from `/lhr/vehicle/odom`) |

For `IMU_STALE` and `WHEEL_STALE`, a message that the EKF drops does not count
as fresh: one with a value that is not finite, with an unknown IMU frame or
without the names of the rear wheels
([messages that the node drops](../lhr_state_estimation/README.md#messages-that-the-node-drops)).
Both nodes use the same functions for that. The gyro of the yaw-rate fallback is
in the axes of the car, also with the IMU in the mounted LiDAR.

The order above is the priority when several fire at once. A step of the
clock can cause any of the others, so it is first. A dead or
diverged pose explains everything downstream of it, so it is reported
first, then a dead EKF input, which explains the pose drifting, then a dead
mission manager. A dead planner sends neither a path nor the stamp of its map,
so `PATH_STALE` comes before `PERCEPTION_STALE`. None of the checks read ground
truth. A topic that never arrives counts as stale from node startup, except the
mission status, which only counts once a status has armed the car, and a clock that jumps backwards (a sim
reset) counts as stale rather than as perfectly fresh.

`PERCEPTION_STALE` comes from Sim v2's `odom_nan_v8_r2`: the track builder's
cone input froze 9.5 s in while the LiDAR detector kept adding cones, the
car drove the stale path to its end and stopped there at 14.85 s, and no
check fired. A map has advanced when the newest stamp on its cones changes.
The detector stamps every map it builds and fusion relays that stamp, so
fusion's timer republishing an old map does not count. The age is measured
against the newest cloud: a LiDAR gap holds the map still with it and is
`LIDAR_STALE`'s to judge (which ranks first), so no gap under
`lidar_timeout_s` can trip this, even with that raised to 1.5 s for CPU
rendering. Healthy Sim v2 runs on both plants lag at most 0.2 s (maps
advance every 0.1 to 0.18 s), and a cloud the detector drops while it
waits up to 0.5 s for TF adds less than that, so 1.0 s leaves margin. The
check only runs while `DRIVING`: before that a missing map must not withhold
the heartbeat `READY` waits for, and after the finish the car is stopped.
Driving without ever having had a map trips at once.

The planner tells this node which map it has
([#353](https://github.com/LonghornRacingElectric/lhre/issues/353)). Before,
this node read the cone topic itself, so it saw no fault when only the
planner's own connection to that topic stopped. That can be the cause of
`odom_nan_v8_r2`. Its recording cannot show whether this connection or the
output of the fusion stopped. Now `track_builder` and `skidpad_planner` publish the newest
stamp of each cone map that they receive on `/lhr/track/centerline/cone_map`
([`cone_map_stamp.hpp`](../lhr_cpp/README.md#cone-map-stamp)). A stop anywhere
from the detector to the planner thus trips here.

- A planner that does not publish this topic counts as a planner without a
  map: the car trips when it starts to drive. A new planner must thus publish
  the topic, or its launch file must set `monitor_perception` to `false`.
- The planner sends the stamp when it receives the map. If its timer then
  stops, the stamps go on, and `PATH_STALE` trips.
- A car that stands still or sees no new cone does not trip, because the
  detector stamps a new map for each scan.

Odometry arrives faster than the 20 Hz checks run, so a bad sample (a NaN, a
speed spike, a step outside the fence) is held until the next check reads
it rather than being overwritten by the good sample after it.

### A dead planner

`track_builder` sends its path at 5 Hz and `skidpad_planner` at 20 Hz, also
when the path is empty. Silence thus means that the planner died or hung. The
controller keeps the last path and stops only when that path is 1.0 s old. No
check found this before
([#614](https://github.com/LonghornRacingElectric/lhre/issues/614)): the car drove
8.5 m to 8.8 m after the kill at 4.8 m/s, the mission stayed in `DRIVING`, and
the car could start again without a person when the path came back.

- `path_timeout_s` is 0.6 s. One lost path at 5 Hz leaves a gap of 0.4 s, which
  does not trip. The limit is less than the 1.0 s of the controller.
- In 237 recorded gate and fault runs, the longest gap was 0.20 s with
  `track_builder` and 0.06 s with `skidpad_planner`.
- The check runs in all mission states, thus the car cannot arm without a
  planner.
- An empty path is not a fault. The planner sends one before it sees the first
  cones, and the controller stops for it.
- `track_builder` is also silent while the pose is not finite. `EKF_DIVERGED`
  finds that first, and it has the higher priority.
- The planner can also be late because the computer has no CPU time for it. One
  simulation on a computer with too much load (before this check) had a gap of
  0.76 s in the path, while all nodes were frozen. The check trips there. The
  path was then almost as old as the controller accepts.

### A cone map that stops before the start

When the cone detector or the fusion node dies, the planner goes on with its old
map and sends the same path again and again. So the path does not show the fault.
Before [#684](https://github.com/LonghornRacingElectric/lhre/issues/684), this node
looked at the age of the map only in `DRIVING`. The car stayed `READY` with a dead
detector, and stopped 0.1 s after the go.

- The check now runs in all mission states. In `READY` it trips. In `OFF` it holds
  the heartbeat back, so the car does not get `READY`, also after a reset.
- A map without cones is not a fault before `DRIVING`. After a reset, the detector
  clears its map and sends an empty one. The car can then stand in front of a course
  that it does not see yet. It has no path, so `mission_manager` keeps it in
  [`OFF`](../lhr_mission_manager/README.md#no-path-in-ready).
- The planner sends the stamp 0 for a map without cones, so this node can tell an
  empty course from a dead detector.
- With no selected mission, no planner sends the path, and the stamp is 0. A detector
  that died shows when a mission is selected. The planner then sends the stamp of its
  old map, and the car stays in `OFF`.
- Before the first map, this node cannot tell them apart. The car has no path then,
  and stays in `OFF`.

### A LiDAR that sees nothing

A covered window does not stop the clouds. The Mid-360 still sends its 20,000
points at 10 Hz, and puts each beam without a return at the origin. The detector
finds nothing in such a cloud. It then sends its last map again with a new
stamp, so `LIDAR_STALE` and `PERCEPTION_STALE` stay quiet
([#614](https://github.com/LonghornRacingElectric/lhre/issues/614)).

A road without cones is normal, so the check does not count cones. It counts
the returns from 0.8 m to 20 m, the range that the detector uses:

| Cloud | Returns in range |
|---|---|
| Mid-360 outdoors, the frame with the fewest (10/4 recordings) | 5868 |
| Mid-360 indoors, the frame with the fewest (10/4 recordings) | 10,913 |
| Simulated Mid-360, the frame with the fewest | 10,871 |
| One packet of the Livox driver | 96 at most |
| Covered window | 0 |

- The limit is 1000 returns, about one sixth of the lowest frame of the real
  sensor. The ground gives returns too, so a part of a course with few cones
  does not come near the limit: the lowest frame on acceleration had 10,873.
- The Livox driver sends clouds of one packet for some time after a step
  forward of the system clock. Those clouds also count as blind.
- A cloud that the detector cannot read, for example one without `x`, also
  counts as blind.
- `LIDAR_BLIND` has its own code because the crew must clean the window, not
  look for a loose cable.
- The check does not find a window that is covered in part. A LiDAR that looks
  at the ground on one side only still has 1000 returns. That needs data of a
  dirty window on the car.
- The limits are constants in `monitors.hpp`, not parameters.

### An old cloud

The detector accepts a cloud with a stamp up to 10 s old, because its transform
buffer goes that far back. A driver or a computer that is late then gives a map
of the past, and the car drives on it. A cloud thus counts as fresh only when
its stamp is at most 0.5 s from the clock of this computer, in either direction.
0.5 s is also how long the detector waits for the pose of a cloud. The delay in
the simulator is at most 0.05 s. The stamp of the real sensor is the time of the
first point, so a frame arrives about 0.1 s after its stamp.

When the LiDAR stamps with its own clock, which starts at zero, no cloud is
fresh and the car cannot arm. The detector could not find the pose of those
clouds.

### A car that does not slow down

No check compares the commanded speed with the measured speed, so a brake that
does not work shows only as a car that drives on
([#614](https://github.com/LonghornRacingElectric/lhre/issues/614)). This is a known gap, not
a decision that the check is not necessary. The check needs the deceleration
that the car must reach, and nobody has measured it on Orion. The design:

- While the command asks for less speed than the measured one, integrate the
  deceleration that the controller asks for. Allow a measured share of it.
- Trip when the measured speed is above that ramp for a window, as
  `STEER_TRACKING` does for the angle.
- Use the wheel speeds, not the EKF, so that a wrong pose cannot hide it.

### A steering motor that is late

The delay from a command to the motion of Orion's steering motor is not
measured yet ([#430](https://github.com/LonghornRacingElectric/lhre/issues/430)).
Before, `STEER_TRACKING` allowed no delay. A motor that followed each command
exactly, but 0.06 s to 0.09 s late, then stopped 27% of the drives, although
the car drove well
([#615](https://github.com/LonghornRacingElectric/lhre/issues/615)).

So the check now allows a delay of `steer_lag_s` (0.1 s). Each angle that a
motor with no delay had in the last 0.1 s is right.

2,000 drives of the [random courses](../lhr_stress/README.md) for each value,
at up to 5 m/s, with a motor that is up to 0.25 s late and no other fault. The
table gives the share of drives that this check stopped:

| Delay of the motor | `steer_lag_s` 0 | 0.1 s | 0.2 s |
| --- | ---: | ---: | ---: |
| 0 to 0.03 s | 0% | 0% | 0% |
| 0.03 to 0.06 s | 4% | 0% | 0% |
| 0.06 to 0.09 s | 27% | 0% | 0% |
| 0.09 to 0.12 s | 55% | 0% | 0% |
| 0.12 to 0.15 s | 66% | 1% | 0% |
| 0.15 to 0.20 s | 80% | 35% | 0% |
| 0.20 to 0.25 s | 81% | 64% | 0% |

With the check off, 1,991 of these cars finish with no cone hit, and a late
motor does not make it worse. So the driving does not set the limit. The limit
is the time to see a stuck motor.

- A stuck motor trips at most 0.1 s later than before: about 0.35 s after the
  command moves away from the frozen angle. The budget is 1 s.
- An angle that the command did not have in this time is wrong. So a motor that
  is ahead of its command trips.
- When the delay of the motor is known, set `steer_lag_s` to it.

### Limits that are not numbers

A comparison with NaN is always false, so a timeout of NaN turned its check off
without a message
([#614](https://github.com/LonghornRacingElectric/lhre/issues/614)). The node now
refuses each limit that is NaN, infinite or negative, and a timeout of 0. It
stops at startup with the name of the parameter. Without the node there is no
heartbeat, so the car cannot arm. `max_position_std_m` may still be 0, which
turns that bound off.

### A step of the system clock

Every age here is on a steady clock, so a step of the system clock changes
none of them and stops no tick
([clocks on the car](../../README.md#clocks-on-the-car)). Only the freshness of
a cloud also uses its stamp ([above](#an-old-cloud)). The nodes also keep
their timers. But a step still separates the header stamps from before it and
after it, and this computer from every other one. After a step back, the LiDAR
detector starts its cone map again and the fusion withdraws its map. No other
check finds a step in time, so `safety_node` trips on the step itself
([#611](https://github.com/LonghornRacingElectric/lhre/issues/611)).

- Each tick compares the system clock with the steady clock, and the
  difference with the one of the last tick. A change of more than 0.05 s is a
  step. At 5 m/s the car drives 0.25 m in that time.
- A clock that slews does not trip. With its default limit, chrony moves it by
  about 4 ms in each tick at 20 Hz.
- The fault stays for 1 s. In `OFF` this stops the heartbeat, so
  `mission_manager` starts `safety_settle_s` again. In `READY` and `DRIVING`
  the fault latches as usual.
- The limits are constants in `monitors.hpp`, not parameters. No launch may
  switch the check off.
- With `use_sim_time` both clocks are `/clock`, so this check never trips. A
  `/clock` that goes back makes the ages negative, and a negative age counts
  as stale.

### A freeze of the computer

With no CPU time, all nodes can stand still together while the car drives on.
After more than 0.5 s, `ekf_node` keeps its last pose
([a gap in the prediction](../lhr_state_estimation/README.md#a-gap-in-the-prediction)).
The pose is then wrong by the distance that the car drove, so `safety_node` must
trip:

- After one freeze, the late tick runs before the messages that wait. It finds
  the old ages.
- With two freezes in a row, the second one can start just after that tick. The
  node then already has the messages. They run before the next tick and make
  every age new.
- So a tick also trips `ODOM_STALE` when the last one is more than
  `odom_timeout_s` old. The fault stays for one tick, and it latches as usual
  in `READY` and `DRIVING`.

The uncertainty bound is off by default (`max_position_std_m: 0`). Without
GNSS the EKF's position variance starts at 1 m² and only grows, so any bound
trips before the car moves; the first Gazebo run on 10/18 did exactly that.
Turn it on once GNSS keeps the covariance bounded.

The steering check compares the measured steering angle with the command
([#208](https://github.com/LonghornRacingElectric/lhre/issues/208)). On the
car the angle comes from the steering motor's encoder; in Gazebo,
`joint_cmd_adapter` publishes the steering joints' actual angles as the
same single bicycle-model angle (`/lhr/vehicle/steering_measured`,
`sensor_msgs/JointState`, one joint named `steering`). The command is
clamped to `autonomy.yml`'s steering lock and rate-limited at its
`max_rate_rad_s` before the comparison, so a saturated actuator or a step it
is still following is not a fault. A
[delay](#a-steering-motor-that-is-late) of up to `steer_lag_s` is not a fault
either. 0.035 rad (about 2°) for 0.2 s is ten 50 Hz samples' worth of a stuck
actuator. A measured angle that stops arriving, or never arrives, trips too, since
the steering can no longer be checked. `require_steer_measurement` (on by
default) makes a missing measurement stale from startup like every other
stream, so a wrong topic name or an encoder that is dead at boot keeps the
car from arming instead of quietly handing the check to the weaker rule.
It is not a Gazebo launch argument: Gazebo always publishes the measured
angle, so requiring it is never optional there.

The 11/1 fault matrix showed why the yaw rate was not enough. The old rule
compared it with v·tan(δ)/L inside a band of 0.15 rad/s or half the
expected rate, for 1 s: a freeze mid-corner kept widening the band while
the controller asked for more steering, and at 5.3 m/s the car left the
course before the 1 s window filled. That rule remains only as the
fallback for a plant with no steering measurement, with
`require_steer_measurement` off, from `steer_min_speed_mps` up. With
`monitor_imu` it reads the gyro itself rather than the EKF's yaw rate, which
holds the last gyro value when the IMU dies, so a frozen estimate cannot hide
a stuck actuator ([#126](https://github.com/LonghornRacingElectric/lhre/issues/126));
without an IMU it reads the yaw rate in `/lhr/vehicle/odom`.

The check runs through the braking after the finish on purpose: the
mission stays `DRIVING` until the car is stopped, and a steering fault
while it is still moving is a real one. A trip there that the stack did not
cause is the plant's to fix, not the check's. Until 11/29 the Gazebo plant
tripped it about 0.5 s after the finish of courses that end mid-corner,
`extreme_decreasing` among them: it locked all four wheels on the stop
command and the sliding tyres knocked the steering knuckles to their stops
(see [Measured steering](../lhr_gazebo/README.md#measured-steering)).

A stuck actuator is invisible while the command still asks for the angle it
is stuck at, and no check can see it. The fault tools time `steer_freeze`
from when the command first moves `steer_angle_tol_rad` off the frozen
angle, as well as from the injection.

The checks live in `monitors.hpp` and what the node does with them in
`latch.hpp`, both without ROS, so `test/test_monitors.py` and
`test/test_latch.py` exercise them directly. The shell only feeds them
messages and publishes the result.

## What a trip does

- A fault only trips the car while `/lhr/mission/status` is `READY` or
  `DRIVING`. Before that the stack is still coming up; after it the car is
  already stopped. A fault still stops the heartbeat in any state.
- In `FINISHED`, the emergency brake
  [holds the car](../lhr_mission_manager/README.md#the-finish). No fault trips
  there, so a car can stand at the finish while the crew stops the sensors. A
  trip that latched in the last moment of `DRIVING` still sends its emergency,
  and `mission_manager` goes from `FINISHED` to `EMERGENCY`.
- The first fault latches and publishes `true` on `/lhr/mission/emergency`
  every tick until `/lhr/mission/reset` clears it. Every tick, not once, so
  one dropped message cannot leave the car driving.
- `mission_manager` goes to `EMERGENCY` from either `READY` or `DRIVING`, and
  ignores an emergency that arrived while `OFF`, so the tail of a cleared
  trip cannot stop the next run. A check that is still failing after reset
  withholds the heartbeat, so with `require_safety_heartbeat` (the Gazebo
  launch sets it from `safety:=true`) the mission manager stays in `OFF`
  instead of re-arming. Without it, the check trips again as soon as the
  mission reaches `READY`.
- The geofence is not such a check. It only exists while the car is armed,
  so a reset does not need the car back inside the old fence
  ([#395](https://github.com/LonghornRacingElectric/lhre/issues/395)).
  After an e-stop and a tow, or after a `GEOFENCE` trip, the car arms again
  where it stands, inside a new fence centred there. The crew decides
  whether that place is safe to drive from. Before #395 the fence stayed
  centred where the car last armed, so a car more than
  `geofence_radius_m` from there could never arm again until `safety_node`
  restarted.
- Both nodes subscribe to the reset. This command sends it until the mission has left
  `EMERGENCY` and `safety_node` holds no trip
  ([how](../lhr_mission_manager/README.md#commands-from-a-shell)). The next run then needs
  [a selection](../lhr_mission_manager/README.md#select-a-mission-and-run-again):

```bash
ros2 run lhr_mission_manager mission_command reset
```

## Teleop and inspection

In the [teleop](../lhr_teleop/README.md) mission, a person drives. In the
[inspection](../lhr_mission_manager/README.md#inspection) mission, the car stands on supports.
No planner sends a path in them. So the node does not use these checks there: `LIDAR_STALE`,
`LIDAR_BLIND`, `PATH_STALE` and `PERCEPTION_STALE`. **The car then does not stop for a dead
LiDAR.** In teleop, the operator must see the track. All the other checks stay.

`SPEED_CAP` checks the cap of these missions a second time:

| What | Limit | Teleop, with the default | Inspection |
| --- | --- | --- | --- |
| The speed command | The cap: `teleop_max_speed_mps`, or 1.0 m/s in inspection | 1.4 m/s | 1.0 m/s |
| The measured speed | `max_speed_factor` x the cap | 2.1 m/s | 1.5 m/s |

- A command that is NaN is a fault too.
- `teleop_bridge` and `pure_pursuit` keep the command at the cap, so this trips only for an
  error in that node, for another node that sends commands, or for a car that does not follow.
- **The mission counts only while the car is not armed.** `mission_manager` changes it only in
  `OFF`. So a wrong message on `/lhr/mission/selected` in `DRIVING` cannot turn a check off.
- With no message on that topic, all checks run.
- When `teleop_bridge` dies, the commands end, and `CMD_STALE` trips after 0.25 s.
- When the operator goes silent, there is no fault. `teleop_bridge` sends a speed of 0.

## Second publisher

The node gives a warning when `/lhr/vehicle/cmd` has more publishers than
`command_publishers` (1, and 2 when `teleop_bridge` runs), or when `/lhr/mission/status` has
more than one, for example the demo of another computer. It is not a fault
([why](../lhr_cpp/README.md#second-publisher-warning)). `mission_manager` does the
same for go, reset and the heartbeat.

## Outputs

| Topic | Type | Meaning |
|---|---|---|
| `/lhr/safety/heartbeat` | `std_msgs/UInt32` | Counter, advanced and published only while healthy and not latched |
| `/lhr/safety/status` | `diagnostic_msgs/DiagnosticStatus` | Every tick: `OK` or `ERROR` and the latched (else live) fault name, plus `code`, `latched`, `live`, `heartbeat`, `mission_state` values |
| `/lhr/mission/emergency` | `std_msgs/Bool` | `true` every tick while latched |

The fault codes (`Fault` in `monitors.hpp`) are what the CAN heartbeat will
carry once the message set is agreed with Electronics, so they are
append-only: never renumber or reuse one.

## Code layout

`safety_node_cpp` is the node, named `safety_node`. It is a C++ core in a
component shell
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)), and reads
the vehicle numbers from `autonomy.yml` through `lhr_vehicle::load_vehicle()`:

| Piece | Files |
|---|---|
| Checks | `monitors.hpp`, `src/monitors.cpp` |
| Latch | `latch.hpp`, `src/latch.cpp` |
| Glue: mission state, tick, reset, status text | `safety_core.hpp`, `src/safety_core.cpp` |
| ROS | `safety_shell.hpp`, `src/safety_shell.cpp` |
| Binding | `src/binding.cpp` (`lhr_safety_core`) |

The core builds with `-ffp-contract=off`, since GCC on aarch64 would
otherwise fuse a multiply and an add into one FMA, and the Jetson would then
round differently from the PCs.

### Parity

`lhr_safety.parity:SafetyAdapter` feeds the core every message the node
subscribes to and returns each tick: emergency, heartbeat, the fault shown
and live, and the status text. Use it to show that a change to the core
keeps its outputs: record them before the change and compare after it.
Gate and fault-matrix bags hold the node's inputs only if recorded with
them:

```bash
RECORD_TOPICS="/lhr/lidar/points /lhr/imu/data /lhr/sensor/wheel_speeds /lhr/vehicle/cmd /lhr/vehicle/steering_measured /lhr/mission/status /lhr/track/centerline /lhr/track/centerline/cone_map" \
  ../testing/tools/gate/run_gate.sh
ros2 run lhr_cpp parity --adapter lhr_safety.parity:SafetyAdapter --sim-time \
  --params safety_params.yaml --bag <run>/bag --record before.json
# Change the core and build, then:
ros2 run lhr_cpp parity --adapter lhr_safety.parity:SafetyAdapter --sim-time \
  --params safety_params.yaml --bag <run>/bag --reference before.json
```

`--params` holds the node's parameters for that run, from its `args.txt`:
any `safety_*` threshold the run set, such as the fault matrix's `geofence`
case. `/lhr/mission/reset` isn't an input: gated runs never publish it, and
the harness refuses a bag without an input topic. The unit tests cover reset.
A bag from before #353 has no `/lhr/track/centerline/cone_map`. Set
`monitor_perception: false` for it.
[The 12/4 port campaign](../../../testing/2026-12-04-safety-cpp-port/README.md)
compared this core with the Python node that it replaced, over every gate and
fault-matrix bag.

## Running

```bash
./scripts/run_gazebo_demo.sh perception:=lidar estimator:=ekf safety:=true
```

On a CPU-rendered machine (the Mac Docker container) Gazebo drops LiDAR
frames: the cloud arrived at 5.6 Hz with gaps up to 1.1 s on 10/18 while
the ZED cameras always rendered (#123), and still has gaps up to about
0.7 s with them off since #160. The default
`lidar_timeout_s` (0.3 s, three missed frames) is for the real Mid-360, so
add `safety_lidar_timeout_s:=1.5` there:

```bash
./scripts/run_gazebo_demo.sh gui:=false perception:=lidar estimator:=ekf safety:=true safety_lidar_timeout_s:=1.5
```

`safety:=true` is off by default until the fault-injection runs
([#117](https://github.com/LonghornRacingElectric/lhre/issues/117)) have
tuned the thresholds. Every threshold is a `safety_*` launch argument with
the same default as the node. These parameters are deliberately not
arguments:

- `monitor_lidar` follows `perception`: the Gazebo LiDAR always publishes,
  but under `perception:=sim` nothing reads the cloud, so its age says
  nothing about what the car can see.
- `monitor_perception` follows `perception` too: only the LiDAR detector
  stamps a fresh map each scan. Under `perception:=sim`, `sensor_sim`
  sends the cones only when it sees a new one, with their fixed stamps.
- `monitor_imu` and `monitor_wheels` follow `estimator`: only the EKF reads
  the IMU and the wheel speeds, and the wheel speeds only exist under it.
- `rate_hz` (20) is the check and heartbeat rate, not a threshold; the
  timeouts are what get tuned. The node refuses a rate outside 10 Hz to
  1 kHz. Below 10 Hz a tick can't trip a check within the 0.2 s the fault
  matrix allows past its timeout, or keep heartbeat gaps under the 0.25 s that
  `mission_manager` and the watchdog accept. Above 1 kHz the timer fires about
  back to back, and a spinning node keeps the heartbeat going instead of
  falling silent.
- `lidar_topic` and `imu_topic` are fixed by the bridge config, and
  `wheel_topic` by `inertial_sim`.
- `steering_measured_topic` is fixed by `joint_cmd_adapter`.
- `require_steer_measurement` stays on: Gazebo always publishes the measured
  steering angle, so a run without it is a broken run, not an option.

## Not done here

- In sim the stop goes through `pure_pursuit` commanding speed 0. After a
  `CMD_STALE` trip that node is the dead one, so the stop comes from
  `joint_cmd_adapter`'s own command timeout (`adapter_cmd_timeout_s`) instead.
  The adapter's heartbeat stop does not act there: `mission_manager` reaches
  `EMERGENCY` first, and the heartbeat stop does not count in `EMERGENCY`.
  On the car the hardware loop opens regardless.
- On `plant:=gazebo`, braking is still the controller commanding speed 0, or
  the adapter's heartbeat stop below. `joint_cmd_adapter` ramps both down at
  the spring brake's 6 m/s² whatever caused the stop, so stops there are
  optimistic. `plant:=fmu` caps service
  braking at regen and fires a spring brake on this node's latch, on `EMERGENCY`, or when the
  heartbeat stops
  ([#199](https://github.com/LonghornRacingElectric/lhre/issues/199),
  [brakes](../lhr_sim_fmu/README.md#brakes)).
- After `MISSION_STALE` the stop cannot go through `mission_manager`, the
  dead node. The trip still latches and the heartbeat stops, which is what
  the car's loop acts on
  ([#127](https://github.com/LonghornRacingElectric/lhre/issues/127)). The FMU plant's
  stand-in for the loop fires its spring brake on the latch
  (`safety_latch`). On 12/20 every `mission_kill` run on it stopped inside
  the formula. On the Gazebo plant,
  `joint_cmd_adapter` stands in for the loop's heartbeat watchdog. It ramps
  the wheels down at the spring brake's 6 m/s² once the heartbeat has
  stopped for `adapter_heartbeat_timeout_s` (0.25 s)
  ([heartbeat stop](../lhr_gazebo/README.md#heartbeat-stop),
  [#290](https://github.com/LonghornRacingElectric/lhre/issues/290)). On that
  plant the heartbeat stop acts only when no emergency arrives: a dead
  `mission_manager`, or a dead or hung `safety_node`. After the second,
  `mission_manager` also goes to `EMERGENCY` at the same 0.25 s limit. The
  fault tools' `mission_kill` is in the default matrix.
- Thresholds are starting points; #117 measures time to trip and stop
  distance against the PDR table with
  [the fault injection tools](../../../testing/tools/fault_injection/README.md).
- The geofence is a radius around where the car armed. The car's will be
  the surveyed test-area boundary from RTK. In sim it defaults to 300 m so
  one fence holds every gate course
  ([#229](https://github.com/LonghornRacingElectric/lhre/issues/229)): no
  point on a closed course is farther from the start than half its lap, the
  rules checker caps laps at 500 m, and acceleration reaches 152 m with its
  braking zone. Measured from spawn, the farthest cones are 184 m on the
  500 m extreme scenario, 147 m on the worst of 1000 generated
  rules-compliant seeds, and 79 m on AMZ's FSG layout. `lhr_gazebo`'s
  `test_geofence_reach.py` fails on any committed world or generated gate
  course that comes within 20 m of the fence. The fault matrix's `geofence`
  case still shrinks it to 20 m on purpose.

## Tests

```bash
colcon test --packages-select lhr_safety lhr_mission_manager lhr_gazebo
colcon test-result --verbose
```

This package's own tests:

- `test_monitors.py`, `test_latch.py` and `test_safety_core.py` run on the
  core through the binding.
- The gtests `test_monitors`, `test_latch` and `test_safety_core` have the
  same cases in C++, so they also run under ASan, UBSan and TSan
  (`scripts/sanitize.sh`). `test_safety_shell` checks the shell: the node's
  30 parameters by name, type and default and no others, that each
  threshold and flag reaches its own field of the config, the vehicle
  numbers, which topics each check subscribes to, that a sensor message which
  the EKF drops is not fresh, the count of the LiDAR returns, covariance decoding, the status text, and handlers through to a tick. It also steps the
  system clock in each direction.
- `test_safety_shell_io` runs the node itself. A peer node sends messages on
  its topics in sim time and reads what the node publishes. Each input stops
  in turn, with a different timeout for each, and the test checks the tick of
  the trip, the emergency on each tick, the heartbeat count and the status. It
  also covers the latch and the reset, the new fence at the next arming,
  odometry that is not finite, the measured angle, the source of the yaw rate,
  a cone map from before the start, messages that wait in a queue together,
  a freeze of the node, the QoS of each topic, and the tick rate. When you add
  an input or an output to the node, add it here.
- `test_parity.py` replays three synthetic runs and compares them with
  `parity_golden.json`, recorded from the Python core before its removal
  ([golden files](../lhr_cpp/README.md#golden-files)). A fourth run stops the
  planner's cone map and must trip.

`lhr_gazebo`'s `test_safety_launch.py` checks the launch defaults, overrides
and types against the node, and that the planner of each branch publishes its
cone map stamp (`test_skidpad_launch.py` for the skidpad planner).
`lhr_gazebo`'s `test_planner_map_age.py` runs each planner with this node on
real topics. It stops the cone map for the planner only, then for all nodes,
in `DRIVING` and in `READY`, and the car must trip on `PERCEPTION_STALE` each
time. When the map comes back, one reset must let the car drive again. `lhr_mission_manager`'s
`test_state_machine.py` covers the emergency and reset transitions.
`lhr_mission_manager`'s `test_safety_settle.py` and `lhr_gazebo`'s
`test_safety_prearm.py` cover the heartbeat wait before READY, and
`lhr_mission_manager`'s `test_drive_guards.py` covers a heartbeat that stops
later.
