# Fault injection tools

Proves in Gazebo that each `lhr_safety` check catches its fault mid-drive and
stops the car, and measures how fast
([#117](https://github.com/LonghornRacingElectric/lhre/issues/117)). Each
stop is scored against the PDR formula d = v(T + 0.2 s) + v²/2a, with T the
check's trip-time limit (not the measured trip time) and a the spring brake's
6 m/s² floor, as the
[Sim v2 pass criteria](../../../docs/plans/sim-v2-pass-criteria.md#fault-matrix)
define it. Clean laps count false trips. Every run launches with the gate stack in
[`stack.args`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/tools/gate/stack.args), the same file the
[gate runner](../gate/README.md) reads
([#237](https://github.com/LonghornRacingElectric/lhre/issues/237)), so the
fault matrix runs the FMU plant, the Mid-360 caster, camera fusion and the
FMU's noisy IMU and wheel speeds
([sensor noise](../gate/README.md#sensor-noise)) like the gate, white noise
without the startup bias. Its runs keep the standalone `imu_seed:=1`, so they
share one noise seed. Matrices from before #237 ran the Gazebo GPU LiDAR without cameras, and
matrices from before the FMU joined the stack ran the Gazebo plant, so their
numbers are not directly comparable.

## Files

| File | What it does |
|---|---|
| `run_faults.sh` | Runs the matrix: every case at every speed, `REPEATS` times, plus clean `rules_autocross` laps. One headless launch per run, recorded to a bag and ended in sim time by the gate's `watch_run.py` |
| `analyze_run.py` | Scores one bag and writes its row to `results.csv`, replacing an earlier run with the same id |
| `summarize.py` | Turns `results.csv` into the markdown table for the campaign README |

Between two runs, `run_faults.sh` deletes the
[shared memory](../gate/README.md#the-sim-v2-gate) of the killed nodes.

The faults themselves come from `lhr_gazebo`'s `fault_injector`
(`fault:=<kind>` on the Gazebo launch); see
[lhr_gazebo's README](../../../ros2/src/lhr_gazebo/README.md#fault-injection).

| Case | Fault | Should trip |
|---|---|---|
| `ekf_kill` | Kill `ekf_node` | `ODOM_STALE` |
| `controller_kill` | Kill `pure_pursuit` | `CMD_STALE` |
| `controller_pause` | Freeze `pure_pursuit` for 3 s | `CMD_STALE` |
| `odom_nan` | NaN in the estimated pose from then on | `EKF_DIVERGED` |
| `odom_spike` | One estimated-odometry sample at 410 m/s | `EKF_DIVERGED` |
| `lidar_drop` | Stop forwarding the point cloud | `LIDAR_STALE` |
| `lidar_blind` | Forward each cloud with all points at the origin, as a covered window gives ([#614](https://github.com/LonghornRacingElectric/lhre/issues/614)) | `LIDAR_BLIND` |
| `lidar_old` | Forward each cloud with a stamp 2 s in the past | `LIDAR_STALE` |
| `cmd_nan` | NaN steering in every command | `CMD_INVALID` |
| `steer_freeze` | The actuators keep the steering angle from the fault on; `safety_node` still sees the real command, and the measured angle stops following it | `STEER_TRACKING` |
| `imu_drop` | Stop forwarding the IMU; the EKF keeps publishing fresh odometry ([#126](https://github.com/LonghornRacingElectric/lhre/issues/126)) | `IMU_STALE` |
| `wheel_drop` | Stop forwarding the wheel speeds, likewise | `WHEEL_STALE` |
| `mission_kill` | Kill `mission_manager` | `MISSION_STALE` |
| `planner_kill` | Kill `track_builder` | `PATH_STALE` |
| `geofence` | No injection: the fence shrinks to `FENCE` m (20) | `GEOFENCE` |
| `phone_stop` | A person presses STOP on the [phone e-stop](../../../ros2/src/lhr_gazebo/README.md#phone-e-stop) | `PHONE_ESTOP` |
| `phone_lost` | The phone goes silent, as after a crash of the app | `PHONE_ESTOP` |
| `remote_stop` | The relay of the remote stop opens the shutdown circuit for 1 s, and no node of the stack sends an emergency ([#649](https://github.com/LonghornRacingElectric/lhre/issues/649)) | `SHUTDOWN_OPEN` |
| `clean` | None, on `CLEAN_TRACK` seeds, `rules_autocross` by default (a seed with no committed world gets one generated into `$OUT/worlds`) | Nothing |

In the two phone cases, `phone_go.py` of the gate plays the phone and gives the go, as in the
[lap that the phone starts](../gate/README.md#the-lap-that-the-phone-starts). `PHONE_ESTOP` is
not a check of `safety_node`. The checker of the phone sends the emergency and stops the
heartbeat, and `safety_node` does not latch. So the scorer counts the first
`/lhr/mission/emergency` in `DRIVING`, unless `safety_node` latched in the same moment. The deadline
is 0.2 s after a STOP, and the age limit of the link plus 0.2 s after the phone goes silent. The
age limit is 1 s of real time. That is less sim time in a slow simulation, so do not use the
latency or the stop distance of `phone_lost` to pick the limit for the car
([#200](https://github.com/LonghornRacingElectric/lhre/issues/200)).

`SHUTDOWN_OPEN` is not a check of `safety_node` either. The plant's brake stops the car at once,
also when the stack does not know why. So the scorer counts the `EMERGENCY` of `mission_manager`,
which [reads the circuit](../../../ros2/src/lhr_mission_manager/README.md#the-shutdown-circuit-and-the-brake),
unless `safety_node` latched before it. The deadline is 0.2 s. After 1 s the relay closes again,
and the state must stay `EMERGENCY`.

After `mission_kill` no `EMERGENCY` comes, because the node that would go
there is dead. The stop comes from the plant's stand-in for the car's
hardware loop
([#290](https://github.com/LonghornRacingElectric/lhre/issues/290)). On
`plant:=fmu` the spring brake fires on the `MISSION_STALE` latch
(`safety_latch` on `/lhr/sim/ebs`), since the last mission status persists. On `plant:=gazebo`,
`joint_cmd_adapter` ramps the wheels down once the heartbeat has stopped for
`adapter_heartbeat_timeout_s` (0.25 s) after the trip
([heartbeat stop](../../../ros2/src/lhr_gazebo/README.md#heartbeat-stop)).
The run goes on to `RUN_S` like the others. It is scored against
`safety_mission_timeout_s` plus 0.2 s, like the other stale streams.

## Running

From `autonomy/ros2`, after `./scripts/build.sh`, on Ubuntu or in the Docker
container:

```bash
../testing/tools/fault_injection/run_faults.sh
```

It prints the same progress lines as the
[gate runner](../gate/README.md#running). Here, `exit 1` means that a run had no
world, or that its bag could not be analyzed.

The fault runner uses the same ROS domain reservations and Gazebo isolation
as the gate runner. See [concurrent runs](../gate/README.md#concurrent-runs)
for overrides and namespace requirements.
If you set `ROS_DOMAIN_ID`, the next row can reuse that domain after the
previous row finishes. If a run stops early, wait for its remaining processes
to exit before you reuse its domain.

With no variables set this is the Sim v2 fault matrix: 20 cases at 3, 5
and 8 m/s and 3 corner cases at 3 and 5 m/s, twice each on the oval, plus clean laps on `rules_autocross` seeds 1
to 5, 137 runs on the stack in `stack.args`, `plant:=fmu` included. A test
pins that plan (`test_default_fault_plan_is_the_sim_v2_matrix` in
`lhr_gazebo`), and `test_gate_stack_is_the_sim_v2_stack` pins the stack.
Every run loads Orion's FMU, so it needs the artifact, BobSim at its pin and
fmpy, as the gate's [what a gated run needs](../gate/README.md#what-a-gated-run-needs)
lists.

Environment variables pick the matrix: `CASES` (empty for none), `SPEEDS` (`v_max` values,
default `3 5 8`), `REPEATS` (2), `TRACK` (for the fault cases, `oval`),
`CLEAN_TRACK` (for the clean laps, `rules_autocross`; `autocross` gives the
MVP seeds), `CLEAN_SEEDS` (`1 2 3 4 5`, empty for none; with `CASES` empty too there is
nothing to run and the runner refuses), `AFTER` (fault seconds after
`DRIVING`, 28), `AT_SPEED` (0.92: the fault also waits for this share of
`v_max`; 0 to 1, 0 fires on time alone, anything else stops the runner), `RUN_S` (63),
`CLEAN_S` (180, the gate's cap on the same courses at the same `v_max`), `HANG_S` (60), `OUT` and
`EXTRA` (more launch arguments; the gate stack and each case's own arguments
follow it and take precedence). Any `EXTRA` makes the campaign diagnostic:
the criteria give no run its own settings, so every row records it in
`overrides` and none can pass. `AFTER`, `RUN_S` and `CLEAN_S` are sim
seconds, so a machine that runs below real time gets the same runs, only
later ([#227](https://github.com/LonghornRacingElectric/lhre/issues/227)).
`HANG_S` is the one wall-time setting: a run whose `/clock` stands still that
long ends as `hung` (the gate's
[`watch_run.py`](../gate/README.md#sim-time-not-wall-time) does this for
both tools, and writes `bags/<id>.end.txt`). `RECORD_TOPICS` adds topics to
every bag, each once, as the [gate runner](../gate/README.md#running) does;
it changes no run, so the campaign still counts. The full matrix is 137 runs. The
59 it had on 11/1 took 71 minutes in the Mac container. A quick check:

```bash
CASES="ekf_kill steer_freeze" SPEEDS=5 REPEATS=1 CLEAN_SEEDS= \
    ../testing/tools/fault_injection/run_faults.sh
```

On a CPU-rendered machine (the Mac container) Gazebo still drops LiDAR
frames, with gaps up to about 0.7 s even with the cameras off (#160), so
add `EXTRA="safety_lidar_timeout_s:=1.5"` or every run trips `LIDAR_STALE`
first. That campaign is a diagnostic: its summary says so and its verdict is
FAIL, since Sim v2 keeps the 0.3 s timeout with no exception.

## What each tier tests

The car stands still for the
[first 3 s of `DRIVING`](../../../ros2/src/lhr_control/README.md#the-first-3-s-of-driving),
and `AFTER` includes them. So `AFTER` is 28 s and `RUN_S` is 63 s. Campaigns
from before this rule used 25 s and 60 s. The car drives for 25 s before the
fault in both. With `AFTER=25` and the hold, the 8 m/s fault came at 7.37 m/s,
while the car was still speeding up. That row needs 7.5 m/s.

A fault fires `AFTER` sim seconds into `DRIVING` and once the car is doing
`AT_SPEED` times its tier's `v_max`, read from the plant's own odometry
(`fault_min_speed_mps` on the Gazebo launch). A time alone does not test a
speed: the oval is an ellipse whose tight ends (9 m radius) cap the car near
5.2 m/s at the default `a_lat_max` of 3.0, and on 11/1 every 8 m/s run hit
25 s in a tight end, at 5.3 m/s
([#207](https://github.com/LonghornRacingElectric/lhre/issues/207)). The flat
sides (42 m radius) let it reach 8 m/s for about 71 m of each 128 m lap, so
the 8 m/s tier now faults there, at most one lap after `AFTER`.

| Tier | What it tests |
|---|---|
| 3 and 5 m/s | The whole oval is at `v_max`, so the fault fires at `AFTER` |
| 8 m/s | The fault waits for the flat side, up to one lap (about 24 s) after `AFTER`, still inside `RUN_S` |
| `*_corner` (3 and 5 m/s) | The fault also waits for a tight end of the oval, at most one lap after `AFTER` |
| `geofence` (every tier) | Not an injection: the car trips where it crosses the `FENCE` radius, at whatever speed it has there (6.3 m/s on the 8 m/s tier on 11/1) |

A `*_corner` case is the same fault, started in a turn of 0.1 1/m or more
(`fault_min_curvature` on the Gazebo launch). The other cases start where the
car is after `AFTER`: at 0.02 to 0.06 1/m in the campaigns up to 12/24. The planner, the detector and the
fusion node have a corner case. After one of these faults, the controller
follows the last path, and only a corner shows if that path is good enough for
the stop ([#619](https://github.com/LonghornRacingElectric/lhre/issues/619)).
There is no corner case above 5 m/s: the car cannot go faster in the corner, so
the plan leaves that tier out.

`AT_SPEED` sits a little above that 90% line so a fired fault always counts
as `at_speed`, with margin below the speed the car actually settles at. The
proportional pedal and a little steer on the straights hold the FMU car about
4% under `v_max` (2.84 to 2.88 m/s on the 3 m/s tier, 11/30); the old 0.95
left about 1% and missed `controller_pause_v3_r2` in the 11/30 final campaign
at 2.84 m/s.

`results.csv` marks each injected run `at_speed` (`v_at_fault` at least 90% of
`v_max`, missed faults included), the summary table gives the median speed at
the fault, and the summary names every injected run below that, so a tier that
did not run at its speed cannot pass for one that did. `geofence` is left
blank: where it trips is set by the fence, not the tier.

Fault trials launch with `keep_lapping:=true` and `enable_metrics:=false`.
A finished lap ends the mission
([lhr_mission_manager](../../../ros2/src/lhr_mission_manager/README.md#autocross)),
and `safety_node` only arms in `READY` and `DRIVING`. So a fault after the
first lap would score `missed`. An 8 m/s oval lap takes about 24 s, under
`AFTER`, and the 8 m/s tier can wait up to another lap for its speed. Fault
trials run to `RUN_S`. `test_gate_runner.py` in `lhr_gazebo` checks both
arguments.

Clean trials launch with metrics on and record `/lhr/metrics/lap_complete`,
so each one is a single lap: the mission ends its own lap and reaches
`FINISHED` after the stop, safety disarms, and `watch_run.py --settle 2` ends
the run two sim seconds later, or at `CLEAN_S` if that comes first. When
metrics invalidates the lap (a cone hit or the car off course), the mission
does not know it and drives on. `watch_run.py` then ends the run two sim seconds after metrics' outcome,
with `reason=metrics` in `bags/<id>.end.txt`
([how a run ends](../gate/README.md#how-a-run-ends)). The row is
`incomplete_lap`. Before #315 clean
trials kept metrics off and drove for all of `CLEAN_S`, several MVP laps, which
gave false trips more time to show but never proved a lap completed. A clean
row now needs both: one completed lap and no trip.

Every run also records the planner's cone input, the centerline and the FMU
pose lag, like the [gate runner](../gate/README.md), so a stall in the
perception chain shows in the bag. It records the moving car the same way
too (`/lhr/vehicle/scene`, `/lhr/vehicle/joint_states`, `/tf`, with the
scene's QoS pinned), so a trip replays in Foxglove as the car doing it.

Output goes to `~/lhr-test-data/<date>-fault-injection/`: `bags/` (one bag
plus launch arguments, launch log and recorder log per run), `worlds/` (generated seeds),
`expected.txt` (planned run IDs), `results.csv`, and `summary.md`. Bags
never go in git; the campaign folder under `autonomy/testing/` gets
`results.csv`, the summary and the chosen figures, and the bags go to
SharePoint ([testing/README.md](../../README.md)).

## Reading the results

- `result`: what the run shows.
  - `caught`: the expected check tripped after the fault.
  - `wrong_check`: a different check tripped first. That's a finding, not
    noise.
  - `missed`: the fault ran and nothing tripped.
  - `early_trip`: something tripped before the fault, which is a false trip.
    The geofence case is the exception: the fence trips on the estimate,
    which can cross before the truth does, so an early `GEOFENCE` counts and
    its latency is negative.
  - `clean`: the recorded lap completed and the mission reached `FINISHED`
    with no safety trip. `false_trip` means safety tripped during a clean
    trial. `incomplete_lap` means it drove without a trip but did not prove a
    completed lap: a cone hit or off-course run (metrics end the lap
    invalid), a lap slower than `CLEAN_S`, or no safety status in the bag.
    That is a failure to fix, like a false trip, not a run to repeat until it
    passes; `bags/<id>.metrics.csv` gives the lap's `outcome` and
    `lap_invalid_reason`. The summary counts it with the clean laps.
  - `no_drive` (never reached `DRIVING`, or covered under 10 m before the
    fault), `no_fault` (the fault never started), `hung` (the sim
    clock stopped) and `error` (the bag did not read): the run itself went
    wrong. These are listed under the
    summary table, not counted in it. Rerun them, but first check a
    `no_fault` run's launch log: if `fault_injector` logged that the fault
    waits for a speed or a turn, the car never reached the gate on that track, and
    only a track or `AT_SPEED` the tier can reach fixes it, not a longer
    `RUN_S`.
- `tripped`: the check that latched. Under its table the summary names the
  check behind every `wrong_check` and `early_trip`. `CLOCK_STEP` has
  no case: with simulated time `/clock` is the only clock, so
  `safety_node` cannot see a step in a simulation. Its tests step the clocks
  ([lhr_safety](../../../ros2/src/lhr_safety/README.md#a-step-of-the-system-clock)).
  Clouds of one packet and a missing geofence have no case: the unit tests of
  `lhr_safety` make them.
- `at_speed`: `v_at_fault` was at least 90% of `v_max`, so the run tested
  its tier (blank when either is unknown, and for `geofence`).
- `trip_latency_s`: fault to latched trip, in sim time. Every time in the
  row is sim seconds from header stamps or the recorded `/clock`, never
  wall seconds ([how](../gate/README.md#sim-time-not-wall-time)).
- `visible_after_s` and `latency_from_visible_s` (`steer_freeze` only): a
  frozen actuator is invisible until the command moves
  `steer_angle_tol_rad` off the frozen angle, so these split the latency at
  that moment. A trip before the freeze shows scores 0, and a freeze that
  never shows reads `never` with 0. The `STEER_TRACKING` budget in the Sim
  v2 pass criteria applies to `latency_from_visible_s`
  ([#208](https://github.com/LonghornRacingElectric/lhre/issues/208)); the
  summary prints both. A freeze that never becomes visible fails acceptance.
- `trip_limit_s` and `within_trip_limit`: compare detection against the
  deadline for the expected check. Stale-stream deadlines (`MISSION_STALE`
  included) use the timeout actually passed to launch plus 0.2 s. The last
  duplicate argument wins, as in ROS launch. Steering uses latency from
  visibility.
- `stop_dist_m` and `stop_time_s`: path length and time to standstill, from
  ground truth, counted from the fault. For `steer_freeze` they count from
  when the freeze becomes visible, or from the trip if that came first,
  since the criteria start its T there; a freeze that never shows keeps the
  fault as the start. On `plant:=fmu` stops come from the modeled brakes
  ([#199](https://github.com/LonghornRacingElectric/lhre/issues/199), [brakes](../../../ros2/src/lhr_sim_fmu/README.md#brakes)):
  regen-capped service braking and the spring-brake EBS. On `plant:=gazebo` the wheels ramp down at the spring brake's 6 m/s² with no reaction time, or stop at once on the adapter's command timeout, so stops there are optimistic.
  The bag records `/lhr/sim/ebs`, so it shows when the spring brake fired
  and why (`safety_latch`, `mission_emergency` or `heartbeat_lost`).
- `pdr_dist_m` and `within_pdr`: the allowed stop, with T the trip-time
  limit and v the speed where `stop_dist_m` starts, and whether the stop fit
  it with the car staying stopped (`max_v_after_stop` at most 0.5 m/s). A
  run that never stops is false.
- `mission_stops` and `commands_stop`: whether the stack itself reacted
  ([#619](https://github.com/LonghornRacingElectric/lhre/issues/619)). The
  simulator brakes on the trip alone, so a good stop does not show this.
  `mission_stops`: `mission_manager` goes to `EMERGENCY` at most 0.3 s after
  the trip (`emergency_latency_s`) and stays there. It is `n/a` after
  `mission_kill`. `commands_stop`: the last speed command that is not 0 comes
  at most 0.3 s after the trip (`last_drive_cmd_s`), and at least one command
  with speed 0 follows. After `controller_kill`, no command is correct.
- `off_course` and `cones_hit`: the car from the fault to the end of the
  bag, against the course and the cones of the world. The car is the body box
  and the box of the wheels, as in the metrics of a lap
  ([lhr_metrics](../../../ros2/src/lhr_metrics/README.md)). The scorer reads
  `/lhr/vehicle/odom_truth`. `off_course` is
  `True` when a part of the car crosses the cone line. `cones_hit` counts the
  cones that it touches. Both are empty when the world is not on the computer
  that scores the run, and such a run cannot pass. `steer_freeze` can pass off
  the course, because nothing can steer that car.
- `drove_m`: distance covered in `DRIVING` before the fault or trip.
- `clock_pause_s` and `clock_ran`: the longest real time between two `/clock`
  messages after the go, and whether it is below 1 s. A longer pause hides the
  same delay in each latency of the row, so the run fails
  ([why](../gate/README.md#sim-time-not-wall-time)). The summary lists these
  runs. Both are empty when the bag has no `/clock`.
- `overrides`: settings outside the gate stack and launch defaults, which
  the criteria do not allow: the runner's `EXTRA`, then any safety timer
  (every `SafetyConfig` field ending in `_s`) launched at another value,
  stricter ones included. Empty for an acceptance run.
- `passed`: a completed clean lap or a fault caught by the expected check,
  within both the trip-time and stopping budgets, with a reaction of the
  stack, on the course and with no cone hit, at the tested tier's speed, with
  a clock that ran and no `overrides`. The 8 m/s injected tier must reach at least
  7.5 m/s. Geofence retains its crossing-based speed exception.

The runner exits nonzero when any planned row is missing, duplicated, or
fails acceptance. Use a fresh output directory for a changed matrix. To
rebuild the acceptance verdict from new results, run
`python3 summarize.py results.csv --expected expected.txt`. Omitting the
plan still renders historical CSVs as descriptive reports. Old recordings
without lap completion cannot establish clean-lap acceptance.
A summary whose rows have `overrides` lists them under "Diagnostic, not
acceptance" and its verdict is FAIL, even from rows edited to say passed.
To re-score a recording, pass its recorded `<id>.args.txt` to
`analyze_run.py --launch-args`, and the campaign's `EXTRA` to `--extra`.
With no argument file, the analyzer uses launch defaults.

Every run uses the Gazebo/FMU coupling from `stack.args`. See [FMU motion](../../../ros2/src/lhr_gazebo/README.md#fmu-motion)
for sensor limitations and pose lag. `EXTRA="plant:=gazebo"` alone still
runs the FMU, since the stack follows `EXTRA`. The gate README gives the
[Gazebo-plant diagnostic](../gate/README.md#what-a-gated-run-needs), a copy
of the stack without its plant line plus `EXTRA="plant:=gazebo"`; its
summary lists `plant:=gazebo` under "Diagnostic, not acceptance". Keep
measured steering required. In FMU mode the plant supplies the applied angle
after each accepted step. Command-loss stopping distances use the FMU command
timeout and proportional braking.

## Rules-compliant courses

Clean laps run on `rules_autocross` by default, the Sim v2 courses;
`CLEAN_TRACK=autocross` gives the MVP seeds. `TRACK=rules_autocross` runs
the fault cases there too, which is not the Sim v2 matrix: the oval is what
lets each tier reach its speed. Missing worlds are generated with the shared
generator into `$OUT/worlds`; the analyzer records the selected style. For
example:

```bash
TRACK=rules_autocross CASES=lidar_drop SPEEDS=5 \
  REPEATS=1 CLEAN_SEEDS=1 OUT="$HOME/lhr-test-data/rules-faults" \
  ../testing/tools/fault_injection/run_faults.sh
```

Use a separate output directory when changing styles, since fault/clean run
IDs retain their existing format. The courses are longer than MVP autocross
(about 270 to 490 m on seeds 1 to 5), so `CLEAN_S` defaults to the gate's
180 s cap for them; raise it for a lap that needs longer. Their geometry
checks do not guarantee the controller can complete them. See
[the course contract](../../../ros2/src/lhr_trackgen/README.md#rules-compliant-autocross).
