---
campaign:
  question: >-
    Does the C++ `mission_manager` decide exactly what Python does on
    recordings, pass the gate and the fault matrix, and what does it cost on
    the Orin?
  status: >-
    Identical decisions on every recording (113 runs on x86, 11 on the Orin, 0
    ticks differ). C++: gate 21 of 21, fault matrix 71 of 71. Python on the
    same commit: gate 21 of 21. On the Orin the C++ node uses 10 to 11x less
    CPU per input
  table: simulator-validation
---
# mission_manager C++ port: parity, gate, faults and timing (2026-12-05)

PR [#398](https://github.com/LonghornRacingElectric/lhre/pull/398) ports
`mission_manager` to a C++ shell and core and makes it the default in both
demo launches ([#379](https://github.com/LonghornRacingElectric/lhre/issues/379)).
This is the evidence that the C++ node decides exactly what the Python one
does, that the stack still passes the gate and the fault matrix with it, and
what it costs on jet-sone, the computer that goes on Orion.

- **Same decisions, exactly.** The parity harness fed both cores every input
  of every recorded run and compared each 100 ms tick: the state, completion,
  the plot number, the log lines, the acceleration distance and the skidpad
  laps, plus the notes each odometry message logs. 113 runs on x86 (65,258
  ticks) and 11 on jet-sone (aarch64, 5,525 ticks), with no tolerances and no
  tick that differs. The one place the math can differ is the speed:
  `std::hypot` and `math.hypot` may round the last bit differently, which
  could only change a decision for a speed within one ulp of the 0.5 m/s stop
  threshold. Every fault run trips safety, so the two cores went to
  EMERGENCY on the same tick every time; the skidpad runs counted the same
  four laps and completed on the same crossing.
- **Gate:** C++ 21 of 21. Python on the same commit (`mission_impl:=python`)
  21 of 21, with the same worst stop distance and cross-track error.
- **Fault matrix (C++):** PASS, 71 of 71 planned rows, 0 false trips on the
  5 clean laps.
- **Timing on jet-sone:** the C++ node uses 10 to 11x less CPU per input and half the memory.
  Per core call through the binding, C++ is slower on the inputs that only
  set a flag (the binding costs more than the logic) and 2x faster on skidpad
  odometry, where it counts laps.

## Parity

`mission_parity.py` runs `lhr_cpp`'s parity harness (`--sim-time`) over every
finished run of a campaign. Each run's node parameters come from its
`args.txt` the way the launch file builds them: the track forces the
acceleration and skidpad missions, `safety:=true` sets
`require_safety_heartbeat`, and `auto_go`, `ready_hold_sec` and
`safety_settle_s` pass through. Fault runs launch without metrics, so
nothing publishes `/lhr/metrics/lap_complete` there; for those runs the
script drops that input, since the node received none either.

| Bags | Runs | Ticks | Differ |
| --- | --- | --- | --- |
| C++ gate (x86) | 21 | 10,500 | 0 |
| Python gate (x86) | 21 | 10,502 | 0 |
| C++ fault matrix and clean laps (x86) | 71 | 44,256 | 0 |
| C++ gate subset on jet-sone (aarch64): 5 autocross, 3 acceleration, 3 skidpad | 11 | 5,525 | 0 |

The bags recorded the node's inputs with `RECORD_TOPICS` (gate README):
`/lhr/mission/emergency`, `/lhr/safety/heartbeat` and `/lhr/skidpad/layout`
on top of the runners' own odometry, centerline and lap topics.
The campaign's list also named `/lhr/mission/go` and `/lhr/mission/reset`,
but no gated run publishes them, so no bag holds them: the rerun below
leaves them out, and the unit tests are what cover them on both cores.
Results:
[parity-gate-cpp.csv](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-mission-cpp-port/parity-gate-cpp.csv),
[parity-gate-py.csv](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-mission-cpp-port/parity-gate-py.csv),
[parity-faults-cpp.csv](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-mission-cpp-port/parity-faults-cpp.csv),
[parity-aarch64-gate.csv](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-mission-cpp-port/parity-aarch64-gate.csv).

## Gate

The default gate (21 runs: 5 autocross seeds x 3, acceleration x 3, skidpad
x 3) on the gate stack with the FMU plant, both nodes' C++ ports the
default, and the same plan again with `mission_impl:=python`:

| | C++ | Python |
| --- | --- | --- |
| Runs passed | 21 of 21 | 21 of 21 |
| Stop after finish, max / mean | 4.68 / 4.39 m | 4.68 / 4.48 m |
| Max cross-track error, worst autocross run | 0.281 m | 0.281 m |
| Max cross-track error, worst skidpad run | 0.350 m | 0.350 m |
| Autocross lap / reference | 1.04 every run | 1.04 every run |
| Finish gap on truth (acceleration, skidpad) | 0.19 to 0.39 m | 0.39 m every run |

The two differ only as runs of the same plan do: the sim is not
deterministic run to run (the three repeats of one seed differ by about as
much), and both nodes complete on the same tick for the same inputs, as the
parity shows.

Per-run tables: [gate-cpp.md](gate-cpp.md), [gate-py.md](gate-py.md).

## Fault matrix

All 11 fault kinds at 3, 5 and 8 m/s, two runs each, and 5 clean laps, on
the C++ default: PASS, 71 of 71 planned rows. Every fault was caught by its
expected check, none tripped early, and every stop was within the PDR
formula and the trip limit; the clean laps had no false trips. These runs
mostly test `safety_node`; what they test here is that `mission_manager_cpp`
takes every trip to EMERGENCY and the brake follows, which the parity above
confirms tick by tick. Table: [faults-cpp.md](faults-cpp.md).

## Timing on jet-sone

Stock clocks (`jetperf status`: stock, power mode MAXN), nothing else
running, the shared bench lock held, on 11 of the C++ gate's bags. Node mode
replays the five input topics at 22x the recording's pace, about the car's own
rates (the runs were recorded at about 0.05x real time).

| Mode | Python | C++ |
| --- | --- | --- |
| node, CPU per input above idle (5 autocross, 3 acceleration bags) | 1.76 to 2.07 ms | 0.16 to 0.20 ms (10.2 to 11.2x less) |
| node, status messages published | 505 to 636 per bag | the same count on every bag |
| node, peak RSS | 68 MiB | 30 to 31 MiB |
| core, tick p50 / p99 (5 autocross bags) | 3.3 / 6.5 µs | 4.8 / 8.8 µs (1.4x slower) |
| core, odometry p50, autocross | 1.1 µs | 1.2 µs |
| core, odometry p50, skidpad (lap count) | 3.0 µs | 1.5 µs (2.0x faster) |
| core, heartbeat / centerline p50 | 0.6 / 0.4 µs | 0.9 / 0.9 µs |

The node is a 10 Hz timer, so it publishes a status per tick, not per input;
both published the same number on every bag. The node numbers are what Orion
pays: the Python node spends nearly all its time taking messages in through
rclpy and publishing, not deciding.

The core numbers are slower for C++ on most inputs, and that is the binding,
not the logic. Most handlers set a flag or two, which costs Python a fraction
of a microsecond; a call into pybind11 costs about that much before any work,
and a tick also builds a Tick, its notes and the state string as Python
objects on the way out. Where the core does real arithmetic, the skidpad
lap count (a frame change and three wraps per pose), C++ is twice as fast
through the same binding. The first run looked every method up on each call,
a new pybind11 wrapper each time; the adapter now looks them up once, which
took the C++ tick from 6.2 to 4.8 µs.

## Setup

- hil: 48 cores, Docker image `lhr-autonomy-dev`, BobSim 999dc843 and its
  FMU artifact (c684cd35), the PR at 9daf098a, eight workers, one container
  per shard (own PID namespace, ROS domain and Gazebo partition, no
  network). The campaign ran from 3:28 to 9:08 PM CT.
- jet-sone: JetPack r39.2.1, MAXN, stock clocks (`jetperf status`), the
  package built from the same tree. Timing held the shared bench lock
  (`/home/car/jetson-bench.lock`) with nothing else running.
- Raw data (bags, launch logs) stays on hil in `~/sc/out/mm*` and the merged
  scoring folders in `~/sc/merged/mm` and `~/sc/merged/mmpy`; the jet-sone
  copies are in `~/mmbags/`.

## How to rerun

The Python node left the repo with [#382](https://github.com/LonghornRacingElectric/lhre/issues/382). Run these commands on the commit
under Setup, or on another one that has both versions, such as d558794d on
`main`. `mission_parity.py` does not run on a later commit.

```bash
# record the node's inputs
RECORD_TOPICS="/lhr/mission/emergency /lhr/safety/heartbeat /lhr/skidpad/layout" \
  ../testing/tools/gate/run_gate.sh
# parity over a campaign folder (gate OUT or fault OUT)
python3 mission_parity.py --out parity.csv <campaign>...
# timing, on jet-sone at stock clocks
ros2 run lhr_cpp timing core --adapter lhr_mission_manager.parity:MissionAdapter --sim-time \
  --params mission_params.yaml --bag <run>/bag
ros2 run lhr_cpp timing node --python lhr_mission_manager/mission_manager \
  --cpp lhr_mission_manager/mission_manager_cpp --bag <run>/bag \
  --input /lhr/vehicle/odom --input /lhr/track/centerline --input /lhr/mission/emergency \
  --input /lhr/metrics/lap_complete --input /lhr/safety/heartbeat \
  --output /lhr/mission/status --rate 22 -- -p require_safety_heartbeat:=true
```
