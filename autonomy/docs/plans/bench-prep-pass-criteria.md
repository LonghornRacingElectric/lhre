# Bench Prep pass criteria (12/13)

**Status: draft, 2026-12-05.** Tracks
[#356](https://github.com/LonghornRacingElectric/lhre/issues/356). The work
feeding it is the
[Bench Prep milestone](https://github.com/LonghornRacingElectric/lhre/milestone/3),
due Sunday 12/13.

Bench Prep is our first milestone on real hardware: the Mid-360 and the
ZED 2i live on the Orin, the autonomy CAN frames, the gyro-bias estimate, the
FMU on ARM and a first real-data replay set. The bench rig itself (steering
bench, the hardware heartbeat loop, the phone e-stop) is the next milestone.
This page fixes what each issue has to show, so 12/13 is a pass or a fail.

## Where it runs

- **Car computer:** jet-sone, the Jetson AGX Orin 64 GB, at stock clocks in
  MAXN unless a line says 30 W. Check the mode with `jetperf status` before a
  measured run.
- **Bench:** the Mid-360 and the Orin on the switch, the Mid-360 on a bench
  supply (9 to 27 V, about 18 W at startup), the ZED 2i on its locking USB
  cable. The sensors sit still; cones stand on a taped layout whose positions
  are measured with a tape from a marked point under the Mid-360.
- **Recordings:** every bench session is recorded and goes to SharePoint
  (VMS > Autonomous > Test Data), never git. Writeups follow
  [testing/README.md](../../testing/README.md).

## Sensors on the Orin

| Issue | What is measured | Pass line |
| --- | --- | --- |
| [#358](https://github.com/LonghornRacingElectric/lhre/issues/358) Mid-360 into the stack | A 10-minute live session on the taped layout, perception and `safety_node` running on jet-sone | The detector handles at least 99% of scans; scan-to-cone-map latency (newest scan's stamp to the cone map's publish time) at most 150 ms at p95 and never over 300 ms, the LiDAR timeout; every taped cone in range is in the map in at least 95% of ticks, within 0.20 m of its measured position (median), with no map cone more than 0.5 m from a real one; `safety_node` never trips `LIDAR_STALE` |
| [#351](https://github.com/LonghornRacingElectric/lhre/issues/351) Detector keeps up | Replay of the three 10/4 Mid-360 recordings through the detector on jet-sone, with the gate stack's detector settings (`gazebo_demo.launch.py`), not the node defaults | At most 50 ms of CPU per scan at MAXN and under 100 ms at 30 W; cone output matches the current detector within a tolerance pinned by a test; the default gate still passes. A C++ detector from [#372](https://github.com/LonghornRacingElectric/lhre/issues/372) counts if it meets the same lines |
| [#242](https://github.com/LonghornRacingElectric/lhre/issues/242) Camera mount | The mount decision | One position and orientation in `autonomy.yml` with the reasoning (view over the nose, the nearest cone it must see, a bracket inside the primary structure envelope), outside the Mid-360's field of view and clear of its bracket; both generated models regenerated and `lhr_gazebo`'s staleness test passing |
| [#359](https://github.com/LonghornRacingElectric/lhre/issues/359) ZED 2i live and fused | A live session with the Mid-360 on the taped layout, using #242's mount transform | ZED SDK 5.6 and the ROS 2 wrapper on jet-sone; images at 15 Hz or more with under 1% dropped; fusion colors at least 90% of in-view cones correctly (blue, yellow, orange) and never colors a cone that isn't there; the ZED's own CPU, GPU and power recorded for #363 |

## Car interface

| Issue | What is measured | Pass line |
| --- | --- | --- |
| [#360](https://github.com/LonghornRacingElectric/lhre/issues/360) Autonomy CAN frames | The message-set ADR, `vehicle_interface`'s core and shell, and a loop test on jet-sone: `can0` wired to `can1` through two 3.3 V CAN FD-capable transceivers at 1 Mbps | The ADR is merged with ELC's approval (Roland); gtest covers every frame's encoding, scaling, limits and stale or missing feedback, and decode(encode(x)) is exact; over 10 minutes of the loop, `candump` shows every frame at its specified period within 10%, zero bus errors, and the heartbeat frame only while `safety_node` is healthy |
| [#357](https://github.com/LonghornRacingElectric/lhre/issues/357) Watchdog requirements | The requirements page next to the parts and datasheets page in Notion | It names the heartbeat frame (from #360), the timeout and how [#200](https://github.com/LonghornRacingElectric/lhre/issues/200) sets it from measured trip times, what it cuts and in what order, how it latches and resets, and how trip time is measured on the bench; Roland has reviewed it; #200 and #290 link to it |

## Plant, tools and replay

| Issue | What is measured | Pass line |
| --- | --- | --- |
| [#361](https://github.com/LonghornRacingElectric/lhre/issues/361) FMU on ARM | The aarch64 build and a gate on jet-sone | An aarch64 `OrionFMI.fmu` built with `make -C simulation fmu` in Docker, with provenance like the x86 artifact; the default gate with `plant:=fmu` passes on jet-sone, with the real-time factor recorded; `simulation/docs/fmu.md` says how to rebuild it for ARM. (The first two are done: 21/21 at 0.10x on 12/2, in #365.) |
| [#350](https://github.com/LonghornRacingElectric/lhre/issues/350) Run isolation by default | The gate and fault tools | Every run gets a unique ROS domain and Gazebo partition, LOCALHOST discovery and `GZ_IP=127.0.0.1` unless the caller overrides them; the runners refuse a domain another live run is using; a test pins both; the gate README's isolation section is updated |
| [#362](https://github.com/LonghornRacingElectric/lhre/issues/362) Bench recording and replay | The record command, the replay tool and the first sessions from #358 | One command records the bench topics to MCAP with the commit and settings; replaying a stored session through perception reproduces its stored outputs within the tool's stated tolerances, and two replays of one session agree exactly; the first sessions and their expected outputs are on SharePoint and pass |

## State estimation

| Issue | What is measured | Pass line |
| --- | --- | --- |
| [#87](https://github.com/LonghornRacingElectric/lhre/issues/87) Gyro bias | The EKF with an injected constant gyro bias of 1 deg/s (what the 10/4 test measured at rest), in a unit test and in Gazebo | The bias estimate is within 0.1 deg/s after 5 s of confirmed standstill and stays within 0.2 deg/s while turning, using the rear-wheel yaw rate with its slip and scale checks; bias injection reaches the IMU the EKF reads in Gazebo; with the bias on, the EKF position error stays at most 0.5 m on the five `rules_autocross` gate seeds |

## Compute and bring-up

| Issue | What is measured | Pass line |
| --- | --- | --- |
| [#363](https://github.com/LonghornRacingElectric/lhre/issues/363) Compute headroom | Recorded sensor data replayed into only the car-side nodes on jet-sone, on the wall clock, at 1x and faster until deadlines slip | A rerunnable writeup in `testing/` at MAXN and 30 W: per-node CPU against its deadline, scan-to-steering latency, dropped or late messages, memory, GPU and power, the headroom per node and for the whole stack, and the nodes that need porting or GPU offload. The compute requirement itself (every deadline kept at 1.5x load at MAXN and at 1x at 30 W) is part of the fusion and detector ports, [#373](https://github.com/LonghornRacingElectric/lhre/issues/373) and [#372](https://github.com/LonghornRacingElectric/lhre/issues/372) (see [changes](#changes-after-work-started)) |
| [#297](https://github.com/LonghornRacingElectric/lhre/issues/297) Orin bring-up | The issue's done-when | JetPack 7.2 and Jazzy run from the NVMe and `colcon test` passes (done); headroom and power recorded (#365, then #363); Mid-360, ZED 2i and CAN each work on the bench (#358, #359, #360); the on-car architecture page says AGX Orin 64 GB; the car accessory list is final once the LV battery for autonomy is decided with ELC |

## Rules

- A line passes on a recorded, rerunnable measurement on the machine it
  names, not on a description of one.
- No waivers. An issue that misses its pass line on 12/13 stays open, and the
  milestone misses.
- Changing a pass line after work starts needs a reason written here and an
  approval on the PR that changes it.

## Changes after work started

- **12/5, #363.** The compute requirement moved to #373 and #372. #363 asks
  for a measurement, and a measurement can't meet a performance line on its
  own. The 12/5 headroom test
  ([2026-12-05 Orin headroom](../../testing/2026-12-05-orin-headroom/README.md))
  found `camera_lidar_fusion` with no headroom: its thread saturates as the
  cone map grows, and it skips ticks at normal load. By average load every
  other node has 1.7x or more, but the detector's slowest ticks (p99 85 to
  92 ms against its 100 ms period) leave it 1.1 to 1.2x. The line now sits
  with the work that can meet it, the fusion and detector ports, both due the
  same day. (The first version of this entry named fusion alone.)
- **12/5, #351.** The detector line now names the settings it is measured
  with. The 11/29 replay behind #351 ran the node defaults, which differ from
  the gate stack's settings in about nine parameters. The 12/5 test ran the
  gate stack's settings with 0.5 s of scan stacking added: 110 to 185 ms a
  scan, 44% processed. So stacking alone is enough to make the detector that
  slow; without it the detector ran real Mid-360 scans alone at about 0.5 of a
  core. The other eight parameters were not tested separately.

## Open questions

- The detector line (#351) and the compute line (now in #372 and #373) assume the
  `lidar_cone_detector` that was on main on 12/13. The Python version is gone
  since then (#382).
- The #358 accuracy line assumes the tape-measured cone positions are good to
  about 5 cm; if the bench can't do better, the 0.20 m line is the first to
  revisit.
