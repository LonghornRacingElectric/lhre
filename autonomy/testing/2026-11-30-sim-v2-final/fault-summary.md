| Fault | v_max (m/s) | Speed at fault, median (m/s) | Runs | Caught by expected check | Tripped before the fault | Trip latency, median (s) | Stop distance, max (m) | PDR formula, max (m) | Within formula | Within trip limit |
|---|---|---|---|---|---|---|---|---|---|---|
| `cmd_nan` | 3 | 2.88 | 2 | 2/2 | 0 | 0.08 | 1.35 | 1.85 | 2/2 | 2/2 |
| `cmd_nan` | 5 | 4.82 | 2 | 2/2 | 0 | 0.08 | 3.00 | 3.87 | 2/2 | 2/2 |
| `cmd_nan` | 8 | 7.74 | 2 | 2/2 | 0 | 0.08 | 6.58 | 8.09 | 2/2 | 2/2 |
| `controller_kill` | 3 | 2.88 | 2 | 2/2 | 0 | 0.28 | 2.05 | 2.57 | 2/2 | 2/2 |
| `controller_kill` | 5 | 4.82 | 2 | 2/2 | 0 | 0.28 | 4.05 | 5.07 | 2/2 | 2/2 |
| `controller_kill` | 8 | 7.74 | 2 | 2/2 | 0 | 0.28 | 8.40 | 10.03 | 2/2 | 2/2 |
| `controller_pause` | 3 | 2.88 | 1 | 1/1 | 0 | 0.28 | 1.99 | 2.57 | 1/1 | 1/1 |
| `controller_pause` | 5 | 4.81 | 2 | 2/2 | 0 | 0.28 | 4.05 | 5.07 | 2/2 | 2/2 |
| `controller_pause` | 8 | 7.74 | 2 | 2/2 | 0 | 0.28 | 8.24 | 10.03 | 2/2 | 2/2 |
| `ekf_kill` | 3 | 2.88 | 2 | 2/2 | 0 | 0.28 | 1.99 | 2.57 | 2/2 | 2/2 |
| `ekf_kill` | 5 | 4.82 | 2 | 2/2 | 0 | 0.28 | 4.15 | 5.07 | 2/2 | 2/2 |
| `ekf_kill` | 8 | 7.74 | 2 | 2/2 | 0 | 0.28 | 8.25 | 10.03 | 2/2 | 2/2 |
| `geofence` | 3 | 2.87 | 2 | 2/2 | 0 | 0.07 | 1.40 | 1.84 | 2/2 | 2/2 |
| `geofence` | 5 | 4.81 | 2 | 2/2 | 0 | 0.05 | 2.98 | 3.85 | 2/2 | 2/2 |
| `geofence` | 8 | 6.03 | 2 | 2/2 | 0 | 0.01 | 4.06 | 5.44 | 2/2 | 2/2 |
| `imu_drop` | 3 | 2.88 | 2 | 2/2 | 0 | 0.28 | 2.05 | 2.57 | 2/2 | 2/2 |
| `imu_drop` | 5 | 4.82 | 2 | 2/2 | 0 | 0.28 | 4.06 | 5.07 | 2/2 | 2/2 |
| `imu_drop` | 8 | 7.74 | 2 | 2/2 | 0 | 0.28 | 8.25 | 10.03 | 2/2 | 2/2 |
| `lidar_drop` | 3 | 2.88 | 2 | 2/2 | 0 | 0.32 | 2.11 | 2.71 | 2/2 | 2/2 |
| `lidar_drop` | 5 | 4.82 | 2 | 2/2 | 0 | 0.33 | 4.35 | 5.31 | 2/2 | 2/2 |
| `lidar_drop` | 8 | 7.74 | 2 | 2/2 | 0 | 0.33 | 8.56 | 10.42 | 2/2 | 2/2 |
| `odom_nan` | 3 | 2.88 | 2 | 2/2 | 0 | 0.03 | 1.20 | 1.85 | 2/2 | 2/2 |
| `odom_nan` | 5 | 4.82 | 2 | 2/2 | 0 | 0.03 | 2.55 | 3.87 | 2/2 | 2/2 |
| `odom_nan` | 8 | 7.74 | 2 | 2/2 | 0 | 0.03 | 5.87 | 8.09 | 2/2 | 2/2 |
| `odom_spike` | 3 | 2.88 | 2 | 2/2 | 0 | 0.02 | 1.24 | 1.85 | 2/2 | 2/2 |
| `odom_spike` | 5 | 4.82 | 2 | 2/2 | 0 | 0.03 | 2.80 | 3.87 | 2/2 | 2/2 |
| `odom_spike` | 8 | 7.74 | 2 | 2/2 | 0 | 0.03 | 6.24 | 8.09 | 2/2 | 2/2 |
| `steer_freeze` | 3 | 2.88 | 2 | 2/2 | 0 | 4.16 | 1.93 | 4.15 | 2/2 | 2/2 |
| `steer_freeze` | 5 | 4.82 | 2 | 2/2 | 0 | 0.78 | 3.95 | 7.73 | 2/2 | 2/2 |
| `steer_freeze` | 8 | 7.74 | 2 | 2/2 | 0 | 1.06 | 7.28 | 13.93 | 2/2 | 2/2 |
| `wheel_drop` | 3 | 2.88 | 2 | 2/2 | 0 | 0.28 | 2.05 | 2.57 | 2/2 | 2/2 |
| `wheel_drop` | 5 | 4.82 | 2 | 2/2 | 0 | 0.28 | 4.16 | 5.07 | 2/2 | 2/2 |
| `wheel_drop` | 8 | 7.74 | 2 | 2/2 | 0 | 0.28 | 8.41 | 10.03 | 2/2 | 2/2 |

`steer_freeze`: visible 0.80 s after the freeze (median), then tripped within 0.25 s.

Clean laps: 5 runs, 0 false trips, 0 incomplete.

Not scored (rerun these): controller_pause_v3_r2 (no_fault)

Acceptance: FAIL, 70 of 71 planned rows passed.
Missing, duplicate or failed rows: controller_pause_v3_r2
