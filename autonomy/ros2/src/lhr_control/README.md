# lhr_control

Pure pursuit steering and curvature-based speed planning. Consumes
`/lhr/track/centerline`, `/lhr/vehicle/odom`, and mission status; publishes
`/lhr/vehicle/cmd`. Vehicle geometry and steering limits come from
[lhr_vehicle](../lhr_vehicle/README.md).

Units are SI. Yaw, steering angle and curvature are positive
counterclockwise (REP-103), so a positive steering angle turns left. The
steering angle is the road wheel angle of a kinematic bicycle,
`atan(wheelbase * curvature)`, about the rear axle.

## Python and C++ nodes

The node has two versions with the same node name (`pure_pursuit`),
topics, QoS, parameter names, types and defaults
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md),
issue [#377](https://github.com/LonghornRacingElectric/lhre/issues/377)):

| Piece | Where | What it does |
| --- | --- | --- |
| Python core | `lhr_control/pursuit.py` | `PursuitCore`: the steering and speed logic, with no ROS |
| Python node | `lhr_control/pursuit_node.py`, executable `pursuit_node` | Declares the parameters, decodes the messages, calls the core, publishes |
| C++ core | `include/lhr_control/pursuit.hpp`, `src/pursuit.cpp` | The same logic and the same names, with no ROS |
| C++ shell | `src/pursuit_shell.cpp`, executable `pursuit_node_cpp`, component `lhr_control::PursuitShell` | The C++ node |
| Binding | `lhr_control_core` | The C++ core for Python tests and the parity adapter |

Both cores take the same events: `centerline(points, stamp_ns)`,
`odom(x, y, qx, qy, qz, qw)`, `mission_status(status)` and
`mission_complete(complete)`. `tick(stamp_ns)` returns the command for one
control period, or nothing. A command without a target is a stop, and the
node then publishes only `/lhr/vehicle/cmd`. The cores never read files.
The nodes fill `wheelbase` and `max_steer` from `load_vehicle()`. Both cores
check the [parameters](#parameter-checks) at startup.

`pursuit_impl` picks the version in `gazebo_demo.launch.py` (both
perception branches) and `mvs_demo.launch.py`. C++ is the default. To run
the Python node:

```bash
./scripts/run_gazebo_demo.sh pursuit_impl:=python
ros2 launch lhr_demo mvs_demo.launch.py pursuit_impl:=python
```

The C++ core reuses its path buffer, so a control tick allocates no
memory. The Python node stays installed until
[#382](https://github.com/LonghornRacingElectric/lhre/issues/382).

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
not a launch argument for that reason.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `closed_path` | `true` | Wrap lookahead and curvature for a complete circuit |
| `path_timeout_sec` | `1.0` | Stop if an open path is not updated within this time |
| `wait_for_mission` | `false` | Stay stopped until a mission manager says Driving (the demo launches set it) |

Other steering and speed parameters are listed in the
[workspace reference](../../README.md#lhr_control-pursuit_node).
The controller still assumes ideal vehicle state and actuation; closed-loop
simulation does not validate hardware behavior.

Node cleanup tolerates an already-stopped ROS context after launch shutdown.

## Stop at the end of an open path

On an open path, the speed is not more than
`sqrt(2 * max_decel * remaining)`. `remaining` is the distance along the path
from the car to the last point. So the car brakes for the last point if the
path does not become longer
([#617](https://github.com/LonghornRacingElectric/lhre/issues/617)).

`remaining_distance()` in both cores calculates `remaining`. It finds the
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
component can give a finite yaw. `non_finite_input` on both cores names
the input: `odom`, `centerline` or `previous_speed`.

## Parameter checks

Both cores refuse bad parameters at startup, so the node does not start.
The error names the parameter
([#562](https://github.com/LonghornRacingElectric/lhre/issues/562)):

- A NaN or an infinity in any parameter that is a float. The clamps hide a
  NaN: with a NaN `a_lat_max`, the target speed was always `v_max`.
- Zero or less in `wheelbase`, `max_steer`, `control_hz`, `a_lat_max`,
  `kappa_eps`, `max_accel` or `max_decel`. With a negative `a_lat_max`, the
  C++ core commanded `v_max` and the Python node stopped with an error.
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

The parity tolerances file, `config/pursuit_parity_tolerances.yaml`, is
exact: every output field must be equal to the bit. Two things make that
possible:

- The C++ core copies CPython 3.12's `math.hypot` (which `math.dist` also
  uses) and its compensated float `sum()`. `std::hypot` and a plain loop
  round differently in the last bit. `test_binding.py` compares the copy
  with `math.hypot` on 200,000 random pairs and the special values, and
  fails on another Python version.
- The core and the shell build with `-ffp-contract=off`, so the compiler
  does not fuse a multiply and an add into one rounding.

If a future change needs a tolerance, put the field in the file and the
reason here.

The default gate records every input of the node: `/clock`,
`/lhr/track/centerline`, `/lhr/vehicle/odom`, `/lhr/mission/status` and
`/lhr/mission/complete`. The adapter reads those topics. From
`autonomy/ros2`, run the
[gate](../../../testing/tools/gate/README.md) once with each version on the
same build:

```bash
OUT=data/pursuit-python EXTRA='pursuit_impl:=python' ../testing/tools/gate/run_gate.sh
OUT=data/pursuit-cpp EXTRA='pursuit_impl:=cpp' ../testing/tools/gate/run_gate.sh
```

Compare the two gate summaries. Then replay the gate bags through both
cores. Gazebo starts the node with `closed_path:=false` and the launch's
speed and lookahead values, so give the replay the node's parameters with
`--params`. Take them from a run with
`ros2 param dump /pure_pursuit > pursuit.yaml`. Pass each bag with its own
`--bag`:

```bash
TOL="$(ros2 pkg prefix --share lhr_control)/config/pursuit_parity_tolerances.yaml"
ros2 run lhr_cpp parity --adapter lhr_control.parity:PursuitAdapter --sim-time \
  --params pursuit.yaml --tolerances "$TOL" --bag "$BAG" --report pursuit-parity.json
```

Replay feeds both cores every input message and ticks them at 20 Hz on the
bag's `/clock`. It compares the command, the goal point, the curvature and
`v_cmd` at each tick. The shell gtests check the message decoding and
encoding of the C++ node.

Run the timing on jet-sone at MAXN with stock clocks (`jetperf status`
says `stock`), on the same bags. Node mode runs both nodes on wall time, as
on the car, so leave out `/clock`. Gate runs record at about 0.2x real
time, so `--rate 5` replays the inputs at about the car's rate:

```bash
ros2 run lhr_cpp timing core --adapter lhr_control.parity:PursuitAdapter \
  --sim-time --params pursuit.yaml --bag "$BAG" --report pursuit-core-timing.json
ros2 run lhr_cpp timing node --python lhr_control/pursuit_node \
  --cpp lhr_control/pursuit_node_cpp --bag "$BAG" \
  --input /lhr/track/centerline --input /lhr/vehicle/odom \
  --input /lhr/mission/status --input /lhr/mission/complete \
  --output /lhr/vehicle/cmd --rate 5 --report pursuit-node-timing.json \
  -- --params-file pursuit.yaml -p use_sim_time:=false
```

The node publishes on its 20 Hz timer, not per input, so compare the CPU
columns of the node timing, not the answered count.

### Replay lineage

Set the C++ node parameter `trace_replay_lineage` to `true` during a
headroom replay to log the path stamp and command stamp in nanoseconds.
The report uses these stamps to trace commands to their source scans.
A command with no target records a zero path stamp. This includes stops
after a stale or empty path. A completion brake with a valid target
retains the path stamp. Path freshness still uses receipt time.

### Results

The [port's campaign](../../../testing/2026-12-18-pursuit-cpp-port/README.md)
has the full tables:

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
- A corner ahead of the car near the end of an open path. The speed comes from
  the corner, and the lookahead comes from the straight.
- An open path with no odometry yet. The car must not start.
- The first speed after a stop with no path point ahead. It starts from 0.
- A zigzag path, for `curvature_window` and the `v_min` floor.
- Two runs with a reset between them. The first ends at the finish and the
  second in an emergency.
- A closed path that stays valid with no new centerline.
- A car at the last point of a closed path. It must not brake there.

| File | What it checks |
| --- | --- |
| `test_mission_gate.py`, `test_open_path.py`, `test_pursuit_geometry.py` | The cases above, on the Python core |
| `test_non_finite.py` | NaN and infinite inputs give no command, on the Python core |
| `test_stop_steering.py` | Each stop holds the last steering angle, and the angle is 0 before the first drive command, on the Python core |
| `test_path_end.py` | The distance to the end of an open path, and the stop of a kinematic car at the end of a straight and of a curve, on the Python core |
| `test_path_end.cpp` | The cases of `test_path_end.py` as gtests. Labeled `core` |
| `test_cpp_core.py` | The same six files again, unchanged, on the C++ core through the binding |
| `test_pursuit_core.cpp` | The cases as gtests, with Python's modulo, hypot and index edges. Labeled `core`, so CI also runs it under ThreadSanitizer |
| `test_pursuit_shell.cpp` | The C++ node's parameters, overrides, refused types and rates, message decoding and encoding, reliable subscriptions, and the node on its topics with a simulated clock |
| `test_pursuit_node.py` | The Python node's parameters and message fields |
| `test_binding.py` | `python_hypot` against `math.hypot`, `remaining_distance` of both cores on 20,000 random paths, the config fields, the [parameter checks](#parameter-checks) on both cores and the binding's argument checks |
| `test_parity.py` | The parity harness on a closed-loop sim-time bag, and exact agreement of the cores on 300 random runs |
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
