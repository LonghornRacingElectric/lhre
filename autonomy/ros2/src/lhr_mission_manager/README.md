# lhr_mission_manager

Coordinate the demo's OFF, READY, DRIVING, FINISHED and EMERGENCY states.
The controller reads `/lhr/mission/status`; an available centerline lets the
manager enter READY. Go, emergency and reset commands arrive on the matching
`/lhr/mission/*` Boolean topics.

Completion depends on the mission: autocross waits for metrics' verified lap
on `/lhr/metrics/lap_complete`, acceleration for 75.30 m of travel along the
start heading (the nose on the finish line), skidpad for its lap sequence
(below), inspection for 28 s. Once complete, the manager publishes `true` on
`/lhr/mission/complete` every tick and stays in DRIVING so pursuit can brake;
FINISHED means the car is below 0.5 m/s. Manual and ebs_test
[never leave OFF](#missions-that-do-not-drive).

When metrics invalidates a lap, for example on a cone hit, it exits and
publishes no lap. An autocross mission then stays DRIVING, and the car
keeps driving. The manager does not end the mission on metrics' verdict.
It is the car's state machine, and the car has no sim scorer. The gate and
fault runners end such a run themselves, a few sim seconds after metrics
publishes its outcome
([how a run ends](../../../testing/tools/gate/README.md#how-a-run-ends),
[#352](https://github.com/LonghornRacingElectric/lhre/issues/352)).

## NaN and infinite odometry

The manager checks the pose and the planar speed of each odometry sample
apart ([#563](https://github.com/LonghornRacingElectric/lhre/issues/563)).
A half with a NaN or an infinity keeps its last finite value, and the other
half still counts. `pure_pursuit` drives on the pose alone, so a car with a
NaN velocity must still reach its finish. Both nodes log a warning at most
once in 5 s. Before this check:

- A NaN speed at the finish held the run in DRIVING, also when the car had
  stopped.
- A NaN pose at the start made the acceleration distance NaN, so the run
  never completed.
- One NaN yaw in a skidpad lap made the next crossing count as a left lap
  ([#406](https://github.com/LonghornRacingElectric/lhre/issues/406)).

The manager raises no fault for bad odometry, because two other nodes read
the same topic:

- `safety_node` trips on a non-finite position, velocity, yaw rate or
  variance while the car is armed (`EKF_DIVERGED`,
  [lhr_safety](../lhr_safety/README.md)). Its emergency moves the manager to
  EMERGENCY. It does not read the orientation.
- `pure_pursuit` sends no command on a bad pose, the orientation included
  ([lhr_control](../lhr_control/README.md#nan-and-infinite-inputs)).
  `safety_node` then trips on `CMD_STALE`.

A launch without `safety_node` has neither trip.

Two limits follow from the last finite values:

- A low speed from before the finish does not end the run. If the newest
  speed at the finish is not finite, the manager waits for a finite one
  before FINISHED. With no odometry at all, the speed still reads as zero,
  as before.
- A gap in the finite poses can lose a skidpad lap, and the run then does
  not complete. The count takes the turn across a gap as the shorter way
  round, so half a circle is too long anywhere. Over the timing line, a gap
  of about 10 m is enough to lose the crossing.

## Skidpad

The manager counts the skidpad itself rather than trusting the planner's
word for it ([#114](https://github.com/LonghornRacingElectric/lhre/issues/114)).
Under `mission:=skidpad` it subscribes to `/lhr/skidpad/layout`, the latched
layout pose the [skidpad planner](../lhr_track_builder/README.md#skidpad-planning)
fitted, and feeds every odometry pose from the first one in DRIVING to its own
`SkidpadLaps` counter: the C++ node to its port in `src/skidpad_laps.cpp`,
the Python node to the one in
[`lhr_trackgen.skidpad_geometry`](../lhr_trackgen/README.md#skidpad). The
first forward crossing of the timing line starts the count; each crossing
after a full turn is a lap, right or left by the way the car turned. The
mission completes on the crossing that ends the fourth lap of 2 right then
2 left, which is the finish line, so `/lhr/mission/complete` rises there and
the stop distance is measured from it (25 m allowed, DD.4.3), not from a
standstill. Pursuit brakes along the exit lane and FINISHED follows below
0.5 m/s. A lap out of order (incorrect laps, a DNF) is logged and the run
can never complete. A reset after an emergency keeps the count, as
acceleration keeps its start pose: the planner keeps its place on the route
across the reset, and the count follows the car through EMERGENCY, OFF and
READY as the route does, so after a trip mid-sequence the car drives the
laps it has left and both finish together. A count started again would wait
for four laps the route no longer has, and the car would stop at the end of
the exit lane still DRIVING. `test/test_skidpad_completion.py` covers the
sequence, the wrong order, the layout and DRIVING preconditions, and a trip
and reset mid-sequence against a stand-in for the planner's count, on both
cores. The gtest `test_skidpad_laps` covers the C++ counter's laps and edges,
and `test_cpp_skidpad.py` holds it to `lhr_trackgen`'s pose by pose.

The [C++ skidpad planner](../lhr_skidpad_planner/README.md) links
`lhr_mission_manager::skidpad_laps`. Both nodes use the same timing-line
rules.

## Running

Run it through [the demo launchers](../lhr_demo/README.md), or use
`ros2 run lhr_mission_manager mission_manager_cpp` (or `mission_manager`, the
Python node) in a built ROS workspace.

| Parameter | Default | Purpose |
| --- | --- | --- |
| `mission` | `autocross` | Mission selection: `inspection`, `manual`, `ebs_test`, `acceleration`, `skidpad` or `autocross`. Any other name stops the node at startup, with an error that lists these names |
| `auto_go` | `true` | Start after the READY hold without an explicit go command |
| `ready_hold_sec` | `5.0` | Time to hold READY |
| `status_hz` | `10.0` | Status update rate. The C++ node refuses zero or less, infinity, NaN, rates below about 1.1e-10 Hz, whose period overflows int64 nanoseconds, and rates above 1 kHz (100 times the default), whose timer would fire back to back (the Python node dies dividing by zero) |
| `require_safety_heartbeat` | `false` | Wait for `/lhr/safety/heartbeat` before READY, and end READY and DRIVING when it stops ([lost heartbeat](#lost-safety-heartbeat)) |
| `safety_settle_s` | `2.0` | How long the heartbeat must arrive without a gap |

With `require_safety_heartbeat`, READY waits until `safety_node`'s
heartbeat has arrived for `safety_settle_s` with no gap over 0.25 s.
Arming on the first centerline would arm in the busiest moment of startup,
when a sensor that is merely late reads as stale and safety latches an
emergency ([#164](https://github.com/LonghornRacingElectric/lhre/issues/164)).
A check that never passes keeps the car in OFF instead.

A go counts only in READY. The manager ignores a go in every other state,
so an early or a second go cannot start the car at the next READY, also
after an emergency and a reset. If an emergency arrives together with a go,
the emergency wins and the go is lost. Send a new go when the car is READY.

The state machine uses the node clock; demo launches select simulated time.
`/lhr/debug/mission_state` publishes the numeric state for plotting. Node
cleanup tolerates an already-stopped ROS context after launch shutdown.

### Lost safety heartbeat

With `require_safety_heartbeat`, the heartbeat must also stay alive after
READY begins. It is lost after a gap of more than 0.25 s, or when the clock
goes back (a restart of sim time). The manager checks this at each tick. A gap
that ends before the tick also counts.

| State | On a lost heartbeat | Why |
| --- | --- | --- |
| READY | Back to OFF. A go on the same tick is lost, and the READY hold starts again | The car stands still, so nobody has to reset it. OFF already waits for a steady heartbeat, and OFF releases the brake that the simulated plants hold after a gap. If the manager stayed in READY, the next go would drive against that brake |
| DRIVING, also while the car brakes after the finish | EMERGENCY, until a reset | The car must not start again by itself when `safety_node` comes back |

An emergency on the same tick wins, and the two are one trip. When a check
in `safety_node` trips, its emergency arrives before the gap is over. So a
lost heartbeat in DRIVING means a dead or hung `safety_node`, and the log says
`Safety heartbeat lost in DRIVING`.

The limit is the same 0.25 s that READY waits with, and that both simulated
plants brake at ([Gazebo](../lhr_gazebo/README.md#heartbeat-stop),
[FMU](../lhr_sim_fmu/README.md#brakes)). With a longer limit, the mission
would stay in DRIVING while the plant holds its brake. `safety_node` sends a
heartbeat every 0.05 s. In 332 recorded Gazebo runs, at 0.10 to 0.78 times
real time, the largest gap in READY or DRIVING was 0.061 s of sim time. Nobody
has measured the gap on the car's computer yet.

### Missions that do not drive

The rules list six missions (DO.1.2). Two of them never leave OFF here,
whatever go, path or heartbeat arrives. The node logs one line that says so.

- `manual`: a person drives the car, so the planner must not command motion.
- `ebs_test`: the run needs at least 40 km/h within 20 m and then a remote
  stop. No node plans that run yet.

## C++ node

`mission_manager_cpp` is the C++ port
([#379](https://github.com/LonghornRacingElectric/lhre/issues/379)) and both
demo launches run it by default; `mission_impl:=python` runs the Python
`mission_manager` it replaced, which stays installed until
[#382](https://github.com/LonghornRacingElectric/lhre/issues/382). Both take
the node name `mission_manager` and the same topics, QoS and parameters. The
layout is the porting guide's ([cpp-port.md](../../../docs/plans/cpp-port.md)):

| Piece | Python | C++ |
|---|---|---|
| State machine, completion, heartbeat settle | `mission_core.py` | `mission_core.hpp`, `src/mission_core.cpp` |
| Skidpad lap count | `lhr_trackgen.skidpad_geometry` | `skidpad_laps.hpp`, `src/skidpad_laps.cpp` |
| ROS | `mission_manager_node.py` | `mission_shell.hpp`, `src/mission_shell.cpp` |
| Binding | | `src/binding.cpp` (`lhr_mission_manager_core`) |

The decisions moved out of the node into `MissionCore`, free of ROS: the
node feeds it each message and its clock's nanoseconds, publishes each
tick's state, and logs the notes the core returns, so the parity harness
compares everything the node decides. The Python node's outputs didn't
change. Time becomes seconds the two ways the node always made it: the
heartbeat in float seconds (`ns * 1e-9`), the READY hold and the inspection
timer as an integer-nanosecond duration divided by `1e9`.

The C++ is a line-for-line port, kept that way so parity is exact: no
tolerances. The core builds with `-ffp-contract=off`, since GCC on aarch64
would otherwise fuse a multiply and an add into one FMA where Python rounds
twice. The one difference left is `math.hypot`, which CPython computes
itself while C++ calls the C library; the two can differ in the last bit,
which only matters for a speed exactly on the 0.5 m/s stop threshold.

The skidpad counter is ported here rather than shared, since `lhr_trackgen`
is a Python package and the planner and the metrics still count with the
Python one. `test_cpp_skidpad.py` holds the two counters to the same events,
laps and failure text pose by pose, on the rules route, a wrong order and
seeded wandering laps, and `to_layout` to the bit.

### Parity

`lhr_mission_manager.parity:MissionAdapter` feeds both `MissionCore`s every
message the node subscribes to and compares each tick: the state, completion,
the plot number, the log lines, the acceleration distance and the skidpad
laps, plus the notes each odometry message logs. Gate and fault-matrix bags
hold the node's inputs only if recorded with them:

```bash
RECORD_TOPICS="/lhr/mission/emergency /lhr/safety/heartbeat /lhr/skidpad/layout" \
  ../testing/tools/gate/run_gate.sh
ros2 run lhr_cpp parity --adapter lhr_mission_manager.parity:MissionAdapter --sim-time \
  --params mission_params.yaml --bag <run>/bag
```

`--params` holds the node's parameters for that run, from its `args.txt`:
the mission the track forces (`acceleration`, `skidpad`, else `mission:=`),
`require_safety_heartbeat: true` with `safety:=true`, and any `auto_go`,
`ready_hold_sec` or `safety_settle_s` the run set. The skidpad layout is an
input only under `mission: skidpad` and the heartbeat only with
`require_safety_heartbeat`. `/lhr/mission/go` and `/lhr/mission/reset`
aren't inputs: gated runs never publish them, and the harness refuses a bag
without an input topic. The unit tests cover both on both cores. Fault runs
launch without metrics, so nothing publishes the lap flag there; drop
`lap_complete` from the inputs for those runs (`--topic` can't remove one).
The [2026-12-05 writeup](../../../testing/2026-12-05-mission-cpp-port/README.md)
has the script that ran this over every gate and fault-matrix bag, and the
results: identical decisions on all of them, and the C++ node uses 10 to 11x
less CPU per input on jet-sone.

### Timing

```bash
ros2 run lhr_cpp timing core --adapter lhr_mission_manager.parity:MissionAdapter \
  --sim-time --params mission_params.yaml --bag <run>/bag
ros2 run lhr_cpp timing node --python lhr_mission_manager/mission_manager \
  --cpp lhr_mission_manager/mission_manager_cpp --bag <run>/bag \
  --input /lhr/vehicle/odom --input /lhr/track/centerline --input /lhr/mission/emergency \
  --input /lhr/metrics/lap_complete --input /lhr/safety/heartbeat \
  --output /lhr/mission/status -- -p require_safety_heartbeat:=true
```

The [timing harness](../lhr_cpp/README.md#timing-harness) measures both on
the same recordings as parity, on jet-sone at stock clocks.

## Tests

```bash
colcon test --packages-select lhr_mission_manager lhr_gazebo lhr_demo
colcon test-result --verbose
```

- `test_state_machine.py`, `test_mission_complete.py`, `test_safety_settle.py`,
  `test_drive_guards.py` and `test_skidpad_completion.py` are the cases. They
  drive `MissionCore` directly through plain helpers, not fixtures, so
  `test_cpp_core.py` loads all five again with the binding standing in for
  `mission_core` and every case runs on both cores; a case added to them runs
  on both.
- `test_drive_guards.py` and the gtest `test_drive_guards` cover the lost
  heartbeat and the missions that do not drive: a gap at the limit and 1 ns
  over it, a gap between two ticks, a go or an emergency on the same tick, a
  reset, a clock that goes back, and no change without the parameter.
- `test_mission_node.py` builds the Python node and sends it odometry and a
  layout, so a parameter or message field read wrong (a quaternion in
  another order) fails before a `mission_impl:=python` run does. It also
  checks the refused mission names, a heartbeat that stops on the node's
  clock, and that the node can log an error after an info line.
- The gtests `test_mission_core` and `test_skidpad_laps` port the same cases
  to C++, edges included, so they also run under ASan, UBSan and TSan
  (`scripts/sanitize.sh`). Some cases are only here: a restart after an
  emergency, an emergency in the same tick as a go or a finish, a false
  message after a true one, a new path during the hold in READY, a second
  layout, a crossing after a trip, and the lane, heading and turn limits at
  the timing line.
- The gtest `test_mission_shell` checks the shell: the six parameters by name,
  type and default and no others, overrides, the timer period, the refused
  rates and mission names, which topics each mission subscribes to and that
  they are reliable, message decoding, and handlers through to a tick. It also
  runs the node on its topics, with intra-process messages and sim time. The
  runs are an autocross lap with the safety heartbeat, the go, emergency and
  reset topics, the 75.30 m acceleration finish with roll and pitch in the
  odometry, and four skidpad laps on a layout that the planner latched before
  the node started. At each tick, the node must publish the expected status,
  completion and plot number once.
- `test_executable.py` runs the installed `mission_manager_cpp` with a refused
  rate. It fails if the executable does not find the node in its library,
  which the build does not check.
- `test_parity.py` writes sim-time bags (an acceleration run, a trip, runs
  where only the heartbeat stops, a skidpad run, a skidpad run with NaN and
  infinite odometry) and runs the parity harness on them, and checks that a
  drifted core fails.

`lhr_gazebo`'s `test_mission_launch.py` checks that `mission_impl` picks the
executable and leaves the parameters alone in both perception branches, and
that overrides reach either implementation typed; `lhr_demo`'s
`test_launch_param_types.py` does the same for `mvs_demo.launch.py`.
