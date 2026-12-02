# FMU gate speed on hil (2026-12-02)

## Question

The FMU-plant gate runs at about 0.1x real time on hil and on the Orin, so
the 21-run gate takes about three hours. What do Gazebo's real-time pacing
and the CVODE tolerance cost, and how close can one run get to real time?

## Answer

- **The tolerance is the only knob that helps.** At 1e-5 instead of 1e-6, a
  run took 392 s instead of 519 s (1.32x), and the FMU solve per 20 ms step
  fell from 177 ms to 126 ms (1.40x, as #364 found standalone). The lap,
  cross-track error, EKF error and pose lag did not change.
- **Gazebo's pacing costs nothing measurable here.** Turning it off changed
  the run by 2 to 7 ms per step, inside the spread between the two stock
  runs.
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

For gate turnaround, running the 21 runs in parallel matters more than any
of these settings; hil has 48 threads for it. Per-run speed only matters
for the bench rig, where real hardware cannot wait for the plant.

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
  steps was not checked separately. The conclusion holds either way: with
  everything else at 28 ms per step, a 20 ms pacing floor cannot be what
  limits it on this machine. On a much faster machine it could start to.
- hil's cores are from 2016, so its per-run speed is a low bound, not what
  a current desktop would do.
- The Mac and cloud numbers are other people's runs with other FMU builds
  of the same pins, so the 6x is a lead, not a measurement.

## Data

On hil: `~/fmuspeed/autonomy/ros2/data/fmuspeed/<setting>/` (gate runs with
bags, timing reports with every step) and `~/fmuspeed.log`. SharePoint
upload pending.

## Files

- [`results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-speed-hil/results.csv): one row per setting.
- [`log.md`](log.md): what was run when.
- `fmuspeed.sh`, `fmuspeed_report.py`: the run and the table.
