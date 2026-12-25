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
`odom(x, y, qx, qy, qz, qw)`, `mission_status(status)` and
`mission_complete(complete)`. `tick(stamp_ns)` returns the command for one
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
command [holds the steering angle](#steering-while-the-car-stops).

Open-path speeds respect acceleration limits from zero and decrease with the
[distance to the path end](#stop-at-the-end-of-an-open-path), even below
`v_min`. A missing forward corridor therefore causes a stop rather than a
turn back toward the start of the path. These checks use only the perceived
path, not track truth.

Past the finish, `/lhr/mission/complete` brakes to zero while the mission
is still Driving (Finished means stopped). Steering keeps following the
path so the car stops in its lane, and with no path or target it still
commands the stop rather than going quiet.

The car only moves while the mission status is Driving. With no status at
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

Other steering and speed parameters are listed in the
[workspace reference](../../README.md#lhr_control-pursuit_node).
The controller still assumes ideal vehicle state and actuation; closed-loop
simulation does not validate hardware behavior.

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

- The 0.3 s comes from Gazebo. The delay of Orion is not known. The controller
  does not read the measured speed, so a car with a longer delay goes above
  `a_lat_max` at the start of a corner. In Gazebo with `v_max` 8 m/s, the
  peak was up to 3.3 m/s^2.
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

On an open path, the speed is not more than
`sqrt(2 * max_decel * remaining)`. `remaining` is the distance along the path
from the car to the last point. So the car brakes for the last point if the
path does not become longer
([#617](https://github.com/LonghornRacingElectric/lhre/issues/617)).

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

The car still stops past the last point, for three reasons:

- Each command is for the start of its tick. On a straight path this gives
  `v_max / (2 * control_hz)`: 0.125 m with the values of the Gazebo launch,
  for each distance between the points.
- In a tight corner the car drives inside the path, so the path ends sooner.
- The speed of the car follows the command with a delay, and the controller
  does not read the measured speed. In Gazebo with the FMU plant, the car
  was about 0.7 m/s faster than the command while it braked from 4.8 m/s. It
  stopped 1.27 m to 1.33 m past the last point in three runs. With the first
  form it stopped 1.54 m to 1.79 m past it. Nobody measured this on Orion.

## Steering while the car stops

Each stop command has speed 0 and the last steering angle that the node
commanded ([#606](https://github.com/LonghornRacingElectric/lhre/issues/606)).
A stop comes from a mission status that is not Driving, an empty path, an
old open path, or a path with no point ahead. The car still rolls after the
command. If a stop in a corner set the angle to 0, the car would leave the
corner in a straight line and could hit the outside cones.

| When | Steering angle |
| --- | --- |
| Before the first drive command, also after a restart of the node | 0 |
| Braking past the finish, with a path | Follows the path |
| Finished or Emergency | Holds the last angle |
| Off and Ready after a reset | Holds the angle of the last run |
| Driving again, or a path that comes back | Follows the path from the first tick. The speed starts from 0 |
| A NaN or an infinite input | The node sends no command. The held angle does not change |

After a reset the wheels stay where the last run left them, until the next
drive command. `safety_node` compares the measured angle with this held
angle. If a person turns the wheels by hand while the car is Off, it may
report `STEER_TRACKING`.

It is still open whether the steering motor keeps its power in an
emergency. Without power, the motor cannot hold the angle.

## NaN and infinite inputs

A NaN or an infinity in the odometry pose, in a path point or in the
speed that the rate limits start from makes the tick send no command
([#554](https://github.com/LonghornRacingElectric/lhre/issues/554)). The
node then logs which input it was, at most once in 5 s. Before this
check, the steering clamp turned the NaN steering angle of a NaN pose
into full left lock at `v_min`.

The node sends nothing, not a stop. With no command, `safety_node`
reports `CMD_STALE` after `cmd_timeout_s` (0.25 s) and stops the car
([lhr_safety](../lhr_safety/README.md)). So a bad value that lasts less
than 0.25 s does not stop the car. The stops that read none of these
values still go out: the mission gate and an expired open path. The
check covers the quaternion as well as the yaw, because an infinite
component can give a finite yaw. The core's `non_finite_input` names
the input: `odom`, `centerline` or `previous_speed`.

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
- A corner ahead of the car near the end of an open path. The curvature at the
  goal comes from the corner, and the lookahead comes from the straight.
- An open path with no odometry yet. The car must not start.
- The first speed after a stop with no path point ahead. It starts from 0.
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
| `test_pursuit_core.cpp` | The cases as gtests, with the modulo, hypot and index edges. Labeled `core`, so CI also runs it under ThreadSanitizer |
| `test_pursuit_shell.cpp` | The node's parameters, overrides, refused types and rates, message decoding and encoding, reliable subscriptions, the node on its topics with a simulated clock, and steps of the system clock |
| `test_binding.py` | `python_hypot` against `math.hypot`, the config fields, the [parameter checks](#parameter-checks) and the binding's argument checks |
| `test_parity.py` | The core on a closed-loop sim-time bag and on 400 random runs, and `remaining_distance` on 20,000 random paths, against `parity_golden.json`, recorded from the Python core before its removal, or from this core where the [speed in corners](#speed-in-corners) changed the speed ([golden files](../lhr_cpp/README.md#golden-files)) |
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
