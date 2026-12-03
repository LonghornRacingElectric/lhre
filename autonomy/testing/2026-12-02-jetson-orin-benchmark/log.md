# Log, 2026-12-02 Jetson AGX Orin benchmark

Times are Central. Machine: jet-sone, the loaned Jetson AGX Orin 64 GB dev
kit (#297).

- **Sun 11/29, 8:31 PM.** First MAXN campaign, Gazebo plant, at `1f4ee006`:
  21 of 21 in 38 min. A second at 9:17 PM with
  `TRACK_STYLE=rules_autocross`: 21 of 21 in 97 min. Detector replay at MAXN
  the same night. Superseded by the runs below on `1bda4219`.
- **Tue 12/1, 8:44 PM.** A campaign started on the 11/29 checkout (FMU
  before #335, no ROS isolation). Stopped at 8:48 PM; its results moved
  aside as stale.
- **8:47 PM.** `make -C simulation fmu` at `1bda4219` builds an aarch64
  `OrionFMI.fmu` in Docker (`fmu_sha256` `4628ad6a...`). Workspace rebuilt.
- **8:58 to 9:04 PM.** `lhr_sim_fmu` tests against that FMU: 109 of 110. The
  failure is the documented abrupt pull-away (nonlinear system 12557 near
  5.03 s), which x86 shows too.
- **11:21 PM.** FMU-plant gate started at MAXN, isolated: `ROS_DOMAIN_ID=74`,
  localhost discovery, own `GZ_PARTITION`, `GZ_IP=127.0.0.1`.
- **Wed 12/2, 2:13 AM.** FMU gate ends 20 of 21. `skidpad_r3` never drove:
  Gazebo's control service timed out at launch and `fmu_pose` exited
  ("Gazebo pose/control service, clock or FMU readiness is unavailable"),
  sim time 0.
- **2:17 AM.** `nvidia-jetpack` 7.2.2 installed (CUDA 13.2, cuDNN 9.20,
  TensorRT 11.4). Its one-shot Docker CE swap looped on a stale
  `docker.socket`; unstuck with `systemctl daemon-reload` and `reset-failed`.
- **2:20 to 3:35 AM.** A separate TensorRT inference test used the GPU. No
  gate ran meanwhile.
- **3:38 AM.** `skidpad_r3` moved to `stale-skidpad_r3-startup-flake` and
  rerun: passes (68.5 s sim, 620 s wall). FMU gate 21 of 21.
- **4:00 to 4:57 AM.** Unrelated ROS client library benchmarks in Docker. No
  gate ran meanwhile.
- **4:58 AM.** `nvpmodel -m 2`, reboot. The board came back reporting
  MODE_30W with all 12 cores at full clock: `nvpmodel.service` had failed at
  boot asking for another reboot. A 30 W campaign started at 4:59 was stopped
  at 5:00 and moved to `invalid-jet-30w-gazebo-not-applied`.
- **5:02 AM.** Cause: `nvidia-cdi-refresh.service`, added by the JetPack
  install's container toolkit, loads NVML at boot, which powers the GPU up
  before nvpmodel can apply the 30 W TPC mask. Drop-in
  `After=nvpmodel.service`, reboot: 30 W applies (cores 0-7 at 1.728 GHz, GPU
  612 MHz, TPC mask 240).
- **5:05 AM.** 30 W Gazebo campaign at `1bda4219`. 6:12 AM: 21 of 21 in
  67 min. Detector replay at 30 W, 6:12 to 6:15 AM.
- **6:17 AM.** `nvpmodel -m 0`, reboot. MAXN verified (all limits at max).
- **6:18 AM.** MAXN Gazebo campaign at `1bda4219`. 7:03 AM: 21 of 21 in
  45 min. Detector replay at MAXN, 7:03 to 7:06 AM.
- **1:41 PM.** GPU clock pinning test at MAXN (governor, three GPU floors,
  floor with rail-gating off, `jetson_clocks`, governor again). Clocks
  restored and verified after.
- **2:12 PM.** Garage idle test at MAXN (memory clock caps, `gdm` stopped,
  CPUs 4 to 11 offline, all three). Everything restored and verified after.
- **2:22 PM.** `jetperf` installed to `/usr/local/bin` with its systemd
  units; run, GPU-only, overlapping holds, `kill -9` and the units checked
  against the real clocks. Ends at stock.
- **2:46 PM.** Pinned repeat at `1bda4219`, from a clean checkout with this
  folder copied in. jet-sone idle and at stock. Detector replay under
  `jetperf run`, 2:46 to 2:50 PM.
- **2:50 PM.** `CLOCKS=full ./run_pending.sh gazebo`. 3:27 PM: 21 of 21 in
  37 min; `machine.txt` shows the full hold at both ends.
- **3:27 PM.** `CLOCKS=full ./run_pending.sh fmu`. 6:15 PM: 21 of 21 in
  168 min, no reruns. Clocks back to stock on exit (`jetperf status`).
