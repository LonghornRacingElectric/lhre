# Gate, C++ mission_manager (9daf098a): PASS, 21 of 21 runs pass

| Run | Outcome | Stop after finish | Off course | Cones | Max CTE | Max EKF error | Lap / reference | Health | Max pose lag | Pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| acceleration_r1 | mission_finished | 4.68 m (pass) | 0 (pass) | 0 (pass) | 0.0051 (pass) | 0.0542 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |
| acceleration_r2 | mission_finished | 4.49 m (pass) | 0 (pass) | 0 (pass) | 0.0055 (pass) | 0.0487 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |
| acceleration_r3 | mission_finished | 4.68 m (pass) | 0 (pass) | 0 (pass) | 0.0057 (pass) | 0.0463 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |
| autocross_s1_r1 | lap | 4.38 m (pass) | 0 (pass) | 0 (pass) | 0.2020 (pass) | 0.0696 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s1_r2 | lap | 4.38 m (pass) | 0 (pass) | 0 (pass) | 0.2059 (pass) | 0.0638 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s1_r3 | lap | 4.38 m (pass) | 0 (pass) | 0 (pass) | 0.1969 (pass) | 0.0635 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s2_r1 | lap | 4.57 m (pass) | 0 (pass) | 0 (pass) | 0.2548 (pass) | 0.0636 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s2_r2 | lap | 4.57 m (pass) | 0 (pass) | 0 (pass) | 0.2484 (pass) | 0.0698 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s2_r3 | lap | 4.38 m (pass) | 0 (pass) | 0 (pass) | 0.2508 (pass) | 0.0634 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s3_r1 | lap | 4.37 m (pass) | 0 (pass) | 0 (pass) | 0.1826 (pass) | 0.0658 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s3_r2 | lap | 4.08 m (pass) | 0 (pass) | 0 (pass) | 0.1818 (pass) | 0.0626 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s3_r3 | lap | 4.28 m (pass) | 0 (pass) | 0 (pass) | 0.1940 (pass) | 0.0567 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s4_r1 | lap | 4.38 m (pass) | 0 (pass) | 0 (pass) | 0.2229 (pass) | 0.0596 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s4_r2 | lap | 3.98 m (pass) | 0 (pass) | 0 (pass) | 0.2214 (pass) | 0.1214 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s4_r3 | lap | 4.57 m (pass) | 0 (pass) | 0 (pass) | 0.2317 (pass) | 0.0570 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s5_r1 | lap | 4.28 m (pass) | 0 (pass) | 0 (pass) | 0.2570 (pass) | 0.0659 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s5_r2 | lap | 4.19 m (pass) | 0 (pass) | 0 (pass) | 0.2809 (pass) | 0.0676 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| autocross_s5_r3 | lap | 3.99 m (pass) | 0 (pass) | 0 (pass) | 0.2561 (pass) | 0.0707 (pass) | 1.04 (pass) | pass | 0.038 s (pass) | yes |
| skidpad_r1 | mission_finished | 4.60 m (pass) | 0 (pass) | 0 (pass) | 0.3409 (pass) | 0.1008 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |
| skidpad_r2 | mission_finished | 4.60 m (pass) | 0 (pass) | 0 (pass) | 0.3503 (pass) | 0.1105 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |
| skidpad_r3 | mission_finished | 4.40 m (pass) | 0 (pass) | 0 (pass) | 0.3487 (pass) | 0.1030 (pass) | n/a (pass) | pass | 0.038 s (pass) | yes |

Sim speed: 0.05 to 0.06 times real time (sim seconds per wall second, startup included).

## Finish on truth

The stop is measured from where truth crossed the finish. The mission completes on the EKF; the gap is how far truth drove from the line to that completion, negative when it came early.

| Run | Truth finish (s) | Mission completion (s) | Gap (m) |
| --- | --- | --- | --- |
| acceleration_r1 | 26.01 | 26.10 | 0.29 |
| acceleration_r2 | 25.91 | 26.00 | 0.29 |
| acceleration_r3 | 25.91 | 26.00 | 0.39 |
| skidpad_r1 | 62.01 | 62.10 | 0.39 |
| skidpad_r2 | 61.91 | 62.00 | 0.29 |
| skidpad_r3 | 61.86 | 61.90 | 0.19 |

## Reference laps

Computed from each course and the run's speed limits (#232).

| Style | Seed | Reference lap (s) |
| --- | --- | --- |
| autocross | 1 | 33.91 |
| autocross | 2 | 34.10 |
| autocross | 3 | 34.00 |
| autocross | 4 | 33.57 |
| autocross | 5 | 34.85 |
