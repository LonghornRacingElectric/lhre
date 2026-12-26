# lhr_control

Pure pursuit steering and curvature-based speed planning. Consumes
`/lhr/track/centerline`, `/lhr/vehicle/odom`, and mission status; publishes
`/lhr/vehicle/cmd`. Vehicle geometry and steering limits come from
[lhr_vehicle](../lhr_vehicle/README.md).

Units are SI. Yaw, steering angle and curvature are positive
counterclockwise (REP-103), so a positive steering angle turns left. The
steering angle is the road wheel angle of a kinematic bicycle,
`atan(wheelbase * curvature)`, about the rear axle.

## Code layout

`pursuit_node_cpp` is the node, named `pure_pursuit`. It is a C++ core in a
component shell
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)):

| Piece | Where | What it does |
| --- | --- | --- |
| Core | `include/lhr_control/pursuit.hpp`, `src/pursuit.cpp` | `PursuitCore`: the steering and speed logic, with no ROS |
| Shell | `src/pursuit_shell.cpp`, component `lhr_control::PursuitShell` | Declares the parameters, decodes the messages, calls the core, publishes |
| Binding | `src/binding.cpp` (`lhr_control_core`) | The core for the Python tests and the parity adapter |

The core takes these events: `centerline(points, stamp_ns)`,
`odom(x, y, qx, qy, qz, qw, speed)`, `mission_status(status)` and
`mission_complete(complete)`. `speed` is the
[measured forward speed](#measured-speed), `twist.linear.x` of the odometry. `tick(stamp_ns)` returns the command for one
control period, or nothing. A command without a target is a stop, and the
node then publishes only `/lhr/vehicle/cmd`. The core never reads files.
The shell fills `wheelbase` and `max_steer` from `load_vehicle()`, and the
core checks the [parameters](#parameter-checks) at startup.
The core reuses its path buffer, so a control tick allocates no memory.

## Closed tracks and local paths

`closed_path=true` supports a complete closed circuit and remains the node
default. Gazebo sets `closed_path=false` for both simplified and LiDAR
perception because both publish a car-anchored forward prefix. MVS LiDAR
mode also selects open paths; its simplified mode still keeps the
closed-path setting despite the same forward-prefix producer (left as is
when [#92](https://github.com/LonghornRacingElectric/lhre/issues/92) closed).
Open-path lookahead and curvature estimates do not wrap between
the two endpoints. Targets behind the vehicle are rejected. Empty paths, expired local
paths, or paths with no forward target produce a zero-speed command. That
command [holds the steering angle](#steering-while-the-car-stops). After a short
stop of this kind, the car [drives on](#a-gap-in-the-path).

Open-path speeds respect acceleration limits from zero and decrease with the
[distance to the path end](#stop-at-the-end-of-an-open-path), even below
`v_min`. A missing forward corridor therefore causes a stop rather than a
turn back toward the start of the path. These checks use only the perceived
path, not track truth.

Past the finish, `/lhr/mission/complete` brakes to zero while the mission
is still Driving (Finished means that the
[emergency brake holds the car](../lhr_mission_manager/README.md#the-finish)). Steering keeps following the
path so the car stops in its lane, and with no path or target it still
commands the stop rather than going quiet.

The car only moves while the mission status is Driving, after the
[first 3 s](#the-first-3-s-of-driving). It also stops when the
[status is too old](#a-mission-status-that-is-too-old). In the
[teleop](../lhr_teleop/README.md) mission, the node publishes nothing, because
`teleop_bridge` commands the car. It reads the mission from
`/lhr/mission/selected`. With no status at
all the node runs freely, for tests and standalone use, unless
`wait_for_mission` is set. Both demo launches set it, since they always
start a mission manager: otherwise a path that arrives before the
manager's first status moves the car before the mission exists. It is
not a launch argument for that reason. `scripts/run_control.sh` sets it too. To
drive with no mission manager, add `-p wait_for_mission:=false` to the script.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `closed_path` | `true` | Wrap lookahead and curvature for a complete circuit |
| `path_timeout_sec` | `1.0` | Stop if an open path is not updated within this time. The age is on a [steady clock](../../README.md#clocks-on-the-car), and a negative age also stops the car |
| `wait_for_mission` | `false` | Stay stopped until a mission manager says Driving (the demo launches set it) |

## The first 3 s of Driving

The car must stand still for the first 3 s of Driving (DD.3.2.3 in the
[rules](../../../docs/rules/fsae-track-and-events.md#driving-dd32),
[#608](https://github.com/LonghornRacingElectric/lhre/issues/608)). In this
time the node sends a stop, as in Ready. Then the speed starts from 0.

- **The start.** The 3 s start at the first control tick in Driving. If that
  tick is late, the car stands still for longer, not for less.
- **Each Driving has its own 3 s**, also after an emergency and a reset. The
  mission manager repeats its state, and a repeat starts no new hold.
- **No mission manager.** The node runs freely, and there is no hold.
- **No path or a NaN.** The stop needs no path and no pose, so it goes out.
  `safety_node` thus sees a command from the first tick in Driving.
- **The clock.** The time is on the
  [steady clock](../../README.md#clocks-on-the-car), which never jumps on the
  car. In a simulation, `/clock` can go back. In the hold, the 3 s then start
  again. After the hold, the car drives on. If `/clock` jumps forward in the
  hold, the hold is too short.
- **It is a constant** and not a parameter, because it comes from the rules.

Some other times also count from the start of Driving:

| Time | What the hold changes |
| --- | --- |
| The 30 s to start ([`lhr_mission_manager`](../lhr_mission_manager/README.md#standstill-in-driving)) | The hold uses 3 s of them |
| The lap time ([`lhr_metrics`](../lhr_metrics/README.md)) | Nothing. A lap starts at the first motion of the car. Only the run is 3 s longer |
| `fault_after_s` of the [fault injector](../../../testing/tools/fault_injection/README.md#what-each-tier-tests) | The car drives for 3 s less before the fault. So the fault trials now wait 28 s and not 25 s |

## The motion of the inspection

In the mission [`inspection`](../lhr_mission_manager/README.md#inspection), the car stands on
supports. After the first 3 s, `pure_pursuit` sends a fixed motion (DO.1.3):

| What | Value |
| --- | --- |
| Speed of the wheels | 1.0 m/s, reached with `max_accel` |
| Steering | A sine wave of 0.2 rad (11.5°) with a period of 10.75 s. It moves at most 0.12 rad/s |

- **It ends when `/lhr/mission/complete` is true**, 21.5 s after the first motion. That is two
  waves, so the wheels end straight.
- **It reads no path and no pose.** With cones in view, the planner is quiet, and this node does
  not follow a path in this mission.
- **The values are small on purpose.** A person can start the mission by mistake with the car on
  the ground. `safety_node` trips above 1.0 m/s
  ([`SPEED_CAP`](../lhr_safety/README.md#teleop-and-inspection)).
- **They are constants and not parameters**, because one motion is enough for each car. Nobody
  has tried them on Orion yet.

## A mission status that is too old

`mission_manager` sends its status at 10 Hz. When the last status is more than 0.6 s
old, the node sends a stop. Before, it kept the last status. When `mission_manager`
died in Driving, the speed command went up to `v_max`, and only the end of the safety
heartbeat stopped the car
([#678](https://github.com/LonghornRacingElectric/lhre/issues/678)).

- **`safety_node` is first.** It says `MISSION_STALE`
  [after 0.5 s](../lhr_safety/README.md) and stops the heartbeat. This stop is a second
  one, for a car that drives on without the heartbeat.
- **The status comes back.** The car still rolls, so the speed starts as after
  [a gap in the path](#a-gap-in-the-path), and the car does not stand still for 3 s
  again. In practice this happens only after a short pause: `safety_node` keeps its
  emergency until a person resets it.
- **No mission manager.** With no status at all, none can be too old.
- **The clock.** The age is on the [steady clock](../../README.md#clocks-on-the-car).
  If `/clock` goes back in a simulation, the 0.6 s start again.
- **It is a constant**, because it must stay longer than `mission_timeout_s` of
  `safety_node`.
- **The controller itself stood still.** When the process gets no time for more than
  0.6 s, the first messages that it then reads are old, but their time of arrival is
  new. In 8 of 120 tests, a controller that was stopped for 3 s read an old `DRIVING`
  and sent one or two commands of up to 2.9 m/s in `EMERGENCY`
  ([#619](https://github.com/LonghornRacingElectric/lhre/issues/619)). So after more
  than 0.6 s with no tick, the node sends a stop for 0.3 s. Then it uses the newest
  status.

Other steering and speed parameters are listed in the
[workspace reference](../../README.md#lhr_control-pursuit_node).
The controller uses the vehicle state as it comes and has no model of the
actuators. Closed-loop simulation does not validate hardware behavior.

## Speed in corners

The core keeps the lateral acceleration at `a_lat_max` or less from the entry
to the exit of each corner
([#617](https://github.com/LonghornRacingElectric/lhre/issues/617)). Before,
the speed came from the curvature at the lookahead point only. Above about
8 m/s the car then braked too late for a tight corner. At 5 m/s it accelerated
in the last part of a tight turn, because the lookahead point was already on
the straight.

In each tick, `corner_speed()` drives a kinematic car from the pose of the
real car along the path, in steps of 0.25 m. This preview steers as the tick
does, with the same lookahead and the same goal points. At each step, `s`
metres ahead, the speed of the car now must obey:

```
v^2 <= a_lat_max / |curvature| + 2 * max_decel * (s - late)
late = 0.25 m + v * (1 / control_hz + 0.3 s)
```

- `curvature` is the curvature that the steering asks for at that step. The
  first step is the steering command of this tick. So the car does not
  accelerate before it steers out of the corner.
- `late` keeps the error on the slow side. A corner can start anywhere in a
  step. The car holds a command for one control period, and then follows it
  late. In Gazebo, the car had the speed of a falling command 0.2 s later
  (median), and 0.3 s later at the 90th percentile. Without the 0.3 s, it was
  0.4 m/s above the command at the start of the tight corners of
  `extreme_hairpin`, and the lateral acceleration was 3.3 m/s^2.
  The term `s - late` is never less than 0.
- `max_decel` is also the limit for the
  [end of an open path](#stop-at-the-end-of-an-open-path).
- The preview ends where the car can stop from its present speed. It also ends
  after 100 m, and then the car must be able to stop there. At
  `max_decel` 2 m/s^2 this limits the speed to about 19 m/s.
- On a closed path the preview continues across the first point.
- `v_min` is the lowest speed for a corner, as before.

The preview uses the steering and not the curvature of the path, because the
track builder makes a new path from noisy cones 5 times each second. We
measured this on the recorded paths of 13 Gazebo laps. Each 0.4 s, we compared
the speed limit on the recorded path with the limit on the reference line. This
table gives the share of limits that were more than 0.5 m/s too low, for
`v_max` 8 m/s:

| Curvature from | FSG | FSI | Autocross seeds 1 to 5 | Six extreme courses |
| --- | --- | --- | --- | --- |
| Path points 2 m before and after each place | 53% | 66% | 0 to 6% | 1 to 2% |
| Path points 4 m before and after each place | 16% | 22% | 0 to 3% | 0 to 1% |
| The steering in the preview | 1% | 4% | 0 to 3% | 0 to 2% |

With `v_max` 5 m/s, the preview gave no such limit on any of the 13 laps.

These limits stay:

- The 0.3 s comes from Gazebo. The delay of Orion is not known. A car with a
  longer delay goes above `a_lat_max` at the start of a corner. The
  [measured speed](#measured-speed) makes this smaller, but not zero.
- A new path can move the steering faster than `max_decel` can slow the car.
  The car then brakes at `max_decel` until the speed is right.
- A tick costs more than before. On recorded laps with `v_max` 5 m/s, the
  [timing harness](../lhr_cpp/README.md#timing-harness) gave a median of 9 to
  11 us, and 3 to 4 us before, on a laptop. We did not measure it on the
  Jetson. The preview does not get longer with the path. But 1,000 repeated
  points ahead of the car cost 0.5 ms.
- `/lhr/debug/curvature` is still the path curvature at the lookahead point.
  The speed does not use it.

## Stop at the end of an open path

On an open path, the speed `v` must obey
`v^2 / (2 * max_decel) + v * (1 / control_hz + 0.3 s) <= remaining`.
`remaining` is the distance along the path from the car to the last point. So
the car brakes for the last point if the path does not become longer
([#617](https://github.com/LonghornRacingElectric/lhre/issues/617)). The 0.3 s
is the same delay as for a [corner](#speed-in-corners).

`remaining_distance()` in the core calculates `remaining`. It finds the
place on the path that is nearest to the car, on the step to the closest
point or on the step from it. It measures from that place, not from the
closest point:

| Case | `remaining` |
| --- | --- |
| The closest point is behind the car | Shorter than the distance from that point |
| The closest point is ahead of the car | Longer than the distance from that point |
| The car is beside the path | The offset to the side does not change it |
| The car is before the first point | The first step continues back in a straight line |
| The car is past the last point | 0 |
| Repeated points | They have no direction, so the next different point gives it |
| One point only | The straight distance from the car |

The first form added the distance to the closest point in each case. With
the closest point behind the car, `remaining` was too long by up to one step
between the points, and the car braked too late.

A car with a delay of 0.3 s or less stops from 0.1 m before the last point to
0.2 m after it. A slower car stops later. The table in the
[next section](#measured-speed) has the numbers.

## Measured speed

The car does not have the speed of the command. The FMU car has pedals in
proportion to the speed error
([lhr_sim_fmu](../lhr_sim_fmu/README.md)), so it needs an error to brake at
all. In Gazebo it followed a falling command 0.3 s late and a rising command
0.9 s late. While it braked with 2 m/s^2, it was 0.65 m/s faster than the
command. Before, the controller did not know this
([#617](https://github.com/LonghornRacingElectric/lhre/issues/617)).

The plan brakes 0.3 s early for each corner and for the end of the path. This
is the main correction, and it needs no measurement. The measured speed
corrects the rest with two rules in `next_speed()`:

1. **Too fast for this place.** The limits for the corner and for the end of the
   path, without the 0.3 s, give the highest speed that the car can have here. If
   the measured speed is more than 0.2 m/s above that, the command goes below the
   plan by the rest of the difference. It can then fall with
   `1.5 * max_decel`.
2. **Too far behind the command.** The command is not more than
   `1.5 s * max_accel` above the measured speed. So the command does not go up to
   `v_max` when the wheels get no torque, and the car does not get the full step
   when the torque comes back.

In each tick, both rules can only lower the command. So a wrong speed cannot
make the car faster than the plan, and the correction cannot make the speed
swing around the plan at constant speed. After a lower command, the plan of the
next tick can be a little higher, because a slower car can brake later. This was
less than 0.02 m/s with the recorded inputs of the Gazebo runs. The rate limits
stay: one wrong sample costs one step of at most
`1.5 * max_decel / control_hz`.

The numbers are constants in `pursuit.cpp` and not parameters, because each one
comes from a measurement of the plant or from the sweep below. Change
`kSpeedDelayS` when somebody measures the delay of Orion.

We drove the core with simple models of the car. The table gives the distance
past the end of a straight path from 5 m/s, and the peak lateral acceleration
in a half turn of 4.5 m radius with `v_max` 8 m/s:

| Car | End before | End now | Peak before | Peak now |
| --- | --- | --- | --- | --- |
| No delay | -0.06 m | -0.09 m | 3.0 m/s^2 | 3.0 m/s^2 |
| Lag of 0.3 s, as the FMU car | 0.99 m | 0.15 m | 2.9 m/s^2 | 2.9 m/s^2 |
| Lag of 0.6 s | 2.07 m | 0.74 m | 3.7 m/s^2 | 3.5 m/s^2 |
| Delay of 0.3 s | 1.51 m | 0.12 m | 3.1 m/s^2 | 3.1 m/s^2 |
| Delay of 0.6 s | 2.90 m | 0.38 m | 4.7 m/s^2 | 3.4 m/s^2 |

With no correction from the measured speed, the two slowest cars pass the end by
1.14 m and 1.57 m. A correction with two times the gain changes the distance by
less than 0.1 m. With `v_max` 5 m/s, the peaks do not change by more than
0.03 m/s^2, and the car with a delay of 0.6 s still gets 3.9 m/s^2.

In Gazebo, on a straight open path at 5 m/s, the car stopped here:

| Plant | Before | Now |
| --- | --- | --- |
| `plant:=fmu` | 1.24 to 1.27 m past the end | 0.21 to 0.23 m past the end |
| `plant:=fmu` with `fmu_pedal_gain:=0.05`, a slower car | 2.45 m past the end | 1.04 m past the end |
| `plant:=gazebo`, almost no delay | 0.03 m past the end | 0.11 m before the end |

What a wrong measured speed does, on `extreme_hairpin` with these models:

| Measured speed | Effect |
| --- | --- |
| Too low by 10 to 20%, up to 0.2 s late, or noise of 0.1 m/s | Less than 0.1 s for a lap |
| Always 0, or too low by 50% | The car drives with 1.5 m/s or 2.8 m/s at most |
| Too high by 10%, 20% or 50% | The lap takes 0.4 s, 2.3 s or 8 s more |
| Frozen | The car drives at most `1.5 s * max_accel` faster than that. Frozen above the speed for a corner, it slows more |
| 15 m/s for 0.1 s | 0.01 s for the lap |
| Always 15 m/s | The car stops on the path |
| Always less than `-1.5 s * max_accel` | The car does not start |
| NaN or infinite | [No command](#nan-and-infinite-inputs) |

The car stayed on the course in each case. But at the end of a path the
correction needs a good speed. With a speed that is too low, only the 0.3 s of
the plan is left.

These limits stay:

- A car that is always slower than its command by more than
  `1.5 s * max_accel` drives slower than before. With 40% less speed than the
  command, it reached 2.3 m/s and not 3.0 m/s. A car that needs a larger error
  than that to start to roll does not start. A car with a lag of 3 s starts.
- With a short path ahead, the 0.3 s costs time. With `v_max` 8 m/s and a path of
  19 m, a lap takes 0.2 to 0.9 s more. In Gazebo the car sees only about 15 m of
  path on a straight, and a lap of FSG took 1.8 s more (3%). With `v_max` 5 m/s
  it takes the same time.
- Nobody measured the delay of Orion.

## A gap in the path

With an empty path, an old path or a path with no point ahead, the node sends a
stop. Before, the speed then started again from 0 when the path came back, also if
the car still rolled. On `extreme_hairpin` in Gazebo, one empty path took the car
from 4.9 m/s to 1.3 m/s, and the lap took 2.6 s longer
([#617](https://github.com/LonghornRacingElectric/lhre/issues/617)).

Now the first speed after the gap starts from the lower of these two:

- the last command before the gap, less `max_decel` times the length of the gap
- the measured speed

The gap still brakes the car, because the node does not know why the path is
missing. Only the restart is different. In Gazebo, an empty path at the same place
now slows the car to 4.3 m/s, and the lap takes less than 0.2 s longer than with no
gap.

- **The plan stays above this.** Corners, the end of the path, the rate limits and
  the correction for a car that is too fast apply from the first tick.
- **A long gap.** After the last command divided by `max_decel`, the speed starts
  from 0. From 5 m/s with 2 m/s^2, this is 2.5 s.
- **No measured speed.** The speed starts from 0.
- **A wrong measured speed.** If it is too low, the car starts slower. If it is too
  high, the first limit stays.
- **A stop of the mission.** After an emergency, a reset or the
  [first 3 s](#the-first-3-s-of-driving), the speed starts from 0.

With `max_accel` above `max_decel`, the first command after a gap of one tick can
be above the last command before it, by the difference of the two in one tick. It is
never above the command with no gap. No launch file has such values.

We drove the core with a model of the FMU car at 5 m/s. The gap is on a straight.
`track_builder` sends five paths per second, so one empty path is four ticks:

| Gap | Lowest speed before | Now | Time lost before | Now |
| --- | --- | --- | --- | --- |
| 1 tick | 1.4 m/s | 4.9 m/s | 2.6 s | 0.1 s |
| 4 ticks, one empty path | 1.3 m/s | 4.4 m/s | 2.7 s | 0.2 s |
| 0.5 s | 1.1 m/s | 3.5 m/s | 3.0 s | 0.6 s |
| 1 s | 0.7 m/s | 2.0 m/s | 3.5 s | 1.8 s |
| 3 s | 0 | 0 | 5.5 s | 5.5 s |

If the path is empty in each second tick, the car still slows until it stops. If
one path of ten is empty, the same drive with a turn takes 2 s longer. Before, it
took 107 s longer.

## Steering limit at speed

The lateral acceleration of the steering command is not more than
`1.5 * a_lat_max`. The speed for this is the measured speed, but at least the
command and at most 1.2 times the command. After a stop the command is 0 and the
car still rolls. So the upper limit falls with `max_decel` from the last command
and not at once.

Before, a path that ended near the car gave full steering lock. At 4.8 m/s, a
path that ends 1 m ahead and 0.3 m to the side asked for 9.1 m/s^2. Now it asks
for 4.5 m/s^2
([#617](https://github.com/LonghornRacingElectric/lhre/issues/617)).

The plan keeps a normal corner at `a_lat_max`, so the limit does not touch it.
With the values of the Gazebo launch and `max_steer` 0.55 rad, all angles are
free below 3.4 m/s. A turn of 4.5 m radius is free up to 4.5 m/s, and the plan
is 3.7 m/s there. Because of the factor 1.2, a wrong measured speed cannot take
away the steering for a corner.

We also tried a minimum lookahead distance of `lookahead_min` in the steering
formula. It gives 3.5 m/s^2 for that path. But when a path is cut to 1.5 m in a
hairpin of 4.5 m radius, the angle falls from 19 to 11 degrees at each speed, and
the car leaves the corner. The limit at speed keeps the 19 degrees.

## Steering while the car stops

Each stop command has speed 0 and the last steering angle that the node
commanded ([#606](https://github.com/LonghornRacingElectric/lhre/issues/606)).
A stop comes from a mission status that is not Driving, the
[first 3 s](#the-first-3-s-of-driving) of Driving, an empty path, an
old open path, or a path with no point ahead. The car still rolls after the
command. If a stop in a corner set the angle to 0, the car would leave the
corner in a straight line and could hit the outside cones.

| When | Steering angle |
| --- | --- |
| Before the first drive command, also after a restart of the node | 0 |
| Braking past the finish, with a path | Follows the path |
| Finished or Emergency | Holds the last angle |
| Off, while the car rolls or its speed is not known | Holds the last angle |
| Off, when the car stands still (below 0.1 m/s) | 0 |
| Ready and the first 3 s of Driving after that | 0 |
| After these 3 s | Follows the path from the first tick. The speed starts from 0 |
| A path that comes back | Follows the path from the first tick. The speed [goes on](#a-gap-in-the-path) |
| A NaN or an infinite input | The node sends no command. The held angle does not change |

In Off, the crew puts the car at the next start with straight
wheels (DD.3.1.2). `safety_node` compares the measured angle with the commanded
one. With the angle of the last run, it would report `STEER_TRACKING` for the
straight wheels, and the car could not go to Ready. If the wheels are not straight
in Off, it may report `STEER_TRACKING`.

It is still open whether the steering motor keeps its power in an
emergency. Without power, the motor cannot hold the angle.

## NaN and infinite inputs

A NaN or an infinity in the odometry pose, in the measured speed, in a path
point or in the speed that the rate limits start from makes the tick send no command
([#554](https://github.com/LonghornRacingElectric/lhre/issues/554)). The
node then logs which input it was, at most once in 5 s. Before this
check, the steering clamp turned the NaN steering angle of a NaN pose
into full left lock at `v_min`.

The node sends nothing, not a stop. With no command, `safety_node`
reports `CMD_STALE` after `cmd_timeout_s` (0.25 s) and stops the car
([lhr_safety](../lhr_safety/README.md)). So a bad value that lasts less
than 0.25 s does not stop the car. The stops that read none of these
values still go out: the mission gate, the first 3 s of Driving and an
expired open path. The
check covers the quaternion as well as the yaw, because an infinite
component can give a finite yaw. The core's `non_finite_input` names
the input: `odom`, `centerline` or `previous_speed`. A bad measured speed is
`odom` too. `safety_node` also stops the car for a NaN in the odometry speed.

## Parameter checks

The core refuses bad parameters at startup, so the node does not start.
The error names the parameter
([#562](https://github.com/LonghornRacingElectric/lhre/issues/562)):

- A NaN or an infinity in any parameter that is a float. The clamps hide a
  NaN: with a NaN `a_lat_max`, the target speed was always `v_max`.
- Zero or less in `wheelbase`, `max_steer`, `control_hz`, `a_lat_max`,
  `kappa_eps`, `max_accel` or `max_decel`. With a negative `a_lat_max`, the
  core commanded `v_max`.
- Speed limits that do not obey `0 <= v_min <= v_max`. With `v_min` above
  `v_max`, a closed path commanded more than `v_max`. An open path has no
  `v_min` floor, but the check is the same. So when you set `v_max` below
  the default `v_min` (2 m/s), set `v_min` too.

The ignored `target_speed` parameter is not checked.

## The goal point

The goal is the first place where the path is one lookahead away from the car.
Most of the time, this place is between two path points, and the core
calculates it. So the goal moves with the car.

Before, the goal was the first path point that was at least one lookahead away
([#617](https://github.com/LonghornRacingElectric/lhre/issues/617)). The points
are about 1.4 m apart in a tight turn, so the goal jumped by that distance and
the steering jumped with it. In a hairpin of 4 m radius, the angle changed
between two values from tick to tick. The car also cut the corner, because the
goal was up to 1.4 m too far away.

- If the closest path point is already farther away than the lookahead, that
  point is the goal.
- On an open path, the goal must be more than 0.1 m ahead of the car. If the
  circle crosses the path beside the car, the next path point is the goal. If
  no point is far enough away, the last point ahead is the goal.
- The path between two points is straight. In a turn the goal is then a little
  inside the curve: 5 cm for points 1.4 m apart on a radius of 4.5 m.

## Lookahead on the tightest turns

The lookahead shortens with path curvature,
`ld_max - lookahead_curvature_gain * |kappa|`. The gain of 9 is sized for
the rules' 4.5 m minimum radius: from a 5 m maximum it leaves 3 m there.
The earlier 3 left 4.3 m, nearly the radius, so on a hairpin exit the goal
point reached the straight about 60 degrees early and the car unwound and
ran 0.6 m wide. On the 3 m wide `extreme_combined` course that hit the
outside cone in every lap.

## Parity and timing

`lhr_control.parity:PursuitAdapter` feeds the core every input message and
ticks it at 20 Hz on the bag's `/clock`. It returns the command, the goal
point, the curvature and `v_cmd` of each tick. Use it to show that a change
to the core keeps its outputs: record them before the change and compare
after it.

The default gate records every input of the node: `/clock`,
`/lhr/track/centerline`, `/lhr/vehicle/odom`, `/lhr/mission/status` and
`/lhr/mission/complete`. So any [gate](../../../testing/tools/gate/README.md)
bag works. Gazebo starts the node with `closed_path:=false` and the launch's
speed and lookahead values, so give the replay the node's parameters with
`--params`. Take them from a run with
`ros2 param dump /pure_pursuit > pursuit.yaml`. Pass each bag with its own
`--bag`:

```bash
TOL="$(ros2 pkg prefix --share lhr_control)/config/pursuit_parity_tolerances.yaml"
ros2 run lhr_cpp parity --adapter lhr_control.parity:PursuitAdapter --sim-time \
  --params pursuit.yaml --bag "$BAG" --record before.json
# Change the core and build, then:
ros2 run lhr_cpp parity --adapter lhr_control.parity:PursuitAdapter --sim-time \
  --params pursuit.yaml --bag "$BAG" --reference before.json --tolerances "$TOL"
```

The tolerances file is exact: every output field must be equal to the bit.
The core and the shell build with `-ffp-contract=off`, so the compiler does
not fuse a multiply and an add into one rounding, and the Jetson gives the
same outputs as the PCs. If a change needs a tolerance, put the field in the
file and the reason here.

The core also rounds lengths and their sum as CPython 3.12's `math.hypot` and
`sum()` do. `std::hypot` and a plain loop round differently in the last bit,
and the port had to match the Python node to the bit. `test_binding.py`
compares `python_hypot` with `math.hypot` on 200,000 random pairs and the
special values, and fails on another Python version.

Run the timing on jet-sone at MAXN with stock clocks (`jetperf status`
says `stock`), on the same bags. Node mode runs the node on wall time, as
on the car, so leave out `/clock`. Gate runs record at about 0.2x real
time, so `--rate 5` replays the inputs at about the car's rate:

```bash
ros2 run lhr_cpp timing core --adapter lhr_control.parity:PursuitAdapter \
  --sim-time --params pursuit.yaml --bag "$BAG" --report before-core.json
ros2 run lhr_cpp timing node --node lhr_control/pursuit_node_cpp --bag "$BAG" \
  --input /lhr/track/centerline --input /lhr/vehicle/odom \
  --input /lhr/mission/status --input /lhr/mission/complete \
  --output /lhr/vehicle/cmd --rate 5 --report before-node.json \
  -- --params-file pursuit.yaml -p use_sim_time:=false
```

After the change, run them again with `--baseline before-core.json` and
`--baseline before-node.json`. The node publishes on its 20 Hz timer, not per
input, so compare the CPU columns of the node timing, not the answered count.

### Replay lineage

Set the node parameter `trace_replay_lineage` to `true` during a
headroom replay to log the path stamp and command stamp in nanoseconds.
The report uses these stamps to trace commands to their source scans.
A command with no target records a zero path stamp. This includes stops
after a stale or empty path. A completion brake with a valid target
retains the path stamp. Path freshness still uses receipt time.

### Results of the port

The [port's campaign](../../../testing/2026-12-18-pursuit-cpp-port/README.md)
compared this node with the Python node that it replaced
([#377](https://github.com/LonghornRacingElectric/lhre/issues/377)). It has
the full tables:

- Parity on 84 jet-sone gate runs: 86,548 ticks, 0 differ.
- Gate: 21 of 21 for C++ and for Python on the same commit.
- Timing on jet-sone: the C++ node uses 6 to 10x less CPU per input and
  less than half the memory. A C++ control tick is about 4x faster.

## Tests

From the built ROS workspace, run `colcon test --packages-select lhr_control
--return-code-on-test-failure` and `colcon test-result --verbose`. The autonomy
CI workflow discovers the same tests without launching a simulator.

Analytic cases check zero steering on straight paths in different map headings,
signed circle curvature and steering, steering saturation, closed-path wrap,
and degenerate geometry. Speed checks cover the lateral acceleration budget,
speed clamps, acceleration/deceleration limits, adaptive lookahead, endpoint
stopping and mission gating. Translated and rotated circles check that steering
uses the vehicle frame. A kinematic car laps a 4.5 m radius stadium in a 3 m
lane through the control tick, on the Gazebo launch's speed and
lookahead settings, and the scorer's body-and-wheel box must stay inside the
lane in both directions. Existing local-path cases cover short horizons,
stale/empty paths, forward targets and acceleration from rest.

The gtests also have these cases, which are not in the Python files:

- An open path around an arc, to the left and to the right, in three map
  headings. The goal, the curvature and the steering angle must have their
  analytic values.
- A car that moves in steps of 1 mm along a path with points 5 m apart. The
  [goal point](#the-goal-point) must stay one lookahead away and must not jump.
- A corner ahead of the car near the end of an open path. The curvature at the
  goal comes from the corner, and the lookahead comes from the straight.
- An open path with no odometry yet. The car must not start.
- The first speed after a stop with no path point ahead and no measured speed. It
  starts from 0.
- A zigzag path, for the effect of `curvature_window` on the lookahead.
- Two runs with a reset between them. The first ends at the finish and the
  second in an emergency.
- A closed path that stays valid with no new centerline.
- A car at the last point of a closed path. It must not brake there.

| File | What it checks |
| --- | --- |
| `test_mission_gate.py`, `test_open_path.py`, `test_pursuit_geometry.py` | The cases above, on the core through the binding |
| `test_non_finite.py` | NaN and infinite inputs give no command |
| `test_stop_steering.py` | Each stop holds the last steering angle, and the angle is 0 before the first drive command |
| `test_path_end.py` | The distance to the end of an open path, and the stop of a kinematic car at the end of a straight and of a curve |
| `test_path_end.cpp` | The cases of `test_path_end.py` as gtests. Labeled `core` |
| `test_speed_plan.cpp` | The [speed in corners](#speed-in-corners), most of it with a kinematic car: turns of 4.5 m and 6 m radius from entry to exit, two corners in one braking distance, the wrap point of a closed path, noisy straights, and short, repeated, crossing and very long paths. One test has a car that follows its commands late. The car must not lose more time than 1% and 0.3 s in each corner. Labeled `core` |
| `test_measured_speed.cpp` | The [measured speed](#measured-speed) and the [steering limit](#steering-limit-at-speed): cars with a lag and with a delay of up to 0.6 s at the end of a path and in tight turns, a start from rest, wrong and noisy speeds, and both sides of each limit. Labeled `core` |
| `test_path_gap.cpp` | The first speed after a [gap in the path](#a-gap-in-the-path): gaps from one tick to longer than the car needs to stop, wrong speeds, a corner and the end of a path after the gap, an old path, a clock that goes back, each stop of the mission, and a path that is often empty. Labeled `core` |
| `test_mission_timeout.cpp` | A [status that is too old](#a-mission-status-that-is-too-old): the limit to the nanosecond, a status that comes back, a new state after the pause, a dead manager in the first 3 s, no mission manager, a clock that goes back, and a NaN pose. Labeled `core` |
| `test_start_hold.cpp` | The [first 3 s of Driving](#the-first-3-s-of-driving): the limit to the nanosecond, a late tick, a second Driving, a clock that goes back, no mission manager, the finish, and missing or NaN inputs. Labeled `core` |
| `test_pursuit_core.cpp` | The cases as gtests, with the modulo, hypot and index edges. Labeled `core`, so CI also runs it under ThreadSanitizer |
| `test_pursuit_shell.cpp` | The node's parameters, overrides, refused types and rates, message decoding and encoding, reliable subscriptions, the node on its topics with a simulated clock, and steps of the system clock |
| `test_binding.py` | `python_hypot` against `math.hypot`, the config fields, the [parameter checks](#parameter-checks) and the binding's argument checks |
| `test_parity.py` | The core on a closed-loop sim-time bag and on 400 random runs, and `remaining_distance` on 20,000 random paths, against `parity_golden.json`, recorded from the Python core before its removal, or from this core where the [speed in corners](#speed-in-corners), the end of an open path, the steering limit, the [first 3 s of Driving](#the-first-3-s-of-driving) or the [goal point](#the-goal-point) changed the command ([golden files](../lhr_cpp/README.md#golden-files)) |
| `test_executable.py` | The installed `pursuit_node_cpp` with a refused `control_hz`. The test fails if the executable does not find the node in its library, which the build does not check |

The topic tests in `test_pursuit_shell.cpp` use intra-process messages. They
check the commands, their stamps, the debug topics and the path age. Each
input topic must have its effect on the command. `control_hz` must set both
the timer and the speed steps. The file sets `ROS_AUTOMATIC_DISCOVERY_RANGE`
to `OFF`, so that two runs on one ROS domain do not disturb each other.

These tests do not measure DDS delivery or physical tracking. The closed-path
speed floor remains `v_min`, including startup and curves whose lateral budget
would otherwise demand a lower speed. Open paths can command below that floor
to accelerate from rest or stop at their endpoint.
