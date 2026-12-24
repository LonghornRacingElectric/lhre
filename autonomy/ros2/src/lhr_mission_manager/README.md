# lhr_mission_manager

Coordinate the demo's OFF, READY, DRIVING, FINISHED and EMERGENCY states.
The controller reads `/lhr/mission/status`; an available centerline lets the
manager enter READY. Go, emergency and reset commands arrive on the matching
`/lhr/mission/*` Boolean topics.

Completion depends on the mission: autocross waits for metrics' verified lap
on `/lhr/metrics/lap_complete`, acceleration for 75.30 m of travel along the
start heading (the nose on the finish line), skidpad for its lap sequence
(below), inspection for 28 s. Ebs_test and manual never complete yet. Once
complete, the manager publishes `true` on `/lhr/mission/complete` every tick
and stays in DRIVING so pursuit can brake; FINISHED means the car is below
0.5 m/s.

When metrics invalidates a lap, for example on a cone hit, it exits and
publishes no lap. An autocross mission then stays DRIVING, and the car
keeps driving. The manager does not end the mission on metrics' verdict.
It is the car's state machine, and the car has no sim scorer. The gate and
fault runners end such a run themselves, a few sim seconds after metrics
publishes its outcome
([how a run ends](../../../testing/tools/gate/README.md#how-a-run-ends),
[#352](https://github.com/LonghornRacingElectric/lhre/issues/352)).

## Skidpad

The manager counts the skidpad itself rather than trusting the planner's
word for it ([#114](https://github.com/LonghornRacingElectric/lhre/issues/114)).
Under `mission:=skidpad` it subscribes to `/lhr/skidpad/layout`, the latched
layout pose the [skidpad planner](../lhr_skidpad_planner/README.md#skidpad-planning)
fitted, and feeds every odometry pose from the first one in DRIVING to its own
`SkidpadLaps` counter in `src/skidpad_laps.cpp`. The first forward crossing
of the timing line starts the count; each crossing after a full turn is a
lap, right or left by the way the car turned. The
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
and reset mid-sequence against a stand-in for the planner's count. The gtest
`test_skidpad_laps` covers the counter's laps and edges, and
`test_cpp_skidpad.py` holds it to the Python counter in
[`lhr_trackgen.skidpad_geometry`](../lhr_trackgen/README.md#skidpad), which
defines the course: the same events, laps and failure text pose by pose, on
the rules route, a wrong order and seeded wandering laps, and `to_layout` to
the bit.

The [skidpad planner](../lhr_skidpad_planner/README.md) links
`lhr_mission_manager::skidpad_laps`. Both nodes use the same timing-line
rules.

## Running

Run it through [the demo launchers](../lhr_demo/README.md), or use
`ros2 run lhr_mission_manager mission_manager_cpp` in a built ROS workspace.

| Parameter | Default | Purpose |
| --- | --- | --- |
| `mission` | `autocross` | Mission selection |
| `auto_go` | `true` | Start after the READY hold without an explicit go command |
| `ready_hold_sec` | `5.0` | Time to hold READY |
| `status_hz` | `10.0` | Status update rate. The node refuses zero or less, infinity, NaN, rates below about 1.1e-10 Hz, whose period overflows int64 nanoseconds, and rates above 1 kHz (100 times the default), whose timer would fire back to back |
| `require_safety_heartbeat` | `false` | Also wait for `/lhr/safety/heartbeat` before READY |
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

The supported mission names are inspection, manual, ebs_test, acceleration,
skidpad and autocross; another name logs a warning and never completes. The
state machine uses the node clock; demo launches select simulated time.
`/lhr/debug/mission_state` publishes the numeric state for plotting.

## Code layout

`mission_manager_cpp` is the node, named `mission_manager`. It is a C++ core
in a component shell
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)):

| Piece | Files |
|---|---|
| State machine, completion, heartbeat settle | `mission_core.hpp`, `src/mission_core.cpp` |
| Skidpad lap count | `skidpad_laps.hpp`, `src/skidpad_laps.cpp` |
| ROS | `mission_shell.hpp`, `src/mission_shell.cpp` |
| Binding | `src/binding.cpp` (`lhr_mission_manager_core`) |

The shell feeds `MissionCore` each message and its clock's nanoseconds,
publishes each tick's state, and logs the notes the core returns, so the
parity harness compares everything the node decides. Time becomes seconds in
two ways: the heartbeat in float seconds (`ns * 1e-9`), the READY hold and
the inspection timer as an integer-nanosecond duration divided by `1e9`.

The core builds with `-ffp-contract=off`, since GCC on aarch64 would
otherwise fuse a multiply and an add into one FMA, and the Jetson would then
round differently from the PCs.

### Parity

`lhr_mission_manager.parity:MissionAdapter` feeds the core every message the
node subscribes to and returns each tick: the state, completion, the plot
number, the log lines, the acceleration distance and the skidpad laps, plus
the notes each odometry message logs. Use it to show that a change to the
core keeps its outputs: record them before the change and compare after it.
Gate and fault-matrix bags hold the node's inputs only if recorded with
them:

```bash
RECORD_TOPICS="/lhr/mission/emergency /lhr/safety/heartbeat /lhr/skidpad/layout" \
  ../testing/tools/gate/run_gate.sh
ros2 run lhr_cpp parity --adapter lhr_mission_manager.parity:MissionAdapter --sim-time \
  --params mission_params.yaml --bag <run>/bag --record before.json
# Change the core and build, then:
ros2 run lhr_cpp parity --adapter lhr_mission_manager.parity:MissionAdapter --sim-time \
  --params mission_params.yaml --bag <run>/bag --reference before.json
```

`--params` holds the node's parameters for that run, from its `args.txt`:
the mission the track forces (`acceleration`, `skidpad`, else `mission:=`),
`require_safety_heartbeat: true` with `safety:=true`, and any `auto_go`,
`ready_hold_sec` or `safety_settle_s` the run set. The skidpad layout is an
input only under `mission: skidpad` and the heartbeat only with
`require_safety_heartbeat`. `/lhr/mission/go` and `/lhr/mission/reset`
aren't inputs: gated runs never publish them, and the harness refuses a bag
without an input topic. The unit tests cover both. Fault runs launch without metrics,
so nothing publishes the lap flag there; drop
`lap_complete` from the inputs for those runs (`--topic` can't remove one).
The [2026-12-05 writeup](../../../testing/2026-12-05-mission-cpp-port/README.md)
compared this core with the Python node that it replaced
([#379](https://github.com/LonghornRacingElectric/lhre/issues/379)), over
every gate and fault-matrix bag: identical decisions on all of them, and 10
to 11x less CPU per input on jet-sone.

### Timing

```bash
ros2 run lhr_cpp timing core --adapter lhr_mission_manager.parity:MissionAdapter \
  --sim-time --params mission_params.yaml --bag <run>/bag --report before-core.json
ros2 run lhr_cpp timing node --node lhr_mission_manager/mission_manager_cpp --bag <run>/bag \
  --input /lhr/vehicle/odom --input /lhr/track/centerline --input /lhr/mission/emergency \
  --input /lhr/metrics/lap_complete --input /lhr/safety/heartbeat \
  --output /lhr/mission/status --report before-node.json -- -p require_safety_heartbeat:=true
```

The [timing harness](../lhr_cpp/README.md#timing-harness) measures the core
and the node on the same recordings as parity, on jet-sone at stock clocks.
After a change, run both again with `--baseline` and the earlier report.

## Tests

```bash
colcon test --packages-select lhr_mission_manager lhr_gazebo lhr_demo
colcon test-result --verbose
```

- `test_state_machine.py`, `test_mission_complete.py`, `test_safety_settle.py`
  and `test_skidpad_completion.py` are the cases. They drive `MissionCore`
  directly through the binding.
- The gtests `test_mission_core` and `test_skidpad_laps` have the same cases
  in C++, edges included, so they also run under ASan, UBSan and TSan
  (`scripts/sanitize.sh`). `test_mission_shell` checks the shell: the six
  parameters by name, type and default and no others, overrides, the timer
  period, the refused rates, which topics each mission subscribes to, message
  decoding, and handlers through to a tick.
- `test_parity.py` writes sim-time bags (an acceleration run, a trip, a
  skidpad run), replays them and compares them with `parity_golden.json`,
  recorded from the Python core before its removal
  ([golden files](../lhr_cpp/README.md#golden-files)). It also checks that a
  drifted core fails.

`lhr_gazebo`'s `test_mission_launch.py` checks the executable and the node
name in both perception branches, and that overrides reach the node typed;
`lhr_demo`'s
`test_launch_param_types.py` does the same for `mvs_demo.launch.py`.
