# Fault matrix, Python node (d7f34fdc), rows finished by 8 AM

The rest of the matrix was still running on hil. Rows listed as missing below had not finished; none failed.

| Fault | v_max (m/s) | Speed at fault, median (m/s) | Runs | Caught by expected check | Tripped before the fault | Trip latency, median (s) | Stop distance, max (m) | PDR formula, max (m) | Within formula | Within trip limit |
|---|---|---|---|---|---|---|---|---|---|---|
| `cmd_nan` | 3 | 2.88 | 2 | 2/2 | 0 | 0.07 | 1.29 | 1.85 | 2/2 | 2/2 |
| `cmd_nan` | 5 | 4.81 | 1 | 1/1 | 0 | 0.08 | 2.89 | 3.85 | 1/1 | 1/1 |
| `controller_kill` | 3 | 2.88 | 2 | 2/2 | 0 | 0.28 | 2.05 | 2.57 | 2/2 | 2/2 |
| `controller_kill` | 5 | 4.82 | 2 | 2/2 | 0 | 0.25 | 4.05 | 5.07 | 2/2 | 2/2 |
| `controller_kill` | 8 | 7.74 | 1 | 1/1 | 0 | 0.28 | 8.40 | 10.03 | 1/1 | 1/1 |
| `controller_pause` | 3 | 2.88 | 2 | 2/2 | 0 | 0.27 | 1.99 | 2.57 | 2/2 | 2/2 |
| `controller_pause` | 5 | 4.82 | 2 | 2/2 | 0 | 0.27 | 4.05 | 5.07 | 2/2 | 2/2 |
| `controller_pause` | 8 | 7.74 | 1 | 1/1 | 0 | 0.26 | 8.09 | 10.03 | 1/1 | 1/1 |
| `ekf_kill` | 3 | 2.88 | 2 | 2/2 | 0 | 0.28 | 1.99 | 2.57 | 2/2 | 2/2 |
| `ekf_kill` | 5 | 4.82 | 2 | 2/2 | 0 | 0.28 | 4.06 | 5.07 | 2/2 | 2/2 |
| `ekf_kill` | 8 | 7.72 | 2 | 2/2 | 0 | 0.28 | 8.26 | 10.03 | 2/2 | 2/2 |
| `imu_drop` | 3 | 2.88 | 2 | 2/2 | 0 | 0.26 | 2.05 | 2.57 | 2/2 | 2/2 |
| `lidar_drop` | 3 | 2.88 | 2 | 2/2 | 0 | 0.32 | 2.11 | 2.71 | 2/2 | 2/2 |
| `lidar_drop` | 5 | 4.82 | 1 | 1/1 | 0 | 0.32 | 4.25 | 5.31 | 1/1 | 1/1 |
| `odom_nan` | 3 | 2.88 | 2 | 2/2 | 0 | 0.03 | 1.14 | 1.85 | 2/2 | 2/2 |
| `odom_nan` | 5 | 4.82 | 2 | 2/2 | 0 | 0.04 | 2.65 | 3.87 | 2/2 | 2/2 |
| `odom_spike` | 3 | 2.88 | 2 | 2/2 | 0 | 0.03 | 1.24 | 1.85 | 2/2 | 2/2 |
| `odom_spike` | 5 | 4.82 | 2 | 2/2 | 0 | 0.03 | 2.80 | 3.87 | 2/2 | 2/2 |
| `steer_freeze` | 3 | 2.88 | 2 | 2/2 | 0 | 4.02 | 1.93 | 4.15 | 2/2 | 2/2 |

`steer_freeze`: visible 3.77 s after the freeze (median), then tripped within 0.25 s.

Acceptance: FAIL, 34 of 54 planned rows passed.
Missing, duplicate or failed rows: cmd_nan_v5_r2, cmd_nan_v8_r1, cmd_nan_v8_r2, controller_kill_v8_r2, controller_pause_v8_r2, imu_drop_v5_r1, imu_drop_v5_r2, imu_drop_v8_r1, imu_drop_v8_r2, lidar_drop_v5_r2, lidar_drop_v8_r1, lidar_drop_v8_r2, odom_nan_v8_r1, odom_nan_v8_r2, odom_spike_v8_r1, odom_spike_v8_r2, steer_freeze_v5_r1, steer_freeze_v5_r2, steer_freeze_v8_r1, steer_freeze_v8_r2
