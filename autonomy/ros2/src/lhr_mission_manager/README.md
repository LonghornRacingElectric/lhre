# lhr_mission_manager

Coordinate the demo's OFF, READY, DRIVING, FINISHED and EMERGENCY states.
The controller reads `/lhr/mission/status`; an available centerline lets the
manager enter READY. Go, emergency and reset commands arrive on the matching
`/lhr/mission/*` Boolean topics. A person can
[select the mission and run again](#select-a-mission-and-run-again) with no new
launch.

Completion depends on the mission: autocross waits for the end of one lap
([below](#autocross)), acceleration for 75.30 m of travel along the
start heading (the nose on the finish line), skidpad for its lap sequence
(below). Once complete, the manager publishes `true` on
`/lhr/mission/complete` every tick and stays in DRIVING so pursuit can brake.
When the car stands still, the manager asks for the emergency brake, and
FINISHED follows ([the finish](#the-finish)). [Inspection](#inspection) ends by
time, and [teleop](#teleop) has no finish. Manual and ebs_test
[never leave OFF](#missions-that-do-not-drive). A car that stands still in
DRIVING for 30 s goes to [EMERGENCY](#standstill-in-driving).

The manager reads nothing from the sim's scorer
([lhr_metrics](../lhr_metrics/README.md)), because the car has none. The
scorer judges the run on its own. When it invalidates a lap, for example on a
cone hit, the car drives on to the end of its lap. The gate and fault runners
end such a run themselves, a few sim seconds after the scorer publishes its
outcome
([how a run ends](../../../testing/tools/gate/README.md#how-a-run-ends),
[#352](https://github.com/LonghornRacingElectric/lhre/issues/352)).

## NaN and infinite odometry

The manager checks the pose and the planar speed of each odometry sample
apart ([#563](https://github.com/LonghornRacingElectric/lhre/issues/563)).
A half with a NaN or an infinity keeps its last finite value, and the other
half still counts. `pure_pursuit` drives on the pose alone, so a car with a
NaN velocity must still reach its finish. The node logs a warning at most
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
  before it asks for the brake. If none comes for 30 s, the run ends in
  [EMERGENCY](#standstill-in-driving). With no odometry at all, the speed
  still reads as zero, as before.
- A gap in the finite poses can lose a skidpad lap, and the run then does
  not complete. The count takes the turn across a gap as the shorter way
  round, so half a circle is too long anywhere. Over the timing line, a gap
  of about 10 m is enough to lose the crossing. The
  [autocross lap](#autocross) has the same two limits: half a circle
  anywhere, and 10 m over the finish.

## Autocross

The manager finds the end of the lap from odometry
([#607](https://github.com/LonghornRacingElectric/lhre/issues/607)). The cones
at the start then correct the drift of the pose
([below](#the-cones-at-the-start)). It uses no colors, because colors are not
reliable yet. The sim and the car run the same code, so the gate tests what
the car runs. `AutocrossLap` in `src/autocross_lap.cpp` takes the first pose
in DRIVING as the start pose. The run ends when two poses in a row meet all of
these conditions:

| Condition | Value | Why |
| --- | --- | --- |
| Ahead of the start pose, along the start heading | `autocross_finish_m`, 10 m | The front wheels are staged 6 m behind the line (DD.4.4.3). The other 4 m are for the pose drift |
| Driven forward since the start | 50 m or more | A quarter of the shortest legal lap (200 m), so a turn near the start is not a lap |
| Turned since the start | 360 degrees, plus or minus 60 | A closed course that does not cross itself always gives one full turn. A lane near the start gives half a turn or none, in either direction |
| Beside the start pose | 25 m or less | The pose drifts over the lap. In a narrow window the car would never stop |
| Before the first of the two poses | 10 m or less past the finish | The car crossed the finish, and did not come from far ahead of it |

The next pose confirms the crossing, so one wrong pose does not end the run.
A step of more than 5 m between two poses is a jump of the estimate. It does
not count as driven distance. Driving backwards subtracts from the distance.

**An early finish or none.** An early finish loses the run. A run that never
finishes leaves a car that does not stop, so the window is wide. The turn
condition keeps a wide window safe. A sweep over the 19 courses of the gate
drove 1281 start places with a constant gyro bias, without the cones at the
start:

| Gyro bias | Ends on the lap | Ends early | Finds no finish |
| --- | --- | --- | --- |
| 0 to 2 mrad/s | 100% | 0% | 0% |
| 3 mrad/s | 94.6% | 0% | 5.4% |
| 5.8 mrad/s | 72.3% | 1.9% | 25.8% |

With a window of 5 m, 18.7% of the places find no finish at 1 mrad/s. With no
window at all, 1.2% end early with no bias. `test_autocross_courses.py`
repeats the sweep at 0 and 1 mrad/s with fewer start places.

### The cones at the start

The pose drifts over a lap, and the finish line drifts with it. A gyro bias of
2 mrad/s moves it by some metres. The cones do not move. So `StartCones` in
`src/start_cones.cpp` finds the start again by the shape that the cones make.
It reads the cone map `/lhr/sensor/cones_detected`, which comes from the LiDAR
alone. A camera changes nothing.

1. In the first 15 m, the manager learns the cones within 30 m of the start
   pose.
2. After 50 m of driving, it compares each new cone map with them. Only the
   cones within 15 m of the car count. A match needs seven cones, and 90% of
   the cones must agree to 0.4 m. So one missing or false cone at the line is
   no problem.
3. After five matches in a row that agree to 1 m, it moves the start pose to
   the place that they give. It does this once, and the log says how far the
   pose drifted. The turn no longer counts then.

If the car crosses the finish of the odometry before that, it drives up to
10 m farther to find the cones. It never goes past 30 m, the largest
`autocross_finish_m`.

**A wrong match** would end the run early or hide the finish. These limits
prevent that:

| Limit | Value | Why |
| --- | --- | --- |
| Drift of the heading that the match needs | 3.5 mrad for each metre driven | 17.5 mrad/s (three sigma of the startup bias) at 5 m/s |
| Place of the match, compared with the place that this drift gives | 3 m | A drift that grows evenly explains almost all of the error. The rest is for the wheels |
| Distance that the line can move | 100 m | A gyro bias of 10 mrad/s moves it by 87 m on a lap of 500 m with two long lanes |
| Matches that the drift does not explain | 3 | The course then has other parts that look like the start. The cones do not count any more in this run |

If a limit refuses the match, or if there is no match, the odometry alone ends
the lap, and the stop is up to 10 m later. A wrong match inside all limits moves
the finish by some metres. In 10,000 random laps without a fault, one car
stopped 4 m too early, but still behind the line.

The table gives the part of the laps that end within 1 m of the right place in
the [stress test](../lhr_stress/README.md). Each value is 32 laps on 8 random
courses with the four large cones, with the bias in both directions, with and
without a camera:

| Gyro bias | Lap of 330 m: odometry alone | with the cones | Lap of 500 m: odometry alone | with the cones |
| --- | --- | --- | --- | --- |
| 1 mrad/s | 50% | 100% | 28% | 100% |
| 2 mrad/s | 38% | 100% | 13% | 100% |
| 5 mrad/s | 19% | 100% | 0% | 100% |
| 7.5 mrad/s | 13% | 88% | 0% | 100% |
| 10 mrad/s | 13% | 72% | 0% | 69% |

A wheel scale error of up to 2% moves the finish by less than 1 m, with and
without the cones. With a larger error, the cones make the finish worse. The
map no longer matches on some courses, and the car stops later. At 6%, 61% of
the laps end within 1 m, and 97% with the odometry alone.

The start must look different from the rest of the course. The four large cones
before and after the line (DD.1.1) do that. Without them, two even rows look
the same at many places, and the odometry alone ends most laps. Put the four
cones down for each autocross test.

**If the lap has no end.** The run also ends after 600 m, which is the longest
legal lap (500 m) and 20% for the odometry's scale error. The manager then
logs an error. This cannot end a legal lap early, but on a short course the
car drives two or three laps first. Be ready to stop the car by hand.

These cases find no finish, or a wrong one:

- **A gyro bias that nothing removes, when the cones do not find the start.**
  The EKF does not estimate the bias yet
  ([#87](https://github.com/LonghornRacingElectric/lhre/issues/87)).
  `vehicle/autonomy.yml` assumes a startup bias of 5.8 mrad/s (one sigma).
  Remove the bias before a run. The cones correct the finish only. The path
  still bends where old and new cones meet, and the car can touch a cone.
- **A path that ends before the finish.** The drift can break the path first.
  In Gazebo, a bias of 1 mrad/s and a wheel scale error of 2% moved the cones
  of the start by 4 m at the end of a 487 m lap. The track builder joined
  them with the new ones, and the car stopped at the line in DRIVING. Half of
  that drift was no problem. Such a run now ends in
  [EMERGENCY](#standstill-in-driving) after 30 s.
- **A course that is not one closed loop, or that crosses itself.** A figure
  eight turns through 0 degrees.
- **A car that is not staged on the course direction.** The finish is a line
  across the start heading. Up to 10 degrees off is tested.

The start pose, the distance and the turn follow the car through EMERGENCY,
because it can roll on after a trip. A [reset](#select-a-mission-and-run-again)
clears them. The next lap then starts where the car stands at its first
DRIVING.

In the sim the scorer's gate is at the start pose, so the mission completes
10 m past that gate. On the car, the front wheels are then 4 m past the line.
A run in the gate stops about 15 m past the scorer's gate, and the rules
allow 30 m.

`keep_lapping:=true` turns the end off. Use it for a fault trial that must
still be driving after the first lap, or to watch the car in a viewer. Do not
use it on the car. The node logs a warning when it is set.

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
standstill. Pursuit brakes along the exit lane, and [the finish](#the-finish)
follows. A lap out of order (incorrect laps, a DNF) is logged and the run
can never complete. The count follows the car through EMERGENCY, but a reset
clears it and the layout: the planner drops its route on the same step to OFF, and it gives a
new one only to a car that stands at the staging spot
([Reset](../lhr_skidpad_planner/README.md#reset)). A run that stopped in the laps
thus starts again from the line, with a new selection and a new go. An old count would be laps ahead
of the new route, and the mission would complete too early.
`test/test_skidpad_completion.py` covers the
sequence, the wrong order, the layout and DRIVING preconditions, and a new run
after a reset in the laps against a stand-in for the planner's count.
`test_mission_reset.py` in the planner's package runs both cores together. The
gtest
`test_skidpad_laps` covers the counter's laps and edges, and
`test_cpp_skidpad.py` holds it to the Python counter in
[`lhr_trackgen.skidpad_geometry`](../lhr_trackgen/README.md#skidpad), which
defines the course: the same events, laps and failure text pose by pose, on
the rules route, a wrong order and seeded wandering laps, and `to_layout` to
the bit.

The [skidpad planner](../lhr_skidpad_planner/README.md) links
`lhr_mission_manager::skidpad_laps`. Both nodes use the same timing-line
rules.

## The finish

A finished car must be held by its emergency brake. The rules define FINISHED
as a complete mission, a car that stands still and an active emergency brake
(DO.1.1.1, [#650](https://github.com/LonghornRacingElectric/lhre/issues/650)).
The manager does these steps in DRIVING, after the mission is complete:

| Step | Condition | Output |
| --- | --- | --- |
| 1. Brake with the motors | The mission is complete | `true` on `/lhr/mission/complete` |
| 2. Ask for the emergency brake | Below 0.5 m/s for 3 s | `true` on `/lhr/mission/hold_brake` |
| 3. FINISHED | Below 0.1 m/s for 0.5 s, with step 2 done and [the brake on](#the-shutdown-circuit-and-the-brake) | `FINISHED` on `/lhr/mission/status` |

### `/lhr/mission/hold_brake`

`std_msgs/Bool`, on every tick. `true` means: open the shutdown circuit, so that
the emergency brake holds the car. It stays `true` in FINISHED, and also in an
EMERGENCY after it. Only a reset makes it `false`.

It is a topic of its own because no other topic can say this:

- FINISHED must come after the brake, so it cannot be the request for it.
- `/lhr/mission/emergency` gives EMERGENCY. FINISHED could not tell a brake
  request from a remote stop.
- `/lhr/mission/complete` is `true` while the car still drives at full speed.
- A heartbeat that stops means a dead `safety_node`, which is an emergency.

**What the vehicle interface must do.** No node does this on the car yet
([#446](https://github.com/LonghornRacingElectric/lhre/issues/446),
[#660](https://github.com/LonghornRacingElectric/lhre/issues/660)):

- Open the shutdown circuit when `hold_brake` is `true` or the state is
  EMERGENCY. Keep it open until the state is OFF. If the stack or the computer
  stops in FINISHED, the circuit must stay open.
- Leave this opening out of
  [`/lhr/vehicle/shutdown_closed`](#the-shutdown-circuit-and-the-brake). The
  manager opened the circuit, and the run would end in EMERGENCY. A remote stop is an
  emergency in FINISHED too, so the message must tell the two apart.

Of the simulated plants, only [`lhr_sim_fmu`](../lhr_sim_fmu/README.md#what-fires-the-ebs)
has an emergency brake. It comes on with the reason `mission_finished`, and the
[gate](../../../testing/tools/gate/README.md#reading-the-results) fails a run
without it. On the other plants, `pure_pursuit` commands speed 0 in FINISHED, and
that holds the car.

### Why these limits

- **0.5 m/s for 3 s.** The spring brake must not stop a car at speed. In 42 gate
  runs on the FMU, the car went from 0.5 m/s to 0.1 m/s in 0.6 s or less, and to
  0.05 m/s in 2.8 s or less.
- **Why the motors cannot hold the car.** Near standstill, a speed command of 0
  has almost no force. Without the emergency brake, the stopped FMU car rolled
  up to 1.0 m in 30 s, on flat ground.
- **Why not only a lower speed limit.** On a slope the car creeps until the pedal
  balances the slope. The FMU's pedal gives about 2.8 m/s² for each 1 m/s of
  speed error. By calculation, the car then creeps at 0.1 m/s on a 3% slope and
  at 0.2 m/s on a 6% slope. With a limit of 0.1 m/s alone, the brake would never come on there.
  With 0.5 m/s for 3 s, it comes on for each slope below 14%.
- **0.1 m/s for 0.5 s.** The estimated speed of a car that stands still was
  0.006 m/s RMS and 0.023 m/s at most, in the same 42 runs, with the sensor noise
  on. So noise does not hold the car in DRIVING. The brake acts in 0.2 s
  (DT.3.2.5), so 0.5 s shows a car that the brake holds. With
  `require_shutdown_circuit`, the brake must also be on for all of this time.
- **30 s.** The rules give a car 30 s from the stop to FINISHED (DD.2.1.3.c). The
  manager needs about 4 s. If the brake does not hold the car, the run ends in
  EMERGENCY 30 s after the request, with
  `The emergency brake did not hold the car for 30 s` in the log.

A finished car that rolls at 0.5 m/s or more, for example on a steep slope with
no motor brake, stays in DRIVING. The manager does not ask for the emergency
brake then.

### What leaves FINISHED

- **An emergency, from every publisher.** A remote stop in FINISHED gives
  EMERGENCY (DO.1.1.1). Then a reset gives OFF. The brake request itself sends no
  emergency, so it cannot do this. If an emergency arrives on the tick of the
  brake request or of FINISHED, the emergency wins.
- **`safety_node`** trips only in READY and DRIVING, and a car that stands at the
  finish for hours trips nothing. An emergency from it in FINISHED is a trip from
  the last moment of DRIVING, and the run did not end well.
- **A heartbeat that stops changes nothing.** The brake holds the car, and the
  crew may switch the stack off.
- **A reset gives OFF** and releases the emergency brake. If an emergency arrives
  on the same tick, the emergency wins and the reset is lost.
- **A go or a selection changes nothing.**

## Select a mission and run again

The rules want the mission selected on the car, before READY, without an
external device (DO.1.1.2, DO.1.2.2). At the start line, no laptop is near the
car (DD.3.1.3). So one launch must be enough for all the runs of a day
([#653](https://github.com/LonghornRacingElectric/lhre/issues/653)).

| Topic | Type | Who sends it |
| --- | --- | --- |
| `/lhr/mission/select` | `std_msgs/String` | The position of the mission selector on the car. An empty string means no mission. `vehicle_interface` will send it ([#429](https://github.com/LonghornRacingElectric/lhre/issues/429)). In simulation and on the bench, `mission_command select` does |
| `/lhr/mission/selected` | `std_msgs/String` | This node, on each tick. It is empty with no mission. The display on the car shows it (DO.1.4), and [the planners](../lhr_jetson/README.md#one-planner-for-each-mission) read it |

No message over the air selects a mission. The phone sends only stop, arm and
go ([protocol](../../../docs/plans/phone-estop-protocol.md)).

**One selection is for one run:**

1. In OFF, a person turns the selector to a mission.
2. READY, a go, DRIVING, and FINISHED or EMERGENCY follow.
3. A person at the car sends a reset. The manager goes to OFF, releases the
   brake request and forgets the run and the selection.
4. The car stays in OFF until step 1.

**What counts as a selection:**

- **Only a change of the position counts.** `vehicle_interface` can send the
  position again and again. For a second run of the same mission, turn the
  selector away and back. The first message after a start of the node counts too.
- **It counts only in OFF.** In each other state the manager ignores it, and the
  log says `Ignored the selection of "skidpad" in READY: it counts only in OFF`.
  It does not count later either: after the reset, turn the selector again. To
  correct a wrong mission in READY, send an emergency and a reset first.
- **An unknown name selects no mission.** The log has an error. A name in the
  wrong case is unknown.
- **A path counts from 1 s after the selection.** The planner of the last mission
  can still send for a moment. Without this wait, its path could give READY for
  the new mission.
- **A selection from before the node started does not count**, because the topic is
  not latched. After a restart of the node, the mission is the one of the
  parameter.

**What a reset clears:** the selected mission, the start pose of acceleration, the
autocross lap with its start cones, the skidpad count and layout, the completion, the
brake request, the last path, and each go, reset and emergency that waited for the
next tick. A heartbeat that is steady stays steady.

**Why a reset also ends the selection.** If the mission stayed selected, READY
would come back about 0.2 s after the reset, with the next path. The car would
then be in READY while the crew pushes it, and there would be no time in OFF to
select another mission.

**What this costs.** After a trip in the middle of a lap, the car cannot end the
same lap. Before, it could go on after a reset and a go. The rules end a run at the
remote stop, so only tests lose something.

**Not decided** (#653, #429):

- Which signal on the car sends the reset. The rules release the emergency brake with
  a handle at the car (DO.1.1.1).
- Where the selector is, and if it has a position for no mission.
- If the position at power-on is a selection. Now it is one. It leads to READY and never
  to motion, because that needs a go.

## Running

Run it through [the demo launchers](../lhr_demo/README.md), or use
`ros2 run lhr_mission_manager mission_manager_cpp` in a built ROS workspace.

| Parameter | Default | Purpose |
| --- | --- | --- |
| `mission` | `autocross` | The mission that is selected at startup, for one run: `inspection`, `manual`, `ebs_test`, `acceleration`, `skidpad`, `autocross` or `teleop`. Empty means none. Any other name stops the node at startup, with an error that lists these names. [Later runs](#select-a-mission-and-run-again) get theirs from a topic |
| `auto_go` | `false` | Start after the READY hold without a go. Only for simulation: the simulation launch files set it to `true` ([why](#go)) |
| `ready_hold_sec` | `5.0` | How long READY must last before a go or `auto_go` counts. The rules want 5 s (DD.3.2.2) |
| `status_hz` | `10.0` | Status update rate. The node refuses zero or less, infinity, NaN, rates below about 1.1e-10 Hz, whose period overflows int64 nanoseconds, and rates above 1 kHz (100 times the default), whose timer would fire back to back |
| `require_safety_heartbeat` | `false` | Wait for `/lhr/safety/heartbeat` before READY, and end READY and DRIVING when it stops ([lost heartbeat](#lost-safety-heartbeat)) |
| `safety_settle_s` | `2.0` | How long the heartbeat must arrive without a gap |
| `require_shutdown_circuit` | `false` | Follow [the shutdown circuit and the brake](#the-shutdown-circuit-and-the-brake) that the car measures. `true` on the car, and on the FMU plant with `safety:=true` |
| `autocross_finish_m` | `10.0` | Where autocross ends, in metres ahead of the start pose. The node refuses a value that is not from 0 to 30, because the car could not stop in the 30 m that the rules allow |
| `keep_lapping` | `false` | Never end an autocross run ([above](#autocross)) |

With `require_safety_heartbeat`, READY waits until `safety_node`'s
heartbeat has arrived for `safety_settle_s` with no gap over 0.25 s.
Arming on the first centerline would arm in the busiest moment of startup,
when a sensor that is merely late reads as stale and safety latches an
emergency ([#164](https://github.com/LonghornRacingElectric/lhre/issues/164)).
A check that never passes keeps the car in OFF instead.

The heartbeat gap and every hold are on a steady clock, or on `/clock` in the
demo launches, which select simulated time. So a step of the system clock on
the car changes none of them
([clocks on the car](../../README.md#clocks-on-the-car)).
`/lhr/debug/mission_state` publishes the numeric state for plotting.

The node gives a warning when `/lhr/mission/go`, `/lhr/mission/reset`,
`/lhr/mission/select`, `/lhr/safety/heartbeat`, `/lhr/vehicle/shutdown_closed` or
`/lhr/vehicle/brake_applied` has more than one publisher
([why not a fault](../lhr_cpp/README.md#second-publisher-warning)).

### Go

A go counts only in READY, after `ready_hold_sec`. The manager drops every
other go, so an early or a second go cannot start the car later, also after an
emergency and a reset. For a go in the READY hold, the log says
`Ignored a go: the READY hold is not over`. If an emergency arrives together
with a go, the emergency wins and the go is lost. Send a new go when the car
has been READY for 5 s.

**Why an early go is not kept.** The car would start some seconds after the
operator pressed the button, when nobody expects it.

### No path in READY

READY says that a go starts the car, so READY needs a path. When the planner
sends only empty paths for 0.5 s, the manager goes back to OFF. The log says
`No path in READY`. The next path makes the car READY again, and the READY hold
starts again. No reset is necessary, because the car stood still.

A planner in a normal run can send one empty path between two good ones. Thus one empty
path does not end READY, and a go on that tick waits for the next path. It
waits at most 0.5 s, and it is lost when READY ends.

A dead planner sends nothing, also no empty path. `safety_node` finds that
([`PATH_STALE`](../lhr_safety/README.md#a-dead-planner)), and a dead cone
detector too
([`PERCEPTION_STALE`](../lhr_safety/README.md#a-cone-map-that-stops-before-the-start)).

**Why `auto_go` is `false` here and `true` in the simulation launches.** The
node keeps no memory of an EMERGENCY when it starts again. With `auto_go`, a
restarted node would drive 5 s after READY, with no reset and no go. A car
launch file that forgets the parameter must not do that. Nobody stands beside
a simulated car, and the gate runs need the automatic start.

**A simulation that is slower than real time.** The hold counts the node's
clock, so 5 s of `/clock` can be 20 s of wall time. A program that counts 5 s
of wall time and then sends one go is too early there. Set
`ready_hold_sec:=0.0` for such a run.

**After the go, the car stands still for 3 s** (DD.3.2.3,
[#608](https://github.com/LonghornRacingElectric/lhre/issues/608)). The state
is DRIVING in that time, so
[`pure_pursuit` holds the car](../lhr_control/README.md#the-first-3-s-of-driving).

### Standstill in DRIVING

The rules give a car 30 s to start after the go (DD.3.2.4), and 30 s to
continue after a stop (DD.3.3.1). The first 3 s after the go, when the car
[must stand still](#go), are a part of the 30 s. `pure_pursuit` waits with no
limit: it stops when the path ends and drives again when a path comes back. So a car
that stood for some minutes could start while people walk to it.

After 30 s with no motion, the manager goes from DRIVING to EMERGENCY, and
the log says `No motion for 30 s in DRIVING`. The simulated plants then hold
the brake. Only a reset, a new selection, a new READY hold and a new go start the
car again.

- **What counts as motion.** An odometry speed of 0.5 m/s or more, the same
  limit as for [the finish](#the-finish). In [teleop](#teleop) it is 0.1 m/s. One sample starts the 30 s again, so the limit
  counts one stop and not the sum of several. A shorter stop changes nothing.
- **No odometry counts as no motion.** Nothing shows that the car moves, and
  `pure_pursuit` would drive on when the odometry comes back.
- **A NaN speed with a finite pose counts as motion.** `pure_pursuit` drives
  on the pose alone, so the car can be on its way. A car that stands still
  with a NaN speed therefore stays in DRIVING. `safety_node` trips on it. After
  the mission is complete, the car only brakes, so there a NaN speed is no motion.
- **Why EMERGENCY.** FINISHED would say that the mission is complete, and OFF
  would arm again with no reset.
- **The limit is a constant**, because it comes from the rules. In 85 recorded
  Gazebo runs that finished, the car moved 1.22 s or less after DRIVING began,
  and no stop was longer than 0.05 s. Those runs had no 3 s after the go, so
  the car now moves about 3 s later.

On stands, the wheel speed must show the motion, or the run ends after 30 s.

### Commands from a shell

```bash
ros2 run lhr_mission_manager mission_command go         # or emergency, or reset
ros2 run lhr_mission_manager mission_command select skidpad
```

| Command | It sends | It ends when |
| --- | --- | --- |
| `emergency` | Each 0.05 s, at once and in any state | The state is `EMERGENCY` |
| `go` | Each 0.4 s, only in `READY` | The state is `DRIVING`. In any other state, and in the READY hold, it fails at once |
| `reset` | Each 0.4 s, in `EMERGENCY` or `FINISHED`, or while `safety_node` holds a trip | None of them is true any more |
| `select <mission>` | Each 0.4 s, only in `OFF`: no mission first, then the mission | `/lhr/mission/selected` shows the mission. In any other state it fails at once |

It prints the state, and the exit code is 0 only when the command had its effect. It stops after
10 s (`--timeout`). In `OFF` the manager ignores an emergency, so there the tool
sends until the time is over and then fails. A reset also prints the status of `safety_node`. If
`no status` stands there, `safety_node` does not run or did not answer in 4 s.

The tool must not repeat a go until the READY hold is over, because the car would then start some
seconds after the command. It reads `/rosout`, and stops when the manager logs that it ignored the
go. Send a new go after the hold. On the Orin, the car started after 0 of 30 commands in the hold,
also 8 s later.

`ros2 topic pub --once` sends one message when it finds one subscriber, and that can be a
recorder or a viewer. On the Orin, with the simulator, a recorder and `foxglove_bridge` with a
viewer:

| Command | `ros2 topic pub --once` | `mission_command` |
| --- | --- | --- |
| Emergency | 44 of 50 had an effect | 50 of 50 |
| Go (after 6 s in `READY`) | 47 of 50 | 50 of 50 |
| Reset (with `-w 2`) | 48 of 50 | 50 of 50 |

More messages help, but they do not tell you if they arrived. 20 messages in 2 s had no effect in
2 of 152 tries, because two nodes can need more than 3 s to find each other.

The state changed 1.1 s to 4.3 s after the start of `mission_command` (median 1.2 s). So the
command does not replace the emergency stop buttons of the car.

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

### The shutdown circuit and the brake

The remote stop, a shutdown button and a fault of the car open the shutdown circuit
with no message to the stack. The brake then stops the car. If the circuit closes
again, for example because a phone gets its signal back, a mission that is still in
DRIVING would drive on with no go
([#649](https://github.com/LonghornRacingElectric/lhre/issues/649)). So with
`require_shutdown_circuit`, the manager reads what the car measures:

| Topic | `true` means | Orion can measure it with |
| --- | --- | --- |
| `/lhr/vehicle/shutdown_closed` | Each contact of the shutdown circuit is closed. The contact that the stack opens itself, for `hold_brake` and EMERGENCY, does not count | The sense lines of the circuit |
| `/lhr/vehicle/brake_applied` | The brakes hold the car | The front brake pressure, above a limit |

Both are `std_msgs/Bool`. `vehicle_interface` must send them at 20 Hz or more
([#429](https://github.com/LonghornRacingElectric/lhre/issues/429)). A message counts
for 0.25 s, the limit of the heartbeat.

| State | The circuit opens | No message of one of the two |
| --- | --- | --- |
| OFF | Stays in OFF | Stays in OFF |
| READY | EMERGENCY, until a reset | Back to OFF, because the car stands still |
| DRIVING | EMERGENCY, until a reset | EMERGENCY, until a reset (DT.3.2.2) |
| FINISHED | EMERGENCY, until a reset (DO.1.1.1) | No change |

An opening between two ticks counts too, also when the circuit is closed again at
the tick.

**The brake check.** The rules want a check of the brake before Ready, and then
always (DT.3.1.3). Each time that the circuit opens, or that the stack asks for the
brake, the brake must be on in less than 1 s. READY needs a brake that did this the
last time. So after each start of the node, the circuit must be open one time with
the brake on. On the car, this is the usual order: the stack starts, and the crew
closes the circuit after that. If the circuit was already closed, press a shutdown
button, wait 1 s, and close the circuit again.

In OFF, the log says what the manager waits for, for example
`Waiting for the shutdown circuit to close`.

What the manager does not know:

- **If the emergency brake is strong enough.** It only sees that the brake came on.
- **What put the brake on.** In READY, the brake may hold the car (DO.1.1.1), so the
  manager does not wait until it is off. When a second brake is already on, the check
  passes with an emergency brake that does nothing.
- **If the brake is off in DRIVING.** The car then stands still or drives slowly.

### Teleop

In the mission `teleop`, a person drives the car from the pits
([lhr_teleop](../lhr_teleop/README.md),
[#438](https://github.com/LonghornRacingElectric/lhre/issues/438)). It is not a mission of
the rules, and the rules do not allow it at a competition (DO.2.2). It is for our tests.

The states, the go, the heartbeat, the emergency and the reset are the same as in the
other missions. Three things are different:

- **READY needs the operator and not a path.** `teleop_bridge` sends `true` on
  `/lhr/teleop/ready` while good commands arrive and the pedal is released. When that stops
  for 0.5 s, READY ends, as for [an empty path](#no-path-in-ready).
- **There is no finish.** The run ends with an emergency or after 30 s of
  [standing still](#standstill-in-driving). Then a reset leads to OFF.
- **Slow driving counts as motion.** Any speed of 0.1 m/s or more starts the 30 s again. In the
  other missions, the limit is 0.5 m/s.

Without `teleop_bridge`, a car with this mission stays in OFF.

### Inspection

In the mission `inspection`, the car stands on supports with its wheels off. The
drivetrain turns slowly, and the steering moves in a slow sine wave (DO.1.3,
[#655](https://github.com/LonghornRacingElectric/lhre/issues/655)).
[`pure_pursuit`](../lhr_control/README.md#the-motion-of-the-inspection) sends that motion.

- **READY needs no path**, only the heartbeat. The go, the emergency and the reset are the
  same as in the other missions.
- **The mission is complete 24.8 s after the go.** The rules want FINISHED after 25 s to 30 s.
  They do not say if the 3 s of standstill after the go count. With this time, both ways to
  count are right: when the wheels stop at once, FINISHED comes 28.3 s after the go and 25.3 s
  after the first motion.
- **The stop must be quick.** If the free wheels need more than 1.2 s to go below 0.5 m/s,
  FINISHED can come later than 30 s after the go. Measure this on Orion.

**Put the car on its supports before the go.** The software cannot see if the wheels touch the
ground. A car on the ground drives about 21 m at 1 m/s, and it turns left and right. Stop it with
an emergency.

### Missions that do not drive

The rules list six missions (DO.1.2). Two of them never leave OFF here,
whatever go, path or heartbeat arrives. The node logs one line that says so.

- `manual`: a person drives the car, so the planner must not command motion.
- `ebs_test`: the run needs at least 40 km/h within 20 m and then a remote
  stop. No node plans that run yet
  ([#655](https://github.com/LonghornRacingElectric/lhre/issues/655)).

## Code layout

`mission_manager_cpp` is the node, named `mission_manager`. It is a C++ core
in a component shell
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)):

| Piece | Files |
|---|---|
| State machine, completion, heartbeat settle | `mission_core.hpp`, `src/mission_core.cpp` |
| Autocross lap | `autocross_lap.hpp`, `src/autocross_lap.cpp` |
| Cones at the start of the lap | `start_cones.hpp`, `src/start_cones.cpp` |
| Skidpad lap count | `skidpad_laps.hpp`, `src/skidpad_laps.cpp` |
| ROS | `mission_shell.hpp`, `src/mission_shell.cpp` |
| Binding | `src/binding.cpp` (`lhr_mission_manager_core`) |
| Commands from a shell | `lhr_mission_manager/mission_command.py` |

The shell feeds `MissionCore` each message and the nanoseconds of that clock,
publishes each tick's state, and logs the notes the core returns, so the
parity harness compares everything the node decides. Time becomes seconds in
two ways: the heartbeat in float seconds (`ns * 1e-9`), the READY hold and
the standstill limit as an integer-nanosecond duration divided by `1e9`.

The core builds with `-ffp-contract=off`, since GCC on aarch64 would
otherwise fuse a multiply and an add into one FMA, and the Jetson would then
round differently from the PCs.

### Parity

`lhr_mission_manager.parity:MissionAdapter` feeds the core every message the
node subscribes to and returns each tick: the state, completion, the plot
number, the log lines, the acceleration distance, the skidpad laps and, under
autocross, the driven distance and turn, plus the notes each odometry message
and cone map logs. Use it to show that a change to the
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
`auto_go: true` unless the run set `auto_go:=false`,
`require_safety_heartbeat: true` with `safety:=true`, and any
`ready_hold_sec` or `safety_settle_s` the run set. The skidpad layout is an
input only under `mission: skidpad` and the heartbeat only with
`require_safety_heartbeat`. `/lhr/mission/go`, `/lhr/mission/reset` and
`/lhr/mission/select`
aren't inputs: gated runs never publish them, and the harness refuses a bag
without an input topic. The unit tests cover them.
The [2026-12-05 writeup](../../../testing/2026-12-05-mission-cpp-port/README.md)
compared this core with the Python node that it replaced
([#379](https://github.com/LonghornRacingElectric/lhre/issues/379)), over
every gate and fault-matrix bag: identical decisions on all of them, and 10
to 11x less CPU per input on jet-sone. Both cores ended autocross on the
scorer's lap then, so an autocross recording from before #607 completes at a
different tick.

### Timing

```bash
ros2 run lhr_cpp timing core --adapter lhr_mission_manager.parity:MissionAdapter \
  --sim-time --params mission_params.yaml --bag <run>/bag --report before-core.json
ros2 run lhr_cpp timing node --node lhr_mission_manager/mission_manager_cpp --bag <run>/bag \
  --input /lhr/vehicle/odom --input /lhr/track/centerline --input /lhr/mission/emergency \
  --input /lhr/safety/heartbeat \
  --output /lhr/mission/status --report before-node.json -- \
  -p auto_go:=true -p require_safety_heartbeat:=true
```

The [timing harness](../lhr_cpp/README.md#timing-harness) measures the core
and the node on the same recordings as parity, on jet-sone at stock clocks.
After a change, run both again with `--baseline` and the earlier report.

## Tests

```bash
colcon test --packages-select lhr_mission_manager lhr_gazebo lhr_demo
colcon test-result --verbose
```

- `test_state_machine.py`, `test_mission_complete.py`, `test_safety_settle.py`,
  `test_drive_guards.py` and `test_skidpad_completion.py` are the cases. They
  drive `MissionCore` directly through the binding.
- `test_drive_guards.py` and the gtest `test_drive_guards` cover the lost
  heartbeat, the standstill and the missions that do not drive. The gtest also
  has the path that goes away in READY. The heartbeat
  cases are a gap at the limit and 1 ns over it, a gap between two ticks, a go
  or an emergency on the same tick, a reset, a clock that goes back, and no
  change without the parameter. The standstill cases are 30 s and 1 ns less,
  a path that comes back later, repeated short stops, the speed limit,
  silent odometry, a NaN speed, and a finish or an emergency on the same tick.
- The gtest `test_shutdown_circuit` covers
  [the shutdown circuit and the brake](#the-shutdown-circuit-and-the-brake) in each
  state: an open circuit, a silent car, an opening between two ticks, and a brake
  that is late, does not come on or never holds the finished car.
- The gtests `test_mission_core` and `test_skidpad_laps` have the same cases
  in C++, edges included, so they also run under ASan, UBSan and TSan
  (`scripts/sanitize.sh`). The group `Selection` of `test_mission_core` covers
  [the selection and the next run](#select-a-mission-and-run-again): each state,
  a position that repeats, unknown names, the 1 s on both sides, a reset and an
  emergency on the same tick in FINISHED, old commands, and each part of a run that
  a reset clears. Some cases are only here: a restart after an
  emergency, an emergency in the same tick as a go or a finish, a false
  message after a true one, a new path during the hold in READY, a second
  layout, a crossing after a trip, and the lane, heading and turn limits at
  the timing line.
- The gtest `test_autocross_lap` has one case for each condition of the
  [autocross finish](#autocross): lanes near the start in both directions, a
  drifted pose, a gap and a jump in the odometry, a start off the course, a
  car that stands on the line and a lap driven backwards. It also has a case
  for each limit of the [cones at the start](#the-cones-at-the-start): a
  missing and a false cone, an even row, a second line on the course and a map
  that comes late.
- The gtest `test_start_cones` checks the match alone: the place and the
  heading, noise, too few cones, and each limit on both sides.
- `test_autocross_courses.py` drives every course that the sim can generate,
  both ways and from many start places, with and without a gyro bias.
- The gtest `test_mission_shell` checks the shell: the eight parameters by
  name, type and default and no others, overrides, the timer period, the
  refused rates, mission names and finish distances, which topics each mission
  subscribes to and that they are reliable, message decoding, the warning for
  bad odometry, and handlers through to a tick. Steps of the system clock must
  not change the heartbeat gap, a hold, the wait after a selection or the standstill
  limit. It also runs
  the node on its topics, with intra-process messages and sim time. The runs
  are an autocross lap with the safety heartbeat, the go, emergency and reset
  topics, the 75.30 m acceleration finish with roll and pitch in the odometry,
  and four skidpad laps on a layout that the planner latched before the node
  started. At each tick, the node must publish the expected status, completion
  and plot number once.
- `test_mission_command.py` runs `mission_command` while three other nodes listen. The mission
  manager starts only after they have the emergency. It also checks a go outside `READY` and in
  the READY hold, a missing manager and a reset that `safety_node` missed.
- `test_mission_docs.py` checks that no page under `autonomy/` documents `ros2 topic pub` for these
  topics, and that the pages use only commands that the tool has. CI's `Docs` job also runs it.
- `test_executable.py` runs the installed `mission_manager_cpp` with a refused
  rate. It fails if the executable does not find the node in its library,
  which the build does not check.
- `test_parity.py` writes sim-time bags (an acceleration run, a trip, runs
  where only the heartbeat stops, a skidpad run, a skidpad run with NaN and
  infinite odometry, and autocross runs with and without a cone map), replays
  them and compares them with
  `parity_golden.json`
  ([golden files](../lhr_cpp/README.md#golden-files)). The Python core wrote its
  first version. The C++ core wrote it again when the brake request came
  ([#650](https://github.com/LonghornRacingElectric/lhre/issues/650)). The test
  also checks that a drifted core fails.

`lhr_gazebo`'s `test_mission_launch.py` checks the executable and the node
name in both perception branches, and that overrides reach the node typed;
`lhr_demo`'s
`test_launch_param_types.py` does the same for `mvs_demo.launch.py`.
