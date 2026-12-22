---
campaign:
  question: >-
    What do Gazebo's pacing and the CVODE tolerance cost, how close can one
    FMU run get to real time, and how many runs fit on hil at once?
  status: >-
    Tolerance 1e-5 is 1.32x faster with no change in driving; pacing made no
    clear difference (its cap never binds at 0.1x); real time is out of reach
    (205 ms per 20 ms step, 177 ms of it in the solver). 8 runs at once is the
    best throughput (26 runs an hour against 7), all isolated
  table: simulator-validation
---
# FMU gate speed on hil (2026-12-02)

## Question

The FMU-plant gate runs at about 0.1x real time on hil and on the Orin, so
the 21-run gate takes about three hours. What do Gazebo's real-time pacing
and the CVODE tolerance cost, how close can one run get to real time, and
how many runs can hil run at once without them interfering?

## Answer

- **The tolerance is the only knob that helps.** At 1e-5 instead of 1e-6, a
  run took 392 s instead of 519 s (1.32x), and the FMU solve per 20 ms step
  fell from 177 ms to 126 ms (1.40x, as #364 found standalone). The lap,
  cross-track error, EKF error and pose lag did not change.
- **Gazebo's pacing made no clear difference, as expected.** Unpaced, the
  run took 507 s against 525 s and 513 s for the two stock runs, 2 to 7 ms
  per step. One run per setting cannot tell that from noise, and at 0.1x
  real time the 1.0 pacing cap never binds, so this test could not show
  what pacing costs.
- **Real time is out of reach with settings.** One 20 ms step takes about
  205 ms of wall time: about 177 ms in the FMU solve and about 28 ms in
  everything else (Gazebo, rendering, the coordinator, ROS). Everything else
  alone already exceeds the 20 ms budget.
- **The solve is 6x slower on x86 than on Apple Silicon.** The same BobSim
  and BobLib pins solved a step in 27 ms in an arm64 container on a Mac
  (11/28), 155 ms in a 4-core x86 cloud container (#364) and 177 ms here.
  CPU generation explains part of that, not all of it. How the exporter
  compiles the model (in BobLib's FMU export, upstream) is the first thing
  to check.

- **Eight runs at once is hil's best throughput.** 24 runs in batches of 4,
  8 and 12 all passed with no safety trips, and no run could reach another's
  processes. CPU contention still shifted the worst run at 12 (EKF error
  0.12 m against about 0.07 m, [below](#parallel-runs)); at 8 nothing moved.
  Eight at once finished 26 runs an hour against 7 one at a time; twelve
  saturated the CPU and fell back to 22. At eight, the full gate would take
  under an hour instead of three (an estimate, not a measured gate).

Per-run speed only matters for the bench rig, where real hardware cannot
wait for the plant. For gate turnaround, parallel runs are the lever.

## Results

One autocross seed 1 gate run per setting, in this order, at `1bda4219`.

| Setting | Pass | Run wall time | Sim speed | Wall time per 20 ms step | FMU solve mean / p95 | Everything else |
| --- | --- | --- | --- | --- | --- | --- |
| Stock (paced, tolerance 1e-6) | yes | 525 s | 0.094x | 208 ms | 179 / 366 ms | 28 ms |
| Pacing off | yes | 507 s | 0.098x | 201 ms | 174 / 345 ms | 27 ms |
| Tolerance 1e-5 | yes | 392 s | 0.126x | 155 ms | 126 / 271 ms | 28 ms |
| Both | yes | 393 s | 0.126x | 155 ms | 127 / 275 ms | 28 ms |
| Stock again | yes | 513 s | 0.096x | 203 ms | 175 / 346 ms | 29 ms |

| Setting | Lap | Max CTE | Max EKF error | Max pose lag |
| --- | --- | --- | --- | --- |
| Stock | 35.216 s | 0.200 m | 0.070 m | 38 ms |
| Pacing off | 35.217 s | 0.200 m | 0.070 m | 38 ms |
| Tolerance 1e-5 | 35.217 s | 0.201 m | 0.070 m | 38 ms |
| Both | 35.218 s | 0.202 m | 0.070 m | 38 ms |
| Stock again | 35.219 s | 0.201 m | 0.070 m | 38 ms |

Sim speed is from the gate and includes startup. Per-step times come from
the timing report's observed real-time factor, which covers stepping only;
"everything else" is the step's wall time minus the FMU solve. The solve
statistics cover every step of the run (about 2,480), not only the 4 to
5 m/s band the [lhr_sim_fmu timing report](../../ros2/src/lhr_sim_fmu/README.md#gazebo-timing-report)
uses for acceptance.

## Parallel runs

The same stock run, N copies at once, one container each.

| Runs at once | Pass | Per-run sim speed | Runs per hour | Laps | Max CTE | Max EKF error | CPU mean / peak | RAM peak | Load peak | GPU util peak / memory |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 (the two stock runs above) | 2/2 | 0.095x | 6.9 | 35.216-35.219 s | 0.200-0.201 m | 0.070-0.070 m | - | - | - | - |
| 4 | 4/4 | 0.070x | 19.9 | 35.216-35.255 s | 0.199-0.226 m | 0.070-0.076 m | 69% / 83% | 11 GB | 61 | 22% / 1.2 GB |
| 8 | 8/8 | 0.046x | 26.1 | 35.215-35.218 s | 0.199-0.203 m | 0.068-0.072 m | 87% / 96% | 20 GB | 155 | 35% / 2.3 GB |
| 12 | 12/12 | 0.026x | 21.7 | 35.216-35.312 s | 0.199-0.240 m | 0.069-0.121 m | 93% / 99% | 28 GB | 243 | 38% / 3.5 GB |

- **The CPU is the limit.** Twelve runs saturate it and finish fewer runs an
  hour than eight. RAM and the GPU never come close.
- **The runs are isolated.** No run tripped safety or ended in an
  emergency. `run_gate.sh`'s cleanup kills every `gz sim`,
  `parameter_bridge` and launch parameter process it can see, and inside a
  container it can see only its own: during the 4-run batch each container
  saw one `gz sim`, one `ros2 launch` and about 31 processes, had only a
  loopback interface, and had its own IPC namespace, `/tmp`, Gazebo
  partition and ROS domain. Each run writes to its own folder of the shared
  worktree.
- **Load still moves the driving.** One run at 4 lapped 0.04 s slower with
  0.03 m more cross-track error. One run at 12 lapped 0.1 s slower with
  0.04 m more cross-track error, and its max EKF error rose to 0.121 m
  against 0.068 to 0.076 m in the other 23 runs, about 70% more (the gate's
  limit is 0.5 m). All passed. Lockstep holds Gazebo for the plant, not for
  the stack's nodes, so a starved node answers later in sim time. At 8 every
  run matched the solo runs: laps to 3 ms, EKF error 0.068 to 0.072 m. A
  saturated batch is slower and also less like a solo run, a second reason
  to stop at 8.
- **Never run `run_gate.sh` on the hil host itself while containers run.**
  On the host its cleanup sees every container's `gz sim` and kills them
  all.

## Method

[`fmuspeed.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-speed-hil/fmuspeed.sh)
makes a scratch worktree at `1bda4219` (the commit of the
[Orin benchmark](../2026-12-02-jetson-orin-benchmark/README.md)), copies in
BobSim at its pin and the matching FMU artifact, builds in the autonomy dev
image and runs one gate run per setting in the same container:
`run_gate.sh` with `SEEDS=1 REPEATS=1` and no acceleration or skidpad, so
the gate stack from `stack.args` (FMU plant, LiDAR and stereo fusion, EKF,
safety). `timing_report` from `lhr_sim_fmu` records every FMU step beside
it. The settings are edits to the scratch worktree: `<real_time_factor>` in
the world SDFs (0 is unpaced in gz-sim) and the tolerance in
`lhr_sim_fmu/plant.py`, which loads from the source tree under the
symlinked build. They are put back at the end.
[`fmuspeed_report.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-speed-hil/fmuspeed_report.py)
writes the table and `results.csv`.

[`fmupar.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-speed-hil/fmupar.sh)
reuses that worktree with the stock settings and starts N containers at
once (ROS domain 80 + i, partition `fmupar-<i>`, `--network none`), each
running the same single gate run, while a sampler logs host CPU, memory,
load and GPU every 15 s. Batches of 4, 8 and 12 ran one after another.
[`fmupar_report.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-speed-hil/fmupar_report.py)
writes the parallel table and `parallel.csv`. Runs per hour is batch size
times 3600 over the slowest run in the batch.

## Setup

- hil: two Xeon E5-2650 v4 (24 cores, 48 threads, 2.2 GHz, turbo to
  2.9 GHz, governor `schedutil`), 64 GB DDR4 in 4 of 8 channels, Quadro
  M4000 (8 GB). Gazebo renders on the GPU.
- Docker image `lhr-autonomy-dev` (built 11/16), `--network none`, its own
  ROS domain and Gazebo partition. Nothing else ran on hil.
- FMU `c684cd352036` (BobSim `999dc84`, BobLib `2935955`), the same model
  hash as the Orin's ARM build of this commit.

## Caveats

- One run per setting, one course. The two stock runs differ by 12 s (2%).
- Whether gz-sim honored `real_time_factor` 0 during lockstep's batched
  steps was not checked separately. If it did not, pacing may still hide
  in the 28 ms of everything else, but that caps what it could ever save
  here at about 14% of a step. On a much faster machine it could matter
  more.
- The parallel batches are one course, one run per container, and the
  full-gate time is extrapolated from them. A real 21-run sharded gate on
  hil has not been run.
- hil's cores are from 2016, so its per-run speed is a low bound, not what
  a current desktop would do.
- The Mac and cloud numbers are other people's runs with other FMU builds
  of the same pins, so the 6x is a lead, not a measurement.

## Data

On hil: `~/fmuspeed/autonomy/ros2/data/fmuspeed/<setting>/` (gate runs with
bags, timing reports with every step), `.../data/fmupar/n<N>/` (one folder
per container, `host.csv` from the sampler), `~/fmuspeed.log` and
`~/fmupar.log`. SharePoint upload pending.

## Files

- [`results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-speed-hil/results.csv): one row per setting.
- [`log.md`](log.md): what was run when.
- [`parallel.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-speed-hil/parallel.csv): one row per run, solo and parallel.
- `fmuspeed.sh`, `fmuspeed_report.py`: the settings runs and their table.
- `fmupar.sh`, `fmupar_report.py`: the parallel batches and their table.
