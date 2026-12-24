---
campaign:
  question: >-
    Does the C++ skidpad planner match Python and pass the Gazebo gate?
  status: >-
    Both planners passed all 3 runs. Replay found zero differences outside
    tolerance across 11,492 outputs. Orin timing is pending.
  table: simulator-validation
---
# Skidpad planner C++ port (2026-12-06)

The [C++ planner](../../ros2/src/lhr_skidpad_planner/README.md) and the Python
planner each passed all three skidpad runs in the hardware-in-the-loop (HIL)
Gazebo gate. Recorded-data parity found zero differences outside tolerance
across the six recordings.

## Gate configuration

- The gate ran on HIL with a Quadro M4000 on December 6, 2026.
- The saved planner and launch sources match commit
  [`ca3129cb`](https://github.com/LonghornRacingElectric/lhre/commit/ca3129cb6d929110bb8df89b76a8c0e89e3bd5a0).
- The gate used the `orion-baseline-3` vehicle bundle and BobSim commit
  `999dc843`.
- Both variants used the Functional Mock-up Unit (FMU) plant, Mid-360,
  stereo fusion, and default safety settings.

## Gate scores

Both planners stopped 4.60 m past the finish in each run. The gate recorded
zero cone hits and zero off-course events in all six runs. The maximum pose
lag was 38 ms for each planner.

| Inertial measurement unit seed | C++ max cross-track error (m) | Python max cross-track error (m) |
| --- | --- | --- |
| 19 | 0.3461 | 0.3464 |
| 20 | 0.3500 | 0.3502 |
| 21 | 0.3490 | 0.3484 |

See [the gate scores CSV](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-skidpad-cpp-port/gate.csv)
for the full set of scores. HIL retains the gate summaries and recordings
under `~/skidpad-378.pVwigM/results/`.

## Recorded-data parity

The replay compares the two implementations on every bag. It uses the
recorded clock and feeds identical odometry, LiDAR cones, and fused colors
to both planners. The historical replay compared 11,492 outputs and zero
differed outside tolerance. Its largest path coordinate difference was
1.68 nm.

The Linux ARM64 replay used ROS 2 Jazzy in a local container. All six bags
passed on the updated branch. The replay compared 11,492 outputs, with
zero messages skipped and zero differences outside tolerance. The largest
path coordinate difference was 2.81 nm. See
[the per-run parity CSV](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-skidpad-cpp-port/parity-aarch64.csv).

## Rerun

The Python planner left the repo with [#382](https://github.com/LonghornRacingElectric/lhre/issues/382). Use the commit under
[Gate configuration](#gate-configuration), or another one that has both
versions. On a later commit, the launch ignores `skidpad_planner_impl:=python` without a
warning and runs the C++ node.

1. Build the ROS 2 workspace and source its install environment.
2. Record both variants. Follow the
   [gate instructions](../tools/gate/README.md) for hardware and isolation.
3. Replay the six bags and save a CSV with one row per recording.

From `autonomy/ros2`, record both implementations with the same settings.

```bash
for impl in cpp python; do
  SEEDS= ACCEL_REPEATS=0 SKIDPAD_REPEATS=3 IMU_SEED=19 \
    RECORD_TOPICS='/lhr/perception/cones_fused /lhr/skidpad/layout /lhr/skidpad/status' \
    OUT="$PWD/data/gate-$impl" EXTRA="skidpad_planner_impl:=$impl" \
    ../testing/tools/gate/run_gate.sh
done
```

Replay the default gate recordings. The
[replay script](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-skidpad-cpp-port/replay.py)
exits with a failure if a comparison fails. It does not run on a commit without
the Python planner.

```bash
python3 ../testing/2026-12-06-skidpad-cpp-port/replay.py \
  --out data/skidpad-parity.csv data/gate-cpp data/gate-python
```

Core and node timing at MAXN with stock clocks are pending on the Orin.
