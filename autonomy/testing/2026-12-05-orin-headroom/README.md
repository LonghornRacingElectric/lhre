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

Measurements in progress.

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
still plays at 1x. It overwrites each stamp with the wall clock as the
message goes out, so freshness checks and scan-time TF lookups see live
data. It publishes the raw bytes without deserializing them.
`/lhr/vehicle/odom_truth` goes out for the first second only, to seed the
EKF the way a survey fix will on the car.

**Why not replay faster than real time.** On the wall clock a 2x replay
does not double the work. The nodes run on fixed timers (the detector
processes the newest scan at 10 Hz and drops the rest), and the EKF's dead
reckoning would fall behind the LiDAR's view of the world, smearing the cone
map. The sweep instead keeps the data at 1x and caps the CPU clock at 1/1.5,
1/2 and 1/3 of MAXN's 2.2 GHz: each callback then takes 1.5, 2 or 3 times as
long, which is what a 1.5x, 2x or 3x heavier stack would cost. The CPU time
per tick at each cap checks that the nodes slow down in proportion (they are
CPU-bound).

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
`CAP_MHZ` caps the CPU clock for it and puts the old limit back afterwards.
Change the power mode with `sudo nvpmodel -m 0` (MAXN) or `-m 2` (30 W) and
a reboot, then check that `nvpmodel -q --verbose` shows `REAL_VAL` equal to
`CONF_VAL` ([12/2 writeup](../2026-12-02-jetson-orin-benchmark/README.md#power-modes)).
