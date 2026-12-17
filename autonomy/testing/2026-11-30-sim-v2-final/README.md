---
campaign:
  question: >-
    Does the stack pass the official Sim v2 acceptance on the final main?
  status: >-
    Pass, with one documented harness rerun. Gate 35/35 with pose lag at most
    38 ms. Faults 70/71 official; the miss was the fault tool's speed gate
    (`controller_pause_v3_r2`, `no_fault`), and its shard passed 2/2 rerun at
    `AT_SPEED=0.92`
  data: On hil, red-mesa and WSL, upload pending
---
# Sim v2 gate, final, 2026-11-30

Does the autonomy stack pass the official
[Sim v2 acceptance](../../docs/plans/sim-v2-pass-criteria.md)
([#204](https://github.com/LonghornRacingElectric/lhre/issues/204)) on the
final main? **Yes, with one documented harness rerun.** The stack and the
tools are main at `f8344034`. Every run was scored with the tools at that
commit, which now place messages on sim time and check the FMU pose lag.

- **Gate: 35 of 35 runs pass every criterion, pose lag included.** That
  covers rules-compliant autocross, acceleration, skidpad, the seven
  extremes, FSG, FSI and the MVP regression. Pose lag never went above
  38 ms, against the 100 ms limit.
- **Faults: 70 of 71 rows pass in the official scoring.** The one miss,
  `controller_pause_v3_r2`, is a harness problem, not the stack. The fault
  waits until the car reaches 0.95 x 3 = 2.85 m/s, and this run held
  2.84 m/s, so the fault never fired (`no_fault`).
- **With the rerun: 71 of 71.** The whole `controller_pause_v3` shard ran
  again at the same commit with only the runner's speed gate set to
  `AT_SPEED=0.92`. Both runs fired at 2.88 m/s, were caught by `CMD_STALE`
  in 0.28 s and stopped within their allowance. #348 makes 0.92 the
  default. No other row was rerun
  ([harness rerun](#harness-rerun-controller_pause_v3)).

Both misses from the [first campaign](../2026-11-30-sim-v2-gate/README.md)
are gone:
- The pose-lag outliers no longer occur.
- `odom_nan_v8_r2`'s stop did not recur: `odom_nan_v8` caught
  `EKF_DIVERGED` on both runs.
- `imu_drop_v3_r2` passes on the fixed scorer.

## Verdict by criterion

Every run used the stack in `stack.args` at f8344034 with no `EXTRA`, no
timer or `RUN_S` change, and the default 0.3 s LiDAR timeout. The IMU has
white noise and no startup bias. That is the criteria's own rule until the
EKF estimates bias ([#87](https://github.com/LonghornRacingElectric/lhre/issues/87)):
"the gate runs white noise with no IMU startup bias (Gray, 11/29)".

| Criterion | Threshold | Result |
| --- | --- | --- |
| Gate matrix | 35 planned runs, none dropped | 35 of 35 ran and scored |
| Completes | `lap` or `mission_finished` | 35 of 35 |
| Stops after finish | Within 30 / 75 / 25 m, stays stopped | 35 of 35: 3.47 to 4.68 m, never above 0.10 m/s after the standstill |
| Off course, cones hit | 0 | 0 on all 35 |
| Max cross-track error | At most 1.0 m | 35 of 35: 0.005 to 0.661 m |
| Max EKF error | At most 0.5 m | 35 of 35: 0.043 to 0.209 m |
| Lap time | At most 1.5x the reference | 1.03 to 1.05x on all 29 laps |
| Health | No exit, timeout or trip | 35 of 35, no safety trip of any kind |
| FMU pose lag | At most 100 ms | 35 of 35: 37 to 38 ms, no unmatched frame |
| Fault matrix | 71 planned rows | 71 of 71 ran and scored |
| Caught by its own check | Every fault | 70 of 71 in the official scoring, and no other check ever came first. 71 of 71 with the harness rerun |
| Trip time, stale streams | Timeout + 0.2 s | All within: 0.28 to 0.33 s against 0.45 to 0.50 s |
| Trip time, invalid values | At most 0.2 s | All within: 0.011 to 0.081 s |
| Trip time, `STEER_TRACKING` | 1.0 s from visible | All within: 0.25 s |
| Stop distance | Within v(T + 0.2) + v²/2a, then stays stopped | Every stopping row; the longest stop is 0.84 of its allowance |
| Top tier speed | At least 7.5 m/s | 7.74 m/s on every injected 8 m/s row |
| Clean laps | 0 false trips | 5 of 5, no trip; `PERCEPTION_STALE` never fired anywhere |

## What changed since the first campaign

The [first official campaign](../2026-11-30-sim-v2-gate/README.md) ran at
`1c4a15f8`. It passed 35 of 35 gate runs and 69 of 71 fault rows on the
scorer, and missed two criteria. Everything below landed on main before this
run:

| Change | PR | Why |
| --- | --- | --- |
| Pursuit lookahead gain 3 to 9 (the first run's tree) | [#342](https://github.com/LonghornRacingElectric/lhre/pull/342) | `extreme_combined` clears its cones |
| Both scorers place messages on sim time from header stamps or `/clock` interpolation, never wall seconds | [#343](https://github.com/LonghornRacingElectric/lhre/pull/343) | `imu_drop_v3_r2` failed "stays stopped" on a mapping artifact |
| The first campaign's write-up | [#344](https://github.com/LonghornRacingElectric/lhre/pull/344) | |
| `fmu_pose` matches each frame to a fresh pose sample; `score_gate.py` scores pose lag; `run_gate.sh` records `/lhr/sim/fmu_pose_lag` | [#347](https://github.com/LonghornRacingElectric/lhre/pull/347) | The pose-lag row was outside the scorer |
| Gate and fault bags record the cone topics; fusion's LiDAR passthrough pinned | [#345](https://github.com/LonghornRacingElectric/lhre/pull/345) | `odom_nan_v8_r2`'s frozen cone input was not in the bag |
| New `PERCEPTION_STALE` trip when the planner's cone map stops advancing while `DRIVING` | [#346](https://github.com/LonghornRacingElectric/lhre/pull/346) | A frozen cone map stopped the car with no trip |

The procedure changed too:
- **No live graph monitors.** The first campaign ran a publisher watch,
  `ros2 topic info` every 120 s inside each slot. Under load that delayed
  DDS delivery by up to 1.1 s. It caused that campaign's pose-lag outliers
  and very likely set off `odom_nan_v8_r2`'s stalled cone subscription.
  Nothing joined the ROS graph this time; the foreign-traffic evidence
  comes from the bags afterwards.
- **hil ran at most 4 containers,** not 6. Its load average stayed at a
  median of 48 (at most 62) on 48 threads, against 81 to 107 in the first
  campaign.
- **red-mesa ran each shard in its own PID and network namespace,** like
  WSL.

## Gate

[`gate-results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-11-30-sim-v2-final/gate-results.csv)
and [`gate-summary.md`](gate-summary.md) are the scorer's own output for
all 35 runs.

| Set | Runs | Machine | Stop after finish | Max CTE | Max EKF error | Lap / reference | Max pose lag |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `rules_autocross` seeds 1 to 5, x3 | 15 | WSL | 4.30 to 4.68 m | 0.50 to 0.53 m | 0.05 to 0.21 m | 1.03 to 1.04 | 38 ms |
| Acceleration x3 | 3 | WSL | 4.68 m | 0.005 to 0.006 m | 0.04 to 0.05 m | n/a | 38 ms |
| Skidpad x3 | 3 | WSL | 4.60 m | 0.34 to 0.35 m | 0.10 to 0.11 m | n/a | 37 to 38 ms |
| Extremes, 7 courses | 7 | WSL | 3.47 to 4.49 m | 0.32 to 0.66 m | 0.07 to 0.14 m | 1.03 to 1.05 | 38 ms |
| FSG, FSI | 2 | WSL | 4.27 to 4.57 m | 0.52 to 0.61 m | 0.14 to 0.20 m | 1.05 | 38 ms |
| MVP `autocross` seeds 1 to 5 | 5 | red-mesa | 4.37 to 4.58 m | 0.18 to 0.26 m | 0.06 to 0.07 m | 1.04 | 38 ms |

No run had a cone contact, an off-course event, a node exit, a safety trip
or a hang. `extreme_combined` lapped with 0.53 m CTE at 1.04x its
reference. Pose lag comes from `/lhr/sim/fmu_pose_lag` in every bag: 1,831
to 7,796 frames per run, none unmatched. The 103 to 167 ms frames of the
first campaign are gone.

## Fault matrix

[`fault-results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-11-30-sim-v2-final/fault-results.csv)
and [`fault-summary.md`](fault-summary.md) are the official scoring.
[`fault-results-with-harness-rerun.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-11-30-sim-v2-final/fault-results-with-harness-rerun.csv)
and [`fault-summary-with-harness-rerun.md`](fault-summary-with-harness-rerun.md)
are the same rows with the `controller_pause_v3` shard replaced by its
rerun.

| Fault | Expected check | Trip latency | Limit | Longest stop / largest allowance |
| --- | --- | --- | --- | --- |
| `ekf_kill` | `ODOM_STALE` | 0.28 s | 0.45 s | 8.25 / 10.03 m |
| `controller_kill`, `controller_pause` | `CMD_STALE` | 0.28 s | 0.45 s | 8.40 / 10.03 m |
| `imu_drop` | `IMU_STALE` | 0.28 s | 0.45 s | 8.25 / 10.03 m |
| `wheel_drop` | `WHEEL_STALE` | 0.28 s | 0.45 s | 8.41 / 10.03 m |
| `lidar_drop` | `LIDAR_STALE` | 0.31 to 0.33 s | 0.50 s | 8.56 / 10.42 m |
| `odom_nan`, `odom_spike` | `EKF_DIVERGED` | 0.011 to 0.033 s | 0.20 s | 6.24 / 8.09 m |
| `cmd_nan` | `CMD_INVALID` | 0.080 to 0.081 s | 0.20 s | 6.58 / 8.09 m |
| `geofence` | `GEOFENCE` | 0.011 to 0.071 s | 0.20 s | 4.06 / 5.44 m |
| `steer_freeze` | `STEER_TRACKING` | 0.25 s after the freeze shows, which took 0.53 to 3.93 s | 1.0 s | 7.28 / 13.93 m |

- **Coverage.** Each row covers 3, 5 and 8 m/s, twice each.
- **Speed and order.** The 8 m/s tier was at 7.74 m/s when the fault
  fired. Nothing tripped before its fault, and no fault tripped a different
  check first.
- **Clean laps.** The five clean laps on `rules_autocross` seeds 1 to 5
  (274 to 492 m) completed with no trip.
- **`odom_nan_v8`.** It caught `EKF_DIVERGED` on both runs. That is the
  first campaign's mid-drive stop, which did not recur.
- **`PERCEPTION_STALE`.** The new check never fired in any of the 106 runs,
  so it did not false-trip a clean lap or beat any fault's own check.

### Harness rerun: `controller_pause_v3`

The official row `controller_pause_v3_r2` scored `no_fault`.

- **What happened.** The car drove the oval normally at its 3.0 m/s
  command, with no trip and no stall. The fault came due at 32.1 s, gated
  on 0.95 x 3 = 2.85 m/s, and `fault_injector` logged "controller_pause is
  due but waits for 2.85 m/s: the plant is at 2.84 m/s". Truth speed held
  2.83 to 2.84 m/s until the 60 s cap.
- **Why it held 2.84.** Pursuit kept about 0.04 rad of steer on this run's
  straights. With the proportional pedal's steady-state error, that
  settled the car 0.04 m/s below the 2.88 m/s every other 3 m/s run
  reached, so the gate left about 1% of margin.
- **The fix.** `analyze_run.py` already counts a run at speed from 90% of
  `v_max`. #348, merged after this campaign as `9867a6f2`, lowers the
  runner's default gate to 0.92. It changes only `run_faults.sh`'s default,
  its test and the fault README, not the stack.
- **The rerun.** The coordinator approved rerunning the whole shard
  (`CASES=controller_pause SPEEDS=3 REPEATS=2`) at the same commit with
  only `AT_SPEED=0.92`. `AT_SPEED` is a matrix variable, not `EXTRA`, so
  the rows carry no overrides. Nothing else was rerun: every other row
  fired under the stricter 0.95 gate.

| Row | Speed gate | Result | Speed at fault | At speed | Trip latency | Stop / allowance | Passed |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `controller_pause_v3_r1` | 0.95 (official) | caught `CMD_STALE` | 2.88 m/s | yes | 0.281 s | 1.99 / 2.57 m | yes |
| `controller_pause_v3_r2` | 0.95 (official) | `no_fault`: car at 2.84 m/s | - | - | - | - | **no** |
| `controller_pause_v3_r1` | 0.92 (rerun) | caught `CMD_STALE` | 2.88 m/s | yes | 0.281 s | 2.05 / 2.57 m | yes |
| `controller_pause_v3_r2` | 0.92 (rerun) | caught `CMD_STALE` | 2.88 m/s | yes | 0.280 s | 1.99 / 2.57 m | yes |

Both rerun rows are in
[`controller_pause_v3-at092-results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-11-30-sim-v2-final/controller_pause_v3-at092-results.csv).

## Foreign traffic

No run took in another run's topics. Every slot was isolated by
construction:

| Machine | PID namespace | Network | `ROS_DOMAIN_ID` | Discovery | `GZ_PARTITION` / `GZ_IP` |
| --- | --- | --- | --- | --- | --- |
| hil | one container per slot | `--network none` | 61 to 64 | `LOCALHOST` | `sf-1` to `sf-4` / 127.0.0.1 |
| red-mesa | one `sudo unshare --pid --net` per shard | loopback only | 71 | `LOCALHOST` | `sf-red-mesa` / 127.0.0.1 |
| WSL | one `unshare --pid --net` per slot | loopback only | 81, 82 | `LOCALHOST` | `sf-wsl-1`, `sf-wsl-2` / 127.0.0.1 |

red-mesa is shared, so before every shard its worker checked, outside the
namespace, that no other `gz sim`, launch, runner or build was up.

[`foreign-check.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-11-30-sim-v2-final/foreign-check.csv)
checks every bag afterwards, gate, fault and rerun. All 108 bags (the 106
official runs and the 2 rerun runs) are clean:

- `/clock`, `/lhr/vehicle/odom_truth`, `/lhr/vehicle/odom` and
  `/lhr/mission/status` each had one publisher when the recorder
  subscribed. rosbag2 keeps one offered QoS profile per publisher in
  `metadata.yaml`.
- The `/clock` and odometry header stamps never go backwards.
- No launch log reports an unexpected initial Gazebo clock.

## Machines, speeds and wall time

| Machine | Setup | Slots | Runs | Speed per run (x real time) |
| --- | --- | --- | --- | --- |
| hil | Ubuntu 26.04, Docker `lhr-autonomy-dev`, 2x Xeon E5-2650 v4 (48 threads), Quadro M4000 | 4 containers | 43 faults and clean laps, plus the 2 rerun runs | 0.050 to 0.071 |
| red-mesa | Native Ubuntu 24.04, Ryzen 7 5800HS (16 threads), RTX 3060 Laptop | 1 | 5 MVP gate, 18 fault | 0.096 to 0.145 |
| black-ridge WSL | WSL2 Ubuntu 24.04, Ryzen 9 5950X (32 threads), RTX 4070 SUPER through D3D12 | 2 | 30 gate (campaign A), 10 fault | 0.098 to 0.170 |

- **Wall time.** The official runs took 3 h 53 min, from 18:02 to 21:55
  CST. The harness rerun overlapped the tail on a free hil slot, from 21:20
  to 21:55.
- **Balancing.** Two fault shards that had not started, `cmd_nan` v5 and
  v8, moved from hil's queue to WSL's to balance the end; their launch
  lines did not change.
- **Reruns.** There were no infrastructure reruns: no run crashed, hung or
  was cut short.
- **After the runs.** Combining and scoring took about an hour more. The
  gate bags now carry the cone topics, which makes reading them much
  slower.

## How it ran

- **Checkouts.** Each machine had a fresh clone at f8344034 in
  `~/sim-v2-final` with a standalone BobSim at its pin `999dc843`.
  `lhr_sim_fmu`'s own provenance check passed on every slot before its
  first run.
- **FMU.** Orion's FMU is
  `c684cd352036d2d86f4825a0a87f7f75ba872317b49b2c18bb58c83cc7adbee2`
  (BobLib `29359554`, vehicle `06295995474e...`), unchanged since
  `simulation/` and `vehicle/` did not change.
- **Matrix.** As in the first campaign, the 35 gate runs are the two runner
  campaigns in the [gate tools](../tools/gate/README.md#the-sim-v2-gate)
  at the default `IMU_SEED=1`, and the fault matrix is `run_faults.sh` with
  no variables.
- **Shards.** The three campaigns ran as 59 shards. At f8344034, the tools'
  own planners showed that the shards plan exactly the unsharded 35 + 71
  launch lines, `imu_seed` included.
- **Scoring.** All 35 gate folders were scored once by `score_gate.py`,
  and the 71 fault rows once by `summarize.py`, each with the full plan's
  `expected.txt`.

## Data

Nothing raw is committed. The combined campaign is on hil in
`~/sim-v2-final/autonomy/ros2/data/sim-v2-combined/`:

- `gate/`: the 35 run folders with bags, worlds and the scorer's output.
- `faults/`: the 71 bags with their launch arguments, logs and end files.
- `faults-with-harness-rerun/`: the rerun scoring.

Each machine keeps its shards and worker logs in
`~/sim-v2-final/autonomy/ros2/data/sim-v2-final/` (hil, red-mesa as gray,
WSL on black-ridge). The red-mesa and WSL copies are also on hil under
`.../data/remote/`. The rerun shard is
`.../data/sim-v2-final/shards/f-controller_pause-v3-at092/` on hil.
SharePoint upload is pending.

## #204 done-when

- **The Docker image runs on hil with GPU rendering, documented in
  `ros2/docker/README.md`.** Done. Four GPU containers ran at once here;
  the Docker README has the parallel, unattended setup.
- **The gate tools run the v2 matrix there unattended at the default
  `safety_lidar_timeout_s`.** Done, with one caveat. All 106 runs went at
  0.3 s, started detached. hil ran the fault cases and clean laps. The 35
  gate runs went to WSL and red-mesa, which run one FMU run about twice as
  fast. The gate runs on hil in the dry runs and the 11/29 smoke.
- **Team access to hil is sorted with whoever runs it.** Not verifiable by
  the agent that ran this. It used the `electric` operator account over the
  tailnet. Left for Gray.
