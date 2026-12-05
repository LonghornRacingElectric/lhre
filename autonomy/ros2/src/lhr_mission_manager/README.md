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

## Skidpad

The manager counts the skidpad itself rather than trusting the planner's
word for it ([#114](https://github.com/LonghornRacingElectric/lhre/issues/114)).
Under `mission:=skidpad` it subscribes to `/lhr/skidpad/layout`, the latched
layout pose the [skidpad planner](../lhr_track_builder/README.md#skidpad-planning)
fitted, and feeds every odometry pose from the first one in DRIVING to its own
`SkidpadLaps` counter from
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
and reset mid-sequence against a stand-in for the planner's count.

The decisions live in `mission_core.py`'s `MissionCore`, free of ROS: the
node feeds it each message and its clock's nanoseconds, publishes each tick's
state, and logs the notes the core returns. The unit tests drive the core
directly, so they need no ROS context
([#379](https://github.com/LonghornRacingElectric/lhre/issues/379)).

Run it through [the demo launcher](../lhr_demo/README.md), or use
`ros2 run lhr_mission_manager mission_manager` in a built ROS workspace.

| Parameter | Default | Purpose |
| --- | --- | --- |
| `mission` | `autocross` | Mission selection |
| `auto_go` | `true` | Start after the READY hold without an explicit go command |
| `ready_hold_sec` | `5.0` | Time to hold READY |
| `status_hz` | `10.0` | Status update rate |
| `require_safety_heartbeat` | `false` | Also wait for `/lhr/safety/heartbeat` before READY |
| `safety_settle_s` | `2.0` | How long the heartbeat must arrive without a gap |

With `require_safety_heartbeat`, READY waits until `safety_node`'s
heartbeat has arrived for `safety_settle_s` with no gap over 0.25 s.
Arming on the first centerline would arm in the busiest moment of startup,
when a sensor that is merely late reads as stale and safety latches an
emergency ([#164](https://github.com/LonghornRacingElectric/lhre/issues/164)).
A check that never passes keeps the car in OFF instead.

The supported mission names are inspection, manual, ebs_test, acceleration,
skidpad and autocross. The state machine uses the node clock; demo launches
select simulated time. `/lhr/debug/mission_state` publishes the numeric state
for plotting. Node cleanup tolerates an already-stopped ROS context after
launch shutdown.
