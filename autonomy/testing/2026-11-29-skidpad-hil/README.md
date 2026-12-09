---
campaign:
  question: >-
    Does the skidpad pass the Sim v2 skidpad rows on the gate stack?
  status: >-
    Pass, 3 of 3: 1.8 m stops, 0.49 m CTE, no contacts. Full default gate with
    skidpad: 21 of 21
  table: simulator-validation
---
# Skidpad on HIL, 2026-11-29

Does the skidpad event pass the Sim v2 skidpad rows on the gate stack
([#114](https://github.com/LonghornRacingElectric/lhre/issues/114),
[pass criteria](../../docs/plans/sim-v2-pass-criteria.md))? **Yes, 3 of 3.**

The runs used PR #137's reworked skidpad: the planner fits the rules layout
from the staging spot on uncolored LiDAR cones, the mission manager counts
2 right then 2 left laps, and metrics scores the figure eight
([planner](../../ros2/src/lhr_track_builder/README.md#skidpad-planning),
[lap count](../../ros2/src/lhr_mission_manager/README.md#skidpad),
[scoring](../../ros2/src/lhr_metrics/README.md#skidpad)), at `48b370ed`.
HIL ran the Jazzy container on its Quadro M4000 with the gate stack from `stack.args`: Gazebo
plant, Mid-360, stereo fusion, EKF and safety at the default 0.3 s LiDAR
timeout, no overrides. The [gate runner](../tools/gate/README.md) did the
runs and scored them:

```bash
SEEDS= ACCEL_REPEATS=0 SKIDPAD_REPEATS=3 OUT=$PWD/data/i114-skidpad ../testing/tools/gate/run_gate.sh
```

| Run | Outcome | Stop after finish | Off course | Cones | Max CTE | Max EKF error | Health |
| --- | --- | --- | --- | --- | --- | --- | --- |
| skidpad_r1 | `mission_finished` | 1.78 m | 0 | 0 | 0.489 m | 0.102 m | pass |
| skidpad_r2 | `mission_finished` | 1.79 m | 0 | 0 | 0.488 m | 0.103 m | pass |
| skidpad_r3 | `mission_finished` | 1.79 m | 0 | 0 | 0.487 m | 0.105 m | pass |

Limits: stop within 25 m, no off-course or cone contact, CTE at most
1.0 m, EKF error at most 0.5 m. Each run took 65 sim seconds at 0.67 to
0.78 times real time. `results.csv` has the scorer's full rows.

- **Acquisition.** Each run acquired the layout while parked, about 1 s
  after the first cones, from 10 to 13 inlier cones per circle at 0.019 to
  0.025 m RMS. The fitted origin was within 3 cm of the world's.
  Camera colors agreed with the fit on 7 to 10 cones and disagreed on none
  (run 3 had no confirmed color at acquisition, which the check allows).
- **Laps.** The mission manager logged `start, right, right, left, left` on
  every run and completed on the fourth lap's crossing; the planner's
  segments followed the same order. No planner fault or safety trip.
- **Refits.** About 440 refits per run, the last ones under 1.3 mm, with
  fit RMS near 0.014 m on all 60 ring cones. Each run's layout ended 2.9
  to 4.3 cm from the world's origin, the EKF error's scale.
- **CTE.** 0.49 m on every run, in line with what pure pursuit's 4.7 m
  lookahead gives on this geometry: a kinematic model of the route at the
  launch's pursuit settings cut the right-to-left change of direction by
  0.46 m. The conservative car box kept clear of the lines and cones.

## Full default gate

The default matrix at `02c9ef0d` (main through #315 merged in), same stack,
with skidpad no longer waived (`waived.txt` empty):

```bash
OUT=$PWD/data/i114-gate ../testing/tools/gate/run_gate.sh
```

**PASS, 21 of 21:** autocross seeds 1 to 5 three times each, acceleration
three times, skidpad three times. `gate-results.csv` has every row.

| Set | Runs | Stop after finish | Max CTE | Max EKF error | Lap / reference |
| --- | --- | --- | --- | --- | --- |
| Autocross seeds 1 to 5 | 15 | 1.37 to 1.90 m | 0.22 to 0.27 m | 0.053 to 0.064 m | 0.99 |
| Acceleration | 3 | 1.46 m | 0.005 m | 0.053 to 0.057 m | n/a |
| Skidpad | 3 | 1.77 to 1.79 m | 0.488 to 0.489 m | 0.108 to 0.109 m | n/a |

No off-course, cone contact, node exit, emergency or hang on any run. Sim
speed was 0.43 to 0.65 times real time. The skidpad rows repeat the 3 of 3
above on the newer merge.

## Gaps

- The Gazebo plant stops the wheels outright, so the 1.8 m stops say
  nothing about braking yet ([#199](https://github.com/LonghornRacingElectric/lhre/issues/199)).
  Skidpad has not run on `plant:=fmu`.
- Native IMU noise is off, as in the gate stack today.
- The refit follows the detector's averaged cone map, not each scan, so it
  shows drift slowly rather than relocalizing.

Raw bags and run folders are on HIL in
`~/lhr-test-data/2026-11-29-skidpad-hil/`; SharePoint upload pending.
