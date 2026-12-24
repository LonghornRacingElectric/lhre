---
campaign:
  question: >-
    Does IMU attitude make the LiDAR ground estimate better than the plane fit
    alone (#464)?
  status: >-
    Add the IMU as a fallback only (hybrid). Where the fit works, the hybrid
    gives the plane's numbers. When the ground goes thin after the start, it
    keeps 0 false cones and 98 to 100% recall, while the plane falls back to
    the band (83 to 92% recall). IMU only fails in sim: up to 2.6 deg of tilt
    error from accelerometer bias and grade. On the bench it is mixed, because
    the bench band is wrong for the tripod. Sim without the FMU, local CPU, no
    Orin timing
  data: >-
    Sim: made by the script. Bench:
    [SharePoint](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data/2026-10-04-mid360-acceptance),
    copies on jet-sone in ~/bench/replay/bags
---
# Hybrid LiDAR ground estimate: plane fit plus IMU attitude

## Question

[#463](https://github.com/LonghornRacingElectric/lhre/issues/463) gave
`lidar_cone_detector` a ground plane that it fits to each scan from the LiDAR
points alone. [#464](https://github.com/LonghornRacingElectric/lhre/issues/464)
asks if IMU attitude makes that estimate better, enough to be worth it. It
compares three estimates:

1. **plane**: the production fit. After a rejected fit, the detector uses the
   fixed `base_link` band.
2. **imu**: the level plane from the IMU's roll and pitch. No fit.
3. **hybrid**: the production fit, seeded and checked by the IMU, with the
   IMU plane as the fallback.

## Answer

**Keep the plane fit, and add the IMU as its fallback (the hybrid). Do not
use the IMU alone.**

- **Where the fit works, the IMU adds nothing.** In braking, cornering, the
  stuck tilt and a 2% grade, plane and hybrid both give 0 false cones per
  scan and 100% recall, in every IMU seed.
- **When the ground goes thin, the hybrid is better.** With 3% or 1% of the
  ground returns, or only a 1.5 m strip along the car, the fit fails in 34 to
  83% of the scans. The plane then uses the band and gets 83 to 92% recall,
  with up to 0.75 false cones per scan. The hybrid uses the learned IMU plane
  and gets 98 to 100% recall and 0 false cones, in every seed.
- **In sim, the IMU alone is worse than the band.** Its level is off by the
  accelerometer bias (40 mg at 3 sigma in
  [autonomy.yml](https://github.com/LonghornRacingElectric/lhre/blob/main/vehicle/autonomy.yml),
  up to 2.3 deg) and by any road grade. Its p95 tilt error was 0.8 to
  1.6 deg in the median seed and up to 2.6 deg in the worst. It mapped 7 to
  67 false cones per scan in sim.
- **On the bench, the IMU alone is mixed.** The IMU and the floor disagree
  by 1.4 to 2.2 deg. Indoors the IMU detects the cone in
  100% of the scans, and the band in 1%. Outdoors it gives 8 to 9 false
  cones per scan against 18 to 19 for the band. But it detects the large
  cone in 39% of the scans, against 61% for the band. Two bench faults
  cause this, so it does not show that the IMU beats the band on the car:
  - The bench band is wrong for the upright tripod. Its `base_link` is the
    sensor frame 0.58 m down, not levelled. The floor tilts 1.2 deg
    (outdoors) to 2.0 deg (indoors) against it. The sensor sees the floor
    only past about 4.7 m, so the floor under each cone is 0.14 to 0.25 m
    above `base_link`. The band starts at 0.05 m, so floor returns near the
    cone get into it. Indoors, we infer that the cone then joins a floor
    cluster too large for the cone test. The IMU plane is 0.09 m up at the
    indoor cone, closer to the floor.
  - Bench false cones are mostly clutter. The true floor still gives 9 to
    18 per scan. Outdoors the IMU plane is 0.12 to 0.14 m above the floor
    under the cone. It cuts clutter and the low part of the cone, so it gets
    fewer false cones and fewer detections.
- **The hybrid needs fits to learn the IMU offset first.** Before 10 fits,
  it uses the band, as the plane does. On the bench, the tripod sensor sees
  so little floor that no fit passes, so the hybrid stays on the band there.
- **Cost:** the hybrid's ground step takes about 0.03 ms more CPU per scan
  than the plane (0.17 against 0.14 ms, median), plus about 0.05 ms for the
  IMU filter. This is local CPU in Docker on an Apple M5, not the Orin.

The follow-up to build the hybrid is
[#551](https://github.com/LonghornRacingElectric/lhre/issues/551).
The C++ core ([#412](https://github.com/LonghornRacingElectric/lhre/pull/412),
[#372](https://github.com/LonghornRacingElectric/lhre/issues/372)) must
carry the same ground model.

## Results

Sim: 10 IMU error seeds. Each cell gives the median, and the worst seed in
brackets. "Recall" is the cone detections as a percentage of the true-ground
run's detections on the same scans. A detection more than 0.5 m from every
real cone is a false cone.

| Case | Estimate | False cones per scan | Recall % | Fallback % | Tilt error p95, deg |
| --- | --- | --- | --- | --- | --- |
| braking | band | 17.30 | 70 | 100 | 1.50 |
| braking | plane | 0.00 | 100 | 0 | 0.00 |
| braking | imu | 39.71 (66.69) | 32 (17) | 0 | 1.22 (1.59) |
| braking | hybrid | 0.00 (0.00) | 100 (100) | 0 | 0.00 (0.00) |
| cornering | band | 34.39 | 56 | 100 | 1.21 |
| cornering | plane | 0.00 | 100 | 0 | 0.00 |
| cornering | imu | 50.17 (59.03) | 56 (36) | 0 | 0.78 (1.52) |
| cornering | hybrid | 0.00 (0.00) | 100 (100) | 0 | 0.00 (0.00) |
| stuck tilt | band | 47.50 | 19 | 100 | 1.25 |
| stuck tilt | plane | 0.00 | 100 | 0 | 0.01 |
| stuck tilt | imu | 33.22 (59.38) | 43 (1) | 0 | 0.82 (2.44) |
| stuck tilt | hybrid | 0.00 (0.00) | 100 (100) | 0 | 0.01 (0.01) |
| 2% grade | band | 15.61 | 72 | 100 | 1.12 |
| 2% grade | plane | 0.00 | 100 | 0 | 0.01 |
| 2% grade | imu | 46.42 (62.96) | 12 (3) | 0 | 1.56 (2.58) |
| 2% grade | hybrid | 0.00 (0.00) | 100 (100) | 0 | 0.01 (0.01) |
| braking, 10% ground | plane | 0.00 | 100 | 0 | 0.02 |
| braking, 10% ground | hybrid | 0.00 (0.00) | 100 (100) | 0 | 0.02 (0.02) |
| braking, 3% ground | plane | 0.00 | 92 | 34 | 0.75 |
| braking, 3% ground | hybrid | 0.00 (0.00) | 99 (99) | 34 | 0.08 (0.08) |
| braking, 1% ground | plane | 0.75 | 83 | 83 | 1.50 |
| braking, 1% ground | hybrid | 0.00 (0.00) | 100 (99) | 83 | 0.04 (0.07) |
| braking, strip only | plane | 0.07 | 84 | 82 | 1.50 |
| braking, strip only | hybrid | 0.00 (0.00) | 100 (98) | 82 | 0.04 (0.07) |

Bench: one cone in each recording. "Detected" is the percentage of scans
that detect it. "truth" is the floor fitted to the whole recording. The
plane falls back to the band in every scan, so the plane and hybrid columns
are also the band's numbers. "Ground under the cone" is the height of each
plane at the cone's position, in `base_link`. The band is at 0 m there.

| Recording | IMU against floor, deg | Plane fallback % | Ground under the cone, m, floor / imu | Detected %, truth / plane / imu / hybrid | False cones per scan, truth / plane / imu / hybrid |
| --- | --- | --- | --- | --- | --- |
| `cone_05m_level` (indoors, 5 m) | 2.24 | 100 (`too_few_points`) | 0.14 / 0.09 | 100 / 1 / 100 / 1 | 8.95 / 11.98 / 13.05 / 11.98 |
| `large_out_15p16m_level` (15.2 m) | 1.43 | 100 (`offset`) | 0.23 / 0.35 | 64 / 61 / 39 / 61 | 16.27 / 18.24 / 8.00 / 18.24 |
| `small_out_17p7m_level` (17.7 m) | 1.48 | 100 (`offset`) | 0.25 / 0.40 | 3 / 6 / 2 / 6 | 18.13 / 19.00 / 9.07 / 19.00 |

CPU per scan, median, in the sim braking case (120 scans, about 14,000
points each). Local: Docker (`lhre-372-build:local`, linux/arm64) on an
Apple M5 with 10 cores. Not the Orin.

| Estimate | Ground step, ms | Whole scan, ms |
| --- | --- | --- |
| plane | 0.14 | 1.7 |
| imu | 0.03 | 35.4 |
| hybrid | 0.17 | 1.7 |
| IMU filter, per scan (10 samples at 100 Hz) | 0.05 | |

The IMU-only whole scan is slow because its false ground returns cluster
into thousands of points. CPU time is per thread. A first run of the same
cases, while another container used about 2 cores, gave 0.16 and 0.20 ms
for the plane and hybrid ground steps. Take the CPU numbers as good to
about 15%. The [log](log.md) has the full table, with all
the thinned cases, the band, the true-ground reference and every bench
variant. [`results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-18-hybrid-ground/results.csv)
has one row per run.

## Method

[`ground_estimates.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-18-hybrid-ground/ground_estimates.py)
does all of it. Each estimate replaces only the detector's `_plane_heights`.
The crop, range filter, stacking, clustering and cone test are the
production node's own, at its default parameters. The production detector
does not change in this PR.

**The estimates.**

- **plane** calls `fit_ground_plane` with the node defaults.
- **imu** runs a complementary filter on the IMU. The gyro carries the
  attitude. The accelerometer pulls it toward gravity with a 1 s time
  constant, after the script removes the car's own acceleration (from
  odometry speed and yaw rate). A sample does not pull when the remainder is
  more than 5% from 1 g. The gyro bias is the mean over the 2 s still start.
  The script gives the filter the true speed and acceleration, so the imu
  numbers are its best case.
- **hybrid** subtracts the IMU plane from the scan, then runs
  `fit_ground_plane` on the remainder. So the IMU centres the candidate
  window, and the tilt limit (1.5 deg) applies to the fit's difference from
  the IMU. The mean of the first 10 accepted fits sets the IMU's level
  offset. Each later fit moves it by 2%, about 5 s at 10 Hz, so it follows a
  change of grade. After a rejected fit, the hybrid uses the IMU plane at
  that offset. Before 10 fits, it uses the band.

**Sim.** The FMU artifact is not on this machine, and building it needs the
OpenModelica simulation image. So the script drives `lhr_lidar_sim`'s
Mid-360 caster directly, with the body roll and pitch inputs that
[#462](https://github.com/LonghornRacingElectric/lhre/pull/462) added and
self-occlusion `surface` (its default). The body attitude follows a scripted
drive:

- Pitch is 0.25 deg per m/s² of deceleration: 1.5 deg at the 6 m/s² EBS
  floor, from #463. Roll is 1 deg/g, from #462. Both lag with a 0.1 s time
  constant (assumed).
- **braking**: 2 s still, 3 m/s² to 12 m/s, 2 s cruise, stop at 6 m/s².
  Cone edges 3 m apart every 5 m, and cones 6 m out every 10 m.
- **cornering**: the FSAE skidpad (9.125 m centre line, 16 inner and 13
  outer cones) at up to 10.4 m/s, 1.2 g.
- **stuck tilt**: 5 s at rest with 1 deg roll and 0.75 deg pitch, the FMU
  fault in #463.
- **2% grade**: the braking drive uphill. The ground is level to the body,
  but the IMU sees the grade.
- **thin ground**: the braking scans, with ground returns cut after the 2 s
  still start, to 10%, 3% or 1%, or to a 1.5 m strip along the car.

The IMU errors come from the `imu` block in `autonomy.yml`: bias, white
noise, and its 100 Hz rate. Each seed draws a new bias. The caster cloud is
the same for every seed.

**Bench.** The three 10/4 tripod recordings: the Mid-360 upright and still,
0.58 m up by tape, one cone each. The cone position is the
[acceptance](../2026-10-04-mid360-acceptance/README.md) table's
`range_center_m` and `bearing_deg`. The IMU is the Mid-360's own
`/livox/imu` (200 Hz). The "truth" floor is a fit to the lowest return in
each 0.5 m cell over the whole recording, trimmed to 5 cm. The floor shows
only past about 4.7 m (the -7 deg lower edge of the field of view at
0.58 m), so walls and clutter crowd the production fit's window. Outdoors the
fit settles above the floor and fails its 0.15 m offset limit. Indoors it
has too few candidates. The indoor floor fit has only 77 of 246 cells
inside 5 cm, so trust the indoor truth row less. The thinned bench cases
cut the ground as in sim, after the first 2 s of each recording.

## What this does not show

- **No FMU and no Gazebo.** The body motion is scripted, not the FMU's.
  Heave is zero, and the body turns about the `base_link` origin. A gate run
  with `plant:=fmu` is the check.
- **No crest and no crowded cone area.** The caster has flat ground only.
  The thin-ground cases stand in for both.
- **No Orin timing.** All CPU numbers are local. Time the hybrid on jet-sone
  with `jetperf status` in the follow-up.
- **The bench has no motion.** It shows the static IMU error and how the
  fit behaves with little floor. It cannot test braking or cornering.
- **Bench false cones are mostly clutter.** The true floor still gives 9 to
  18 per scan. Only the differences between estimates mean anything there.
- **No IMU fault.** A stuck or offset IMU would make the hybrid's 1.5 deg
  check reject good fits. [#551](https://github.com/LonghornRacingElectric/lhre/issues/551)
  asks for that test.
- **The imu filter gets perfect odometry.** A real one has wheel-speed error,
  so real imu numbers can only be worse.

## Rerun

In the autonomy image, with this worktree's `autonomy` mounted at
`/home/ubuntu/autonomy` and the three bags in `/data/bags`:

```bash
cd /home/ubuntu/autonomy/ros2
colcon build --symlink-install --packages-up-to lhr_perception lhr_lidar_sim
source install/setup.bash
cd ../testing/2026-12-18-hybrid-ground
python3 ground_estimates.py --bags /data/bags --seeds 10
python3 ground_estimates.py --summary   # the table only, from results.csv
```

The run takes 14.5 to 17 minutes on the Apple M5. The sim cloud, the IMU
seeds and the thinning are seeded, so the detection numbers repeat. CPU
times change from run to run. The script checks its attitude conventions and
its filter against a perfect IMU before it starts.

Since [#382](https://github.com/LonghornRacingElectric/lhre/issues/382), the
script runs the C++ detector core through its Python binding. So
`ground_cpu_ms_median` and `scan_cpu_ms_median` now time the C++ code plus the
binding. The committed `results.csv` and the CPU table above time the Python
detector. Do not compare the two. The other columns did not change: a run with
one seed gave the same values in all of its 115 rows.

## Provenance

- Code: `main` at 15ef2038 plus this folder.
- Image: `lhre-372-build:local`, `sha256:d4553e1d2126`.
- Bench bags, sha256: `cone_05m_level` 684e1d85…, `large_out_15p16m_level`
  a4af0d3b…, `small_out_17p7m_level` d383e77d….
- The run log and timestamps are in [log.md](log.md).
