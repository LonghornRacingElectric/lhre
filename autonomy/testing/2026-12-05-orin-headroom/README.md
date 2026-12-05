# Orin compute headroom, 2026-12-05

## Question

How much compute headroom does the car-side stack have on Orion's computer,
jet-sone (Jetson AGX Orin 64 GB), when it runs alone on the wall clock with
recorded sensor data and no simulator, at MAXN and at 30 W? Which nodes need
porting or GPU offload?
([#363](https://github.com/LonghornRacingElectric/lhre/issues/363); feeds
the compute line of the Bench Prep pass criteria,
[#356](https://github.com/LonghornRacingElectric/lhre/issues/356).)

## Answer

- **The Orin has plenty of cores; one Python node is at its limit.** At
  MAXN the car-side stack uses 2.7 to 2.9 of 12 cores, about 11 W, 0.9 GB
  and no GPU. But each Python node runs on one thread, and
  `camera_lidar_fusion`'s is at 0.91 to 0.95 of a core with a 30 Hz camera:
  it already skips 11 to 13% of its 10 Hz ticks. **Whole-stack headroom is
  therefore 1.1x at MAXN, set by fusion.** Every other node runs every tick.
- **Headroom per node at MAXN** (1 / main-thread load, stock clocks):
  fusion 1.1x, `lidar_cone_detector` 2.1x (about 2x on real Mid-360 scans),
  `track_builder` 2.1x, `skidpad_planner` 1.8x, `ekf_node` 3.5x,
  `pure_pursuit` 5.4x, `mission_manager` 5.8x, the C++ `safety_node` 14x.
  A pinned-clock sweep agrees: at a load about 2.3x heavier the detector
  reaches its 100 ms deadline and fusion runs under half its ticks, while
  the EKF, pursuit, mission manager and safety node still keep every tick.
- **At 30 W (8 cores at 1.73 GHz) the picture is the same, with fusion
  worse.** The stack uses 2.6 to 2.9 of 8 cores at 9.2 W (9.4 W on
  skidpad). Fusion is at 0.94 to 0.97 and skips 20% of its ticks; the
  headroom of every other node is within 10% of MAXN's. **Whole stack:
  1.0 to 1.1x, set by fusion.** The others: detector 2.2x, track builder
  2.3x, skidpad planner 1.7x, EKF 3.9x, pursuit 5.8x, mission manager
  6.1x, `safety_node` 13x. The stock governor keeps lightly loaded cores
  well below either mode's top clock, so only the saturated node feels the
  lower ceiling.
- **Scan-to-command age is about 410 ms median on autocross (p95 560 ms)
  and 200 ms on skidpad.** Most of it is the stages' timers, mostly the
  track builder's 5 Hz, not compute.
- **The detector is not the emergency the 12/2 replay suggested.** That
  replay ran its node defaults, which stack 0.5 s of scans. In the car's
  configuration it handles real Mid-360 scans at about 0.5 cores. It does
  have a timing bug: if its 10 Hz timer fires just after each scan arrives,
  before the EKF's next pose, it can stop processing scans altogether. Of
  12 full-stack runs, 2 stalled outright and tripped the safety node, and 1
  lost 10% of its scans ([below](#headroom-sweep-pinned-cpu-clocks)).
- **Needs work, in order:** fusion (port and move its image work to the
  GPU), the detector (port; fix the scan-time pose wait), the track builder
  (port and raise its rate), then the rest, whose cost is mostly rclpy
  itself ([below](#what-needs-work)).
- **Not covered yet:** the ZED SDK's own load (the camera arrives with
  [#359](https://github.com/LonghornRacingElectric/lhre/issues/359)),
  `camera_color_classifier` (not in the gate stack), the drivers and the
  CAN bridge, and #362's real bench sessions. `campaign.sh` reruns all of
  it on new bags or after each C++ port.

## Results

### Per node at 1x

The autocross run (46.9 s, 467 scans), stock clocks, two repeats; a range
is the spread between them. *Main* is the main thread's CPU: a Python node
takes, deserializes and handles every message on that one thread, so at 1.0
it falls behind no matter how many cores are free. *Headroom* is 1 / main
(for the C++ `safety_node`, 1 / its process CPU). A tick is one call of the
node's work timer; the detector's count only when a new scan was waiting.

| Node | Main thread (cores) | Process CPU (cores) | Headroom | Period | Tick p50 / p99 / max | Ticks run / due | Late ticks | RSS |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `camera_lidar_fusion` | **0.91** | 1.05 | **1.1x** | 100 ms | 39-42 / 69-86 / 84-96 ms | **406-416 / 469** | 18-19 | 266-290 MB |
| `lidar_cone_detector` | 0.45-0.47 | 0.46-0.48 | 2.1-2.2x | 100 ms | 32-35 / 85-92 / 97-103 ms | 469 / 469 | 0-2 | 100 MB |
| `track_builder` | 0.45-0.47 | 0.46-0.48 | 2.1-2.2x | 200 ms | 12-13 / 75-79 / 89-91 ms | 234 / 234 | 0 | 98 MB |
| `ekf_node` | 0.27-0.30 | 0.29-0.32 | 3.3-3.7x | 20 ms | 1.0 / 1.4 / 4.0 ms | 2344 / 2344 | 0 | 75 MB |
| `pure_pursuit` | 0.18-0.19 | 0.19-0.20 | 5.4x | 50 ms | 1.2 / 1.8 / 2.0 ms | 938 / 938 | 0 | 74 MB |
| `mission_manager` | 0.17 | 0.18 | 5.8x | 100 ms | 0.4 / 0.6 / 2.5 ms | 469 / 469 | 0 | 70 MB |
| `safety_node` (C++) | 0.05 | 0.07 | 14x | 50 ms | | | | 36 MB |
| ZED rig static TFs (5) | 0 | 0.01 | | | | | | 151 MB |
| **Stack** | | **2.7-2.8 of 12** | | | | | | 0.9 GB |

At 30 W, the second and third autocross runs (the first one's detector
stalled, [below](#headroom-sweep-pinned-cpu-clocks)):

| Node | Main thread (cores) | Headroom | Tick p50 / p99 / max | Ticks run / due | Late ticks |
| --- | --- | --- | --- | --- | --- |
| `camera_lidar_fusion` | **0.94** | **1.1x** | 43-48 / 85-92 / 102-106 ms | **368-377 / 469** | 106-114 |
| `lidar_cone_detector` | 0.44-0.45 | 2.2-2.3x | 34-35 / 89-90 / 94-98 ms | 469 / 469 | 0 |
| `track_builder` | 0.42-0.44 | 2.3-2.4x | 12 / 56-79 / 82-83 ms | 234 / 234 | 0 |
| `ekf_node` | 0.25-0.26 | 3.8-4.0x | 1.0 / 1.6 / 4.9 ms | 2344 / 2344 | 0 |
| `pure_pursuit` | 0.17 | 5.7-5.9x | 1.2 / 1.9 / 2.1 ms | 938 / 938 | 0-1 |
| `mission_manager` | 0.16-0.17 | 6.0-6.2x | 0.4 / 1.0 / 2.3 ms | 469 / 469 | 0 |
| `safety_node` (C++) | 0.05 | 13x | | | |
| **Stack** | 2.6 of 8 cores (process CPU) | | | | |

Power 9.2 W mean, 9.9 W peak; scan-to-command age 352-406 / 552-606 ms
(p50 / p95). The 30 W skidpad: fusion 0.97 (588 of 651 ticks),
`skidpad_planner` 0.57 (1.7x, 69 late ticks), stack 2.9 cores, 9.4 W.

The skidpad run (65.1 s) loads the stack the same way, with
`skidpad_planner` in place of `track_builder`: 0.54-0.55 main (1.8x), ticks
2.5 / 4.2 / 4.9 ms against 50 ms, but 75 to 162 of its 1302 ticks start
more than 25 ms late, because they queue behind its 18 ms cone-map callback
on the same thread. Fusion is again at 0.94-0.95, the stack at 2.9 cores.
[`results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/results.csv)
has every run and node.

**Where the time goes.** In the detector and fusion most of the main thread
is the node's own code. Everywhere else it is rclpy: waking up, taking each
message and turning it into Python objects. The callbacks of `ekf_node`,
`pure_pursuit` and `mission_manager` take 0.01 to 0.08 of a core, and the
rest of their 0.17 to 0.30 is that overhead, at 50 Hz odometry, IMU and
wheel speeds. `track_builder` spends 0.12 of its 0.46 in callbacks; the rest
is deserializing fusion's cone map, a `MarkerArray` of every cone, about
15 times a second. Fusion's own work is two callbacks of about 40 ms each:
one per detector map (updating the colour evidence and republishing both
maps) and one per camera frame (decoding it and finding colour regions),
plus deserializing 30 images a second.

**The load grows with the cone map.** The detector keeps every cone it has
seen, and fusion and the track builder handle the whole map each time. Over
the autocross run the map grows to 170 cones, and fusion's per-map callback
grows from about 30 ms to 115 ms (at 1.42 GHz), the detector's tick from 16
to 50 ms. A competition track with more cones per lap will cost more than
this 157 m course, so the headroom here is an upper bound until the map is
bounded or the nodes are ported.

### Headroom sweep: pinned CPU clocks

The autocross run again, with every CPU core pinned at one clock (setup
explains why this stands in for a faster replay). One run per clock. Main
thread in cores; fusion's ticks are the ones it ran out of 469 due.

| CPU clock | Detector ticks took | Scans processed | Fusion main / ticks | Detector main / tick p99 | Track builder main / tick p99 | EKF / pursuit / mission main | Age p50 / p95 | Safety |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2.2 GHz | 1x | 100% | 0.90 / 408 | 0.33 / 70 ms | 0.31 / 30 ms | 0.17 / 0.12 / 0.11 | 306 / 506 ms | no trip |
| 1.42 GHz | 1.44x | 95% | 0.97 / 345 | 0.44 / 99 ms | 0.37 / 41 ms | 0.24 / 0.14 / 0.14 | 387 / 587 ms | no trip |
| 1.11 GHz | (stalled) | 4% | 0.63 / 458 | 0.18 / 82 ms | 0.31 / 30 ms | 0.29 / 0.14 / 0.16 | 1916 / 6116 ms | **PERCEPTION_STALE** 1 s into driving |
| 0.73 GHz | 2.3x | 91% | 0.97 / **216** | 0.66 / **134 ms** | 0.48 / 126 ms | 0.38 / 0.23 / 0.24 | 586 / 986 ms | no trip |

- The clock is not the whole story. From 2.2 to 0.73 GHz (3.0x longer per
  cycle) the detector's ticks grew 2.3x, the track builder's 2.4x and the
  EKF's 1.7x, because memory runs at full speed throughout. So the 0.73 GHz
  row is a stack about 2.3x heavier, not 3x.
- **Fusion has no headroom at all.** It is at 0.90 even with every core at
  full clock, and at 1.42 GHz it drops a quarter of its ticks. Everything
  else still runs every tick at 1.42 GHz.
- **At about 2.3x (0.73 GHz) the detector reaches its deadline.** Its p99
  tick is 134 ms against 100 ms and it processes 91% of scans. Fusion runs
  under half its ticks. The EKF, pursuit, mission manager and
  `safety_node` still keep every tick there, so each has more than 2x.
- **The 1.11 GHz run failed for a different reason: a detector bug.** Its
  timer happened to fire 3 ms after each scan arrived, before the EKF's
  next pose, so every scan-time TF lookup failed. The detector keeps a
  failed scan to retry it, but the next scan replaces it before the next
  tick. It processed 20 of 469 scans, and the safety node tripped on a stale
  cone map. Here the timer's phase is fixed at launch. On the car the
  sensor's clock and the computer's drift apart, so the timer would sweep
  through the bad window (about the first 20 ms after each scan) and could
  stall the detector for minutes at a time. The same stall stopped the
  first 30 W autocross run (timer 9 ms after the scan, 19 working ticks)
  and cost the third 10% of its scans (timer near 0 ms). In every other
  run the timer fired 19 to 67 ms after the scan. The fix belongs in the detector: wait
  for the scan's pose instead of replacing the scan. Its C++ port is the
  natural place.
- Pinning the cores at 2.2 GHz cost 0.4 W over stock (11.2 against 10.8 W).
  The stock governor parks lightly loaded clusters at 0.73 GHz. Pinned, the
  small nodes need 35 to 40% less CPU and the median scan-to-command age
  drops from about 410 ms to 306 ms. Fusion is busy enough to run at full
  clock either way.

### Scan-to-command age

How old the newest LiDAR scan behind each steering command is, traced
through the callback logs (`age()` in `report.py`), over every command in
the replay.

| Run | p50 | p95 | max |
| --- | --- | --- | --- |
| Autocross (`track_builder` at 5 Hz) | 401-419 ms | 552-569 ms | 652-719 ms |
| Skidpad (`skidpad_planner` at 20 Hz) | 193-209 ms | 243-259 ms | 382-399 ms |

Most of it is waiting, not computing. Each stage runs on its own timer, so a
scan waits on average half a period at each one: 50 ms for the detector, 25
ms for pursuit and 100 ms for the 5 Hz track builder. Add about 35 ms of
detector work, 45 ms in fusion and 13 ms of track building, and the
expected median is near 270 ms; queueing behind fusion's busy thread makes
up the rest. The skidpad planner reads the detector's map directly at
20 Hz, which is why its age is half. The track builder's rate is the
biggest single lever on autocross latency, and it costs almost nothing to
raise: its tick takes 13 ms.

### Real Mid-360 scans through the detector

The detector alone on the three 10/4 recordings (stationary sensor on a
tripod, 10 Hz), at MAXN and stock clocks.

| Recording | Gate parameters: main / tick p50 / p99 / scans processed | Node defaults (12/2 replay): main / tick p50 / p99 / scans processed |
| --- | --- | --- |
| `cone_05m_level` | 0.48 / 45 / 84 ms / 99% | 0.90 / 92 / 133 ms / 98% |
| `large_out_15p16m_level` | 0.53 / 50 / 88 ms / 99% | 0.80 / 91 / 136 ms / 83% |
| `small_out_17p7m_level` | 0.49 / 46 / 85 ms / 99% | 0.73 / 82 / 124 ms / 83% |

- Real scans cost about 40% more than the simulated Mid-360's (45 to 50 ms
  per scan at p50 against 32 to 35 ms), so on the car the detector should
  sit near 0.5 cores (2x headroom) rather than the 2.2x the replay shows.
- At its node defaults the detector reproduces the 12/2 replay (about
  90 ms a scan, 83% of scans kept), because those defaults stack 0.5 s of
  scans. The gate and the car run `stack_window_sec:=0.0`, so the 12/2
  finding that the detector cannot keep up does not hold for the car's
  configuration.

## What needs work

In order:

1. **`camera_lidar_fusion`: port it and move its image work to the GPU**
   ([#373](https://github.com/LonghornRacingElectric/lhre/issues/373)). It
   is the only node already at its limit at MAXN, and it skips ticks.
   Both of its 40 ms callbacks are pure Python over every cone and every
   pixel. Finding colour regions in a 1280x720 frame is GPU work. For
   scale, a TensorRT detector the size of YOLO-nano takes 1.25 ms a frame
   on this GPU
   ([12/2](../2026-12-02-jetson-orin-benchmark/README.md#clock-pinning)).
   The GPU sits idle today. Until then, a ZED stream at 15 Hz instead of
   30 Hz halves the image deserializing it does for nothing; it only
   processes 10 frames a second.
2. **`lidar_cone_detector`: port it**
   ([#372](https://github.com/LonghornRacingElectric/lhre/issues/372)).
   It keeps up, near 0.5 cores on real scans, but its p99 tick is 85 to
   92 ms against a 100 ms period, so one slow scan already reaches its
   deadline. Under the car's configuration it is not the emergency the 12/2
   replay suggested
   ([#351](https://github.com/LonghornRacingElectric/lhre/issues/351)).
3. **`track_builder`: port it and raise its rate**
   ([#376](https://github.com/LonghornRacingElectric/lhre/issues/376)).
   Three quarters of its CPU is rclpy deserializing the cone map. Its 5 Hz
   timer is the largest part of the scan-to-command age, and its 13 ms tick
   leaves room for 10 or 20 Hz.
4. **`ekf_node`, `pure_pursuit`, `mission_manager`, `skidpad_planner`:
   port them when their turn comes**
   ([#375](https://github.com/LonghornRacingElectric/lhre/issues/375),
   [#377](https://github.com/LonghornRacingElectric/lhre/issues/377),
   [#379](https://github.com/LonghornRacingElectric/lhre/issues/379),
   [#378](https://github.com/LonghornRacingElectric/lhre/issues/378)).
   None is near a deadline. Together they cost about a core, almost all of
   it rclpy overhead, which C++ removes: `safety_node` handles more
   messages than any of them on 0.07 cores.
5. **Component containers**
   ([#381](https://github.com/LonghornRacingElectric/lhre/issues/381)):
   once the LiDAR and camera paths are C++, sharing a process would stop
   copying every scan, image and cone map between processes.

## Setup

**What runs.** [`car_stack.launch.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/car_stack.launch.py)
evaluates `gazebo_demo.launch.py` with a gate run's own arguments and keeps
only what runs on Orion: `lidar_cone_detector`, `camera_lidar_fusion`,
`ekf_node`, `track_builder` (`skidpad_planner` on the skidpad),
`pure_pursuit`, `mission_manager`, the C++ `safety_node` and the ZED rig's
static transforms. The nodes get exactly the gate's parameters, with
`use_sim_time` off. The simulator, its bridges, the LiDAR caster, the command
adapter, metrics and viewers are not started. Everything but `safety_node`
is still Python; the remaining C++ ports
([milestone 5](https://github.com/LonghornRacingElectric/lhre/milestone/5))
will change these numbers, and rerunning the campaign measures them.

**Inputs.** The hil campaign bags have the LiDAR, IMU and wheel speeds but
no camera, so fusion would have nothing to do on them.
[`record.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/record.sh)
records one gate-stack autocross (seed 1) and one skidpad on the Orin with
the Gazebo plant, with every topic the car-side stack reads from its sensors
plus the left ZED image (1280x720 RGB at 30 Hz). Which plant moved the car
does not change the work per message. The 10/4 Mid-360 recordings (real
LiDAR, stationary, on SharePoint) go through the detector alone, to check
that the simulated scans cost what real ones do.

**Replay.** [`player.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/player.py)
stands in for the sensor drivers. It sends each message at the spacing of the
header stamps, which are capture times, so a bag recorded at 0.3x real time
still plays at 1x. It overwrites each stamp with the wall-clock time it is
due (it goes out within 1 to 5 ms of that), so freshness checks and
scan-time TF lookups see live data and an image keeps its camera_info's
stamp. It publishes the raw bytes without deserializing them. The recorder
kept only 23% (autocross) and 16% (skidpad) of the 30 Hz frames under
rendering load, so the player sends the newest recorded frame at a steady
30 Hz; a repeated frame costs fusion as much as a new one.
`/lhr/vehicle/odom_truth` goes out for the first second only, to seed the
EKF the way a survey fix will on the car.

**Why not replay faster than real time.** On the wall clock a 2x replay
does not double the work. The nodes run on fixed timers (the detector
processes the newest scan at 10 Hz and drops the rest), and the EKF's dead
reckoning would fall behind the LiDAR's view of the world, smearing the cone
map. The sweep instead keeps the data at 1x and pins every CPU core at
2.2 GHz (MAXN's top), 1.42, 1.11 and 0.73 GHz, 1 to 3.02 times as long per
cycle. Pinned, not capped: the stock governor parks lightly loaded clusters
at 0.73 GHz, so a cap alone would slow only some cores. Memory clocks stay
with their governor, so the ticks slow less than the clock does; the tick
times say how much heavier each step really is (2.3x at 0.73 GHz).

**What is measured.** Every Python callback's wall and CPU time, through
[`cbtime/sitecustomize.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/cbtime/sitecustomize.py),
which wraps each timer and subscription without touching the nodes. Each
process's CPU and RSS every second. `tegrastats` every 500 ms. The stack's
outputs and its mission and safety state
([`probe.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/probe.py)).
[`report.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/report.py)
turns the runs into tables, over the player's first to last message.

Each run holds `/home/car/jetson-bench.lock`, so two timing runs on the box
never overlap, and uses its own `ROS_DOMAIN_ID` with localhost-only
discovery.

## How to rerun

On the Jetson, after `../../ros2/scripts/build.sh`:

```bash
./record.sh                              # the input bags, once; raw data stays off git
./campaign.sh                            # every run in the current power mode
python3 report.py ~/hr-data/runs/*       # tables
```

[`headroom.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/headroom.sh)
runs one replay (`headroom.sh <label> <bag> <gazebo_demo args>`);
`CAP_KHZ` pins every CPU core at that clock for it and puts the old limits
back afterwards.
Change the power mode with `sudo nvpmodel -m 0` (MAXN) or `-m 2` (30 W) and
a reboot, then check that `nvpmodel -q --verbose` shows `REAL_VAL` equal to
`CONF_VAL` ([12/2 writeup](../2026-12-02-jetson-orin-benchmark/README.md#power-modes)).
