# Tests

Results from bench, field and simulation tests of the autonomy stack: what
was tested, what passed, and the figures that show it. One folder per test
campaign. The raw data stays out of git.

```text
testing/
  <YYYY-MM-DD>-<name>/
    README.md      # question, result, method, provenance
    results.csv    # one row per run: settings and measured numbers
    log.md         # timestamped log kept during the test
    figures/       # the figures the README and slides use
    *.py           # the scripts that made those figures from the raw data
  tools/<name>/    # recording, run and scoring scripts (livox/, gate/, fault_injection/)
```

| Campaign | Question | Status | Data |
| -------- | -------- | ------ | ---- |
| [2026-10-04 Mid-360 acceptance](2026-10-04-mid360-acceptance/README.md) | Is the donated, dropped Livox Mid-360 good enough for the car, and how far does it see a cone? | Car sensor, provisional: endurance and connector checks not run | [SharePoint](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data/2026-10-04-mid360-acceptance) |
| [2026-10-26 FMU seeds](2026-10-26-fmu-seeds/README.md) | Does the FMU plant complete autocross seeds 1 to 5 with LiDAR and EKF? | 5/5 verified laps; seed 2 has a shutdown error | [SharePoint](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data/2026-10-26-fmu-seeds) |
| [2026-10-28 MVP gate](2026-10-28-mvp-gate/README.md) | Does the full stack, with no ground-truth shortcuts, pass every gate run in Gazebo? | Pass, 18 of 18 (11/1), and 18 of 18 again with camera fusion; skidpad waived | Upload pending |
| [2026-11-07 FMU on red-mesa](2026-11-07-fmu-gazebo-red-mesa/README.md) | Can the FMU drive the Gazebo car fast and reliably enough for the Sim v2 gate? | Not yet: completes laps with #222 pacing, but about one sixth of real time and parallel runs fail on one machine | On red-mesa, upload pending |
| [2026-11-08 Mid-360 and fusion](2026-11-08-mid360-fusion-gate/README.md) | Does the gate select both sensors and preserve baselines? | Automated checks pass; Mac default timeout fails. At 1.5 s seed 1 passes, acceleration fails stay-stopped. Official machine evidence pending | In the Mac container, upload pending |
| [2026-11-08 side classifier fixes](2026-11-08-side-classifier-fixes/README.md) | Do narrow boundaries stay separate and bad initial labels recover? | Regressions pass; combined stack passes 15/15 autocross and 3/3 acceleration repeats at the Mac diagnostic timeout | In the Mac container, upload pending |
| [2026-11-08 LiDAR mount study](2026-11-08-lidar-mount-study/README.md) | Where on Orion should the Mid-360 go, and at what angle? | Upside down inside the main hoop at 7° nose down, bracket 4 to 10°. Sim A/B: all mounts pass 6/6; 6 and 7° tie, 8° maps cones 3 m later. Field check pending | 10/4 capture on SharePoint; sim A/B on red-mesa, upload pending |
| [2026-11-08 camera mount study](2026-11-08-camera-mount-study/README.md) | Where should the ZED 2i sit relative to the hoop-mounted Mid-360? | Simulation uses (0.625, 0, 1.150) m at 5° nose down. The housing bottom clears the hoop top, but its top sits about 52 mm above it, outside the DT.2.3 envelope. Envelope review, bracket and helmet clearance remain open. | Original Notion study and revised working viewer |
| [2026-11-16 machine benchmark](2026-11-16-machine-benchmark/README.md) | Which machines can run the gate, how fast, and does the result depend on the machine? | All five finished machines pass 18/18 at 0.3 s with matching lap times; 0.24x to 0.81x real time; WSL works on NVIDIA, not Intel. Four at once: hil 2.7x gates per hour, all pass; black-ridge 1.8x, one stays-stopped flake | On each machine, upload pending |
| [2026-11-30 Sim v2 gate](2026-11-30-sim-v2-gate/README.md) | Does the stack pass the official Sim v2 acceptance? | Not fully. Gate 35/35 on the scorer, but 3 runs exceed the 100 ms FMU pose lag (a measurement artifact, fixed in #347). Faults 69/71 (70/71 rescored with #343): `odom_nan_v8_r2` stopped mid-drive on a frozen cone map | On hil, red-mesa and WSL, upload pending |
| [2026-11-30 Sim v2 final](2026-11-30-sim-v2-final/README.md) | Does the stack pass the official Sim v2 acceptance on the final main? | Pass, with one documented harness rerun. Gate 35/35 with pose lag at most 38 ms. Faults 70/71 official; the miss was the fault tool's speed gate (`controller_pause_v3_r2`, `no_fault`), and its shard passed 2/2 rerun at `AT_SPEED=0.92` | On hil, red-mesa and WSL, upload pending |
| [2026-12-02 Jetson AGX Orin benchmark](2026-12-02-jetson-orin-benchmark/README.md) | Does the gate pass on the car computer with the ARM FMU, and what do 30 W and the Python LiDAR detector cost? | Gate 21/21 with the FMU at MAXN (0.10x) and with Gazebo at MAXN (0.47x) and 30 W (0.29x). The Python detector keeps 81 to 99% of Mid-360 scans at MAXN, 69 to 83% at 30 W. 30 W needed a boot-order fix after the JetPack install | On jet-sone, upload pending |
| [2026-12-06 bench session](2026-12-06-bench-session/README.md) | Does the perception stack run on the live Mid-360 and ZED 2i on jet-sone and meet the #358 and #359 Bench Prep lines? | Kit for live sessions (launch, recorder, scorer). 12/6: both sensors and the stack ran live on jet-sone, nothing recorded or scored. Dry run on a 10/4 recording: the LiDAR path works, and the latency p95 line reads UNSURE until the detector tags its scan | Upload pending |
| [2026-12-08 BEVO cellular link](2026-12-08-bevo-cellular/README.md) | What can Orion's BEVO cellular link carry for autonomy while the car drives, and what e-stop heartbeat timeout does it allow? | UDP at 2 to 8 Mbit/s lost 0 of 87,500 packets. The Tailscale relay path caps TCP at 22.8 Mbit/s (raw cellular 63 up, 150 down). A TCP flood raised the ping RTT p50 from 46 to 195 ms. No reply gap was longer than 260 ms while BEVO answered, so a 0.5 to 1 s timeout would not have tripped falsely (limited data) | Upload pending |

## Simulator validation

These runs use simulated sensors and vehicle geometry, not physical hardware
acceptance. Their failed checks remain visible even when a change retains its
scope and defers the repair.

| Campaign | Question | Status |
| --- | --- | --- |
| [2026-11-08 native IMU fidelity](2026-11-08-native-imu/README.md) | Does Gazebo's actual IMU receive configured noise/bias, and what does it do to EKF error? | Native model/wiring implemented; historical noisy gate fails; current-branch runtime comparison pending |
| [2026-10-24 PR #133 integration](2026-10-24-pr133-integration/README.md) | Does the source integration preserve launch/fault behavior and drive under current scoring? | **Open:** replacement GPU seed-2 cone contact; default GPU LiDAR timeout fails on the test laptop |
| [2026-11-16 FMU integration review](2026-11-16-fmu-integration-review/README.md) | Can the combined FMU/lockstep launch start safely and route faults and timing observations? | 555 checks, no failures; three native-artifact skips. Production FMU driving remains unverified |
| [2026-11-19 extreme autocross on HIL](2026-11-19-extreme-hil/README.md) | How does the default stack handle all seven fixed courses? | Four of seven pass in the first campaign; decreasing-radius passes on repeat |
| [2026-11-29 skidpad on HIL](2026-11-29-skidpad-hil/README.md) | Does the skidpad pass the Sim v2 skidpad rows on the gate stack? | Pass, 3 of 3: 1.8 m stops, 0.49 m CTE, no contacts. Full default gate with skidpad: 21 of 21 |
| [2026-12-02 FMU gate speed on hil](2026-12-02-fmu-speed-hil/README.md) | What do Gazebo's pacing and the CVODE tolerance cost, how close can one FMU run get to real time, and how many runs fit on hil at once? | Tolerance 1e-5 is 1.32x faster with no change in driving; pacing made no clear difference (its cap never binds at 0.1x); real time is out of reach (205 ms per 20 ms step, 177 ms of it in the solver). 8 runs at once is the best throughput (26 runs an hour against 7), all isolated |
| [2026-12-02 FMU solver cost](2026-12-02-fmu-solver-cost/README.md) | Where does the FMU plant's solve time go: input jumps, CVODE's Jacobian, compile flags, the CPU? | Commands that change every step make CVODE crawl (88 internal steps per 20 ms step); holding them cuts the solve 4.3x, about half of it the jumps. The Jacobian is hard-coded dense in OpenModelica 1.27.1, compile flags change nothing, and half the CPU goes to one linear system. Same solver work on x86 and ARM; the solve is instruction-fetch bound |
| [2026-12-03 FMU plant real time](2026-12-03-fmu-realtime/README.md) | What makes the FMU plant run at real time on x86 with no loss of fidelity? | Two runtime edits in BobLib's exporter (LU reuse, Jacobian age 500) make it 3.25x faster within the solver's own error: 140.9 to 43.3 ms per 20 ms step, 0.46x real time. Tolerance 1e-5 gives 3.94x at a cost, so a person decides. The steering ramp buys no speed. BobLib #80 and #81 are slower with the same output |
| [2026-12-04 safety_node C++ port](2026-12-04-safety-cpp-port/README.md) | Does the C++ `safety_node` decide exactly what Python does on recordings, pass the gate and trip every fault case, and what does it cost on the Orin? | Identical decisions on every recording (184 runs on x86, 14 on the Orin, 0 ticks differ). C++ and Python both pass the gate 21 of 21 and the fault matrix 71 of 71. On the Orin the C++ node uses 12x less CPU per input |
| [2026-12-05 mission_manager C++ port](2026-12-05-mission-cpp-port/README.md) | Does the C++ `mission_manager` decide exactly what Python does on recordings, pass the gate and the fault matrix, and what does it cost on the Orin? | Identical decisions on every recording (113 runs on x86, 11 on the Orin, 0 ticks differ). C++: gate 21 of 21, fault matrix 71 of 71. Python on the same commit: gate 21 of 21. On the Orin the C++ node uses 10 to 11x less CPU per input |
| [2026-12-05 Orin compute headroom](2026-12-05-orin-headroom/README.md) | How much compute headroom does the car-side stack have on the Orin alone, on the wall clock, at MAXN and 30 W, and which nodes need porting or GPU offload? | 2.7 of 12 cores (MAXN) and 2.6 of 8 (30 W), about 11 / 9 W, no GPU, but no whole-stack headroom: `camera_lidar_fusion`'s thread saturates as the cone map grows and skips 11 to 22% of its autocross ticks. 1 / main-thread load: detector and track builder about 2x (detector deadline 1.1 to 1.2x), skidpad planner 1.8x, EKF 3.3 to 4x, pursuit and mission manager 5 to 6x, C++ `safety_node` 13x. Fusion first (port, image work to the GPU). A detector timer/pose race stalled 2 of 12 runs, fixed in #403 |

## Rules

- **Raw data is never committed.** Recordings run 50 to 100 MB per minute.
  Upload each campaign's whole data folder (recordings, ROS 2 bags, health
  logs, every figure) to SharePoint under
  [LHR Electric > Design > _VMS_ > Autonomous > Test Data](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data),
  in a folder named like the campaign folder here, and link it from the
  campaign README and the table above. While testing, the tools write to
  `~/lhr-test-data/<campaign>/` on the test laptop, and
  `~/lhr-test-data/current` points at the active campaign.
- **Check the upload.** A browser folder upload can put the contents
  straight into the target instead of inside a new folder, and can skip
  nested subfolders. Compare the file count and total size with the laptop
  before deleting anything. Upload a campaign once, when it is done:
  SharePoint keeps every replaced version.
- **Commit the figures you will present, not every figure.** The tools write
  two figures per run; pick the ones that carry the result. The rest stay
  with the raw data.
- **Write the log while you test.** Setup changes, faults, people walking
  through the scene, weather. A number without its conditions is not
  reusable.
- **Name runs by setting, keep repeats.** A repeat at the same setting gets
  a `_run<N>` suffix. A bad run moves to `raw/discarded/` with the reason in
  its name and a line in the log, instead of being deleted.
- **Record the clock state on the Jetson.** jet-sone runs at stock clocks
  unless someone pins them with
  [`jetperf`](../ros2/src/lhr_jetson/README.md), and pinned and stock
  timings are different measurements. Put `jetperf status` in the log and
  the README; the Orin benchmark scripts record it for you.
- **Measure, then trust the sensor.** If a reference measurement (a tape)
  disagrees with the sensor by a constant offset, say so and report both.
- **The README answers the question first,** in short, simple technical
  English, like the [simulation studies](../../simulation/docs/studies.md).
