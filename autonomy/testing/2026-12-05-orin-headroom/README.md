---
campaign:
  question: >-
    How much compute headroom does the car-side stack have on the Orin alone,
    on the wall clock, at MAXN and 30 W, and which nodes need porting or GPU
    offload?
  status: >-
    2.7 of 12 cores (MAXN) and 2.6 of 8 (30 W), about 11 / 9 W, no GPU, but no
    whole-stack headroom: `camera_lidar_fusion`'s thread saturates as the cone
    map grows and skips 11 to 22% of its autocross ticks. 1 / main-thread
    load: detector and track builder about 2x (detector deadline 1.1 to 1.2x),
    skidpad planner 1.8x, EKF 3.3 to 4x, pursuit and mission manager 5 to 6x,
    C++ `safety_node` 13x. Fusion first (port, image work to the GPU). A
    detector timer/pose race stalled 2 of 12 runs, fixed in #403
  table: simulator-validation
---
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
  `camera_lidar_fusion`'s is saturated: 0.91 to 0.95 of a core averaged
  over a run, and 1.00 once the first third is over. On autocross it skips
  11 to 13% of its 10 Hz ticks. **The whole stack therefore has no
  headroom at MAXN, set by fusion** (1 / its run average would say 1.1x).
  Every other node runs every tick.
- **Headroom per node at MAXN**, as 1 / main-thread load over the run and as
  deadline headroom (period / p99 tick), stock clocks: fusion 1.1x / 1.2 to
  1.4x, `lidar_cone_detector` 2.1 to 2.2x / 1.1 to 1.2x, `track_builder` 2.1
  to 2.2x / 2.5 to 2.7x, `skidpad_planner` 1.8x / 12x, `ekf_node` 3.3 to
  3.7x / 14 to 15x, `pure_pursuit` 5.4x / 27 to 29x, `mission_manager` 5.8x
  / over 100x, the C++ `safety_node` 14x. These are run averages, and the
  load grows with the cone map: in the last third of autocross the detector
  and track builder are at 0.51 to 0.55 (about 1.9x). On real Mid-360 scans
  in the full stack the detector would be near 0.55 to 0.6 cores, 1.6 to
  1.8x ([below](#real-mid-360-scans-through-the-detector)).
- **A pinned-clock sweep** loads the detector and fusion up to about 1.7x
  their stock load (every core at 0.73 GHz). There the detector misses its
  deadline (p99 tick 153 ms, 85% of scans processed) and fusion runs under
  half its ticks. It loads the EKF, pursuit and mission manager only 1.3 to
  1.4x, so it cannot test their larger headroom.
- **At 30 W (8 cores at 1.73 GHz) the picture is the same, with fusion
  worse.** The stack uses 2.6 to 2.9 of 8 cores at 9.2 W (9.4 W on
  skidpad). Fusion is at 0.94 to 0.97 and skips 20 to 22% of its ticks on
  autocross, 10% on skidpad. Every other node's headroom is within 12% of
  MAXN's, mostly a little higher. **Whole stack: no headroom, set by
  fusion.** The others: detector 2.2x, track builder 2.3x, skidpad planner
  1.7x, EKF 3.9x, pursuit 5.8x, mission manager 6.1x, `safety_node` 13x.
  The stock governor keeps lightly loaded cores well below either mode's
  top clock, so only the saturated node feels the lower ceiling.
- **Scan-to-command age is about 410 ms median on autocross (p95 560 ms)
  and 200 ms on skidpad**, plus the LiDAR driver's delay, which the replay
  leaves out. Most of it is the stages' timers, mostly the track builder's
  5 Hz, not compute.
- **The 12/2 replay's slow detector came from scan stacking.** With the
  gate's parameters plus 0.5 s of stacking it takes 110 to 185 ms a real
  scan and processes 44% of them; without stacking, as the gate and the car
  run it, 45 to 50 ms and 99%. It did have a timing bug, fixed since in
  [#403](https://github.com/LonghornRacingElectric/lhre/pull/403): if its
  10 Hz timer fired just after each scan arrived, before the EKF's pose for
  it, it stopped processing scans. Of 12 full-stack runs, 2 stalled
  outright and tripped the safety node, and 1 lost 10% of its scans. The
  replay sends each scan exactly at its stamp, which opens that window;
  whether the car's driver delay does is not shown
  ([below](#headroom-sweep-pinned-cpu-clocks)).
- **Needs work, in order:** fusion (port and move its image work to the
  GPU), the detector (port, keeping #403's pose wait), the track builder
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
over the run (for the C++ `safety_node`, 1 / its process CPU). A tick is one
call of the node's work timer. *Deadline* is the period over the p99 tick:
how much longer the slowest ticks could get before they overrun. *Ticks run
/ due* counts every timer call; for the detector the tick times count only
calls that processed a scan, and the scans it processed are a column of
`results.csv`.

| Node | Main thread (cores) | Process CPU (cores) | Headroom | Deadline | Period | Tick p50 / p99 / max | Ticks run / due | Late ticks | RSS |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `camera_lidar_fusion` | **0.91** | 1.05 | **1.1x** | 1.2-1.4x | 100 ms | 39-42 / 69-86 / 84-96 ms | **406-416 / 469** | 18-19 | 266-290 MB |
| `lidar_cone_detector` | 0.45-0.47 | 0.46-0.48 | 2.1-2.2x | 1.1-1.2x | 100 ms | 32-35 / 85-92 / 97-103 ms | 469 / 469 | 0-2 | 100 MB |
| `track_builder` | 0.45-0.47 | 0.46-0.48 | 2.1-2.2x | 2.5-2.7x | 200 ms | 12-13 / 75-79 / 89-91 ms | 234 / 234 | 0 | 98 MB |
| `ekf_node` | 0.27-0.30 | 0.29-0.32 | 3.3-3.7x | 14-15x | 20 ms | 1.0 / 1.4 / 4.0 ms | 2344 / 2344 | 0 | 75 MB |
| `pure_pursuit` | 0.18-0.19 | 0.19-0.20 | 5.4x | 27-29x | 50 ms | 1.2 / 1.8 / 2.0 ms | 938 / 938 | 0 | 74 MB |
| `mission_manager` | 0.17 | 0.18 | 5.8x | over 100x | 100 ms | 0.4 / 0.6 / 2.5 ms | 469 / 469 | 0 | 70 MB |
| `safety_node` (C++) | 0.05 | 0.07 | 14x | | 50 ms | | | | 36 MB |
| ZED rig static TFs (5) | 0 | 0.01 | | | | | | | 151 MB |
| **Stack** | | **2.7-2.8 of 12** | | | | | | | 0.9 GB |

**Why fusion skips ticks with 1.2x deadline headroom.** Its tick is not what
overruns. The same thread runs a callback per detector map, which updates
every cone's colour evidence, and it grows with the map: from 21 to 24 ms
(p50) in the first third of autocross to 76 ms in the last, up to 118 ms.
Fusion's main thread is at 0.76 to 0.77 in the first third and 1.00 after
it. Once one map callback plus one tick (about 47 ms by then) no longer
fits in 100 ms, the timer misses its slot: none of the skipped ticks falls
in the first third. On the skidpad the map stops growing, the map callback
stays near 43 ms, and fusion skips 0.2% of its ticks even though its run
average is higher (0.94 to 0.95) and its thread is just as saturated after
the first third. So 1 / its run average (1.1x) overstates it: once the map
has grown, fusion has no headroom.

At 30 W, the second and third autocross runs. The first stalled outright,
and the third lost 10% of its scans to the same detector stall
([below](#headroom-sweep-pinned-cpu-clocks)), which lightens its detector a
little:

| Node | Main thread (cores) | Headroom | Deadline | Tick p50 / p99 / max | Ticks run / due | Late ticks |
| --- | --- | --- | --- | --- | --- | --- |
| `camera_lidar_fusion` | **0.94** | **1.1x** | 1.1-1.2x | 43-48 / 85-92 / 102-106 ms | **368-377 / 469** | 106-114 |
| `lidar_cone_detector` | 0.44-0.45 | 2.2-2.3x | 1.1x | 34-35 / 89-90 / 94-98 ms | 469 / 469 | 0 |
| `track_builder` | 0.42-0.44 | 2.3-2.4x | 2.5-3.6x | 12 / 56-79 / 82-83 ms | 234 / 234 | 0 |
| `ekf_node` | 0.25-0.26 | 3.8-4.0x | 12-13x | 1.0 / 1.6 / 4.9 ms | 2344 / 2344 | 0 |
| `pure_pursuit` | 0.17 | 5.7-5.9x | 26-28x | 1.2 / 1.9 / 2.1 ms | 938 / 938 | 0-1 |
| `mission_manager` | 0.16-0.17 | 6.0-6.2x | about 100x | 0.4 / 1.0 / 2.3 ms | 469 / 469 | 0 |
| `safety_node` (C++) | 0.05 | 13x | | | | |
| **Stack** | 2.6 of 8 cores (process CPU) | | | | | |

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
the autocross run the map grows to 170 cones. From the first third to the
last, fusion's per-map callback goes from about 22 to 76 ms, the detector's
tick from about 25 to 42 ms (p50), and the detector's and track builder's
main threads from 0.35-0.41 to 0.51-0.55. A competition track with more
cones per lap will cost more than this 157 m course, so the headroom here
is an upper bound until the map is bounded or the nodes are ported.

### Headroom sweep: pinned CPU clocks

The autocross run again, with every CPU core pinned at one clock (setup
explains why this stands in for a faster replay). One run per clock.
*Load* is the detector's p50 tick against stock clocks (32 to 35 ms);
fusion's is about the same, the small nodes' less (below). Main thread in
cores; fusion's ticks are the ones it ran out of 469 due.

| CPU clock | Load vs stock (detector) | Scans processed | Fusion main / ticks | Detector main / tick p99 | Track builder main / tick p99 | EKF / pursuit / mission main | Age p50 / p95 | Safety |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2.2 GHz | 0.7x | 100% | 0.90 / 408 | 0.33 / 70 ms | 0.31 / 30 ms | 0.17 / 0.12 / 0.11 | 306 / 506 ms | no trip |
| 1.42 GHz | 1.0-1.1x | 95% | 0.97 / 345 | 0.44 / 99 ms | 0.37 / 41 ms | 0.24 / 0.14 / 0.14 | 387 / 587 ms | no trip |
| 1.11 GHz | (stalled) | 4% | 0.63 / 458 | 0.18 / 82 ms | 0.31 / 30 ms | 0.29 / 0.14 / 0.16 | 1916 / 6116 ms | **PERCEPTION_STALE** 1 s into driving |
| 0.73 GHz | 1.7x | 85% | 0.97 / **216** | 0.66 / **153 ms** | 0.48 / 126 ms | 0.38 / 0.23 / 0.24 | 586 / 986 ms | no trip |

- **Pinned at 2.2 GHz the stack is lighter than at stock**, because the
  stock governor parks lightly loaded clusters at 0.73 GHz; 1.42 GHz is
  about stock. From 2.2 to 0.73 GHz (3.0x longer per cycle) the detector's
  and track builder's p50 ticks grew 2.4x and the EKF's 1.8x, because
  memory runs at full speed throughout. Against stock, the 0.73 GHz run is
  about 1.7x for the detector's and fusion's ticks, 1.3x for the track
  builder's, and 1.3 to 1.4x for the EKF's, pursuit's and mission manager's
  main threads. All ratios are from the p50 ticks and main-thread loads in
  `results.csv`.
- **Fusion has no headroom.** It is at 0.90 even with every core at full
  clock, and at 1.42 GHz (its tick 1.2x stock) it drops a quarter of its
  ticks. At 1.42 GHz the detector's p99 tick is 99 ms and it processes 95%
  of scans; everything else still runs every tick.
- **At about 1.7x stock (0.73 GHz) the detector misses its deadline.** Its
  p99 tick is 153 ms against 100 ms and it processes 85% of scans. Fusion
  runs under half its ticks. The EKF, pursuit, mission manager and
  `safety_node` still keep every tick, but at only 1.3 to 1.4x their stock
  load, which says nothing about their 3 to 6x.
- **The 1.11 GHz run failed for a different reason: a detector bug, fixed
  since in [#403](https://github.com/LonghornRacingElectric/lhre/pull/403).**
  Its timer happened to fire 3 ms after each scan arrived, before the EKF's
  pose for it, so every scan-time TF lookup failed. The detector kept a
  failed scan to retry it, but the next scan replaced it before the next
  tick. It processed 20 of 467 scans, and the safety node tripped on a
  stale cone map. The same stall stopped the first 30 W autocross run
  (timer 9 ms after the scan, 19 working ticks) and cost the third 10% of
  its scans (timer near 0 ms). In every other run the timer fired 19 to
  67 ms after the scan. The window is partly the replay's doing: the player
  sends each scan exactly at its stamp, so the scan and its pose race. On
  the car a scan arrives some time after its stamp, and if that delay is
  more than about 20 ms its pose is already there and the window never
  opens. Whether the car can hit it is not shown
  ([#402](https://github.com/LonghornRacingElectric/lhre/issues/402)).
  With #403 the detector waits for the pose instead of replacing the scan,
  so it no longer stalls either way.
- Pinning the cores at 2.2 GHz cost 0.4 W over stock (11.2 against 10.8 W).
  Pinned, the small nodes need 35 to 45% less CPU and the median
  scan-to-command age drops from about 410 ms to 306 ms. Fusion is busy
  enough to run at full clock either way.

### Scan-to-command age

How old the newest LiDAR scan behind each steering command is, traced
through the callback logs (`age()` in `report.py`), over every command in
the replay. The age starts at the scan's stamp, which the player sends on
time; on the car the LiDAR driver's delay between capture and publish comes
on top, and these numbers leave it out.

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
tripod, 10 Hz), at MAXN and stock clocks, three ways: the gate's
parameters, which the car runs; the same with 0.5 s of scan stacking; and
the node's defaults, as the 12/2 replay ran it. Each cell is main / tick
p50 / p99 / scans processed.

| Recording | Gate parameters | Gate plus 0.5 s stacking | Node defaults (12/2 replay) |
| --- | --- | --- | --- |
| `cone_05m_level` | 0.48 / 45 / 84 ms / 99% | 0.66 / 110 / 239 ms / 44% | 0.90 / 92 / 133 ms / 98% |
| `large_out_15p16m_level` | 0.53 / 50 / 88 ms / 99% | 0.77 / 185 / 221 ms / 45% | 0.80 / 91 / 136 ms / 83% |
| `small_out_17p7m_level` | 0.49 / 46 / 85 ms / 99% | 0.72 / 173 / 234 ms / 44% | 0.73 / 82 / 124 ms / 83% |

- **Stacking alone accounts for the 12/2 result.** Adding 0.5 s of
  stacking to the gate's parameters makes the detector slower than its
  defaults do; the defaults' other differences from the gate's settings
  make it cheaper, not dearer. The gate and the car run
  `stack_window_sec:=0.0`, so the 12/2 finding that the detector cannot
  keep up does not hold for the car's configuration.
- **On the car, expect about 0.55 to 0.6 cores (1.6 to 1.8x).** Real scans
  cost about 40% more than the simulated Mid-360's (45 to 50 ms per scan
  at p50 against 32 to 35 ms). But these runs are the detector alone, with
  0.02 to 0.03 cores of rclpy overhead against 0.10 in the full stack, and
  the sensor stood still, so the cone map never grew. Real callbacks plus
  the full stack's overhead give 0.55 to 0.6, and more late in a long run.
- At 30 W the gate-parameter runs match MAXN (0.45 to 0.55 of a core, 48 to
  51 ms p50), except that `large_out` processed only 79% of its scans. That
  was the stall, not load: its timer fired about 1 ms after each scan, and
  158 of 200 ticks found a scan to process.

## What needs work

In order:

1. **`camera_lidar_fusion`: port it and move its image work to the GPU**
   ([#373](https://github.com/LonghornRacingElectric/lhre/issues/373)). It
   is the only node already at its limit at MAXN, and it skips ticks.
   Both of its 40 ms callbacks are pure Python over every cone and every
   pixel, and the per-map one grows with the map. Finding colour regions in
   a 1280x720 frame is GPU work. For scale, a TensorRT detector the size of
   YOLO-nano takes 1.25 ms a frame on this GPU
   ([12/2](../2026-12-02-jetson-orin-benchmark/README.md#clock-pinning)).
   The GPU sits idle today. Until then, a ZED stream at 15 Hz instead of
   30 Hz halves the image deserializing it does for nothing; it only
   processes 10 frames a second.
2. **`lidar_cone_detector`: port it**
   ([#372](https://github.com/LonghornRacingElectric/lhre/issues/372)),
   keeping #403's pose wait. It keeps up, but its p99 tick is 85 to 92 ms
   against a 100 ms period (deadline headroom 1.1 to 1.2x) on simulated
   scans, and real ones cost about 40% more, so it has little margin on the
   car. Under the car's configuration it is not the emergency the 12/2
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
stamp. A cloud's point times move with its stamp, because the detector's
[deskew](../../ros2/src/lhr_perception/README.md#deskew) drops a cloud whose
point times are more than 1 s from its stamp. A real driver publishes some
time after capture; the player does not model that delay. A 10/4 cloud is
stamped at its first point, so the player sends it about 100 ms before its
last point time. The detector then holds it until the odometry passes that
time. The runs in this campaign were made before the deskew. The player
deserializes only the clouds and publishes the raw bytes of everything else.
The recorder kept only 23% (autocross) and 16% (skidpad) of the
30 Hz frames under rendering load, so the player sends the newest recorded
frame at a steady 30 Hz; a repeated frame costs fusion as much as a new
one. `/lhr/vehicle/odom_truth` goes out for the first second only, to seed
the EKF the way a survey fix will on the car.

**Why not replay faster than real time.** On the wall clock a 2x replay
does not double the work. The nodes run on fixed timers (the detector
processes the newest scan at 10 Hz and drops the rest), and the EKF's dead
reckoning would fall behind the LiDAR's view of the world, smearing the cone
map. The sweep instead keeps the data at 1x and pins every CPU core at
2.2 GHz (MAXN's top), 1.42, 1.11 and 0.73 GHz, 1 to 3.02 times as long per
cycle. Pinned, not capped: the stock governor parks lightly loaded clusters
at 0.73 GHz, so a cap alone would slow only some cores. Memory clocks stay
with their governor, so the ticks slow less than the clock does; the tick
times say how much heavier each step really is (the detector's is 1.7x
stock at 0.73 GHz).

**What is measured.** Every Python callback's wall and CPU time, through
[`cbtime/sitecustomize.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/cbtime/sitecustomize.py),
which wraps each timer and subscription without touching the nodes. Each
process's CPU and RSS every second. `tegrastats` every 500 ms. The stack's
outputs and its mission and safety state
([`probe.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/probe.py)).
[`report.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/report.py)
turns the runs into tables, over the player's first to last message.

**Isolation.** Each run holds the shared bench locks
([`lock.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/lock.sh);
by default the 12/2 benchmark's `~/bench/.bench.lock` and
`/home/car/jetson-bench.lock`, which the C++ port timing runs use;
`BENCH_LOCK` overrides them), so two timing runs on the box never overlap.
It waits up to an hour for them, then exits. An unpinned run refuses to
start unless `jetperf status` says the clocks are stock. Each run uses its
own `ROS_DOMAIN_ID` with localhost-only discovery.

## Data

The stack under test is `main` at 89030815 (#394, the C++ `safety_node`).
The MAXN 1x runs used this branch's first commit (cf7cedb7) and the rest
its second (0576ca94); both differ from 89030815 only in this folder. The
stall fix (#403) came later, so no run includes it. Each run's
`machine.txt` records the commit, power mode, CPU limits and
`jetperf status`: "clocks: stock" for every unpinned run, and pinned
outside jetperf for the sweep.

Raw data is on jet-sone under `~/hr-data/`: `inputs/` (the two recorded
runs, 2.0 GB), `runs/` (every run used here, 37 MB) and `discarded/` (the
first, unpinned clock caps and two runs that recorded the wrong power mode,
11 MB). SharePoint upload pending, to a `2026-12-05-orin-headroom` folder
under
[Test Data](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data).
The 10/4 Mid-360 recordings are in
[that campaign's folder](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data/2026-10-04-mid360-acceptance).
Every number here is from `results.csv` except the detector's timer phase,
the per-third loads and fusion's map-callback times, which come from the
callback and process logs in `runs/`.

## How to rerun

On the Jetson, after `../../ros2/scripts/build.sh`:

```bash
./record.sh                              # the input bags, once; raw data stays off git
./campaign.sh                            # every run in the current power mode
python3 report.py ~/hr-data/runs/*       # tables
```

The Python nodes left the repo with
[#382](https://github.com/LonghornRacingElectric/lhre/issues/382), so a run now
measures the C++ nodes. To repeat the numbers above, use a commit under
[Data](#data). `STACK=detector-defaults` starts the C++ detector. It has the
defaults of the Python detector in this campaign, plus `ground_model`, which is
`plane` since 12/8 ([#469](https://github.com/LonghornRacingElectric/lhre/pull/469)).

`campaign.sh` reads the recorded runs from `INPUTS` (default
`~/hr-data/inputs/gate/runs`) and the 10/4 recordings, as `.mcap` files
from SharePoint, from `REAL` (default `~/bench/replay/bags`), and stops if
either is empty.
[`headroom.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-05-orin-headroom/headroom.sh)
runs one replay (`headroom.sh <label> <bag> <gazebo_demo args>`);
`CAP_KHZ` pins every CPU core at that clock for it and puts the old limits
back afterwards. That writes the cpufreq limits with sudo, so the sweep
needs passwordless sudo (jet-sone has it). It exits with an error if the stack
is not running after `SETTLE_S`.
The report counts distinct processed scan stamps in the replay window.
A dash means the report has no samples for that metric.
Change the power mode with `sudo nvpmodel -m 0` (MAXN) or `-m 2` (30 W) and
a reboot, then check that `nvpmodel -q --verbose` shows `REAL_VAL` equal to
`CONF_VAL` ([12/2 writeup](../2026-12-02-jetson-orin-benchmark/README.md#power-modes)).

## Trace C++ replay lineage

The callback logs cover Python nodes only. To measure the scan-to-command age
with C++ nodes, pass `trace_replay_lineage:=true` to `headroom.sh`. Then each
C++ stage logs the stamp of its input and of its output:

| Line | Node | Input | Output |
| --- | --- | --- | --- |
| `LHR_HEADROOM_SCAN` | detector | processed scan | cone map |
| `LHR_HEADROOM_PATH` | track builder, skidpad planner | cone map | path |
| `LHR_HEADROOM_CMD` | pursuit | path | command |

A zero stamp means that the output had no input, or that the stage published
no output. The report starts at each command that `probe.py` received, and
follows the stamps back to the scan. It gives no age to a command with a
missing link, with a stamp that two inputs share, or with no target on a path.

A run can mix Python and C++ nodes. For a Python stage, the report uses the
callback logs. `cbtime` also records three topics that name the input:

- `/lhr/sensor/cones_detected/scan_received`: the scan behind each map. The
  detector can process an older scan while the newest one waits for its pose
  ([#403](https://github.com/LonghornRacingElectric/lhre/pull/403)).
- `/lhr/skidpad/layout`: the map that last moved the skidpad layout.
- `/lhr/control/lookahead`: the commands that follow a path.

The first row of each topic has stamp 0 and records the creation of its
publisher. So a stop command gets no age, even in a run that never follows a
path.

Recordings from before 12/23 do not have these rows. For them, the report uses
the newest scan and map, and counts stop commands while pursuit holds a path.
So do not compare the ages of an old Python recording with a C++ run.
