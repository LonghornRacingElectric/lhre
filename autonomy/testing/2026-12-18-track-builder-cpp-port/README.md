---
campaign:
  question: >-
    Does the C++ `track_builder` publish exactly the centerline Python does
    on recordings, pass the gate, and what does it cost on the Orin?
  status: >-
    Identical centerlines on every recording (72 gate runs on jet-sone, 36
    of them also without color, 0 differ). Gate 21 of 21 for C++ and Python on the same
    commit. On jet-sone the C++ node uses 16 to 20x less CPU per input and a
    third of the memory, and a C++ tick is about 6x faster
  table: simulator-validation
---
# track_builder C++ port: parity, gate and timing (2026-12-18)

PR [#543](https://github.com/LonghornRacingElectric/lhre/pull/543) ports
`track_builder` to a C++ shell and core and makes it the default in both
demo launches ([#376](https://github.com/LonghornRacingElectric/lhre/issues/376)).
This is the evidence that the C++ node publishes exactly the centerline the
Python one does, that the stack still passes the gate with it, and what it
costs on jet-sone, the computer that goes on Orion.

- **Same centerlines, exactly.** The parity harness fed both cores every
  cone map and odometry message of 72 gate runs and compared each 200 ms
  tick: the header and every point. No tolerances, and no tick differs.
- **Gate:** C++ 21 of 21. Python on the same commit
  (`track_builder_impl:=python`) 21 of 21.
- **Timing on jet-sone:** the C++ node uses 16 to 20x less CPU per input
  and a third of the memory. Per tick, the C++ core is 6.1 to 6.3x faster.

## Parity

The parity harness (`ros2 run lhr_cpp parity --sim-time`) replayed every
autocross and acceleration run of the four gate campaigns of this page and
of the [pursuit port](https://github.com/LonghornRacingElectric/lhre/pull/542).
Skidpad runs start the skidpad planner instead of `track_builder`, so they
have nothing to compare. Each run's parameters are the gate's: `boundary`
pairing, `constrained_greedy` chaining, and the track width of the course.

The gate stack runs LiDAR with camera fusion, so the node reads
`/lhr/perception/cones_classified`. A second replay, on this page's two campaigns, fed both cores
`/lhr/sensor/cones_detected` with `boundary_use_color: false`, the LiDAR
branch without fusion.

| Bags | Runs | Centerlines, classified | Centerlines, detected without color | Differ |
| --- | --- | --- | --- | --- |
| C++ track_builder gate | 18 | 4,345 | 4,345 | 0 |
| Python track_builder gate | 18 | 4,340 | 4,340 | 0 |
| C++ pursuit gate | 18 | 4,345 | not run | 0 |
| Python pursuit gate | 18 | 4,342 | not run | 0 |

Before this campaign, the same replay on 91 older jet-sone gate runs (12/2
and 12/3) compared 20,470 centerlines, and 0 differed. Per run:
[parity.csv](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-18-track-builder-cpp-port/parity.csv).

## Gate

The default gate (21 runs: 5 autocross seeds x 3, acceleration x 3, skidpad
x 3) on the gate stack with the FMU plant, once with
`track_builder_impl:=cpp` and once with `track_builder_impl:=python`, on the
same build:

| | C++ | Python |
| --- | --- | --- |
| Runs passed | 21 of 21 | 21 of 21 |
| Stop after finish, max / mean | 4.69 / 4.45 m | 4.68 / 4.41 m |
| Max cross-track error, worst autocross run | 0.256 m | 0.251 m |
| Max cross-track error, worst acceleration run | 0.005 m | 0.006 m |
| Max cross-track error, worst skidpad run | 0.354 m | 0.352 m |
| Autocross lap / reference | 1.04 every run | 1.04 every run |
| Cones hit, off course | 0, 0 | 0, 0 |
| Max EKF error | 0.109 m | 0.110 m |

The two differ only as runs of the same plan do. The sim is not
deterministic run to run, and the three repeats of one seed differ by about
as much. The skidpad runs do not start `track_builder`, so they test only
that the switch leaves skidpad alone.

Per-run tables: [gate-cpp.md](gate-cpp.md), [gate-py.md](gate-py.md).

## Timing on jet-sone

Stock clocks (`jetperf status`: stock, power mode MAXN), nothing else
running, the shared bench lock held, on 8 of the C++ gate's bags: autocross
seeds 1 to 5 (repeat 1) and the three acceleration runs.

Node mode replays the classified cones and odometry at 5x the recording's
pace. The runs were recorded at about 0.2x real time, so 5x is about the
car's own rate. The nodes run on wall time, as on the car, so the replay
leaves out `/clock`.

| Node mode, 8 bags | Python | C++ |
| --- | --- | --- |
| CPU per input above idle, autocross | 7.17 to 7.32 ms | 0.43 to 0.46 ms (15.8 to 16.7x less) |
| CPU per input above idle, acceleration | 5.36 to 5.37 ms | 0.26 to 0.30 ms (17.7 to 20.3x less) |
| Centerlines published | 242 to 334 per bag | the same count on every bag |
| Peak RSS | 97 MiB | 31 to 32 MiB |

A first replay with `/clock` at 5x held the Python node at 100% of a core
on `/clock` alone. The car has no `/clock`, so that replay is not in the
table.

Core mode calls both cores through the parity adapter, 3 passes after a
warm-up pass:

| Call | Python p50 / p99 | C++ p50 / p99 |
| --- | --- | --- |
| tick, autocross | 2,657 / 10,228 µs | 439 / 1,425 µs (6.1x faster) |
| tick, acceleration | 1,522 / 3,072 µs | 244 / 499 µs (6.3x faster) |
| cone map, autocross | 15.5 / 31.0 µs | 16.2 / 33.7 µs |
| odometry | 0.5 / 1.9 µs | 1.0 / 5.1 µs |

A tick does the work: the triangulation, the pairing and the chaining. There
the C++ core is about 6x faster, and its worst tick is 7x faster. The cone
map call copies the cones in, and the odometry call stores a pose. Through
pybind11 each costs about a microsecond more than in Python. The C++ node
calls its core directly and does not pay that cost.

## Setup

- jet-sone: JetPack r39.2.1, MAXN. The gate ran at stock clocks, one
  campaign at a time, with nothing else running.
- The PR at `0f0c104d`, built on jet-sone with `scripts/build.sh`.
- FMU plant: vehicle `orion-baseline-3`, BobSim `d486bd3`, BobLib exporter
  `4f627f8`. The FMU was built on jet-sone from those pins (sha256
  `670676e3`).
- Campaigns: Python 01:06 to 02:44 UTC and C++ 02:44 to 04:19 UTC, 12/19.
  Raw data (bags, launch logs) stays on jet-sone in
  `~/ports/results/gate-track_builder-*`.

## How to rerun

The Python node left the repo with [#382](https://github.com/LonghornRacingElectric/lhre/issues/382). Run these commands on the commit
under Setup, or on another one that has both versions.
On a later commit, the launch ignores `track_builder_impl:=python` without a
warning and runs the C++ node.

From `autonomy/ros2`, with the workspace sourced:

```bash
OUT=data/tb-python EXTRA='track_builder_impl:=python' ../testing/tools/gate/run_gate.sh
OUT=data/tb-cpp EXTRA='track_builder_impl:=cpp' ../testing/tools/gate/run_gate.sh
# parity, once for each autocross and acceleration run's bag
ros2 run lhr_cpp parity --adapter lhr_track_builder.parity:TrackBuilderAdapter --sim-time \
  --params track-builder.yaml --bag "$BAG"
# timing, on jet-sone at stock clocks
ros2 run lhr_cpp timing core --adapter lhr_track_builder.parity:TrackBuilderAdapter --sim-time \
  --params track-builder.yaml --bag "$BAG"
ros2 run lhr_cpp timing node --python lhr_track_builder/track_builder \
  --cpp lhr_track_builder/track_builder_cpp --bag "$BAG" \
  --input /lhr/perception/cones_classified --input /lhr/vehicle/odom \
  --output /lhr/track/centerline --rate 5 -- --params-file track-builder.yaml -p use_sim_time:=false
```

`track-builder.yaml` holds the run's node parameters, from
`ros2 param dump /track_builder`. For the uncolored replay, set
`cone_topic: /lhr/sensor/cones_detected` and `boundary_use_color: false`,
and add `--topic cones=/lhr/sensor/cones_detected`.
