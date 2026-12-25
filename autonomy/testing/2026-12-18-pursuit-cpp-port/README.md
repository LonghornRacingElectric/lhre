---
campaign:
  question: >-
    Does the C++ `pursuit_node` command exactly what Python does on
    recordings, pass the gate, and what does it cost on the Orin?
  status: >-
    Identical commands on every recording (84 gate runs on jet-sone, 86,548
    ticks, 0 differ). Gate 21 of 21 for C++ and for Python on the same
    commit. On jet-sone the C++ node uses 6 to 10x less CPU per input and
    less than half the memory
  table: simulator-validation
---
# pursuit_node C++ port: parity, gate and timing (2026-12-18)

PR [#542](https://github.com/LonghornRacingElectric/lhre/pull/542) ports
`pursuit_node` to a C++ shell and core and makes it the default in both
demo launches ([#377](https://github.com/LonghornRacingElectric/lhre/issues/377)).
This is the evidence that the C++ node commands exactly what the Python
one does, that the stack still passes the gate with it, and what it costs on
jet-sone, the computer that goes on Orion.

- **Same commands, exactly.** The parity harness fed both cores every input
  of 84 gate runs and compared each 50 ms tick: the speed, the steering
  angle, the goal point and the curvature. 86,548 ticks, no tolerances, 0
  differ.
- **Gate:** C++ 21 of 21. Python on the same commit
  (`pursuit_impl:=python`) 21 of 21, with the same worst stop distance and
  cross-track error.
- **Timing on jet-sone:** the C++ node uses 6 to 10x less CPU per input
  and less than half the memory. Per control tick, the C++ core is 3.8 to
  4.0x faster. The binding makes the C++ core slower on the inputs that only
  store a value.

## Parity

The parity harness (`ros2 run lhr_cpp parity --sim-time`) replayed every
run of the four gate campaigns of this page and of the
[track_builder port](https://github.com/LonghornRacingElectric/lhre/pull/543).
All four record the node's inputs: `/clock`, `/lhr/track/centerline`,
`/lhr/vehicle/odom`, `/lhr/mission/status` and `/lhr/mission/complete`.
Both cores got the node's gate parameters: the launch defaults, with
`closed_path: false` and `wait_for_mission: true`. The tolerances file,
`config/pursuit_parity_tolerances.yaml`, is exact.

| Bags | Runs | Ticks | Differ |
| --- | --- | --- | --- |
| C++ pursuit gate | 21 | 21,646 | 0 |
| Python pursuit gate | 21 | 21,631 | 0 |
| C++ track_builder gate | 21 | 21,644 | 0 |
| Python track_builder gate | 21 | 21,627 | 0 |

Before this campaign, the same replay on 106 older jet-sone gate runs (12/2
and 12/3, six campaigns) compared 101,949 ticks, and 0 differed. Per run:
[parity.csv](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-18-pursuit-cpp-port/parity.csv).

## Gate

The default gate (21 runs: 5 autocross seeds x 3, acceleration x 3, skidpad
x 3) on the gate stack with the FMU plant, once with `pursuit_impl:=cpp`
and once with `pursuit_impl:=python`, on the same build:

| | C++ | Python |
| --- | --- | --- |
| Runs passed | 21 of 21 | 21 of 21 |
| Stop after finish, max / mean | 4.69 / 4.48 m | 4.69 / 4.45 m |
| Max cross-track error, worst autocross run | 0.256 m | 0.254 m |
| Max cross-track error, worst acceleration run | 0.004 m | 0.006 m |
| Max cross-track error, worst skidpad run | 0.351 m | 0.354 m |
| Autocross lap / reference | 1.04 every run | 1.04 every run |
| Cones hit, off course | 0, 0 | 0, 0 |
| Max EKF error | 0.110 m | 0.109 m |

The two differ only as runs of the same plan do. The sim is not
deterministic run to run, and the three repeats of one seed differ by about
as much. The parity shows that both cores give the same command for the
same inputs.

Per-run tables: [gate-cpp.md](gate-cpp.md), [gate-py.md](gate-py.md).

## Timing on jet-sone

Stock clocks (`jetperf status`: stock, power mode MAXN), nothing else
running, the shared bench lock held, on 8 of the C++ gate's bags: autocross
seeds 1 to 5 (repeat 1) and the three acceleration runs.

Node mode replays the four input topics at 5x the recording's pace. The
runs were recorded at about 0.2x real time, so 5x is about the car's own
rate. The nodes run on wall time, as on the car, so the replay leaves out
`/clock`.

| Node mode, 8 bags | Python | C++ |
| --- | --- | --- |
| CPU per input above idle, autocross | 1.37 to 1.42 ms | 0.14 to 0.18 ms (7.8 to 10.1x less) |
| CPU per input above idle, acceleration | 0.94 to 1.08 ms | 0.14 to 0.16 ms (5.9 to 7.6x less) |
| Commands published | 969 to 1,397 per bag | the same count, or 1 fewer |
| Peak RSS | 73 MiB | 32 MiB |

The node publishes on its 20 Hz wall-clock timer, so a run can end one tick
early or late. A first replay with `/clock` at 5x held the Python node at
100% of a core on `/clock` alone. The car has no `/clock`, so that replay
is not in the table.

Core mode calls both cores through the parity adapter, 3 passes after a
warm-up pass:

| Call | Python p50 / p99 | C++ p50 / p99 |
| --- | --- | --- |
| tick, autocross | 28.9 / 101.6 µs | 7.6 / 17.8 µs (3.8x faster) |
| tick, acceleration | 27.1 / 39.9 µs | 6.7 / 11.6 µs (4.0x faster) |
| odometry | 1.0 / 2.1 µs | 1.2 / 2.7 µs |
| mission status, mission complete | 0.5, 0.4 µs | 1.1, 0.9 µs |
| centerline | 0.9 / 7.2 µs | 3.7 / 32.8 µs |

A tick does the work: the closest point, two curvature estimates, the
lookahead search and the speed plan. There the C++ core is about 4x faster.
The other calls only store their input. A call into pybind11 costs about a
microsecond before any work, so through the binding they are slower in
C++. The centerline call also converts a Python list of points to a
`std::vector`. The C++ node does not pay either cost: its shell swaps each
message's buffer into the core.

## Setup

- jet-sone: JetPack r39.2.1, MAXN. The gate ran at stock clocks, one
  campaign at a time, with nothing else running.
- The PR at `3d589c65`, built on jet-sone with `scripts/build.sh`.
- FMU plant: vehicle `orion-baseline-3`, BobSim `d486bd3`, BobLib exporter
  `4f627f8`. The FMU was built on jet-sone from those pins (sha256
  `670676e3`).
- jet-sone had no `foxglove_msgs`, so `vehicle_scene` exited and every run
  failed the health check. After `ros-jazzy-foxglove-msgs` was installed
  there, both campaigns ran again. The tables above are from that run.
- Campaigns: Python 21:55 to 23:32 UTC and C++ 23:32 to 01:06 UTC, 12/18 to
  12/19. Raw data (bags, launch logs) stays on jet-sone in
  `~/ports/results/gate-pursuit-*`.

## How to rerun

The Python node left the repo with [#382](https://github.com/LonghornRacingElectric/lhre/issues/382). Run these commands on the commit
under Setup, or on another one that has both versions.
On a later commit, the launch ignores `pursuit_impl:=python` without a
warning and runs the C++ node.

From `autonomy/ros2`, with the workspace sourced:

```bash
OUT=data/pursuit-python EXTRA='pursuit_impl:=python' ../testing/tools/gate/run_gate.sh
OUT=data/pursuit-cpp EXTRA='pursuit_impl:=cpp' ../testing/tools/gate/run_gate.sh
# parity, once for each run's bag
TOL="$(ros2 pkg prefix --share lhr_control)/config/pursuit_parity_tolerances.yaml"
ros2 run lhr_cpp parity --adapter lhr_control.parity:PursuitAdapter --sim-time \
  --params pursuit.yaml --tolerances "$TOL" --bag "$BAG"
# timing, on jet-sone at stock clocks
ros2 run lhr_cpp timing core --adapter lhr_control.parity:PursuitAdapter --sim-time \
  --params pursuit.yaml --bag "$BAG"
ros2 run lhr_cpp timing node --python lhr_control/pursuit_node \
  --cpp lhr_control/pursuit_node_cpp --bag "$BAG" \
  --input /lhr/track/centerline --input /lhr/vehicle/odom \
  --input /lhr/mission/status --input /lhr/mission/complete \
  --output /lhr/vehicle/cmd --rate 5 -- --params-file pursuit.yaml -p use_sim_time:=false
```

`pursuit.yaml` holds the gate's node parameters: `ros2 param dump
/pure_pursuit` from a gate run.
