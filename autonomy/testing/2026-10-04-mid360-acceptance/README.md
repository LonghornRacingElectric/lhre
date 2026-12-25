---
campaign:
  question: >-
    Is the donated, dropped Livox Mid-360 good enough for the car, and how far
    does it see a cone?
  status: >-
    Car sensor, provisional: endurance and connector checks not run
  data: >-
    [SharePoint](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data/2026-10-04-mid360-acceptance)
---
# Mid-360 acceptance test, 2026-10-04

## Question

A UT lab donated a Livox Mid-360 that had been dropped hard at least once.
Is it good enough to be the car's LiDAR, and how far does it see a cone at
the height it would sit on the car? The checks and pass lines come from the
LiDAR Test Plan in the Notion wiki.

**Data:** raw recordings, ROS 2 bags of every run, setup photos and every
figure are on SharePoint:
[Test Data > 2026-10-04-mid360-acceptance](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data/2026-10-04-mid360-acceptance).

## Result

**Car sensor, provisional.** The optics, the scan, and the data link are
healthy. The 60 minute endurance run and the connector wiggle test were not
run, so the verdict is not final.

- **No sign of drop damage.** 200,000 points/s for about 3 hours of
  streaming, with packets lost only during host-side outages (below). Walls
  and ceiling are flat to 0.5 to 0.7 cm, a room corner measures 89.7°, and
  the point cloud agrees with IMU gravity to 0.3°.
- **Pass line, small cone at 10 m (at least 50 points in 5 s):** 103 in the
  garage, a pass. Outdoors under full overcast, 46, 49 and 51 in three runs
  (average 49, a marginal fail), and 65 as the light faded.
- **Daylight costs range.** Under cloud, with no direct sun, small-cone hits
  at 9 to 10 m are about half of the garage count. The points that do return
  are as bright as indoors, so ambient light is dropping the weak returns.
  Direct sun was not tested and will be worse.
- **Useful range for a small cone in daylight is about 8 m frame by frame,
  10 to 12 m with stacking.** At 7.7 m the cone is in 99% of 0.1 s frames.
  At 10.3 m it is in about 60%, at 15.3 m in 34%, at 17.9 m in 14%.
- **The near field is blind at this mount.** With the sensor 0.58 m up and
  tipped 0.9° toward the cones, a small cone is fully in view only from
  about 3.9 m (4.4 m if level). It is not visible at all at 1.4 m.
- **Pitch matters.** The same 5 m cone got 433 points in 10 s with the
  sensor tipped 2.5° up on the cone side and 935 when level. The tilt put the
  bottom of the cone out of view.
- **Gyro bias fails the plan's 1 °/s limit and moves with temperature:**
  X axis -1.2 °/s at 46 °C, -2.8 °/s at 57 °C, -4.3 °/s at 66 to 68 °C.
  Stable at a fixed temperature, so the EKF can estimate it, but not as a
  one-time calibration.

![Points on the cone per frame against range](figures/summary_points_vs_range.png)

![How often one frame sees the cone](figures/summary_frames_hit_vs_range.png)

### What it means for the design

- Perception has to stack frames with odometry to see small cones past
  about 8 m in daylight, and the camera has to carry range beyond 10 to
  12 m.
- Mount height and pitch set the near-field blind zone and the point count,
  so they are design numbers. Put them in `vehicle.yaml` with the other
  sensor mounts.
- Cones disappear under the field of view as the car reaches them, so the
  track builder keeps cones it saw earlier.
- State estimation estimates the gyro bias online.
- `lidar_cone_detector` keeps its simulated-LiDAR settings: it drops
  everything within 15 cm of the ground, which held 31 to 71% of the hits on
  a small cone here, and it accepts 1-point clusters. Retune both on this
  test's ROS 2 bags (see
  [ros2/README.md](../../ros2/README.md#lhr_lidar_cone_detector-lidar_cone_detector)).

### Results by range

Points per 0.1 s frame. All runs 10 s (20 s past 12 m), sensor level, no
packets lost in any logged run. Full table:
[results.csv](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-10-04-mid360-acceptance/results.csv).

| Range | Large cone, garage | Small cone, garage | Small cone, outdoors | Large cone, outdoors (dusk) |
| ----- | ------------------ | ------------------ | -------------------- | --------------------------- |
| 1.4 m | 10.4, top 14 cm only | not visible | not visible | 11.4, top only |
| 2.7 m | 15.3 | 5.8, top only | 5.5, top only | 16.4 |
| 3.9 m | 12.1 | 6.0 | 6.2 | 12.5 |
| 5.2 m | 9.3 and 9.5 (repeat) | 5.4 | 4.6 | 8.5 |
| 6.5 m | 6.9 | 4.0 | 3.7 | 7.0 |
| 7.7 m | 5.4 | 3.4 | 2.4 | 4.4 |
| 9.0 m | 4.0 | 2.4 | 1.3 | 3.5 |
| 10.3 m | 3.4 (162 in 5 s) | 2.1 (103 in 5 s) | 0.9 to 1.3 (46 to 65 in 5 s) | 2.4 (113 in 5 s) |
| 11.5 m | 1.7 | 1.2 | 0.95 | 1.7 |
| 15.3 m | | | 0.41 | 0.49 |
| 17.9 m | | | 0.14 | 0.65 |

The cone as the sensor sees it, 10 s of points:

| Large cone, 5.2 m | Small cone, 5.2 m | Large cone, 5.2 m, tipped 2.5° |
| ----------------- | ----------------- | ------------------------------ |
| ![Large cone at 5.2 m](figures/cone_05m_level_silhouette.png) | ![Small cone at 5.2 m](figures/small_5p08m_level_silhouette.png) | ![Large cone at 5.2 m with the sensor tipped](figures/cone_05m_level_try1_silhouette.png) |

| Small cone, 10.3 m, garage | Small cone, 10.3 m, outdoors |
| -------------------------- | ---------------------------- |
| ![Small cone at 10.3 m in the garage](figures/small_10p16m_level_silhouette.png) | ![Small cone at 10.3 m outdoors](figures/small_out_10p16m_level_run2_silhouette.png) |

| Garage, cone at 5.2 m | Outdoors, small cone at 15.3 m |
| --------------------- | ------------------------------ |
| ![Top-down view of the garage](figures/cone_05m_level_overview.png) | ![Top-down view outdoors](figures/small_out_15p16m_level_overview.png) |

### More from the data

Made by [learnings.py](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-10-04-mid360-acceptance/learnings.py)
from the raw recordings.

**Gyro bias follows temperature.** X axis -1.2 °/s at 46 °C to -4.3 °/s at
68 °C, easing back above 70 °C. Y and Z stay near 0 and +1 °/s. Log the core
temperature with every IMU number, and estimate the bias online.

![Gyro bias against core temperature](figures/gyro_bias_vs_temp.png)

**More light, fewer hits at range.** Small-cone body hits under overcast fall
23, 35, 49 and 57% below the garage at 6.5, 7.7, 9.0 and 10.3 m. At dusk
the large cone loses 12 to 27% over the same ranges, and the same 10.3 m spot lost 44% instead of 57% six
minutes later as the light faded. Direct sun is not tested and will be worse.

![Cone-body hits outdoors against the garage](figures/daylight_penalty.png)

**Mount height sets the blind zone.** The bottom of the field of view sits
7.6° below the sensor (spec: 7°). Level at 0.58 m, the whole small cone is in
view from 4.4 m and its top from 1.9 m. Each 10 cm of height adds about
0.75 m of blind zone. Pitching 3° down brings the whole cone in from 3.1 m.
The measured points sit on the curves for the pitch they were taken at.

![Near-field blind zone against mount height and pitch](figures/mount_height.png)

**How long to look.** Time to see a small cone in 95% of windows, with at
least 3 points: 0.1 to 0.2 s out to 7.7 m in both places, then 0.4 s (garage)
and 0.7 s (overcast) at 10.3 m, 1.8 s at 15.3 m, 3.6 s at 17.9 m. At the
40 km/h cap the car covers 5.6 m in 0.5 s. The repo's `lidar_cone_detector`
accepts 1-point clusters, a setting from the clean simulated LiDAR that real
data will not support.

![Stacking time needed against range](figures/frames_to_detect.png)

**The session.** 200,000 points/s whenever the link was up. Every gap was
host-side: nine 5 s USB adapter dropouts and three power events. The core
temperature levels off near 66 °C in the garage and climbs to 72 °C outdoors.

![Throughput and core temperature across the session](figures/session_timeline.png)

### Not run yet

- 60 minute endurance, then tap, flex and shake the connector while
  streaming. The longest clean stretch was 32 minutes (15:52 to 16:25).
- IMU axis rolls and the visual inspection (window, pins, bearing noise).
- Range bias against a tape. The tape was read 10 to 18 cm short of the
  sensor at every position, a constant offset in how it was laid, so
  distances here are the sensor's.
- The 3° down-tilt series, direct sun, and the sun inside the field of view.

### Faults that were not the sensor

- The Mac's USB Ethernet adapter re-enumerated nine times, each a 5 s gap.
  It never landed inside a recording.
- The bench supply cut its output once outdoors (0 V, 0 A). Restarting it
  restored the sensor.
- The Mac went to sleep on battery and stopped the streamer. Run it under
  `caffeinate`.

## Method

- **Setup.** Sensor on a stand 0.58 m above the floor, levelled with the
  IMU to within 1.4°. Cones placed on a line behind the sensor (bearing
  180°), at 50 inch steps by tape to 450 in, then 597 and 697 in. Garage first, then the driveway in front
  of it. Host: a MacBook on a USB Ethernet adapter at 192.168.1.50, sensor at
  192.168.1.134.
- **Recording.** [`tools/livox/`](../tools/livox/README.md) talks to the
  sensor directly over its UDP protocol (no ROS on the Mac), streams to
  Foxglove, and records each position to MCAP and `.npz` on demand.
- **Finding the cone.** Level the cloud with IMU gravity, keep points 3 to
  80 cm above the floor, cluster on a 10 cm grid, and take the cone-shaped
  cluster nearest the expected range. Past 12 m, the cone is also checked
  against a run with the cone elsewhere, to rule out bushes and curbs.
- **Metrics.** Points on the cone per 0.1 s frame (the sensor's 10 Hz
  frame), the share of frames with at least one hit, and points in the
  first 5 s (the test plan's pass line).
- **Lighting.** Garage: indoor light. Outdoors 16:46 to 17:13: overcast, 84%
  low cloud, 0 W/m² direct and about 110 to 250 W/m² diffuse (Open-Meteo for
  the Pickle Research Campus), sun 30° up at 244°, off to the side. Outdoors
  17:14 to 17:27 (large cone): dusk.
- **Cones.** Small: FSAE small cone, 325 mm. Large: orange, about 52 cm
  measured, type not confirmed.

## Provenance

- Unit: Mid-360 S/N 47MCN860030034, firmware 13.18.2.40, loader 13.17.99.20.
- Date: 2026-10-04, 14:24 to 17:29 CDT. Timestamped log: [log.md](log.md).
- Crew: Gray Marshall ran the test. Tanush Chauhan placed and measured the
  cones and talked through every run. Sol Mahajan stopped by to help.
- Raw data on SharePoint,
  [LHR Electric > Design > _VMS_ > Autonomous > Test Data > 2026-10-04-mid360-acceptance](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data/2026-10-04-mid360-acceptance)
  (3.7 GB): per-run MCAP and `.npz` in `raw/` (health logs in `raw/health/`,
  bad runs in `raw/discarded/`), ROS 2 bags of every run in `ros2/`, every
  figure in `figures/`, setup photos in `Pictures/`, plus `runs.csv`,
  `notes.md` and the session settings.
- Earlier bench run (2026-09-27, Tanush Chauhan): LiDAR Test Plan page in
  the Notion wiki.
