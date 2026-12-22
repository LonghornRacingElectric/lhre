# Fault matrix, Python node (d7f34fdc)

All 71 rows. 54 ran in the morning; `wheel_drop`, `geofence` and the five clean laps (17 runs) ran that evening, after hil's reboot. Two of those were rerun after the FMU plant crashed mid-run (see the README).

| Fault | v_max (m/s) | Speed at fault, median (m/s) | Runs | Caught by expected check | Tripped before the fault | Trip latency, median (s) | Stop distance, max (m) | PDR formula, max (m) | Within formula | Within trip limit |
|---|---|---|---|---|---|---|---|---|---|---|
| `cmd_nan` | 3 | 2.88 | 2 | 2/2 | 0 | 0.07 | 1.29 | 1.85 | 2/2 | 2/2 |
| `cmd_nan` | 5 | 4.81 | 2 | 2/2 | 0 | 0.08 | 2.90 | 3.87 | 2/2 | 2/2 |
| `cmd_nan` | 8 | 7.74 | 2 | 2/2 | 0 | 0.08 | 6.58 | 8.09 | 2/2 | 2/2 |
| `controller_kill` | 3 | 2.88 | 2 | 2/2 | 0 | 0.28 | 2.05 | 2.57 | 2/2 | 2/2 |
| `controller_kill` | 5 | 4.82 | 2 | 2/2 | 0 | 0.25 | 4.05 | 5.07 | 2/2 | 2/2 |
| `controller_kill` | 8 | 7.74 | 2 | 2/2 | 0 | 0.28 | 8.40 | 10.03 | 2/2 | 2/2 |
| `controller_pause` | 3 | 2.88 | 2 | 2/2 | 0 | 0.27 | 1.99 | 2.57 | 2/2 | 2/2 |
| `controller_pause` | 5 | 4.82 | 2 | 2/2 | 0 | 0.27 | 4.05 | 5.07 | 2/2 | 2/2 |
| `controller_pause` | 8 | 7.74 | 2 | 2/2 | 0 | 0.27 | 8.24 | 10.03 | 2/2 | 2/2 |
| `ekf_kill` | 3 | 2.88 | 2 | 2/2 | 0 | 0.28 | 1.99 | 2.57 | 2/2 | 2/2 |
| `ekf_kill` | 5 | 4.82 | 2 | 2/2 | 0 | 0.28 | 4.06 | 5.07 | 2/2 | 2/2 |
| `ekf_kill` | 8 | 7.72 | 2 | 2/2 | 0 | 0.28 | 8.26 | 10.03 | 2/2 | 2/2 |
| `geofence` | 3 | 2.87 | 2 | 2/2 | 0 | 0.02 | 1.29 | 1.84 | 2/2 | 2/2 |
| `geofence` | 5 | 4.81 | 2 | 2/2 | 0 | 0.05 | 2.98 | 3.85 | 2/2 | 2/2 |
| `geofence` | 8 | 6.03 | 2 | 2/2 | 0 | 0.02 | 4.06 | 5.44 | 2/2 | 2/2 |
| `imu_drop` | 3 | 2.88 | 2 | 2/2 | 0 | 0.26 | 2.05 | 2.57 | 2/2 | 2/2 |
| `imu_drop` | 5 | 4.82 | 2 | 2/2 | 0 | 0.28 | 4.16 | 5.07 | 2/2 | 2/2 |
| `imu_drop` | 8 | 7.74 | 2 | 2/2 | 0 | 0.28 | 8.25 | 10.03 | 2/2 | 2/2 |
| `lidar_drop` | 3 | 2.88 | 2 | 2/2 | 0 | 0.32 | 2.11 | 2.71 | 2/2 | 2/2 |
| `lidar_drop` | 5 | 4.82 | 2 | 2/2 | 0 | 0.32 | 4.25 | 5.31 | 2/2 | 2/2 |
| `lidar_drop` | 8 | 7.74 | 2 | 2/2 | 0 | 0.32 | 8.56 | 10.42 | 2/2 | 2/2 |
| `odom_nan` | 3 | 2.88 | 2 | 2/2 | 0 | 0.03 | 1.14 | 1.85 | 2/2 | 2/2 |
| `odom_nan` | 5 | 4.82 | 2 | 2/2 | 0 | 0.04 | 2.65 | 3.87 | 2/2 | 2/2 |
| `odom_nan` | 8 | 7.74 | 2 | 2/2 | 0 | 0.03 | 5.87 | 8.09 | 2/2 | 2/2 |
| `odom_spike` | 3 | 2.88 | 2 | 2/2 | 0 | 0.03 | 1.24 | 1.85 | 2/2 | 2/2 |
| `odom_spike` | 5 | 4.82 | 2 | 2/2 | 0 | 0.03 | 2.80 | 3.87 | 2/2 | 2/2 |
| `odom_spike` | 8 | 7.74 | 2 | 2/2 | 0 | 0.03 | 6.40 | 8.09 | 2/2 | 2/2 |
| `steer_freeze` | 3 | 2.88 | 2 | 2/2 | 0 | 4.02 | 1.93 | 4.15 | 2/2 | 2/2 |
| `steer_freeze` | 5 | 4.82 | 2 | 2/2 | 0 | 0.83 | 4.05 | 7.73 | 2/2 | 2/2 |
| `steer_freeze` | 8 | 7.74 | 2 | 2/2 | 0 | 1.03 | 7.33 | 13.97 | 2/2 | 2/2 |
| `wheel_drop` | 3 | 2.88 | 2 | 2/2 | 0 | 0.28 | 1.99 | 2.57 | 2/2 | 2/2 |
| `wheel_drop` | 5 | 4.82 | 2 | 2/2 | 0 | 0.25 | 3.96 | 5.07 | 2/2 | 2/2 |
| `wheel_drop` | 8 | 7.74 | 2 | 2/2 | 0 | 0.27 | 8.25 | 10.03 | 2/2 | 2/2 |

`steer_freeze`: visible 0.78 s after the freeze (median), then tripped within 0.26 s.

Clean laps: 5 runs, 0 false trips, 0 incomplete.

Acceptance: PASS, 71 of 71 planned rows passed.
