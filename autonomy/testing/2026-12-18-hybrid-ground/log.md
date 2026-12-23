# Log, 2026-12-18 and 2026-12-20

Times on 2026-12-18 are US Central. Times on 2026-12-20 are US Pacific.
All runs are on one Apple M5 laptop (10 cores, 16 GB), in Docker, image
`lhre-372-build:local` (`sha256:d4553e1d2126`), linux/arm64. Code: `main`
at 15ef2038 plus this folder. Nothing ran on jet-sone. The bags came from
it by `scp`, read only.

- 19:22. Copied the three bench bags from jet-sone `~/bench/replay/bags/`.
  sha256 `684e1d85dbad…` (`cone_05m_level`), `a4af0d3b27b3…`
  (`large_out_15p16m_level`), `d383e77d4dcb…` (`small_out_17p7m_level`).
  The whole-bag IMU spread over mean is 0.0077, 0.0092 and 0.0089.
- About 19:30. Built `lhr_perception` and `lhr_lidar_sim` with colcon in the
  container.
- About 19:35. First smoke run. The production fit rejects every bench scan.
  Indoors it has too few candidates (`too_few_points`). Outdoors it settles
  above the floor and fails its offset limit (`offset`). The upright tripod
  sensor at 0.58 m sees the floor only past about 4.7 m. Changed the bench truth to a lowest-point-per-cell floor fit.
- About 19:40. Smoke run with one IMU seed. With ground thinned from the first
  scan, the hybrid never learns its IMU offset. It then falls back to the
  raw IMU. Changed the thinning to start after the 2 s still start. The
  bench already covers the case with no fit.
- 19:48 to 20:03. Full run, 10 seeds, 259 replays, 16.6 min. Another
  agent's container (`lhre478`) used about 2.2 cores during most of it.
- 20:03. In that run, a hybrid with no learned offset fell back to the raw
  IMU. In sim braking the raw IMU maps 39.7 false cones per scan, against
  17.3 for the band. Changed the hybrid to use the band until 10 fits have
  set the offset.
- 20:05 to 20:21. Final run, 10 seeds, 259 replays, 15.2 min. Every
  detection number matches the 19:48 run, except the 15 bench hybrid rows
  that the change above moved. CPU medians moved by 10 to 15% between the
  two runs. Load average at the end was 2.3. The first `results.csv` came
  from this run.
- 2026-12-20, review of PR #553. The thinning kept a scan whole only before
  `START_NS` plus 2 s. Sim frames start at `START_NS`, but bench frames carry
  the bag's epoch stamps. So the thinned bench cases cut the ground from the
  first scan. Changed the cutoff to the first frame of each recording plus
  2 s. Added `floor_z_at_cone_m` and `imu_z_at_cone_m` to the bench rows:
  the height of the floor and of the IMU plane at the cone, in `base_link`.
- 2026-12-20, 12:43 to 12:58. Final run, 10 seeds, 259 replays, 14.5 min.
  The bags have the same sha256 as on 12-18. Load average at the end was
  1.0. Every sim detection number and every unthinned bench number matches
  the 12-18 run. The 60 thinned bench rows changed, by up to 10 percentage
  points in detection. In all 15 bench cases the plane fit still fails in
  every scan, so the hybrid still gives the band's numbers. Per row, the
  CPU medians moved by a median of 2% in sim and 3 to 5% on the bench. The
  worst rows moved by 20% in sim and 63% on the bench. `results.csv` and the
  table below come from this run.

## Full table

From `python3 ground_estimates.py --summary`. Sim cells give the median over
10 IMU seeds, and the worst seed in brackets. Bench recall is the percentage
of scans that detect the cone. Sim recall is relative to the true-ground run.
CPU is local, per thread, median per scan.

| Source | Case | Estimate | False cones per scan | Cone recall % | Map false cones | Fallback % | Tilt error p95, deg | Ground CPU, ms | Scan CPU, ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bench | cone_05m_level | truth | 8.95 | 100 | 35 | 0 | 0.00 | 0.04 | 116.6 |
| bench | cone_05m_level | band | 11.98 | 1 | 32 | 100 | 2.01 | 0.00 | 40.0 |
| bench | cone_05m_level | plane | 11.98 | 1 | 32 | 100 | 2.01 | 0.05 | 39.1 |
| bench | cone_05m_level | imu | 13.05 | 100 | 41 | 0 | 2.30 | 0.04 | 40.3 |
| bench | cone_05m_level | hybrid | 11.98 | 1 | 32 | 100 | 2.01 | 0.09 | 38.5 |
| bench | cone_05m_level_ground_0.1 | truth | 9.12 | 100 | 35 | 0 | 0.00 | 0.03 | 94.0 |
| bench | cone_05m_level_ground_0.1 | band | 12.83 | 20 | 39 | 100 | 2.01 | 0.00 | 32.1 |
| bench | cone_05m_level_ground_0.1 | plane | 12.83 | 20 | 39 | 100 | 2.01 | 0.04 | 31.0 |
| bench | cone_05m_level_ground_0.1 | imu | 12.75 | 100 | 41 | 0 | 2.30 | 0.03 | 35.6 |
| bench | cone_05m_level_ground_0.1 | hybrid | 12.83 | 20 | 39 | 100 | 2.01 | 0.08 | 31.5 |
| bench | cone_05m_level_ground_0.03 | truth | 9.11 | 100 | 35 | 0 | 0.00 | 0.03 | 90.9 |
| bench | cone_05m_level_ground_0.03 | band | 13.04 | 28 | 38 | 100 | 2.01 | 0.00 | 30.3 |
| bench | cone_05m_level_ground_0.03 | plane | 13.04 | 28 | 38 | 100 | 2.01 | 0.04 | 29.4 |
| bench | cone_05m_level_ground_0.03 | imu | 12.75 | 100 | 41 | 0 | 2.30 | 0.03 | 33.4 |
| bench | cone_05m_level_ground_0.03 | hybrid | 13.04 | 28 | 38 | 100 | 2.01 | 0.07 | 30.8 |
| bench | cone_05m_level_ground_0.01 | truth | 9.11 | 100 | 35 | 0 | 0.00 | 0.03 | 89.5 |
| bench | cone_05m_level_ground_0.01 | band | 13.04 | 36 | 37 | 100 | 2.01 | 0.00 | 31.6 |
| bench | cone_05m_level_ground_0.01 | plane | 13.04 | 36 | 37 | 100 | 2.01 | 0.05 | 31.2 |
| bench | cone_05m_level_ground_0.01 | imu | 12.75 | 100 | 41 | 0 | 2.30 | 0.03 | 34.6 |
| bench | cone_05m_level_ground_0.01 | hybrid | 13.04 | 36 | 37 | 100 | 2.01 | 0.08 | 31.3 |
| bench | cone_05m_level_ground_strip | truth | 9.09 | 100 | 35 | 0 | 0.00 | 0.03 | 92.9 |
| bench | cone_05m_level_ground_strip | band | 13.05 | 1 | 36 | 100 | 2.01 | 0.00 | 30.7 |
| bench | cone_05m_level_ground_strip | plane | 13.05 | 1 | 36 | 100 | 2.01 | 0.04 | 31.0 |
| bench | cone_05m_level_ground_strip | imu | 12.75 | 100 | 41 | 0 | 2.30 | 0.03 | 35.3 |
| bench | cone_05m_level_ground_strip | hybrid | 13.05 | 1 | 36 | 100 | 2.01 | 0.07 | 29.8 |
| bench | large_out_15p16m_level | truth | 16.27 | 64 | 112 | 0 | 0.00 | 0.02 | 51.8 |
| bench | large_out_15p16m_level | band | 18.24 | 61 | 118 | 100 | 1.15 | 0.00 | 44.9 |
| bench | large_out_15p16m_level | plane | 18.24 | 61 | 118 | 100 | 1.15 | 0.10 | 45.3 |
| bench | large_out_15p16m_level | imu | 8.00 | 39 | 35 | 0 | 1.45 | 0.02 | 43.2 |
| bench | large_out_15p16m_level | hybrid | 18.24 | 61 | 118 | 100 | 1.15 | 0.13 | 47.0 |
| bench | large_out_15p16m_level_ground_0.1 | truth | 15.62 | 59 | 98 | 0 | 0.00 | 0.02 | 53.0 |
| bench | large_out_15p16m_level_ground_0.1 | band | 19.03 | 22 | 138 | 100 | 1.15 | 0.00 | 44.2 |
| bench | large_out_15p16m_level_ground_0.1 | plane | 19.03 | 22 | 138 | 100 | 1.15 | 0.10 | 45.7 |
| bench | large_out_15p16m_level_ground_0.1 | imu | 8.07 | 39 | 36 | 0 | 1.45 | 0.02 | 44.3 |
| bench | large_out_15p16m_level_ground_0.1 | hybrid | 19.03 | 22 | 138 | 100 | 1.15 | 0.11 | 44.4 |
| bench | large_out_15p16m_level_ground_0.03 | truth | 15.54 | 59 | 94 | 0 | 0.00 | 0.02 | 51.4 |
| bench | large_out_15p16m_level_ground_0.03 | band | 16.19 | 20 | 127 | 100 | 1.15 | 0.00 | 43.6 |
| bench | large_out_15p16m_level_ground_0.03 | plane | 16.19 | 20 | 127 | 100 | 1.15 | 0.09 | 43.9 |
| bench | large_out_15p16m_level_ground_0.03 | imu | 8.41 | 39 | 36 | 0 | 1.45 | 0.02 | 43.0 |
| bench | large_out_15p16m_level_ground_0.03 | hybrid | 16.19 | 20 | 127 | 100 | 1.15 | 0.12 | 44.2 |
| bench | large_out_15p16m_level_ground_0.01 | truth | 15.60 | 59 | 95 | 0 | 0.00 | 0.02 | 51.3 |
| bench | large_out_15p16m_level_ground_0.01 | band | 15.06 | 20 | 109 | 100 | 1.15 | 0.00 | 43.4 |
| bench | large_out_15p16m_level_ground_0.01 | plane | 15.06 | 20 | 109 | 100 | 1.15 | 0.09 | 43.2 |
| bench | large_out_15p16m_level_ground_0.01 | imu | 8.53 | 39 | 36 | 0 | 1.45 | 0.02 | 44.1 |
| bench | large_out_15p16m_level_ground_0.01 | hybrid | 15.06 | 20 | 109 | 100 | 1.15 | 0.13 | 45.7 |
| bench | large_out_15p16m_level_ground_strip | truth | 16.57 | 64 | 100 | 0 | 0.00 | 0.02 | 54.2 |
| bench | large_out_15p16m_level_ground_strip | band | 15.44 | 61 | 104 | 100 | 1.15 | 0.00 | 48.4 |
| bench | large_out_15p16m_level_ground_strip | plane | 15.44 | 61 | 104 | 100 | 1.15 | 0.10 | 45.3 |
| bench | large_out_15p16m_level_ground_strip | imu | 8.59 | 39 | 36 | 0 | 1.45 | 0.02 | 44.8 |
| bench | large_out_15p16m_level_ground_strip | hybrid | 15.44 | 61 | 104 | 100 | 1.15 | 0.12 | 43.8 |
| bench | small_out_17p7m_level | truth | 18.13 | 3 | 103 | 0 | 0.00 | 0.02 | 48.6 |
| bench | small_out_17p7m_level | band | 19.00 | 6 | 127 | 100 | 1.15 | 0.00 | 43.5 |
| bench | small_out_17p7m_level | plane | 19.00 | 6 | 127 | 100 | 1.15 | 0.10 | 41.5 |
| bench | small_out_17p7m_level | imu | 9.07 | 2 | 30 | 0 | 1.50 | 0.02 | 39.8 |
| bench | small_out_17p7m_level | hybrid | 19.00 | 6 | 127 | 100 | 1.15 | 0.12 | 42.3 |
| bench | small_out_17p7m_level_ground_0.1 | truth | 17.43 | 3 | 93 | 0 | 0.00 | 0.02 | 45.9 |
| bench | small_out_17p7m_level_ground_0.1 | band | 20.07 | 0 | 146 | 100 | 1.15 | 0.00 | 40.4 |
| bench | small_out_17p7m_level_ground_0.1 | plane | 20.07 | 0 | 146 | 100 | 1.15 | 0.09 | 40.3 |
| bench | small_out_17p7m_level_ground_0.1 | imu | 9.52 | 2 | 33 | 0 | 1.50 | 0.02 | 38.9 |
| bench | small_out_17p7m_level_ground_0.1 | hybrid | 20.07 | 0 | 146 | 100 | 1.15 | 0.11 | 39.7 |
| bench | small_out_17p7m_level_ground_0.03 | truth | 17.75 | 3 | 94 | 0 | 0.00 | 0.02 | 45.9 |
| bench | small_out_17p7m_level_ground_0.03 | band | 17.82 | 0 | 125 | 100 | 1.15 | 0.00 | 39.3 |
| bench | small_out_17p7m_level_ground_0.03 | plane | 17.82 | 0 | 125 | 100 | 1.15 | 0.08 | 40.5 |
| bench | small_out_17p7m_level_ground_0.03 | imu | 10.19 | 2 | 34 | 0 | 1.50 | 0.02 | 39.5 |
| bench | small_out_17p7m_level_ground_0.03 | hybrid | 17.82 | 0 | 125 | 100 | 1.15 | 0.11 | 39.6 |
| bench | small_out_17p7m_level_ground_0.01 | truth | 17.79 | 3 | 94 | 0 | 0.00 | 0.02 | 45.9 |
| bench | small_out_17p7m_level_ground_0.01 | band | 16.99 | 0 | 111 | 100 | 1.15 | 0.00 | 39.4 |
| bench | small_out_17p7m_level_ground_0.01 | plane | 16.99 | 0 | 111 | 100 | 1.15 | 0.08 | 39.5 |
| bench | small_out_17p7m_level_ground_0.01 | imu | 10.30 | 2 | 35 | 0 | 1.50 | 0.02 | 39.2 |
| bench | small_out_17p7m_level_ground_0.01 | hybrid | 16.99 | 0 | 111 | 100 | 1.15 | 0.11 | 39.5 |
| bench | small_out_17p7m_level_ground_strip | truth | 18.89 | 3 | 95 | 0 | 0.00 | 0.02 | 46.2 |
| bench | small_out_17p7m_level_ground_strip | band | 17.15 | 0 | 110 | 100 | 1.15 | 0.00 | 39.2 |
| bench | small_out_17p7m_level_ground_strip | plane | 17.15 | 0 | 110 | 100 | 1.15 | 0.09 | 39.7 |
| bench | small_out_17p7m_level_ground_strip | imu | 10.29 | 2 | 35 | 0 | 1.50 | 0.02 | 38.7 |
| bench | small_out_17p7m_level_ground_strip | hybrid | 17.15 | 0 | 110 | 100 | 1.15 | 0.10 | 39.5 |
| sim | braking | truth | 0.00 | 100 | 0 | 0 | 0.00 | 0.02 | 1.7 |
| sim | braking | band | 17.30 | 70 | 693 | 100 | 1.50 | 0.00 | 6.3 |
| sim | braking | plane | 0.00 | 100 | 0 | 0 | 0.00 | 0.14 | 1.7 |
| sim | braking | imu | 39.71 (66.69) | 32 (17) | 1269 (2166) | 0 (0) | 1.22 (1.59) | 0.03 (0.03) | 35.4 (72.0) |
| sim | braking | hybrid | 0.00 (0.00) | 100 (100) | 0 (0) | 0 (0) | 0.00 (0.00) | 0.17 (0.17) | 1.7 (1.8) |
| sim | braking_ground_0.1 | truth | 0.00 | 100 | 0 | 0 | 0.00 | 0.01 | 1.3 |
| sim | braking_ground_0.1 | band | 5.16 | 77 | 223 | 100 | 1.50 | 0.00 | 1.3 |
| sim | braking_ground_0.1 | plane | 0.00 | 100 | 0 | 0 | 0.02 | 0.08 | 1.4 |
| sim | braking_ground_0.1 | imu | 18.40 (33.38) | 59 (41) | 636 (1191) | 0 (0) | 1.22 (1.59) | 0.02 (0.02) | 18.4 (34.4) |
| sim | braking_ground_0.1 | hybrid | 0.00 (0.00) | 100 (100) | 0 (0) | 0 (0) | 0.02 (0.02) | 0.10 (0.10) | 1.4 (1.6) |
| sim | braking_ground_0.03 | truth | 0.00 | 100 | 0 | 0 | 0.00 | 0.01 | 1.3 |
| sim | braking_ground_0.03 | band | 2.12 | 81 | 94 | 100 | 1.50 | 0.00 | 1.1 |
| sim | braking_ground_0.03 | plane | 0.00 | 92 | 0 | 34 | 0.75 | 0.08 | 1.2 |
| sim | braking_ground_0.03 | imu | 10.22 (20.99) | 71 (42) | 392 (754) | 0 (0) | 1.22 (1.59) | 0.01 (0.02) | 12.6 (23.7) |
| sim | braking_ground_0.03 | hybrid | 0.00 (0.00) | 99 (99) | 0 (0) | 34 (34) | 0.08 (0.08) | 0.10 (0.10) | 1.3 (1.4) |
| sim | braking_ground_0.01 | truth | 0.00 | 100 | 0 | 0 | 0.00 | 0.01 | 1.3 |
| sim | braking_ground_0.01 | band | 0.75 | 83 | 33 | 100 | 1.50 | 0.00 | 1.1 |
| sim | braking_ground_0.01 | plane | 0.75 | 83 | 33 | 83 | 1.50 | 0.03 | 1.1 |
| sim | braking_ground_0.01 | imu | 7.77 (14.47) | 79 (42) | 284 (507) | 0 (0) | 1.22 (1.59) | 0.01 (0.01) | 10.8 (18.9) |
| sim | braking_ground_0.01 | hybrid | 0.00 (0.00) | 100 (99) | 0 (0) | 83 (83) | 0.04 (0.07) | 0.05 (0.05) | 1.3 (1.6) |
| sim | braking_ground_strip | truth | 0.00 | 100 | 0 | 0 | 0.00 | 0.01 | 1.4 |
| sim | braking_ground_strip | band | 0.04 | 84 | 4 | 100 | 1.50 | 0.00 | 1.2 |
| sim | braking_ground_strip | plane | 0.07 | 84 | 7 | 82 | 1.50 | 0.04 | 1.3 |
| sim | braking_ground_strip | imu | 6.72 (12.30) | 82 (42) | 252 (426) | 0 (0) | 1.22 (1.59) | 0.01 (0.02) | 10.0 (17.8) |
| sim | braking_ground_strip | hybrid | 0.00 (0.00) | 100 (98) | 0 (0) | 82 (82) | 0.04 (0.07) | 0.07 (0.07) | 1.4 (1.4) |
| sim | cornering | truth | 0.00 | 100 | 0 | 0 | 0.00 | 0.02 | 1.8 |
| sim | cornering | band | 34.39 | 56 | 1694 | 100 | 1.21 | 0.00 | 41.4 |
| sim | cornering | plane | 0.00 | 100 | 0 | 0 | 0.00 | 0.14 | 1.9 |
| sim | cornering | imu | 50.17 (59.03) | 56 (36) | 1884 (2415) | 0 (0) | 0.78 (1.52) | 0.03 (0.03) | 53.4 (81.4) |
| sim | cornering | hybrid | 0.00 (0.00) | 100 (100) | 0 (0) | 0 (0) | 0.00 (0.00) | 0.17 (0.18) | 2.0 (2.1) |
| sim | stuck_tilt | truth | 0.00 | 100 | 0 | 0 | 0.00 | 0.02 | 0.9 |
| sim | stuck_tilt | band | 47.50 | 19 | 416 | 100 | 1.25 | 0.00 | 38.7 |
| sim | stuck_tilt | plane | 0.00 | 100 | 0 | 0 | 0.01 | 0.14 | 1.0 |
| sim | stuck_tilt | imu | 33.22 (59.38) | 43 (1) | 298 (475) | 0 (0) | 0.82 (2.44) | 0.03 (0.03) | 20.0 (105.3) |
| sim | stuck_tilt | hybrid | 0.00 (0.00) | 100 (100) | 0 (0) | 0 (0) | 0.01 (0.01) | 0.17 (0.18) | 1.1 (1.1) |
| sim | grade_2pct | truth | 0.00 | 100 | 0 | 0 | 0.00 | 0.02 | 1.6 |
| sim | grade_2pct | band | 15.61 | 72 | 644 | 100 | 1.12 | 0.00 | 5.1 |
| sim | grade_2pct | plane | 0.00 | 100 | 0 | 0 | 0.01 | 0.14 | 1.7 |
| sim | grade_2pct | imu | 46.42 (62.96) | 12 (3) | 1537 (2168) | 0 (0) | 1.56 (2.58) | 0.03 (0.03) | 65.4 (96.1) |
| sim | grade_2pct | hybrid | 0.00 (0.00) | 100 (100) | 0 (0) | 0 (0) | 0.01 (0.01) | 0.17 (0.18) | 1.7 (1.9) |
