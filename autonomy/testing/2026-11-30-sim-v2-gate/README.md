---
campaign:
  question: >-
    Does the stack pass the official Sim v2 acceptance?
  status: >-
    Not fully. Gate 35/35 on the scorer, but 3 runs exceed the 100 ms FMU pose
    lag (a measurement artifact, fixed in #347). Faults 69/71 (70/71 rescored
    with #343): `odom_nan_v8_r2` stopped mid-drive on a frozen cone map
  data: On hil, red-mesa and WSL, upload pending
---
# Sim v2 gate, 2026-11-30

Does the autonomy stack pass the official
[Sim v2 acceptance](../../docs/plans/sim-v2-pass-criteria.md)
([#204](https://github.com/LonghornRacingElectric/lhre/issues/204))?
**Not fully.** The stack under test is `1c4a15f8`. The official scoring uses
the tools at that commit. The rescore uses the scorer fix at `44abbd3c`
([#343](https://github.com/LonghornRacingElectric/lhre/pull/343), merged as
`21818c8e`) on the same data.

- **Gate: 35 of 35 runs pass every check the scorer makes,** in both
  scorings. That covers rules-compliant autocross, acceleration, skidpad,
  the seven extremes (`extreme_combined` included), FSG, FSI and the MVP
  regression.
- **The gate does not fully pass the criteria.** The FMU pose-lag row
  (rendered sensor pose at most 100 ms behind the FMU state) is not in the
  scorer. By `fmu_pose`'s own per-run log, 3 of the 35 runs had one or a few
  frames at 103 to 167 ms ([pose lag](#fmu-pose-lag)).
- **Faults: 69 of 71 rows pass in the official scoring, 70 of 71 in the
  rescore.**
  - `imu_drop_v3_r2` fails "stays stopped" only in the official scoring.
    The old scorer turned wall seconds into sim seconds and moved a
    braking sample past the standstill
    ([scorer artifact](#imu_drop_v3_r2-scorer-artifact)).
  - `odom_nan_v8_r2` is a real stack failure in both scorings. The track
    builder's cone input froze, the car drove to the end of its stale path,
    and pursuit stopped it with no safety trip, so the fault never fired
    ([stack failure](#odom_nan_v8_r2-car-stopped-mid-drive)).

So the gate and the fault matrix each miss one criterion. #204 stays open.

## Verdict by criterion

Every run used the stack in `stack.args` at 1c4a15f8 with no `EXTRA`, no
timer or `RUN_S` change, and the default 0.3 s LiDAR timeout. The IMU has
white noise and no startup bias. That is the criteria's own rule until the
EKF estimates bias ([#87](https://github.com/LonghornRacingElectric/lhre/issues/87)):
"the gate runs white noise with no IMU startup bias (Gray, 11/29)".

| Criterion | Threshold | Result |
| --- | --- | --- |
| Gate matrix | 35 planned runs, none dropped | 35 of 35 ran and scored |
| Completes | `lap` or `mission_finished` | 35 of 35 |
| Stops after finish | Within 30 / 75 / 25 m and stays stopped | 35 of 35: 3.28 to 4.78 m, never above 0.10 m/s after the standstill |
| Off course, cones hit | 0 | 0 on all 35 |
| Max cross-track error | At most 1.0 m | 35 of 35: 0.005 to 0.667 m |
| Max EKF error | At most 0.5 m | 35 of 35: 0.043 to 0.202 m |
| Lap time | At most 1.5x the reference | 1.03 to 1.05x on all 29 laps |
| Health | No exit, timeout or trip | 35 of 35 |
| FMU pose lag | At most 100 ms | **32 of 35.** 3 runs had isolated frames at 103 to 167 ms |
| Fault matrix | 71 planned rows | 71 of 71 ran and scored |
| Caught by its own check | Every fault | 70 of 71 caught by the expected check, no other check first. `odom_nan_v8_r2` never fired |
| Trip time, stale streams | Timeout + 0.2 s | All within: 0.26 to 0.34 s against 0.45 to 0.50 s |
| Trip time, invalid values | At most 0.2 s | All within: 0.008 to 0.083 s |
| Trip time, `STEER_TRACKING` | 1.0 s from visible | All within: 0.25 s |
| Stop distance | Within v(T + 0.2) + v²/2a, then stays stopped | 69 of 70 stopping rows in the official scoring (`imu_drop_v3_r2` fails), 70 of 70 in the rescore. Longest stop is 0.89 of its allowance |
| Top tier speed | At least 7.5 m/s | 7.71 to 7.74 m/s on every injected 8 m/s row |
| Clean laps | 0 false trips | 5 of 5 clean laps, no trip |

## Gate

[`gate-results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-11-30-sim-v2-gate/gate-results.csv)
and [`gate-summary.md`](gate-summary.md) are the scorer's own output for
all 35 runs.

| Set | Runs | Machine | Stop after finish | Max CTE | Max EKF error | Lap / reference |
| --- | --- | --- | --- | --- | --- | --- |
| `rules_autocross` seeds 1 to 5, x3 | 15 | WSL | 4.18 to 4.78 m | 0.49 to 0.56 m | 0.05 to 0.18 m | 1.03 to 1.04 |
| Acceleration x3 | 3 | WSL | 4.68 m | 0.005 to 0.006 m | 0.04 to 0.05 m | n/a |
| Skidpad x3 | 3 | WSL | 4.40 to 4.60 m | 0.34 to 0.35 m | 0.10 to 0.11 m | n/a |
| Extremes, 7 courses | 7 | WSL | 3.28 to 4.59 m | 0.32 to 0.67 m | 0.07 to 0.09 m | 1.03 to 1.05 |
| FSG, FSI | 2 | WSL | 4.27 to 4.76 m | 0.51 to 0.61 m | 0.14 to 0.20 m | 1.05 |
| MVP `autocross` seeds 1 to 5 | 5 | red-mesa | 4.38 to 4.67 m | 0.18 to 0.26 m | 0.06 to 0.07 m | 1.04 |

No run had a cone contact, an off-course event, a node exit, an `EMERGENCY`
or a hang. The truth finish of acceleration and skidpad was 0.10 to 0.29 m
before the mission's EKF completion.

`extreme_combined`, the course #342 fixed, lapped with 0.53 m CTE at 1.04x
its reference. The slalom and chicane course had the largest CTE, 0.67 m,
under the 1.0 m limit. The scorer's own audit flags FSG and FSI as
`outside_envelope`: their clear width is under 3 m. They are in the gate
anyway, as the criteria require.

### FMU pose lag

`score_gate.py` does not check this row.
[`run-checks.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-11-30-sim-v2-gate/run-checks.csv)
reads it from `fmu_pose`'s per-sensor log lines in each run's
`launch.log`. Those lines carry the running maximum, so they miss at most
the last sim second
([gate tools](../tools/gate/README.md#the-sim-v2-gate)).

On 32 of the 35 gate runs, the maximum lag was 19 ms for the rendered
Mid-360 cloud and 38 to 76 ms for the cameras. Every run's mean was 19 ms
(LiDAR) and 28 ms (cameras). Three runs went over 100 ms:

| Run | LiDAR max | Left camera max | Right camera max | Means |
| --- | --- | --- | --- | --- |
| `rules_autocross_s2_r2` | 0.139 s | 0.167 s | 0.167 s | 0.019 / 0.028 s |
| `extreme_500m_s1_r1` | 0.139 s | 0.119 s | 0.119 s | 0.019 / 0.028 s |
| `extreme_narrow_s1_r1` | 0.019 s | 0.123 s | 0.103 s | 0.019 / 0.029 s |

These are isolated frames. On `extreme_500m` the LiDAR mean moved from
0.019000 to 0.019102 s over 1182 frames, which is one frame at 0.139 s. No
gate frame went unmatched.

All three ran on WSL, as did all of campaign A, but the machine is not the
cause. Pose lag is not a fault-matrix criterion, yet the same check on the
71 fault runs found one more such run on red-mesa, `geofence_v3_r2` (0.139 s
LiDAR, 0.146 s cameras). 0.139 s recurs as the LiDAR maximum in three runs,
which looks like a stall of a fixed size rather than noise. One fault frame
went unmatched (`odom_nan_v5_r2`).

Lockstep should hold the rendered pose within one 20 ms FMU step, so these
frames need a look. Telling a slow frame from a matching quirk needs each
frame's lag, which is published on `/lhr/sim/fmu_pose_lag`, and the gate
bags do not record that topic.

**Follow-up, same day.** The frames came from the measurement, and lockstep
held ([#347](https://github.com/LonghornRacingElectric/lhre/pull/347)).
`fmu_pose` scored each frame against the newest render-pose sample it had
received, and the samples come on their own topic. Every frame over 38 ms
above was logged while that machine's publisher check
(`ros2 topic info --no-daemon`, every 120 s) was running. Main reproduced
it on WSL with the bags recording `/lhr/sim/fmu_pose_lag` and
`/lhr/sim/render_pose` and the same check every 20 to 30 s: `extreme_500m`
read 112 ms. For each such frame the newer samples are in the bag, each
showing the FMU state from 19 ms before it, and they reached `fmu_pose`
after the frame, up to 1.1 s late. With the fix the same runs read at most
38 ms. `score_gate.py` now scores this row; rescored, these logs still give
32 of 35, because they carry the old measurement.

## Fault matrix

[`fault-results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-11-30-sim-v2-gate/fault-results.csv)
and [`fault-summary.md`](fault-summary.md) are the official scoring. The
rescore is
[`fault-results-rescore.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-11-30-sim-v2-gate/fault-results-rescore.csv)
and [`fault-summary-rescore.md`](fault-summary-rescore.md).

| Fault | Expected check | Trip latency | Limit | Longest stop / largest allowance |
| --- | --- | --- | --- | --- |
| `ekf_kill` | `ODOM_STALE` | 0.28 s | 0.45 s | 8.41 / 10.03 m |
| `controller_kill`, `controller_pause` | `CMD_STALE` | 0.26 to 0.29 s | 0.45 s | 8.34 / 10.03 m |
| `imu_drop` | `IMU_STALE` | 0.28 s | 0.45 s | 8.37 / 10.03 m |
| `wheel_drop` | `WHEEL_STALE` | 0.28 s | 0.45 s | 8.39 / 10.03 m |
| `lidar_drop` | `LIDAR_STALE` | 0.32 to 0.34 s | 0.50 s | 8.74 / 10.42 m |
| `odom_nan`, `odom_spike` | `EKF_DIVERGED` | 0.015 to 0.034 s | 0.20 s | 6.40 / 8.09 m |
| `cmd_nan` | `CMD_INVALID` | 0.035 to 0.083 s | 0.20 s | 6.58 / 8.09 m |
| `geofence` | `GEOFENCE` | 0.008 to 0.069 s | 0.20 s | 4.08 / 5.45 m |
| `steer_freeze` | `STEER_TRACKING` | 0.25 s after the freeze shows, which took 0.53 to 3.88 s | 1.0 s | 7.09 / 13.57 m |

Each row covers 3, 5 and 8 m/s, twice each. The 8 m/s tier was at 7.71 to
7.74 m/s when the fault fired. Nothing tripped before its fault, and no
fault tripped a different check first. The five clean laps on
`rules_autocross` seeds 1 to 5 (274 to 492 m) completed with no trip.

## Failures

### `imu_drop_v3_r2`: scorer artifact

The run caught `IMU_STALE` in 0.28 s and stopped in 2.05 m against an
allowed 2.57 m, the same as `r1`. The official scorer then failed it for
"stays stopped": a peak of 0.52 m/s after the standstill, over the 0.5 m/s
limit.

The 0.52 m/s sample is from before the stop. Its header stamp is 32.981 s
sim, while the car was still braking. At 1c4a15f8, `analyze_run.py` and
`score_gate.py` map a message's bag receive time to sim time as the last
`/clock` plus the wall seconds since it. That only holds at 1x real time.
This run went at 0.13x, and a 0.33 s wall gap in `/clock` delivery moved the
sample to "33.245 s", after the first standstill at 33.063 s. By header
stamps, the speed after the standstill never went above 0.165 m/s, a small
settle-back on the spring brake.

#343 adds `lhr_metrics/bag_time.py`. It uses header stamps where present,
interpolates between `/clock` samples otherwise, and never carries time
forward by wall seconds. Rescored with it, this row gives 0.16 m/s after
the stop and passes. It is the only verdict that differs between the two
scorings
([`rescore-diff.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-11-30-sim-v2-gate/rescore-diff.csv)).
The other shifts are small:

- **Trip latency.** It moved on 44 of the 65 injected rows, by at most
  5 ms (median 1 ms). Emergency latency moved by at most 6 ms.
- **Fault stops.** 24 rows moved, by at most 0.23 m (median 0.09 m), and
  the longest stop went from 0.89 to 0.84 of its allowance.
- **`lidar_drop_v8_r2`.** The rescore puts its standstill 0.28 s earlier,
  so its after-stop peak rises from 0.01 to 0.17 m/s. It still passes.
- **Gate.** Stop distances moved by 0.10 m on 22 of the 35 runs and finish
  gaps by 0.10 m on 4 of 6. Lap times did not move. The gate verdict is
  35 of 35 in both scorings.

The same header-stamp check ran on every stop in the campaign, 35 gate
runs and 71 fault runs. It compares the scorer's after-standstill peak with
the peak on the samples' own stamps (`run-checks.csv`, last three columns).
No other row went over 0.5 m/s either way. The gate's after-standstill
peaks are 0.10 m/s or less by both measures.

### `odom_nan_v8_r2`: car stopped mid-drive

A stack failure in both scorings, kept as FAIL and not rerun in the matrix.

- **What the car did.** `DRIVING` began at 7.1 s and the car reached 4.96
  m/s by 13 s. Pursuit's command then went 5.87, 4.23, 0.0 m/s with
  steering exactly 0.000. The mission stayed `DRIVING`, with no safety
  trip, no `EMERGENCY` and no EBS event. From about 17 s to the 60 s cap,
  the car stood near (22, -7) m, creeping at most 0.06 m/s.
- **Why the fault never fired.** The fault came due at 32 s and waited for
  7.6 m/s. `fault_injector` logged "odom_nan is due but waits for 7.6 m/s:
  the plant is at 0.03 m/s", so the row scored `no_fault`.
- **Diagnosis from the bag** (a separate agent, 11/30). The track builder's
  cone input froze at about 9.5 s sim, while the detector kept publishing
  cones until 17 s. The car drove to the end of the stale path, and
  pursuit's "no lookahead point" exit commanded the stop at about 14.85 s.
  Which link froze is unknown: fusion hanging or starving, or a DDS stall
  under hil's load.
- **Safety gap.** Nothing checks that the cone map or the path is fresh. A
  frozen map gives a stale path and a stop with no trip. Here that was a
  stop in lane, but the same freeze on a curve means driving a stale path.
- **Load.** The shard ran on hil from 02:28 to 03:08 CST. Around the freeze
  (`DRIVING` at 02:50:19, stop about two minutes later) hil was at load
  average 81 to 107 on 48 threads and 85 to 89% CPU busy, with five other
  runs going. The FMU logged one "Solving non-linear system failed at
  time=13.64" debug line just before the stop, a line that appears
  harmlessly in other runs too.
- **Repeats.** These are diagnostic only and not counted. The same shard
  config (`CASES=odom_nan SPEEDS=8 REPEATS=2`, the official launch lines)
  ran three more times. A second recorder captured the cone, centerline and
  pursuit topics. Two repeats ran on hil while the matrix was still going,
  with 4 to 6 runs at once, and one ran on red-mesa with nothing else
  running. All 6 runs caught `EKF_DIVERGED` normally, so the stop did not
  reproduce (0 of 6). A rare event under load stays possible, and the
  missing staleness guard stays a gap whatever the trigger.

## Wall time

The runs took 3 h 26 min, from 01:07 to 04:33 CST: hil 3 h 01 min, red-mesa
3 h 23 min, WSL 3 h 25 min. Five fault shards that had not started moved
from hil's queue to balance the end, one to red-mesa and four to WSL. Their
launch lines did not change. Combining, scoring, rescoring and the extra
checks took about half an hour more.

## How it ran

**Stack.** `1c4a15f81999c8a16a089de0bcac3c661749973e`, the head of
[#342](https://github.com/LonghornRacingElectric/lhre/pull/342): main at
`bb32c8b4` (#335) plus the pursuit lookahead change that lets
`extreme_combined` clear its cones (`lookahead_curvature_gain` 3 to 9).
Every run used the gate stack in `stack.args` at that commit:

- `plant:=fmu`
- `perception:=lidar lidar_source:=mid360`
- `estimator:=ekf`
- `safety:=true` at the default 0.3 s LiDAR timeout
- stereo camera fusion
- the FMU's IMU with white noise and no startup bias
- 0.05 rad/s wheel-speed noise

No `EXTRA`, no `RUN_S` or timer change, no per-course setting. FSG and FSI
ran with `allow_noncompliant_track:=true`, which the criteria allow.

**Plant.** Orion's FMU is
`c684cd352036d2d86f4825a0a87f7f75ba872317b49b2c18bb58c83cc7adbee2`, built
11/29 with `make -C simulation fmu` (#335's build on hil). Its inputs are
BobLib `29359554`, BobSim `999dc843` (the pin at 1c4a15f8) and vehicle
`06295995474e...`. Each machine had a fresh clone with a standalone BobSim
at the pin. `lhr_sim_fmu`'s own provenance check passed on every slot
before its first run.

**Matrix.** The runner takes one `TRACK_STYLE` per campaign, so the 35 gate
runs are two campaigns, both at the default `IMU_SEED=1`
([gate tools](../tools/gate/README.md#the-sim-v2-gate)):

- A, 30 runs: `TRACK_STYLE=rules_autocross EXTREMES=all REAL_TRACKS="amz_fsg amz_fsi" ALLOW_NONCOMPLIANT=1`,
  with `imu_seed` 1 to 30 in plan order.
- B, the MVP regression, 5 runs: `TRACK_STYLE=autocross REPEATS=1 ACCEL_REPEATS=0 SKIDPAD_REPEATS=0`,
  with `imu_seed` 1 to 5. Reusing draws on different courses is harmless.

The fault matrix is `run_faults.sh` with no variables: 71 runs.

**Sharding.** The three campaigns ran as 59 shards across three machines,
one for each of:

- each rules seed (its three repeats)
- each extreme course and each imported course
- each MVP seed
- the acceleration block and the skidpad block
- each fault case and speed (both repeats)
- each clean seed

Each gate shard named every matrix variable and set `IMU_SEED` to its first
run's draw in the unsharded plan. Before launch, the tools' own planners at
1c4a15f8 (`PLAN_ONLY=1`, and `run_faults.sh`'s `plan()`) showed that the
shards plan exactly the unsharded launch lines, 35 and 71, `imu_seed`
included, each once. The generated rules worlds were byte-identical on WSL
(gate) and hil (clean laps).

**Scoring.**
- **Gate.** All 35 run folders and the generated worlds went into one
  campaign with the full plan's `expected.txt`, an empty `waived.txt` and
  the runner's own imported-course audit. `score_gate.py` scored it once.
- **Faults.** The 71 rows went under one header with the full
  `expected.txt`, and `summarize.py` scored them once.
- **Missing runs.** A planned run missing from every shard would have
  failed.
- **Rescore.** It ran from a separate checkout of 44abbd3c over copies of
  the same folders: `score_gate.py` on the gate, and `analyze_run.py` again
  on every fault bag with the arguments the runner gave it.

## Machines and speeds

| Machine | Setup | Slots | Runs | Speed per run (x real time) |
| --- | --- | --- | --- | --- |
| hil | Ubuntu 26.04, Docker `lhr-autonomy-dev` (`70de5ae6`), 2x Xeon E5-2650 v4 (48 threads), Quadro M4000 | 6 containers | 45 faults and clean laps | 0.041 to 0.059 |
| red-mesa | Native Ubuntu 24.04, Ryzen 7 5800HS (16 threads), RTX 3060 Laptop | 1 | 5 MVP gate, 18 fault | 0.094 to 0.144 |
| black-ridge WSL | WSL2 Ubuntu 24.04, Ryzen 9 5950X (32 threads), RTX 4070 SUPER through D3D12 (`GALLIUM_DRIVER=d3d12`) | 2 | 30 gate (campaign A), 8 fault | 0.098 to 0.162 |

Speed is sim seconds over wall seconds for each run, startup included. The
gate scores in sim time, so a machine's speed changes how long a run takes,
not its result
([machine benchmark](../2026-11-16-machine-benchmark/README.md)). One run
uses about seven cores, and the FMU holds one of them at 100%. Six at once
kept hil at a median 86% CPU, with load average 80 to 107 on its 48 threads.

## Isolation

`cleanup()` in both runners pkills every `gz sim` it can see. ROS and
Gazebo discovery also reach the LAN by default. So every slot was its own
PID namespace, with its own ROS domain and Gazebo partition:

| Machine | PID namespace | Network | `ROS_DOMAIN_ID` | Discovery | `GZ_PARTITION` / `GZ_IP` |
| --- | --- | --- | --- | --- | --- |
| hil | one container per slot | `--network none` | 61 to 66 | `LOCALHOST` | `sv2-1` to `sv2-6` / 127.0.0.1 |
| red-mesa | one slot, native | host | 71 | `LOCALHOST` | `sv2-red-mesa` / 127.0.0.1 |
| WSL | `unshare --pid --net` per slot | loopback only | 81, 82 | `LOCALHOST` | `sv2-wsl-1`, `sv2-wsl-2` / 127.0.0.1 |

red-mesa is shared, so before every shard its slot checked that no other
`gz sim`, launch, runner or build was up.

## Infrastructure reruns

None. No official run crashed, hung or was cut short, so no run was rerun or
moved aside. The dry runs at bb32c8b4 before the campaign are not part of
it. One of them, on red-mesa at 00:40 on the default ROS domain, exchanged
topics with a Jetson run on the same LAN and was discarded. That led to the
isolation rules above.

## Foreign traffic

No run took in another run's topics:

- **Publisher watch.** Every 120 s during each shard, a watcher in the
  slot's own namespace recorded who publishes `/clock`,
  `/lhr/vehicle/odom`, `/lhr/vehicle/odom_truth` and `/lhr/mission/status`.
  Over 2,804 samples on the three machines, no topic ever had more
  than one publisher. The publishers were the run's own `ros_gz_bridge`,
  `sim_fmu`, `ekf_node` (or `fault_injector` during odometry faults) and
  `mission_manager`, with GIDs from the slot itself.
- **Bags.** In all 106 bags, the `/clock` and odometry header stamps never
  go backwards. No launch log reports an unexpected initial Gazebo clock.
  Both of those caught the one contaminated dry run.

`run-checks.csv` has the per-run result.

## Data

Nothing raw is committed. The combined campaign is on hil in
`~/sim-v2-official/autonomy/ros2/data/sim-v2-combined/`: `gate/` holds the
35 run folders with bags, worlds, the scorer's output and the shard
sources, and `faults/` holds the 71 bags with their launch arguments, logs
and end files. The rescore is in `.../data/rescore/`. Each machine keeps
its own shard folders and worker logs:

- hil: `~/sim-v2-official/autonomy/ros2/data/sim-v2-official/`
- red-mesa: `~/sim-v2-official/autonomy/ros2/data/sim-v2-official/` (user gray)
- WSL on black-ridge: `~/sim-v2-official/autonomy/ros2/data/sim-v2-official/`

Copies of the red-mesa and WSL shards are on hil under
`.../data/remote/`. The FMU's `provenance.json` and each slot's provenance
check are in the per-machine folders. The `odom_nan` diagnostic repeats are
in `.../data/diag-odomnan-v8/` on hil and red-mesa. SharePoint upload is
pending.

## #204 done-when

- **The Docker image runs on hil with GPU rendering, documented in
  `ros2/docker/README.md`.** Done. This campaign ran six GPU containers at
  once there. The Docker README now has the parallel, unattended setup
  ([parallel and unattended runs](../../ros2/docker/README.md#parallel-and-unattended-runs)),
  and the [gate tools](../tools/gate/README.md#the-sim-v2-gate) have the
  exact 35-run commands, the shard rule and the isolation rule.
- **The gate tools run the v2 matrix there unattended at the default
  `safety_lidar_timeout_s`.** Partly.
  - hil ran 45 of the 106 runs, the fault cases and clean laps, unattended
    at 0.3 s.
  - The 35 gate runs went to WSL and red-mesa, which run one FMU run two to
    three times faster.
  - The gate on hil is covered only by the 11/29 smoke (#335) and this
    campaign's dry runs: acceleration, `rules_autocross` and `amz_fsg`
    passed there.
  - All 106 runs started detached, with no hand-holding beyond queue
    balancing.
- **Team access to hil is sorted with whoever runs it.** Not verifiable by
  the agent that ran this. It used the `electric` operator account over the
  tailnet. Left for Gray.

## Merge check

The campaign ran on #342's head, not on main. #342 was squash-merged as
`aa5cf1ce`, and `git diff 1c4a15f81999c8a16a089de0bcac3c661749973e aa5cf1ce`
is empty, so these results describe main at `aa5cf1ce` exactly.
