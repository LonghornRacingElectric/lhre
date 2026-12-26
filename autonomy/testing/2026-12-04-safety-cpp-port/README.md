---
campaign:
  question: >-
    Does the C++ `safety_node` decide exactly what Python does on recordings,
    pass the gate and trip every fault case, and what does it cost on the
    Orin?
  status: >-
    Identical decisions on every recording (184 runs on x86, 14 on the Orin, 0
    ticks differ). C++ and Python both pass the gate 21 of 21 and the fault
    matrix 71 of 71. On the Orin the C++ node uses 12x less CPU per input
  table: simulator-validation
---
# safety_node C++ port: parity, gate, faults and timing (2026-12-04)

## Question

Does the C++ `safety_node` (#380, PR #394) decide exactly what the Python
node decides on real recordings, does the stack still pass the default gate
and trip every fault matrix case with it, and what does it cost on the Orin?

## Answer

- **Same decisions, exactly.** The parity harness fed both cores every
  input of the recorded gate runs and compared each 50 ms tick: emergency,
  heartbeat, the fault shown and live, and the status text. Python gate
  bags: 21 of 21 runs identical on x86 (21,013 ticks), 14 of 14 on jet-sone
  (aarch64, 13,282 ticks), with no tolerances. The C++ campaign's 92 runs
  matched too, and so did all 71 Python fault runs: 184 runs and
  219,041 ticks on x86. In the
  fault runs the node trips, so the two cores trip on the same tick with the
  same fault every time.
- **The gate passes with the C++ node.** 21 of 21 runs pass with
  `safety_node_cpp`. The Python node on the same tracks and seeds passed 21
  of 21. Laps match, and each run's maximum cross-track error is within
  0.015 m and its EKF error within 0.003 m of the Python run with the same
  seed and repeat; the three repeats of one seed spread up to 0.019 m.
- **Every fault trips as it should with the C++ node.** The fault matrix
  passes, 71 of 71: each of the 11 faults is caught by its expected check in
  the 3, 5 and 8 m/s tiers, within its trip limit and the PDR stopping
  distance, and the 5 clean laps never trip. `geofence` trips at about
  6 m/s in the 8 m/s tier, because the car reaches the fence before it
  reaches full speed. The Python node passes the same matrix, 71
  of 71, caught by the same checks as C++ with trip latencies within
  0.05 s. Those gaps come from the runs, not the nodes: on the same inputs
  the two trip on the same tick. `steer_freeze` differs by up to 0.18 s,
  since it only shows once the command moves off the frozen angle. The last
  17 Python runs waited for a reboot after an unattended NVIDIA driver
  upgrade on hil, and two were rerun after the FMU plant crashed
  ([setup](#setup)).
- **C++ uses 12x less CPU on the Orin.** Replayed at the car's rates, the
  node took 0.17 ms of CPU per input against 2.04 ms for Python (11.9x), and
  34 MiB against 73 MiB. Almost all of Python's cost is rclpy taking the
  message in; the checks themselves are a few microseconds in either
  language.
- **Through the binding, the one-line handlers are slower in C++.** `timing
  core` calls each core through Python. The tick (1.2x), odometry (1.7x) and
  steering (2.2x) calls are faster in C++, but `on_lidar`, `on_wheels` and
  the other handlers that store one number cost about 1.2 µs against 0.5 µs:
  that is pybind11's call overhead on the Orin, more than the work. The node
  never crosses the binding, so the car never pays it. Before two fixes the
  gap was 3 to 4x (below).

## Results

### Parity

`safety_parity.py` runs `lhr_cpp`'s parity harness (`--sim-time`) over every
finished run of a campaign. Each run's node parameters come from its
`args.txt` the way the launch file builds them: the planner's cone topic,
the monitor flags from `perception` and `estimator`, and any `safety_*`
threshold.

| Bags | Machine | Runs identical | Ticks compared |
| --- | --- | --- | --- |
| Python gate (d7f34fdc) | hil (x86) | 21 of 21 | 21,013 |
| Python gate (d7f34fdc) | jet-sone (aarch64) | 14 of 14 | 13,282 |
| C++ gate and fault matrix (1682d315) | hil (x86) | 92 of 92 | 109,518 |
| Python fault matrix (d7f34fdc) | hil (x86) | 71 of 71 | 88,510 |

Per run:
[parity-py-gate.csv](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-04-safety-cpp-port/parity-py-gate.csv),
[parity-aarch64-py-gate.csv](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-04-safety-cpp-port/parity-aarch64-py-gate.csv),
[parity-cpp.csv](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-04-safety-cpp-port/parity-cpp.csv),
[parity-py-faults.csv](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-04-safety-cpp-port/parity-py-faults.csv).

### Gate and fault matrix

hil, 8 runs at a time in separate containers (the
[11/30 sharding rules](../tools/gate/README.md)), FMU plant, default gate
(21 runs) and fault matrix (71 runs), merged and scored once per campaign.

| Campaign | Commit | Node | Gate | Fault matrix |
| --- | --- | --- | --- | --- |
| Python baseline | d7f34fdc (main + `RECORD_TOPICS`) | `safety_node` | 21 of 21 pass | 71 of 71 pass |
| C++ | 1682d315 | `safety_node_cpp` | 21 of 21 pass | 71 of 71 pass |

The Python baseline is the original node, before the port moved its glue
into `SafetyCore`; parity compares that refactor's Python core with C++.
Summaries: [gate-py.md](gate-py.md), [gate-cpp.md](gate-cpp.md),
[faults-cpp.md](faults-cpp.md), [faults-py.md](faults-py.md).

### Timing on jet-sone

Stock clocks (`jetperf status`: stock, power mode MAXN), nothing else
running, on the Python gate's bags. Node mode replays the eight input topics
at 22x the recording's pace, which is the car's own rates (the runs were
recorded at about 0.045x real time).

| Mode | Python | C++ |
| --- | --- | --- |
| node, CPU per input above idle (3 autocross and acceleration bags) | 2.04 ms | 0.17 ms (11.9x less) |
| node, heartbeats published | 2,738 | 2,741 |
| node, peak RSS | 73 MiB | 34 MiB |
| core, tick p50 / p99 (13 bags) | 11.8 / 15.8 µs | 10.0 / 14.1 µs |
| core, odometry p50 | 4.1 µs | 2.4 µs |
| core, measured steering p50 | 2.0 µs | 0.9 µs |
| core, LiDAR arrival p50 | 0.5 µs | 1.2 µs |
| core, wheel speeds p50 | 0.5 µs | 1.1 µs |

The core tick includes the adapter building the status text and the
comparison dict on both sides. Skidpad bags are left out of timing: they
read the detector's cone map, not the fused one the other runs read.

The first run found two problems, both fixed in PR #394:

- **The timing harness couldn't feed the node.** It published every input
  volatile, and `safety_node` takes the cone map transient-local, as the
  planner does, so the C++ and Python nodes never subscribed. The harness
  now publishes every input reliable and transient-local, which matches any
  subscription (`track_builder`'s port needs the same).
- **The binding cost more than the logic.** The adapter fetched
  `core.monitor` for every message, a new pybind11 wrapper each time, and
  every `Fault` going out re-imported the module and called the enum. With
  both fixed the tick went from 14.1 to 10.0 µs and the handlers from about
  2.5 to 1.2 µs.

## Setup

- hil: 48 cores, Docker image `lhr-autonomy-dev`, BobSim 999dc843 and its
  FMU artifact, one container per shard (own PID namespace, ROS domain and
  Gazebo partition, no network). `RECORD_TOPICS` added the safety node's
  inputs to the bags (gate README); about 4 MB per sim second with the
  cloud.
- Raw data (bags, launch logs) stays on hil in `~/sc/out/` and the merged
  scoring folders in `~/sc/merged/`.
- At 6:57 AM `unattended-upgrade` moved hil's NVIDIA userspace from
  580.178.04 to 580.196.07 while the 580.178.04 kernel module stayed loaded.
  Runs already going finished normally; every new `docker run --gpus all`
  failed (`nvidia-persistenced` stopped, NVML version mismatch) until a
  reboot. The Python `wheel_drop`, `geofence` and clean-lap shards (17
  runs) ran that evening, after the reboot (`~/sc/requeue.sh`). hil now
  holds its NVIDIA driver and kernel back from automatic upgrades
  (`/etc/apt/apt.conf.d/51lhr-gpu-hold`), so a campaign can't lose its GPU
  partway; both get updated by hand between campaigns. The kernel is held
  too because hil's driver module ships with each kernel.
- Two of those 17 runs (clean lap seed 2, and `wheel_drop` at 8 m/s repeat
  1) stopped about 30 sim seconds in, when the BobLib FMU's `fmi2DoStep`
  failed fatally and took the launch down. It was the first FMU crash in
  about 180 runs, and `safety_node` wasn't involved: in the `wheel_drop`
  run it had already caught `WHEEL_STALE`. Both reruns passed. The crashed
  runs are on hil in `~/sc/failed-fmu/`.

## How to rerun

The Python node left the repo with [#382](https://github.com/LonghornRacingElectric/lhre/issues/382). Run these commands on a commit
that has both versions, such as d558794d on `main`. `safety_parity.py` does not
run on a later commit.

```bash
# parity over a campaign folder (gate OUT or fault OUT)
python3 safety_parity.py --out parity.csv <campaign>...
# timing, on jet-sone at stock clocks
ros2 run lhr_cpp timing core --adapter lhr_safety.parity:SafetyAdapter --sim-time \
  --params safety_gate.yaml --bag <run>/bag
ros2 run lhr_cpp timing node --python lhr_safety/safety_node --cpp lhr_safety/safety_node_cpp \
  --bag <run>/bag --input /lhr/lidar/points --input /lhr/perception/cones_classified \
  --input /lhr/imu/data --input /lhr/sensor/wheel_speeds --input /lhr/vehicle/odom \
  --input /lhr/vehicle/cmd --input /lhr/vehicle/steering_measured --input /lhr/mission/status \
  --output /lhr/safety/heartbeat --rate 22 -- -p cone_topic:=/lhr/perception/cones_classified
```

`safety_gate.yaml` is `cone_topic: /lhr/perception/cones_classified`.
