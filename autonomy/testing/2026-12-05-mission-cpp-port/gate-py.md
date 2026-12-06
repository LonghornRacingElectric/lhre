# Gate, Python mission_manager (`mission_impl:=python`, 9daf098a): PASS, 21 of 21 runs pass

| Run | Outcome | Stop after finish | Off course | Cones | Max CTE | Max EKF error | Lap / reference | Health | Max pose lag | Pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| acceleration_r1 | mission_finished | 4.68 m (pass) | 0 (pass) | 0 (pass) | 0.0052 (pass) | 0.0537 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |
| acceleration_r2 | mission_finished | 4.68 m (pass) | 0 (pass) | 0 (pass) | 0.0051 (pass) | 0.0484 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |
| acceleration_r3 | mission_finished | 4.68 m (pass) | 0 (pass) | 0 (pass) | 0.0055 (pass) | 0.0466 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |
| autocross_s1_r1 | lap | 4.38 m (pass) | 0 (pass) | 0 (pass) | 0.2024 (pass) | 0.0709 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s1_r2 | lap | 4.38 m (pass) | 0 (pass) | 0 (pass) | 0.2038 (pass) | 0.0632 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s1_r3 | lap | 4.38 m (pass) | 0 (pass) | 0 (pass) | 0.1983 (pass) | 0.0627 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s2_r1 | lap | 4.38 m (pass) | 0 (pass) | 0 (pass) | 0.2530 (pass) | 0.0641 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s2_r2 | lap | 4.38 m (pass) | 0 (pass) | 0 (pass) | 0.2397 (pass) | 0.0661 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s2_r3 | lap | 4.38 m (pass) | 0 (pass) | 0 (pass) | 0.2483 (pass) | 0.0624 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s3_r1 | lap | 4.08 m (pass) | 0 (pass) | 0 (pass) | 0.1838 (pass) | 0.0650 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s3_r2 | lap | 4.28 m (pass) | 0 (pass) | 0 (pass) | 0.1834 (pass) | 0.0629 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s3_r3 | lap | 4.28 m (pass) | 0 (pass) | 0 (pass) | 0.1839 (pass) | 0.0560 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s4_r1 | lap | 4.57 m (pass) | 0 (pass) | 0 (pass) | 0.2249 (pass) | 0.0588 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s4_r2 | lap | 4.57 m (pass) | 0 (pass) | 0 (pass) | 0.2254 (pass) | 0.0562 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s4_r3 | lap | 4.57 m (pass) | 0 (pass) | 0 (pass) | 0.2289 (pass) | 0.0590 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s5_r1 | lap | 4.48 m (pass) | 0 (pass) | 0 (pass) | 0.2563 (pass) | 0.0651 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s5_r2 | lap | 4.48 m (pass) | 0 (pass) | 0 (pass) | 0.2810 (pass) | 0.0703 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s5_r3 | lap | 4.58 m (pass) | 0 (pass) | 0 (pass) | 0.2588 (pass) | 0.0721 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| skidpad_r1 | mission_finished | 4.60 m (pass) | 0 (pass) | 0 (pass) | 0.3413 (pass) | 0.1008 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |
| skidpad_r2 | mission_finished | 4.60 m (pass) | 0 (pass) | 0 (pass) | 0.3465 (pass) | 0.1105 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |
| skidpad_r3 | mission_finished | 4.60 m (pass) | 0 (pass) | 0 (pass) | 0.3495 (pass) | 0.1033 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |

Sim speed: 0.05 to 0.10 times real time (sim seconds per wall second, startup included).

## Finish on truth

The stop is measured from where truth crossed the finish. The mission completes on the EKF; the gap is how far truth drove from the line to that completion, negative when it came early.

| Run | Truth finish (s) | Mission completion (s) | Gap (m) |
| --- | --- | --- | --- |
| acceleration_r1 | 25.92 | 26.00 | 0.39 |
| acceleration_r2 | 25.91 | 26.00 | 0.39 |
| acceleration_r3 | 25.92 | 26.00 | 0.39 |
| skidpad_r1 | 62.01 | 62.10 | 0.39 |
| skidpad_r2 | 61.91 | 62.00 | 0.39 |
| skidpad_r3 | 61.91 | 62.00 | 0.39 |

## Reference laps

Computed from each course and the run's speed limits (#232).

| Style | Seed | Reference lap (s) |
| --- | --- | --- |
| autocross | 1 | 33.91 |
| autocross | 2 | 34.10 |
| autocross | 3 | 34.00 |
| autocross | 4 | 33.57 |
| autocross | 5 | 34.85 |
