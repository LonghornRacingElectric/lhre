# Gate tools

Runs the 10/28 Software MVP gate
([#109](https://github.com/LonghornRacingElectric/lhre/issues/109)) in Gazebo
and scores every run against the
[pass criteria](../../../docs/plans/mvp-pass-criteria.md), so the gate is a
table of passes and failures rather than a judgment call. Every gated run
launches with the gate stack in [`stack.args`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/tools/gate/stack.args),
which the [fault tools](../fault_injection/README.md) share
([#237](https://github.com/LonghornRacingElectric/lhre/issues/237)).
Its default is the MVP matrix with course-derived reference-lap scoring on
the FMU plant, and it scores every run's [FMU pose lag](#fmu-pose-lag).
[The Sim v2 gate](#the-sim-v2-gate) gives the two campaigns that make up the
35 runs of the [Sim v2 criteria](../../../docs/plans/sim-v2-pass-criteria.md)
and how to split them across machines.

## Files

| File | What it does |
|---|---|
| `run_gate.sh` | Runs the matrix: autocross seeds 1 to 5 three times each, acceleration three times, skidpad three times and one [lap that the phone starts](#the-lap-that-the-phone-starts), on the gate stack. One headless launch per run, recorded to a bag |
| `stack.args` | The gate stack: the launch arguments every gated run of this runner and `run_faults.sh` adds, one per line |
| `stack.sh` | Reads `stack.args` for both runners, and refuses a line that is not one `name:=value` argument. Its `checked_plan` makes both runners read their whole run plan before starting and refuse to run if planning fails part way, writes anything to stderr (an unset name inside a `$(...)` only kills that subshell) or plans nothing, so a stale variable after a merge cannot quietly drop runs from a campaign that still scores PASS |
| `score_gate.py` | Reads every run folder and writes `results.csv` (one row per run) and `summary.md` (the pass/fail table). Rerunnable, it only reads |
| `phone_go.py` | Plays the phone e-stop in the [lap that the phone starts](#the-lap-that-the-phone-starts) and in two cases of the [fault matrix](../fault_injection/README.md) |
| `watch_run.py` | Ends each run in sim time and writes how it ended to `end.txt`. The fault tools use it too |

The gate stack is `plant:=fmu perception:=lidar estimator:=ekf safety:=true
lidar_source:=mid360 enable_stereo_camera:=true enable_camera_lidar_fusion:=true
imu_noise:=true imu_startup_bias:=false wheel_speed_noise_std:=0.05`:
Orion's BobLib FMU drives the car and Gazebo renders its sensors, so every
gated run needs the [FMU artifact and its inputs](#what-a-gated-run-needs).
Change it in `stack.args` and both runners follow, so the gate and the fault
matrix cannot drift apart.
Standalone Gazebo launch defaults stay light. Fusion supplies
`/lhr/perception/cones_classified` to the planner and enables LiDAR side
inference for camera fallback. Optional baselines are the one run that opts
out: they name `perception:=sim estimator:=truth safety:=true
lidar_source:=gazebo`, with stereo and fusion explicitly disabled, for
comparison only. They name no plant, so they run the Gazebo launch default.
`test_gate_runner.py` in `lhr_gazebo` fails if any other
planned run of either runner leaves out part of the stack. Lap time is
scored against a [reference lap](#the-reference-lap) computed from the course.
The EKF's IMU and wheel speeds come from the FMU with white noise, and for
now without the IMU's startup bias; see [sensor noise](#sensor-noise) and the
[Sim v2 criteria](../../../docs/plans/sim-v2-pass-criteria.md).
A run ends `SETTLE_S` sim seconds after the mission reaches `FINISHED` or
`EMERGENCY`, so the bag holds the stop, or at `RUN_S` sim seconds. A run
whose lap metrics invalidates ends `SETTLE_S` sim seconds after that
([how a run ends](#how-a-run-ends)).
The gate's bags also hold `/lhr/perception/cones_fused` (for the `camera`
check, about 26 MB in a 60 s autocross), `/lhr/track/centerline/cone_map` (the
cone map that `PERCEPTION_STALE` judges) and `/lhr/mission/hold_brake`.
Besides what scoring reads, both runners record the planner's input and
output (`/lhr/sensor/cones_detected`, `/lhr/perception/cones_classified`,
`/lhr/track/centerline`) and the FMU plant's `/lhr/sim/fmu_pose_lag`, so a
run that stops on a stale cone map can be traced from its own bag. Sim v2's
`odom_nan_v8_r2` could not be: its planner input froze and nothing recorded it.
They also record the moving car ([#454](https://github.com/LonghornRacingElectric/lhre/issues/454)):
`/lhr/vehicle/scene`, `/lhr/vehicle/joint_states` and `/tf`, which carries
each CAD part's frame and the car's pose. Every bag then opens in the
[master layout](../../../ros2/foxglove/README.md#the-moving-car) as Orion
rolling, pitching, steering and spinning its wheels, its suspension links
following the springs, with no stack or checkout. That costs about 3.4 MB
of meshes plus 220 kB per sim second (37 part frames at 50 Hz), 21 MB for
an 80 s autocross. The scene is sent once at startup, so both runners
pass lhr_vehicle's `config/record_qos.yaml` to `ros2 bag record`, which
then asks for it as transient local instead of inferring the QoS from
whoever publishes; the [moving parts](../../../ros2/src/lhr_vehicle_viz/README.md#moving-parts-in-foxglove)
section says when inferring loses it. A missing file stops the runner
before any run.
Skidpad is in the matrix because `lhr_gazebo/worlds/skidpad_seed1.sdf` is
in the tree ([#114](https://github.com/LonghornRacingElectric/lhre/issues/114));
a checkout without it writes skidpad to `waived.txt`, and the summary names
it as waived instead of failing three missing runs. That waiver does not
satisfy #206 or Sim v2, which both require skidpad. Skidpad scores like
acceleration: `track_style:=skidpad` runs the
[skidpad planner](../../../ros2/src/lhr_track_builder/README.md#skidpad-planning),
the [mission manager](../../../ros2/src/lhr_mission_manager/README.md#skidpad)
counts 2 right then 2 left laps and publishes `/lhr/mission/complete` on the
crossing that ends the fourth (the finish line, so the 25 m stop distance is
measured from there), and metrics reports `mission_finished` on the
[figure eight](../../../ros2/src/lhr_metrics/README.md#skidpad): its own
off-course area, cone contacts and cross-track error to the lane centerlines,
and its own count of the laps on truth, which has to read 2 right then
2 left or the run is `invalid_completion`.

## Running

From `autonomy/ros2`, after `./scripts/build.sh`, on Ubuntu or in the Docker
container:

```bash
../testing/tools/gate/run_gate.sh
```

The runner prints `=== [3/35] skidpad_r1` when a run starts, and the same line
with `exit 0` when it ends. [`lhre`](../../../../docs/skills/run-on-team-machines/SKILL.md)
shows these lines as the progress of the job. `exit 0` means that the run
finished, not that it passed.

Environment variables pick the matrix: `SEEDS` (`1 2 3 4 5`), `REPEATS` (3),
`ACCEL_REPEATS` and `SKIDPAD_REPEATS` (3 each, empty or 0 for none),
`PHONE_REPEATS` (1, empty or 0 for none; it drives the first of `SEEDS`),
`BASELINE` (0; 1 adds one truth-stack run per seed, for comparison only),
`RUN_S` (180 sim seconds), `SETTLE_S` (5 sim seconds), `HANG_S` (60 wall
seconds), `OUT` and `EXTRA` (more launch arguments, split on whitespace).
`RECORD_TOPICS` (empty) adds topics to every bag, each once: a C++ port
records its node's inputs this way so the
[parity harness](../../../ros2/src/lhr_cpp/README.md#parity-harness) can
replay them. It changes no run, so the campaign still counts, and it refuses
a name without its leading slash, which ros2 bag would skip without a word.
`IMU_SEED` (1) is the first Gazebo random seed. One sequence covers regular
autocross, extreme and imported courses, acceleration and skidpad in plan
order. Optional truth baselines do not consume draws, and track `seed` stays
fixed across repeats. Because the sequence follows plan order, setting
`EXTREMES` or `REAL_TRACKS` also shifts the seeds of acceleration and skidpad,
and campaigns recorded with `REAL_TRACKS` before seeds reached imported
runs cannot be reproduced seed for seed. The runner
rejects invalid seeds or a plan exhausting the unsigned 32-bit seed range.
Use the same matrix and `IMU_SEED` for a matched clean/noisy comparison,
and change `IMU_SEED` to sample another sequence. The per-run `imu_seed`
is saved in `args.txt` and metrics; it overrides an `EXTRA` seed value.
It seeds **all Gazebo randomness**, including other native sensors, and the
FMU's IMU and wheel-speed error streams, so each gated run draws its own IMU
startup bias and the same `IMU_SEED` repeats it. `run_faults.sh` retains the
standalone `imu_seed:=1` default unless overridden in `EXTRA`; its repeats
are scheduling checks, not independent noise draws.
The runner's per-run arguments, the gate stack among them, follow `EXTRA`,
so the stack and baseline exclusions take precedence. The full matrix without skidpad is
19 runs, with the lap that the phone starts. Historical MVP timing predates the combined Mid-360/camera stack.
A quick check:

```bash
SEEDS=1 REPEATS=1 ACCEL_REPEATS=1 SKIDPAD_REPEATS=1 ../testing/tools/gate/run_gate.sh
```

On a CPU-rendered machine (the Mac container) Gazebo still drops LiDAR
frames, with gaps up to about 0.7 s even with the cameras off (#160), so
add `EXTRA="safety_lidar_timeout_s:=1.5"` or runs trip `LIDAR_STALE`.
Say so next to the results, since it is not a launch default.

### The lap that the phone starts

All other runs start by themselves (`auto_go:=true`). On the car, a person gives
the go. So the last run of the plan, `phone_<style>_s<seed>_r1`, launches with
`auto_go:=false phone_estop:=true`, and `phone_go.py` plays the
[phone e-stop](../../../ros2/src/lhr_gazebo/README.md#phone-e-stop):

1. It arms the car. Before that, the mission stays `OFF`.
2. It waits until the car was `READY` for 5 s of sim time, and presses Go.
3. It holds the car until the recorder ends. The car stops if the phone's link is
   lost, so this run also fails when the link does not hold for the full lap.

`score_gate.py` scores the run like the other laps. The start check covers the
5 s in `READY` and the 3 s without motion after the go. If the car drives without
the phone's Go, the checker stops it with `NO_GO`, and the run fails health.

The runner makes a new key for each run and deletes it after the run. The run
folder has the phone's screen in `phone.log` and the log of the checker in
`phone_estop.jsonl`. The age limit of the link is 1000 ms, so that a busy machine
does not end the run. The largest age in the first four laps was 162 ms.
[#200](https://github.com/LonghornRacingElectric/lhre/issues/200) picks the limit
of the car. The link uses real time, so a machine slower than about 0.1
times real time never offers the Go
([why](../../../ros2/src/lhr_gazebo/README.md#phone-e-stop)). Set
`PHONE_REPEATS=0` there.

### What a gated run needs

`plant:=fmu` makes every gated run of this runner and `run_faults.sh` load
Orion's FMU. Without these the plant exits at startup and every run fails:

- The artifact `simulation/out/fmu/OrionFMI.fmu` and its `provenance.json`,
  the Lite FMU from `make -C simulation fmu` (see the
  [FMU artifact](../../../../simulation/docs/fmu.md)). The plant refuses a
  legacy FMU there. It is ignored by git,
  so each machine builds its own. The loader refuses one that this checkout
  would build differently, and says what changed
  ([when to rebuild](../../../../simulation/docs/fmu.md#when-to-rebuild)).
- BobSim checked out at its pin with its submodules:
  `git submodule update --init --recursive simulation/bobsim` from the repo
  root. The loader generates the car's record with it.
- `fmpy==0.3.32`. The autonomy Docker image has it; native Ubuntu installs it
  with pip.

In the Docker container the checkout is at `/opt/lhr`, where the defaults
find the artifact, BobSim and the vehicle. On native Ubuntu set `BOBSIM_ROOT`
to the absolute `simulation/bobsim` and `BOBSIM_VEHICLE` to the absolute
`vehicle/vehicle.yml`; the artifact then resolves next to `BOBSIM_ROOT`
([lhr_sim_fmu](../../../ros2/src/lhr_sim_fmu/README.md)). Keep a copy of the
artifact's `provenance.json` with the results: neither the metrics nor the
recorded topics carry the FMU hash.

`EXTRA="plant:=gazebo"` does not change the plant. The stack follows `EXTRA`
on the launch line, and ros2 launch keeps the last value of a repeated
argument. To run the earlier Gazebo-plant stack, point the runner at a copy
of the stack without its plant line and give the plant through `EXTRA`:

```bash
stack=$(mktemp)
grep -v '^plant:=' ../testing/tools/gate/stack.args > "$stack"
GATE_STACK_FILE=$stack EXTRA="plant:=gazebo" \
  OUT="$HOME/lhr-test-data/gazebo-plant" ../testing/tools/gate/run_gate.sh
```

The same two variables work for `run_faults.sh`. That campaign is
diagnostic, not acceptance. The fault summary says so because `EXTRA` is
set; `score_gate.py` does not check the stack, so say so next to its
results. `test_extra_cannot_take_a_gated_run_off_the_fmu` in `lhr_gazebo`
pins both: `EXTRA` alone keeps the FMU, and the copied stack runs Gazebo's.

**Shared memory.** The nodes of one run use 0.76 GB in `/dev/shm`, and the ones that
get `SIGKILL` at the end leave 0.49 GB there. `cleanup()` in both runners deletes what
dead nodes left, with [`shm_clean`](../../../ros2/src/lhr_jetson/README.md#after-a-crash).
Without that, a container with `--shm-size 2g` was full in the fourth run, and nodes printed
`Failed to create segment`. In the sixth run the car never drove, and its recording has no
message of `pure_pursuit` or `mission_manager`.

### Sensor noise

The Sim v2 criteria give the EKF the job it will have on the car: the FMU's
IMU and wheel speeds with noise
([#205](https://github.com/LonghornRacingElectric/lhre/issues/205),
[#171](https://github.com/LonghornRacingElectric/lhre/issues/171)), so
`stack.args` sets them rather than inheriting the launch defaults:

| Signal | Gate setting | Source |
| --- | --- | --- |
| Gyro white noise | 0.00039 rad/s per axis | ICM40609 datasheet density in `vehicle/autonomy.yml`, over 25 Hz, half the 20 ms FMU step |
| Accelerometer white noise | 0.0049 m/s² per axis | Same, from the datasheet's 100 µg/√Hz |
| IMU startup bias | **off** (`imu_startup_bias:=false`) | Until the EKF estimates bias ([#87](https://github.com/LonghornRacingElectric/lhre/issues/87)); Gray, 11/29 |
| Wheel-speed white noise | 0.05 rad/s per wheel | `inertial_sim`'s value, which the FMU gate had before #205 |
| Wheel slip and rolling radius | modeled | The FMU's hubs, so no `wheel_scale_error` is added |

`imu_noise:=true` turns on the white noise and, by default, a startup bias per
axis drawn from `imu_seed` (gyro σ 0.0058 rad/s, accelerometer σ 0.13 m/s²,
`vehicle/autonomy.yml`'s assumed 1 deg/s and 40 mg as 3σ;
[sensor model](../../../ros2/src/lhr_sim_fmu/README.md#modeled-imu-and-wheel-speeds)).
`imu_startup_bias:=false` drops that draw and keeps the same seeded white
noise. Before #205 the FMU gate's IMU came from `inertial_sim`, with 0.01 rad/s
and 0.1 m/s² of white noise and no bias. The EKF does not estimate gyro bias
yet, and the bias alone fails it: on 11/29 the 4-run FMU smoke with the bias
on drifted 1.9 to 23.6 m on three of the four runs, and the same acceleration
run without `imu_noise` held 0.04 m (PR #335). The Gazebo plant
showed the same ([validation record](../../2026-11-08-native-imu/README.md)).
So the gate runs white noise only until #87 lands, then drops the
`imu_startup_bias` line. `IMU_SEED` decides each run's draws. Because the
stack follows `EXTRA`, any other comparison runs a copy of the stack without
the line it changes
(see [native IMU noise](../../../ros2/src/lhr_gazebo/README.md#native-imu-noise-and-bias)),
and is diagnostic.

### How a run ends

`watch_run.py` ends every gated run and writes one line to `end.txt`, for
example `reason=metrics mission=DRIVING sim_s=169.0 wall_s=2100.0
metrics=invalid_lap`. `reason` says why the run ended:

| `reason` | The run ended because |
|---|---|
| `finished` | the mission reached `FINISHED` or `EMERGENCY`, then `SETTLE_S` sim seconds passed |
| `metrics` | metrics ended its run with an outcome other than `lap`, the mission did not reach `FINISHED` or `EMERGENCY`, then `SETTLE_S` sim seconds passed |
| `cap` | `RUN_S` sim seconds passed |
| `hung` | `/clock` stood still for `HANG_S` wall seconds. The run fails `health` |
| `exited` | the launch ended on its own |
| `interrupted` | Ctrl-C, or the runner stopped the watch |

`metrics=` is the outcome that `metrics_node` published on
`/lhr/metrics/outcome`
([run outcome](../../../ros2/src/lhr_metrics/README.md#run-outcome)). The
line has it only when metrics published one. Readers that split the line
into `key=value` words read it as before.

The `metrics` reason is for an invalid lap
([#352](https://github.com/LonghornRacingElectric/lhre/issues/352)). When
metrics invalidates the lap, for example on a cone hit, it writes its row
and exits without a lap on `/lhr/metrics/lap_complete`. The mission manager
reads nothing from metrics, so the car drives on to the end of its own lap
([lhr_mission_manager](../../../ros2/src/lhr_mission_manager/README.md#autocross)).
Before #352 such a run drove on to `RUN_S`. On 11/29 an `extreme_combined`
run touched a cone at 164 m and then ran to 900 sim seconds. The runner
ends the run, not the mission: the mission manager is the car's state
machine, and the car has no sim scorer to obey.

A `lap` outcome does not end the run. The mission ends its own lap a few
metres later, and that stop must stay in the bag. The mission can also reach `FINISHED`
or `EMERGENCY` within `SETTLE_S` of a metrics outcome. The run then ends
`SETTLE_S` after the mission's end, so that stop is in the bag too. `score_gate.py`
scores `stops` as `n/a` on an `invalid_lap` run
([reading the results](#reading-the-results)). `test_gate_run_end.py` in
`lhr_gazebo` pins all of this.

### Sim time, not wall time

Every duration that decides a result is in sim seconds
([#227](https://github.com/LonghornRacingElectric/lhre/issues/227)), so a
machine that runs the sim at one sixth of real time (the FMU plant on
red-mesa) runs the same campaign and gets the same answer, only six times
later. `watch_run.py` reads `/clock`, the mission state and metrics'
outcome, and ends the run in sim seconds
([how a run ends](#how-a-run-ends)).

Wall time is only a hang guard: if `/clock` stands still for `HANG_S`
seconds, counting from launch so a sim that never starts counts too, the
run ends as hung and fails `health`. Raise `HANG_S` only if startup on a
machine takes longer than a minute. `summary.md` reports the sim speed each
campaign ran at, which says how long it took and nothing about the result.

The scorers (`score_gate.py` here, `analyze_run.py` in the fault tools)
put every bag message on sim time the same way, through `lhr_metrics`'
[`bag_time.py`](../../../ros2/src/lhr_metrics/README.md#bag-time). A
message with a header (odometry, commands) uses its stamp. One without
(mission and safety status, lap and fault events) is placed between the two
`/clock` samples the recorder got either side of it. The bag's receive times
are wall time, so they only pick those samples: carrying the last `/clock`
forward by wall seconds counted a 0.33 s stall in `/clock` delivery on
red-mesa (about 0.13x) as 0.33 sim seconds, moved a braking sample past the
standstill, and failed a stop that had stayed under 0.17 m/s
(`imu_drop_v3_r2` in Sim v2). A bag without `/clock` keeps its receive
times throughout.

Sim time has one blind spot. When `/clock` stops for a moment, the sim time
stops too, so each latency of the run stays good. On the car, that moment is
real. So a run fails when `/clock` stops for 1 s or more after the go
(`clock_pause_s` in `results.csv`). Such a pause is not normal: in 519 gate and
fault runs, the longest was 0.17 s. Find the cause before you run it again. In
35 more runs, `/clock` stopped for 2 s, because a fault of Fast DDS blocked the
simulator after a node died
([DDS port locks](../../../ros2/src/lhr_vehicle/README.md#dds-port-locks)).

Wall clocks left in the path, and why they stay:

- The cleanup waits between runs (process exit, `sleep 2`). They separate
  runs and never touch a scored run.
- `lhr_demo`'s driving study runner (`--wall-timeout`) is not part of the
  gate.

Output goes to `~/lhr-test-data/<date>-mid360-fusion-gate/`: `runs/<id>/` (bag,
`metrics.csv`, `end.txt`, launch and recorder logs, the complete ROS launch
command in `args.txt`, one argument per line), then
`results.csv` and `summary.md`. `expected.txt` lists every planned run, and
the scorer fails any planned run with no result, so a campaign cut short
(a laptop sleeping, an SSH drop) never reads as a pass. Rerunning resumes:
a finished run (its folder has `args.txt`, written last) is skipped, a run
that was cut short is moved to `incomplete/` and run again, and Ctrl-C stops
the current run cleanly. Move a finished folder aside to rerun it.
Always choose a fresh `OUT` after changing code or settings: resume checks
the completion marker, not whether the saved settings match the new run.
Old MVP folders and their evidence remain historical.
Bags never go in git. A new campaign's write-up goes in
`autonomy/testing/<date>-mid360-fusion-gate/` with `results.csv`, the summary and
the chosen figures, and the bags go to SharePoint
([testing/README.md](../../README.md)).

## Sensor-rate evidence

Run one full stack at a time on red-mesa for official acceptance, with the
default 0.3 s LiDAR timeout. Mac Docker runs are development evidence only,
including any run with a relaxed timeout. While the car is driving, observe
these three topics with the installed ROS tools, saving their output beside
the campaign's raw data:

```bash
ros2 topic hz --wall-time /lhr/lidar/points
ros2 topic hz --wall-time /lhr/sensor/zed2i/left/image_rect
ros2 topic hz --wall-time /lhr/sensor/zed2i/right/image_rect
```

Use separate terminals so their observation intervals overlap. `ros2 topic
info --verbose <topic>` shows publisher/subscriber QoS if a monitor receives
no samples. Record each observed mean rate, maximum interval, window size,
observation duration and whether the window covers driving. These are
subscriber-observed wall-time rates, not configured sensor rates. Record
real-time factor from the change in `/clock` over elapsed wall time too;
wall-time intervals cannot be compared directly with a ROS-time safety
timeout. Missing samples are missing evidence, not a zero rate or a pass.

The campaign README records the commit (and any uncommitted diff), machine,
plant, actual arguments, rate measurements and scoring results. Keep the
camera interruption/recovery check separate from the clean course matrix;
inspect `/lhr/perception/cones_classified` and the centerline before loss,
after `fusion_camera_max_age_sec` and after restoration. Physical colors on
`/lhr/perception/cones_fused` may persist while the planner uses LiDAR sides.
The [#85](https://github.com/LonghornRacingElectric/lhre/issues/85) and
[#86](https://github.com/LonghornRacingElectric/lhre/issues/86) fallback
failure mechanisms, regression fixes and development driving checks are
recorded in the [side-classifier validation](../../2026-11-08-side-classifier-fixes/README.md).
Follow the
[testing rules](../../README.md) for storing and verifying raw recordings.

## Reading the results

Each gate run gets a pass or fail per check:

| Check | Pass when | Source |
|---|---|---|
| `completes` | metrics `outcome` is `lap` (autocross) or `mission_finished` (acceleration, skidpad), and for acceleration and skidpad the truth pose crossed the finish | metrics, bag |
| `start` | the car was in `READY` for 5 s or more before `DRIVING`, and then stood still (below 0.1 m/s) for 3 s or more. `ready_s` and `still_s` are the two times, and a `still_s` below 0 is a car that moved in `READY`. Both can be 0.1 s short, one period of the mission status | bag |
| `nonstop` | the car never stood still (below 0.1 m/s) on the way and then drove on. `stops_before_finish` is the count and `first_stop_s` is the time of the first one | bag |
| `stops` | standstill within 30 m (autocross), 75 m (acceleration) or 25 m (skidpad) of where truth crossed the finish, mission `FINISHED`, and the car never rolls above 0.5 m/s again. `n/a` when metrics' `outcome` is `invalid_lap`: the [run ended](#how-a-run-ends) soon after, so there is no stop to score | bag, metrics |
| `brake` | on the FMU plant, `/lhr/sim/ebs` holds one record: the spring brake came on with the reason `mission_finished`, after the mission's completion and before `FINISHED`. No record, an earlier one, another reason or a release fails. `n/a` on another plant and for an `invalid_lap` | bag; `args.txt` |
| `off_course` | `off_track_count` is 0, and in autocross `off_track_after_finish` too | metrics (#156); bag and world |
| `cones` | `cones_hit` is 0, and in autocross `cones_hit_after_finish` too | metrics (#156); bag and world |
| `cte` | `max_cte` at most 1.0 m | metrics |
| `ekf` | `max_pos_error` at most 0.5 m | metrics |
| `lap_time` | at most 1.5 times the course's reference lap; always passes for acceleration and skidpad | metrics, world |
| `health` | no node other than metrics dies or exits before teardown, no `EMERGENCY`, the sim did not hang, and `/clock` never stopped for 1 s or more after the go ([why](#sim-time-not-wall-time)). The failure list names the safety check that tripped (`tripped` in `results.csv`) | launch log, bag, `end.txt` |
| `pose_lag` | on the FMU plant, no rendered LiDAR or camera frame more than 100 ms behind its FMU pose, and none after the first matched frame that matched no FMU pose. `n/a` on another plant | bag, else launch log; `args.txt` |
| `stuck_tilt` | on the FMU plant, `sim_fmu` counted no stuck-tilt episode: roll or pitch above 0.25 degrees held for 2 s with the car below 0.1 m/s. `n/a` on another plant | bag (`/lhr/sim/stuck_tilt`, else the body joints); `args.txt` |
| `camera` | with camera fusion on, the camera gave a color to at least 80 % of the cones of the map (`cones_colored` of `cones_mapped`). `n/a` without fusion | bag (`/lhr/perception/cones_fused`); `args.txt` |

An `invalid_lap` run fails `completes`, and a `stops` of `n/a` never counts
as a pass. The summary's failure list begins such a run's line with the
reason, for example `invalid lap (cone_contact), fails completes, cones`.
The stop column reads `n/a`, not `never stopped`.

Metrics ends an autocross run at the line, but the car still has to brake
there. So the scorer uses the same course check on the truth poses from the
line to the end of the bag
([#619](https://github.com/LonghornRacingElectric/lhre/issues/619)). The
summary shows such an error as `0 + 3 after the finish`. If this machine does
not have the world of the run, the counts are empty and both checks fail. The
other two events need no second check, because metrics scores them until
`FINISHED`. `test_gate_stop_scoring.py` in `lhr_gazebo` pins this, `start` and
`nonstop`.

The finish is judged on truth. For autocross it is the reference gate
(`/lhr/metrics/lap_complete`, which metrics scores on truth). For
acceleration it is where the truth pose has gone 75.3 m along its staged
heading: the nose staged 0.30 m behind the start line crosses the finish
75 m past it, as the mission manager counts. For skidpad it is the timing-line
crossing that completes 2 right then 2 left laps in metrics' own
truth count. The mission's completion (`/lhr/mission/complete`) runs on the
EKF, so drift can put it short of or past the line; `results.csv` records
it as `mission_finish_s` next to `truth_finish_s`, and `finish_gap_m` is the
truth distance from the line to it, negative when it came early. In autocross
the mission also finds the end of the lap on the EKF, as on the car
([#607](https://github.com/LonghornRacingElectric/lhre/issues/607)). It
completes 10 m past the start pose, which is where the reference gate is, so
an autocross gap is about 10 m. `finished_after_s` is the time from the truth
finish to `FINISHED`. The gate reports it but does not score it. The rules
give 30 s from the stop, not from the finish (DD.2.1.3.c), so this time is the
longer one. The summary lists all of these for every run. A run whose truth never crosses fails `completes` and `stops` whatever
its mission said.
`test_gate_finish.py` in `lhr_gazebo` pins all of this. Rescoring a campaign
recorded before this change can move its stop distances, which used to start
at the mission's completion. On `plant:=fmu` stop distances come from the
modeled brakes
([#199](https://github.com/LonghornRacingElectric/lhre/issues/199), [brakes](../../../ros2/src/lhr_sim_fmu/README.md#brakes)): regen-capped
service braking and the spring-brake EBS. On `plant:=gazebo` the wheels stop outright, so stops there are optimistic.
The bag records `/lhr/sim/ebs`, so every time the spring brake fires or is
released, and why, is in the run. A clean run has one message on it, the brake
that holds the finished car
([what fires the EBS](../../../ros2/src/lhr_sim_fmu/README.md#what-fires-the-ebs)).
`ebs` in `results.csv` lists every record with its time. A campaign recorded
before the car braked at the finish has no such message, so it fails `brake`
when you score it again. `test_gate_brake.py` in `lhr_gazebo` pins this.

### Camera

The planner reads one cone map. A cone without a color from the camera gets
its side from the LiDAR, on the same topic. So a run without a working camera
drives the same lap, and until
[#619](https://github.com/LonghornRacingElectric/lhre/issues/619) it passed.
`camera_lidar_fusion` also publishes the map with only the colors of the
camera, and the `camera` check counts the cones on it.

The limit is 80 %. On four healthy laps the camera colored 92 % (acceleration,
where the first and the last cones stay without a color), 96 % (skidpad), 99 %
(`extreme_narrow`) and 100 % (`autocross`) of the cones. With a color range of
0.5 m (`EXTRA=fusion_max_color_range_m:=0.5`) it colored none, and the same four
laps passed every other check.

The check does not see a camera that stops on the skidpad after the first
lap, because by then each cone has its color. A campaign recorded before this
check has no `/lhr/perception/cones_fused`, so it fails `camera` when you
score it again. `test_gate_camera.py` in `lhr_gazebo` pins this.

### FMU pose lag

On the FMU plant Gazebo renders the sensors at a pose another process
computed. `fmu_pose` publishes one record per rendered LiDAR and camera
frame on `/lhr/sim/fmu_pose_lag`: how far the frame's stamp is behind the
FMU state whose pose Gazebo showed
([FMU motion](../../../ros2/src/lhr_gazebo/README.md#fmu-motion)). The bag
records the topic, and `results.csv` gives the worst lag over every frame
(`max_pose_lag_s`), the frames scored, frames after the first matched one
that matched no FMU pose (`pose_lag_unmatched`), and where they came from
(`pose_lag_source`). Frames rendered before the first FMU pose reached
Gazebo match nothing and do not count. A bag recorded without the topic is
scored from `fmu_pose`'s `FMU pose lag` log lines instead: they carry
running totals once a sim second per sensor, so they miss the last second.
`args.txt` gives the plant; a run on another plant has no lag to score, and
an FMU run with neither records nor log lines fails. `test_gate_pose_lag.py`
in `lhr_gazebo` pins this.

### Stuck tilt

On 12/8 two FMU runs held about 0.69 degrees of pitch with the car stopped,
after a step in the FMU's suspension state. The Mid-360 saw the ground as
cones, and both runs passed every other check. `sim_fmu` now counts such
episodes on `/lhr/sim/stuck_tilt`
([stuck tilt](../../../ros2/src/lhr_sim_fmu/README.md#stuck-tilt)). The bag
records the topic, and `results.csv` gives the count
(`stuck_tilt_episodes`), the worst tilt in an episode in degrees
(`stuck_tilt_max_deg`) and where they came from (`stuck_tilt_source`). A
bag recorded before the topic is scored from `/lhr/vehicle/joint_states`
and the truth speed, with `sim_fmu`'s default limits. An FMU run with
neither fails. `test_gate_stuck_tilt.py` in `lhr_gazebo` pins this.

In lockstep the Mid-360 cloud reads 19 ms and the cameras up to 38 ms. The
11/30 gate logged isolated frames at 103 to 167 ms in 3 of 35 runs and one
fault run. Those came from the measurement: `fmu_pose` scored a frame
against the latest pose sample it had received, and the samples come on a
different topic from the frames. When they arrived late, a frame matched a
sample up to seven FMU steps old although Gazebo had stepped every state in
turn. Every such frame was logged while the campaign's publisher check was
starting short-lived ROS processes on that machine
(`ros2 topic info --no-daemon`), which held up delivery to `fmu_pose` by up
to a second. `fmu_pose` now holds a frame until a sample at or after its
stamp arrives, and records `late_samples`, how many steps the old matching
would have added. Rescoring the 11/30 logs still reads those frames,
because the logs carry the old measurement.

The gate passes only when every run passes. Per the pass criteria, a failed
run gets an issue in the milestone and is repeated after the fix, never
dropped.

Gated runs use the Gazebo/FMU coupling from `stack.args`. See [FMU motion](../../../ros2/src/lhr_gazebo/README.md#fmu-motion)
for sensor limitations and pose lag. Keep measured steering
required. In FMU mode the plant supplies the applied angle after each accepted
step. Command-loss stopping distances use the FMU command timeout and
proportional braking.

### The reference lap

`lap_time` compares the lap with the fastest standing-start lap of the
world's reference centerline under the run's own speed limits: `v_max`,
`a_lat_max` (floored at `v_min`, as the planner is), `max_accel` and
`max_decel` ([#232](https://github.com/LonghornRacingElectric/lhre/issues/232)).
`lhr_metrics/reference_lap.py` computes it from the world and the limits in
the run's `metrics.csv`, starting at rest on the start/finish gate. It
depends only on the course and those numbers, so it is the same on every
machine. It replaced the truth-stack baseline, which laps 11 to 20% slower
on red-mesa than on the Mac and fails outright on some rules-compliant
seeds.

On every lap recorded on red-mesa through 11/8, the no-shortcuts stack
lapped at 0.99 to 1.00 times the reference on the Gazebo plant (autocross
seeds 1 to 5 and rules-compliant seeds 1 to 3) and 1.04 on the FMU plant.
The car can beat the reference slightly because pure pursuit cuts inside
the centerline. The truth stack lapped at 1.10 to 1.19, and 1.70 on
rules-compliant seed 1. So 1.5 leaves room for honest variation and still
catches a car that crawls or stalls.

`results.csv` gives `reference_lap_s` and `lap_reference` (`course`) for each
autocross run, and the summary lists each course's reference. A campaign
recorded before the Gazebo launch logged the speed limits to metrics falls
back to its truth-stack baselines (`lap_reference` reads `truth baseline`).

## Rules-compliant autocross campaigns

Set `TRACK_STYLE=rules_autocross` to replace the autocross rows with the new
seeded course style. The runner generates each matching world under
`$OUT/worlds` and passes it explicitly to launch, and the scorer reads the
reference lap from that world. Default `TRACK_STYLE=autocross` preserves the
MVP matrix and its layouts. Run IDs and the results CSV's `track_style`
distinguish the styles.
Use a separate `OUT` for each campaign. For example, from `autonomy/ros2`:

```bash
TRACK_STYLE=rules_autocross SEEDS=1 REPEATS=1 ACCEL_REPEATS=0 SKIDPAD_REPEATS=0 \
  OUT="$HOME/lhr-test-data/rules-smoke" ../testing/tools/gate/run_gate.sh
```

The runner uses default width/spacing; for custom dimensions generate a world
and run the launch directly as described in
[lhr_trackgen](../../../ros2/src/lhr_trackgen/README.md#rules-compliant-autocross).
`RUN_S` is sim seconds, so a slow machine needs no change; raise it only for
a course whose lap takes longer than 180 sim seconds.
These runs still use the existing MVP scorer thresholds; inclusion and changed
thresholds in the official Sim v2 gate belong to
[#201](https://github.com/LonghornRacingElectric/lhre/issues/201).

## Fixed extreme-course matrix

`EXTREMES=all` adds the seven
[named extreme courses](../../../ros2/src/lhr_gazebo/worlds/README.md#extreme-autocross-set)
to the planned matrix. It defaults to empty, preserving the MVP campaign.
Use a quoted space-separated subset, for example
`EXTREMES="extreme_hairpin extreme_500m"`, to run fewer cases; an unknown
name fails before recording or process cleanup. Each case uses its committed
seed-1 world, `EXTREME_REPEATS` LiDAR/EKF rows (default 1, independent of
the regular-course `REPEATS`), and one simplified-perception/truth
baseline when `BASELINE=1`. Run IDs and CSV styles distinguish every fixture;
course-derived reference laps supply the lap-time check. Truth comparisons
remain optional; legacy baseline matching still requires the same style and seed.

From `autonomy/ros2`, to run the set alone:

```bash
SEEDS= EXTREMES=all EXTREME_REPEATS=1 ACCEL_REPEATS=0 SKIDPAD_REPEATS=0 \
  RUN_S=900 OUT="$HOME/lhr-test-data/extreme-autocross" \
  ../testing/tools/gate/run_gate.sh
```

`EXTREME_REPEATS` must be a nonnegative integer. Extreme and imported rows
share one planning loop, preserving the complete gate stack and later events.
Build `lhr_gazebo` first to install all seven worlds. `RUN_S` is a simulation-time
cap; slow CPU rendering does not require a larger cap. The usual `EXTRA` settings still pass to
every launch. Every planned missing result fails; none is silently omitted
because it has a new style name. Use a fresh output directory when selecting
a different matrix, since the scorer also reads completed folders there.
The runner uses the current Mid-360 and camera-fusion stack for these rows.
The [Sim v2 criteria](../../../docs/plans/sim-v2-pass-criteria.md) include
all seven scenarios; a full-set driving pass remains unverified.

## Imported competition layouts

`REAL_TRACKS="amz_fsg amz_fsi"` appends fixed imported circuits, each with its
own `REAL_REPEATS` LiDAR/EKF runs (default 1, independent of `REPEATS`)
and an optional seed-1 truth comparison
(`BASELINE=1`). The default is empty.
Imports are verified before output creation or process cleanup. Flagged
layouts require `ALLOW_NONCOMPLIANT=1`, which forwards the launch's explicit
acknowledgement. See [sources and measured flags](../../../ros2/src/lhr_gazebo/worlds/competition/README.md).

From the built, sourced ROS workspace, preview an imports-only matrix safely:

```bash
SEEDS="" ACCEL_REPEATS=0 SKIDPAD_REPEATS=0 REPEATS=1   REAL_TRACKS="amz_fsg amz_fsi" ALLOW_NONCOMPLIANT=1 PLAN_ONLY=1   ../testing/tools/gate/run_gate.sh
```

Remove `PLAN_ONLY=1` to run it; choose a fresh `OUT` for a new campaign.
Use default planner settings for acceptance; importing a layout does not
change them or derive a width prior from truth cones. The planner handles
sparse and wide gates itself since #225. Per-course planner overrides do not
qualify as a Sim v2 pass. `REAL_REPEATS` must be a nonnegative integer.
`PLAN_ONLY` prints the audited matrix without launching or stopping processes.
The runner saves `course_audits.json`; the scorer includes flags in the
summary. Course-derived lap times use the same imported scoring reference
as metrics; legacy baseline matching uses layout **and** seed. Missing planned
import runs fail. The [Sim v2 criteria](../../../docs/plans/sim-v2-pass-criteria.md) include
these layouts; both lap clean at default planner settings since
[#225](https://github.com/LonghornRacingElectric/lhre/issues/225).
Neither existing pass thresholds nor the default MVP matrix changes.

## The Sim v2 gate

The runner takes one `TRACK_STYLE` per campaign, so the 35 runs of the
[Sim v2 criteria](../../../docs/plans/sim-v2-pass-criteria.md#run-matrix) are
two campaigns, both at the default `IMU_SEED=1`. The first one also has the
[lap that the phone starts](#the-lap-that-the-phone-starts), which the criteria
do not ask for. From `autonomy/ros2`:

```bash
# 31 runs: rules_autocross seeds 1 to 5 three times, the seven extremes,
# FSG and FSI, acceleration and skidpad three times each (imu_seed 1 to 30),
# and the lap that the phone starts (imu_seed 31)
TRACK_STYLE=rules_autocross EXTREMES=all REAL_TRACKS="amz_fsg amz_fsi" \
  ALLOW_NONCOMPLIANT=1 OUT=$HOME/lhr-test-data/sim-v2-a ../testing/tools/gate/run_gate.sh
# 5 runs: the MVP regression, autocross seeds 1 to 5 once (imu_seed 1 to 5)
TRACK_STYLE=autocross REPEATS=1 ACCEL_REPEATS=0 SKIDPAD_REPEATS=0 PHONE_REPEATS=0 \
  OUT=$HOME/lhr-test-data/sim-v2-b ../testing/tools/gate/run_gate.sh
```

Everything else stays at its default: no `EXTRA`, no `RUN_S`, the stack from
`stack.args`. The [fault matrix](../fault_injection/README.md) is
`run_faults.sh` with no variables. On one machine the three take most of a
day at the FMU plant's 0.05 to 0.15 times real time, so the
[11/30 acceptance](../../2026-11-30-sim-v2-gate/README.md) split them into
shards across machines. A shard must give every run exactly the arguments it
has in the unsharded campaign:

- **Gate.** `imu_seed` follows plan order, so a shard narrows the matrix
  (`SEEDS`, `EXTREMES`, `REAL_TRACKS`, `ACCEL_REPEATS`, `SKIDPAD_REPEATS`,
  `PHONE_REPEATS`, each named, empty for none) and sets `IMU_SEED` to the draw its first run
  has in the full plan. Repeats always start at `r1`, so a seed's repeats,
  acceleration and skidpad stay whole. Check with `PLAN_ONLY=1` that the
  shards' lines, sorted, equal the full plan's.
- **Faults.** No run has its own seed, so any `CASES`, `SPEEDS` and
  `CLEAN_SEEDS` split plans the same lines.
- **Scoring.** Copy every shard's `runs/<id>` and generated `worlds/` into one
  folder with the full plan's `expected.txt`, an empty `waived.txt` and the
  imported-course audit
  (`python3 -m lhr_gazebo.imported_tracks --allow-noncompliant amz_fsg amz_fsi > course_audits.json`),
  and run `score_gate.py` on it once. For faults, put the shards'
  `results.csv` rows under one header and run `summarize.py` with the full
  `expected.txt`. A planned run missing from every shard then fails, as it
  would in one campaign.

### Concurrent runs

The gate and fault runners reserve a ROS domain from 1 to 101 for each run.
They also generate a unique Gazebo partition.
They set `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST` and `GZ_IP=127.0.0.1`.
Set `ROS_DOMAIN_ID`, `GZ_PARTITION`, `ROS_AUTOMATIC_DISCOVERY_RANGE` or
`GZ_IP` in the environment to override its default. A runner refuses a
domain that another gate or fault run holds.

`ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET` is not an override. The setup file of
ROS sets this value when the variable is empty, so the runners cannot see who
chose it. They change it to `LOCALHOST`. To let a run use the network, set
`SYSTEM_DEFAULT`.

Both runners use `/tmp/lhr-run-domains` for reservations. If containers
share a network namespace, mount the same lock directory in each container
and set `LHR_RUN_LOCK_DIR` to that mount. The lock covers only these runners.
Keep other ROS processes on separate domains.

Each concurrent campaign still needs its own PID namespace. The cleanup
commands stop Gazebo and bridge processes that they can see. Use a container
or `unshare --pid --fork --mount-proc` as root. When campaigns share a LAN,
the caller provides separate network namespaces or containers with
`--network none`.

Check for foreign traffic in the bags after each run. Live graph queries,
including with `--no-daemon`, delayed DDS delivery during the 11/30 campaign.
A foreign publisher can appear as a second offered QoS profile on
`/lhr/vehicle/odom_truth` in `metadata.yaml`, or as timestamps that go backwards.

**FMU pose lag.** `score_gate.py` scores the criteria's last row (rendered
sensor pose at most 100 ms behind the FMU state) from each run's bag; see
[FMU pose lag](#fmu-pose-lag). A campaign whose bags lack
`/lhr/sim/fmu_pose_lag`, such as 11/30's, is scored from the
`FMU pose lag sensor=<topic> samples=<n> mean_s=... max_s=... unmatched=<n>`
lines `fmu_pose` logs once per sim second and sensor, short of each run's
final sim second. The
[FMU timing report](../../../ros2/src/lhr_sim_fmu/README.md#gazebo-timing-report)
measures the same quantity with its own observer.
