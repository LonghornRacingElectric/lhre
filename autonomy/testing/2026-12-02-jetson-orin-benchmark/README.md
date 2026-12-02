# Jetson AGX Orin benchmark, 2026-12-02

## Question

Does the gate pass on the planned car computer, the loaned Jetson AGX Orin
64 GB ([#297](https://github.com/LonghornRacingElectric/lhre/issues/297)),
with the FMU plant built for ARM
([#361](https://github.com/LonghornRacingElectric/lhre/issues/361)), and what
do the 30 W mode and the Python LiDAR detector cost on it?

## Answer

- **The Orin passes the default gate 21 of 21 on both plants and in both
  power modes.** FMU plant at MAXN, Gazebo plant at MAXN and at 30 W, all on
  `main` at `1bda4219`. Gazebo laps match the 11/16 machines within 0.02 s
  in both modes. FMU laps match the x86
  [Sim v2 final gate](../2026-11-30-sim-v2-final/README.md) within 0.02 s on
  14 of 15 autocross runs; `autocross_s3_r3` was 0.17 s slower, as far as it
  sits from its own repeats. The FMU pose lag peaks at 33 ms in every run
  (limit 100 ms). The result does not depend on the machine or power mode.
- **The aarch64 FMU builds with `make -C simulation fmu`** on the Orin and
  records provenance like the x86 artifact (`fmu_sha256` `4628ad6a...`,
  BobLib `2935955`, BobSim `999dc84`). `lhr_sim_fmu` passes 109 of 110
  against it; the failure is the documented abrupt pull-away that x86 shows
  too.
- **Speed: 0.10x real time with the FMU plant and 0.47x with Gazebo at
  MAXN; 30 W cuts Gazebo to 0.29x.** A full FMU gate takes about three hours
  on the Orin, so FMU campaigns belong on hil; the Orin is for checking the
  car computer.
- **Power during a Gazebo gate: 16.7 W mean at MAXN, 12.0 W at 30 W**, peaks
  21 to 23 W, junction at most 57 C, no over-current events where counted. These include
  the simulator; the car-side stack alone is
  [#363](https://github.com/LonghornRacingElectric/lhre/issues/363).
- **The Python `lidar_cone_detector` cannot keep up with the Mid-360 on its
  own.** Fed the 10/4 recordings at real time, it handles 81 to 99% of the
  10 Hz scans at MAXN and 69 to 83% at 30 W, at about 95 to 110 ms of CPU
  per scan: one full core. It is the first node to port
  ([#351](https://github.com/LonghornRacingElectric/lhre/issues/351)).
- **30 W silently failed after the JetPack install until a boot-order fix.**
  `nvpmodel -q` reported MODE_30W while all 12 cores ran at MAXN clocks
  ([below](#power-modes)). Check the applied limits, not the mode name.

## Results

One campaign per row, `run_gate.sh` defaults (autocross seeds 1 to 5 three
times, acceleration and skidpad three times each), commit `1bda4219`.

| Campaign | Plant | Mode | Gate | Speed (x real time) | Gate wall time | CPU busy | Board W mean / max | Max temp | Max EKF error / CTE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| jet-maxn-fmu | FMU | MAXN | **21/21** (one rerun) | 0.10 (0.09 to 0.11) | 192 min | 54% | 16.3 / 21.3 | 56.8 C | 0.125 / 0.349 m |
| jet-maxn-gazebo-1bda421 | Gazebo | MAXN | **21/21** | 0.47 (0.43 to 0.58) | 45 min | 57% | 16.7 / 21.3 | 57.3 C | 0.084 / 0.367 m |
| jet-30w-gazebo | Gazebo | 30 W | **21/21** | 0.29 (0.28 to 0.35) | 67 min | 72% | 12.0 / 22.7 | 51.9 C | 0.098 / 0.368 m |

Board W is the sum of the GPU_SOC, CPU_CV and SYS_5V0 rails from
`tegrastats`. The FMU campaign's `skidpad_r3` failed at startup (Gazebo's
control service timed out before sim time moved) and passed on rerun; see
the [log](log.md).
[`results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/results.csv)
has every run, and [`campaigns.md`](campaigns.md) has per-run lap deltas
against the 11/16 machines and per-process CPU.

The per-process tables in `campaigns.md` are not on-car numbers: under sim
time every node also pays for `/clock` and the simulated world shares the
CPU. Measuring the car-side stack alone is #363.

## Detector replay

The production `lidar_cone_detector` at its defaults, fed the three 10/4
Mid-360 acceptance recordings (stationary sensor) with `ros2 bag play
--clock` at 1x to 16x. Kept is processed ticks over the recording's 10 Hz
ticks.

| Recording | Kept at 1x, MAXN | Kept at 1x, 30 W | CPU per processed scan, MAXN / 30 W |
| --- | --- | --- | --- |
| `cone_05m_level` | 99% | 83% | 93 / 94 ms |
| `large_out_15p16m_level` | 98% | 75% | 106 / 110 ms |
| `small_out_17p7m_level` | 81% | 69% | 99 / 107 ms |

At 2x even MAXN keeps only 37 to 67%. Every rate is in
[`replay.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/replay.csv).

## Power modes

The board offers MAXN, 50 W, 30 W and 15 W. 30 W keeps cores 0 to 7 at
1.728 GHz (MAXN: 12 cores at 2.2 GHz), caps the GPU at 612 MHz (MAXN 1.3 GHz)
and gates half its TPCs. Modes that change the core count or TPC mask need a
reboot, and `nvpmodel.service` applies them at boot.

After `nvidia-jetpack` 7.2.2 was installed, that boot step failed: the
container toolkit's `nvidia-cdi-refresh.service` loads NVML at boot, which
powers the GPU up before nvpmodel runs, so the TPC mask can no longer be
set. nvpmodel then asks for another reboot, gets no answer and exits, and
`nvpmodel -q` still reports the requested mode. The fix is a drop-in at
`/etc/systemd/system/nvidia-cdi-refresh.service.d/after-nvpmodel.conf`:

```ini
[Unit]
After=nvpmodel.service
```

After any mode change, check that `nvpmodel -q --verbose` shows `REAL_VAL`
equal to `CONF_VAL`. Expected differences: `GPU_PWR_CNTL_EN` (overwritten
later in the same mode), GPU `MIN_FREQ` 0 (floors at 306 MHz) and
`-1`/INT_MAX meaning "max". The car computer needs the same check.

## Clock pinning

What holding the clocks up costs, and what it buys. A TensorRT FP16 detector
the size of YOLO-nano (from the GPU end-to-end study, kept outside this repo)
ran paced at 30 Hz. Each setting got 30 s idle, then 30 s paced, under root
`tegrastats` at 200 ms. MAXN, 2 Dec, 1:41 PM CT.

| Setting | Idle W | 30 Hz W | 30 Hz frame p50 / p99 |
| --- | --- | --- | --- |
| Governor (stock) | 6.15 | 7.26 | 4.91 / 5.38 ms |
| GPU floor 612 MHz | 6.13 | 7.64 | 2.91 / 3.40 ms |
| GPU floor 918 MHz | 6.11 | 8.02 | 2.19 / 2.44 ms |
| GPU floor 1300 MHz | 6.12 | 9.72 | 1.71 / 2.18 ms |
| GPU floor 1300 MHz, never powered off | 8.87 | 9.79 | 1.70 / 2.11 ms |
| `jetson_clocks` | 10.07 | 10.97 | 1.54 / 1.63 ms |
| Governor again | 6.14 | 7.25 | 4.87 / 5.16 ms |

- At camera rates the governor keeps the GPU at 306 MHz, which is why a
  1.25 ms frame takes 4.9 ms.
- Raising only the GPU floor costs nothing at idle: the GPU still powers off
  between bursts.
- `jetson_clocks` holds CPU, GPU and memory at max and turns GPU rail-gating
  off (`railgate_enable` 0). That is +3.9 W at all times: +2.4 W GPU, +1.2 W
  CPU, +0.3 W system.
- Max junction 46 C; the fan stayed on its thermal curve.

[`jetperf`](../../ros2/src/lhr_jetson/README.md) pins for the length of a
run instead, so none of this is paid at idle.

## Garage idle

What an idle Orin can shed without a reboot, with nothing running. MAXN,
desktop greeter up, 2 Dec, 2:12 PM CT. Each setting got 20 s to settle, then
45 s of root `tegrastats` at 200 ms.

| Setting | Total W | vs stock |
| --- | --- | --- |
| Stock | 6.08 | |
| Memory clock capped at 665 MHz | 5.44 | -0.64 |
| Memory clock capped at 204 MHz | 5.35 | -0.74 |
| Desktop (`gdm`) stopped | 6.11 | +0.03 |
| CPUs 4 to 11 offline | 6.09 | +0.01 |
| All three | 5.34 | -0.74 |
| Stock again | 6.13 | +0.05 |

- Stock is already near the floor. The GPU is powered off and idle cores sit
  in their deepest state, so the desktop and the core count cost nothing
  measurable (the two stock runs differ by 0.05 W).
- Only the memory clock moves it: about 0.6 W, a tenth. It costs bandwidth
  the moment anything runs, so it would be a parked-car setting, not a dev
  one.
- Suspend was not measured: `tegrastats` stops with the board, and waking it
  needs someone at the box.
- The larger garage savings are off the Orin, starting with powering down
  the sensors (Livox lists the Mid-360 at 6.5 W typical).

To rerun, with nobody on the desktop (it stops `gdm`):
`./garage_idle.sh && python3 garage_report.py ~/garage-idle`. It restores
every setting on exit.

## Method

- **Isolation.** Every campaign runs with its own `ROS_DOMAIN_ID`,
  `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`, its own `GZ_PARTITION` and
  `GZ_IP=127.0.0.1` (#350), and no live graph tools attached.
- **Gate.** [`run_pending.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/run_pending.sh)
  names the campaign after the current power mode and plant, holds a lock
  and resumes after a reboot. `CLOCKS=full` or `CLOCKS=gpu` holds the clocks
  through [`jetperf`](../../ros2/src/lhr_jetson/README.md) for the whole
  campaign (label suffix `-clocks-full`, `-clocks-gpu`), and a stock
  campaign refuses to start while someone else holds them. `jet_bench.sh`
  and `replay.sh` record `jetperf status` with every campaign.
  [`jet_bench.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/jet_bench.sh)
  is the 11/16 `bench.sh` protocol (machine record, `vmstat` every 5 s,
  `run_gate.sh` defaults) plus `tegrastats` every 1 s, per-process CPU every
  5 s ([`procsample.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/procsample.py))
  and the over-current counters. With `PLANT=gazebo` it removes
  `plant:=fmu` from a copy of `stack.args`: a diagnostic, not acceptance.
  [`fmu_gate.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/fmu_gate.sh)
  is the isolated FMU-plant launch.
- **Report.** [`jet_report.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/jet_report.py)
  writes `campaigns.md` from the campaign folders and the 11/16 results.
- **Replay.** [`replay.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/replay.sh)
  plays each recording at 1, 2, 4, 8 and 16x under its own ROS domain;
  [`replay_probe.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/replay_probe.py)
  counts scans in and detector ticks out.

To rerun, on the Orin with the workspace built: put the 10/4 recordings
(SharePoint, `2026-10-04-mid360-acceptance`) in `~/bench/replay/bags/`, then

```bash
cd autonomy/testing/2026-12-02-jetson-orin-benchmark
setsid nohup ./run_pending.sh gazebo > /dev/null 2>&1 < /dev/null &   # or ./fmu_gate.sh
CLOCKS=full setsid nohup ./run_pending.sh fmu > /dev/null 2>&1 < /dev/null &   # pinned
./replay.sh
jetperf run -- ./replay.sh MAXN-full   # pinned replay
python3 jet_report.py ~/bench/jet-maxn-gazebo > campaigns.md
```

Outputs go to `~/bench` (`BENCH` overrides it). `cpu_split.py` scales a
`procsample.py` CSV to cores at 1x real time.

## Setup

- JetPack 7.2 (Jetson Linux R39.2.1, Ubuntu 24.04, kernel 6.8) on the NVMe,
  then `nvidia-jetpack` 7.2.2. ROS 2 Jazzy native, per
  [GETTING-STARTED](../../ros2/GETTING-STARTED.md). Docker for
  `make -C simulation fmu`.
- fmpy is installed with `pip --user`; the system numpy 1.26.4 stays so apt's
  SciPy and OpenCV keep working. [`env.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/env.sh)
  points BobSim at this checkout.
- Gazebo renders headless on the GPU (`NVIDIA Tegra Orin (nvgpu)`), no
  `jetson_clocks`.

## Caveats

- One campaign per mode. Speeds varied little within each.
- Gazebo-plant campaigns are diagnostics: the acceptance gate uses the FMU.
- The MAXN Gazebo campaign has no over-current counts: the soctherm hwmon
  index changed after the reboot. `jet_bench.sh` now globs every hwmon.
- The scripts ran from `~/bench`; the copies here only make paths relative
  to the checkout. `jet_report.py` from here reproduces `campaigns.md` byte
  for byte, and `replay.sh` from here reran at MAXN with 81 to 99% kept again.
- Kept depends on how many scans the probe sees per run, so a single
  recording can move about 10 points between repeats.
- The replay recordings are stationary, so EKF and planning do no work in
  them.

## Data

Raw logs, bags and `tegrastats` logs are on jet-sone under `~/bench/`
(`jet-maxn-fmu`, `jet-maxn-gazebo-1bda421`, `jet-30w-gazebo`, `replay/`).
Clock pinning logs are in `~/gpu-e2e/results/pin/`, garage idle logs in
`~/garage-idle/`. SharePoint upload pending.

## Files

- [`results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/results.csv): one row per gate run, all three campaigns.
- [`replay.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-jetson-orin-benchmark/replay.csv): one row per recording and rate, both modes.
- [`campaigns.md`](campaigns.md): the `jet_report.py` output.
- [`log.md`](log.md): what was run when.
- `run_pending.sh`, `jet_bench.sh`, `fmu_gate.sh`, `env.sh`, `procsample.py`, `jet_report.py`, `replay.sh`, `replay_probe.py`, `cpu_split.py`: the scripts above.
- `garage_idle.sh`, `garage_report.py`: the garage idle test and its table.
