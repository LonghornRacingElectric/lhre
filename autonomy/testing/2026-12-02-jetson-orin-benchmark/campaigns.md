| Campaign | Mode | Gate | Speed (x RT) mean (min-max) | Gate wall | CPU busy (vmstat) | Busy cores mean / top core | GR3D mean / max | Rails W mean (GPU_SOC+CPU_CV+SYS_5V0) | Sum W mean / max | Max tj / any | OC start -> end | Max EKF / CTE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| jet-maxn-fmu | MAXN | 21/21 | 0.10 (0.09-0.11) | 192 min | 54% | 6.4 / 77% | 3% / 57% | 3.1+8.1+5.1 | 16.3 / 21.3 | 56.8 / 56.8 C | oc1_event_cnt=0 oc2_event_cnt=0 oc3_event_cnt=0 -> oc1_event_cnt=0 oc2_event_cnt=0 oc3_event_cnt=0 | 0.125 / 0.349 m |
| jet-maxn-gazebo-1bda421 | MAXN | 21/21 | 0.47 (0.43-0.58) | 45 min | 57% | 6.8 / 83% | 5% / 48% | 3.1+8.3+5.3 | 16.7 / 21.3 | 57.3 / 57.3 C | oc*_event_cnt= -> oc*_event_cnt= | 0.084 / 0.367 m |
| jet-30w-gazebo | MODE_30W | 21/21 | 0.29 (0.28-0.35) | 67 min | 72% | 5.7 / 89% | 6% / 44% | 3.1+3.8+5.1 | 12.0 / 22.7 | 51.8 / 51.9 C | oc1_event_cnt=0 oc2_event_cnt=0 oc3_event_cnt=0 -> oc1_event_cnt=0 oc2_event_cnt=0 oc3_event_cnt=0 | 0.098 / 0.368 m |

### jet-maxn-fmu: runs

| Run | Pass | Outcome | Speed | Lap (s) | 11/16 lap mean (n) | Delta (s) | Lap/ref | Max EKF | Max CTE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| acceleration_r1 | yes | mission_finished | 0.09 |  |  |  |  | 0.0540 | 0.0049 |
| acceleration_r2 | yes | mission_finished | 0.09 |  |  |  |  | 0.0486 | 0.0054 |
| acceleration_r3 | yes | mission_finished | 0.09 |  |  |  |  | 0.0478 | 0.0068 |
| autocross_s1_r1 | yes | lap | 0.10 | 35.2150 | 33.6057 (15) | +1.6093 | 1.04 | 0.0718 | 0.2019 |
| autocross_s1_r2 | yes | lap | 0.10 | 35.1932 | 33.6057 (15) | +1.5875 | 1.04 | 0.0640 | 0.1968 |
| autocross_s1_r3 | yes | lap | 0.10 | 35.2147 | 33.6057 (15) | +1.6090 | 1.04 | 0.0635 | 0.1963 |
| autocross_s2_r1 | yes | lap | 0.10 | 35.4077 | 33.8048 (15) | +1.6029 | 1.04 | 0.0636 | 0.2589 |
| autocross_s2_r2 | yes | lap | 0.10 | 35.4073 | 33.8048 (15) | +1.6025 | 1.04 | 0.0703 | 0.2493 |
| autocross_s2_r3 | yes | lap | 0.10 | 35.3969 | 33.8048 (15) | +1.5921 | 1.04 | 0.0615 | 0.2611 |
| autocross_s3_r1 | yes | lap | 0.10 | 35.3001 | 33.7192 (15) | +1.5809 | 1.04 | 0.0663 | 0.1831 |
| autocross_s3_r2 | yes | lap | 0.10 | 35.3009 | 33.7192 (15) | +1.5817 | 1.04 | 0.0619 | 0.1845 |
| autocross_s3_r3 | yes | lap | 0.10 | 35.4903 | 33.7192 (15) | +1.7711 | 1.04 | 0.1253 | 0.1821 |
| autocross_s4_r1 | yes | lap | 0.10 | 34.8451 | 33.2604 (15) | +1.5847 | 1.04 | 0.0589 | 0.2202 |
| autocross_s4_r2 | yes | lap | 0.10 | 34.8648 | 33.2604 (15) | +1.6044 | 1.04 | 0.0569 | 0.2280 |
| autocross_s4_r3 | yes | lap | 0.10 | 34.8642 | 33.2604 (15) | +1.6038 | 1.04 | 0.0580 | 0.2263 |
| autocross_s5_r1 | yes | lap | 0.10 | 36.1605 | 34.5403 (15) | +1.6202 | 1.04 | 0.0660 | 0.2590 |
| autocross_s5_r2 | yes | lap | 0.10 | 36.1796 | 34.5403 (15) | +1.6393 | 1.04 | 0.0677 | 0.2884 |
| autocross_s5_r3 | yes | lap | 0.10 | 36.1596 | 34.5403 (15) | +1.6193 | 1.04 | 0.0715 | 0.2624 |
| skidpad_r1 | yes | mission_finished | 0.11 |  |  |  |  | 0.1008 | 0.3376 |
| skidpad_r2 | yes | mission_finished | 0.11 |  |  |  |  | 0.1102 | 0.3486 |
| skidpad_r3 | yes | mission_finished | 0.11 |  |  |  |  | 0.1033 | 0.3471 |

### jet-maxn-fmu: average cores per process while runs are live (170 min)

Total 6.96 cores; sim-only (gz, bridges, sensor models, runner, recorder, metrics, actuator adapter, static TF) 2.48; stack 4.48.

| Process | Avg cores |
| --- | --- |
| sim_node | 0.93 |
| gz sim (server) | 0.63 |
| fmu_pose | 0.53 |
| safety_node | 0.48 |
| camera_lidar_fusion | 0.48 |
| mission_manager | 0.43 |
| pursuit_node | 0.39 |
| lidar_cone_detector | 0.39 |
| lidar_sim | 0.38 |
| watch_run.py | 0.37 |
| ekf_node | 0.36 |
| metrics_node | 0.36 |
| static_transform_publisher | 0.30 |
| parameter_bridge | 0.30 |
| track_builder | 0.29 |
| ros2 /opt/ros/jazzy/bin/ros2 | 0.14 |
| score_gate.py | 0.11 |
| skidpad_planner | 0.09 |

### jet-maxn-gazebo-1bda421: runs

| Run | Pass | Outcome | Speed | Lap (s) | 11/16 lap mean (n) | Delta (s) | Lap/ref | Max EKF | Max CTE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| acceleration_r1 | yes | mission_finished | 0.44 |  |  |  |  | 0.0553 | 0.0055 |
| acceleration_r2 | yes | mission_finished | 0.43 |  |  |  |  | 0.0559 | 0.0073 |
| acceleration_r3 | yes | mission_finished | 0.44 |  |  |  |  | 0.0569 | 0.0051 |
| autocross_s1_r1 | yes | lap | 0.44 | 33.6098 | 33.6057 (15) | +0.0041 | 0.99 | 0.0564 | 0.2051 |
| autocross_s1_r2 | yes | lap | 0.45 | 33.6190 | 33.6057 (15) | +0.0133 | 0.99 | 0.0574 | 0.2041 |
| autocross_s1_r3 | yes | lap | 0.44 | 33.6204 | 33.6057 (15) | +0.0147 | 0.99 | 0.0577 | 0.2054 |
| autocross_s2_r1 | yes | lap | 0.45 | 33.8148 | 33.8048 (15) | +0.0100 | 0.99 | 0.0634 | 0.2109 |
| autocross_s2_r2 | yes | lap | 0.45 | 33.8156 | 33.8048 (15) | +0.0108 | 0.99 | 0.0549 | 0.2066 |
| autocross_s2_r3 | yes | lap | 0.45 | 33.8167 | 33.8048 (15) | +0.0119 | 0.99 | 0.0785 | 0.2097 |
| autocross_s3_r1 | yes | lap | 0.44 | 33.7257 | 33.7192 (15) | +0.0065 | 0.99 | 0.0556 | 0.1751 |
| autocross_s3_r2 | yes | lap | 0.46 | 33.7270 | 33.7192 (15) | +0.0078 | 0.99 | 0.0581 | 0.1767 |
| autocross_s3_r3 | yes | lap | 0.44 | 33.7246 | 33.7192 (15) | +0.0054 | 0.99 | 0.0546 | 0.1782 |
| autocross_s4_r1 | yes | lap | 0.46 | 33.2727 | 33.2604 (15) | +0.0123 | 0.99 | 0.0675 | 0.2137 |
| autocross_s4_r2 | yes | lap | 0.46 | 33.2759 | 33.2604 (15) | +0.0155 | 0.99 | 0.0674 | 0.2078 |
| autocross_s4_r3 | yes | lap | 0.45 | 33.2747 | 33.2604 (15) | +0.0143 | 0.99 | 0.0610 | 0.2147 |
| autocross_s5_r1 | yes | lap | 0.44 | 34.5539 | 34.5403 (15) | +0.0136 | 0.99 | 0.0543 | 0.2246 |
| autocross_s5_r2 | yes | lap | 0.45 | 34.5541 | 34.5403 (15) | +0.0138 | 0.99 | 0.0531 | 0.2255 |
| autocross_s5_r3 | yes | lap | 0.44 | 34.5537 | 34.5403 (15) | +0.0134 | 0.99 | 0.0605 | 0.2170 |
| skidpad_r1 | yes | mission_finished | 0.58 |  |  |  |  | 0.0774 | 0.3616 |
| skidpad_r2 | yes | mission_finished | 0.58 |  |  |  |  | 0.0835 | 0.3672 |
| skidpad_r3 | yes | mission_finished | 0.57 |  |  |  |  | 0.0817 | 0.3669 |

### jet-maxn-gazebo-1bda421: average cores per process while runs are live (35 min)

Total 8.02 cores; sim-only (gz, bridges, sensor models, runner, recorder, metrics, actuator adapter, static TF) 4.10; stack 3.92.

| Process | Avg cores |
| --- | --- |
| gz sim (server) | 1.20 |
| camera_lidar_fusion | 0.78 |
| safety_node | 0.59 |
| lidar_sim | 0.51 |
| lidar_cone_detector | 0.50 |
| mission_manager | 0.47 |
| pursuit_node | 0.44 |
| ekf_node | 0.44 |
| joint_cmd_adapter | 0.43 |
| watch_run.py | 0.39 |
| track_builder | 0.39 |
| metrics_node | 0.39 |
| inertial_sim | 0.35 |
| parameter_bridge | 0.34 |
| static_transform_publisher | 0.33 |
| score_gate.py | 0.20 |
| ros2 /opt/ros/jazzy/bin/ros2 | 0.16 |
| skidpad_planner | 0.10 |

### jet-30w-gazebo: runs

| Run | Pass | Outcome | Speed | Lap (s) | 11/16 lap mean (n) | Delta (s) | Lap/ref | Max EKF | Max CTE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| acceleration_r1 | yes | mission_finished | 0.29 |  |  |  |  | 0.0711 | 0.0047 |
| acceleration_r2 | yes | mission_finished | 0.29 |  |  |  |  | 0.0647 | 0.0063 |
| acceleration_r3 | yes | mission_finished | 0.29 |  |  |  |  | 0.0711 | 0.0076 |
| autocross_s1_r1 | yes | lap | 0.28 | 33.6210 | 33.6057 (15) | +0.0153 | 0.99 | 0.0717 | 0.2028 |
| autocross_s1_r2 | yes | lap | 0.29 | 33.6105 | 33.6057 (15) | +0.0048 | 0.99 | 0.0634 | 0.2007 |
| autocross_s1_r3 | yes | lap | 0.29 | 33.6221 | 33.6057 (15) | +0.0164 | 0.99 | 0.0611 | 0.2024 |
| autocross_s2_r1 | yes | lap | 0.29 | 33.8140 | 33.8048 (15) | +0.0092 | 0.99 | 0.0637 | 0.2188 |
| autocross_s2_r2 | yes | lap | 0.29 | 33.8025 | 33.8048 (15) | -0.0023 | 0.99 | 0.0833 | 0.2278 |
| autocross_s2_r3 | yes | lap | 0.29 | 33.8157 | 33.8048 (15) | +0.0109 | 0.99 | 0.0886 | 0.2161 |
| autocross_s3_r1 | yes | lap | 0.29 | 33.7278 | 33.7192 (15) | +0.0086 | 0.99 | 0.0749 | 0.1763 |
| autocross_s3_r2 | yes | lap | 0.29 | 33.7287 | 33.7192 (15) | +0.0095 | 0.99 | 0.0673 | 0.1729 |
| autocross_s3_r3 | yes | lap | 0.29 | 33.7289 | 33.7192 (15) | +0.0097 | 0.99 | 0.0653 | 0.1732 |
| autocross_s4_r1 | yes | lap | 0.29 | 33.2767 | 33.2604 (15) | +0.0163 | 0.99 | 0.0630 | 0.2222 |
| autocross_s4_r2 | yes | lap | 0.28 | 33.2658 | 33.2604 (15) | +0.0054 | 0.99 | 0.0779 | 0.2136 |
| autocross_s4_r3 | yes | lap | 0.29 | 33.2746 | 33.2604 (15) | +0.0142 | 0.99 | 0.0982 | 0.2163 |
| autocross_s5_r1 | yes | lap | 0.28 | 34.5534 | 34.5403 (15) | +0.0131 | 0.99 | 0.0619 | 0.2127 |
| autocross_s5_r2 | yes | lap | 0.29 | 34.5558 | 34.5403 (15) | +0.0155 | 0.99 | 0.0609 | 0.2140 |
| autocross_s5_r3 | yes | lap | 0.28 | 34.5556 | 34.5403 (15) | +0.0153 | 0.99 | 0.0646 | 0.2110 |
| skidpad_r1 | yes | mission_finished | 0.35 |  |  |  |  | 0.0768 | 0.3627 |
| skidpad_r2 | yes | mission_finished | 0.35 |  |  |  |  | 0.0880 | 0.3671 |
| skidpad_r3 | yes | mission_finished | 0.34 |  |  |  |  | 0.0755 | 0.3680 |

### jet-30w-gazebo: average cores per process while runs are live (56 min)

Total 6.43 cores; sim-only (gz, bridges, sensor models, runner, recorder, metrics, actuator adapter, static TF) 3.31; stack 3.12.

| Process | Avg cores |
| --- | --- |
| gz sim (server) | 1.00 |
| camera_lidar_fusion | 0.64 |
| safety_node | 0.48 |
| lidar_sim | 0.41 |
| lidar_cone_detector | 0.40 |
| mission_manager | 0.37 |
| pursuit_node | 0.35 |
| ekf_node | 0.34 |
| joint_cmd_adapter | 0.34 |
| watch_run.py | 0.32 |
| track_builder | 0.31 |
| metrics_node | 0.31 |
| inertial_sim | 0.27 |
| parameter_bridge | 0.27 |
| static_transform_publisher | 0.26 |
| score_gate.py | 0.15 |
| ros2 /opt/ros/jazzy/bin/ros2 | 0.13 |
| skidpad_planner | 0.08 |
