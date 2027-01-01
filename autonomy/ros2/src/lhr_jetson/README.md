# lhr_jetson

What runs on the Jetson car computer:

- `car.launch.py` starts the driverless stack
  ([the car stack](#the-car-stack)). Its start after power on is
  `lhr-car.service`.
- `jetperf` pins the clocks only while a run or a mission needs them.
- `car_base.launch.py` keeps other computers out of the car's ROS graph and
  serves the graph to Foxglove read-only ([the car network](#the-car-network)). It also loads a
  repair of Fast DDS into each node, so that a node that crashes does not block the others
  ([DDS port locks](../lhr_vehicle/README.md#dds-port-locks)).
- `shm_clean` deletes the files that killed nodes left in `/dev/shm`
  ([after a crash](#after-a-crash)).

## Why

The stock governor leaves the GPU powered off between bursts and ramps it up
late, so a camera-rate detector frame takes about 4.9 ms instead of 1.5 ms.
NVIDIA's fix, `jetson_clocks`, holds CPU, GPU and memory at max until reboot,
which costs about 3.9 W on an AGX Orin whether anything is running or not
([measurements](../../../testing/2026-12-02-jetson-orin-benchmark/README.md#clock-pinning)).
That is the wrong default for a shared dev box and for a car sitting in the
garage. `jetperf` pins for the length of a run and puts stock back after.

| Hold | What it pins | Cost on jet-sone (MAXN) | 30 Hz frame p50 / p99 |
| --- | --- | --- | --- |
| none (stock governor) | nothing | baseline, 6.1 W idle | 4.9 / 5.4 ms |
| `--gpu-only` | GPU clock floor at max | 0 W idle, +2.5 W while working | 1.7 / 2.2 ms |
| full | `jetson_clocks`: CPU, GPU, memory at max | +3.9 W always | 1.5 / 1.6 ms |

## Use

```bash
jetperf run -- ./run_pending.sh        # full pin for this command only
jetperf run --gpu-only -- python3 x.py # GPU floor only
jetperf status                         # what is pinned, and for whom
jetperf hold demo / jetperf release demo
jetperf off                            # drop every hold, back to stock
```

`run` keeps the command as you and releases on exit, Ctrl-C or crash. Holds
overlap: the strongest wins and stock comes back when the last one ends, so
two teammates' runs don't fight. Every other command re-runs itself under
`sudo -n`.

For the car, the systemd units do the same from a service:
`systemctl start jetperf@mission` pins, `systemctl stop jetperf@mission`
releases (`jetperf-gpu@` for the GPU floor only). They are not enabled at
boot on purpose. Nothing calls them yet. The plan is for the mission manager
to start one on READY, before the go signal, and stop it only once the car
is stopped or the stack shuts down. Never on the EMERGENCY transition
itself: the clocks must not change while the car is braking. A failed pin
must cost only latency, never the mission. `jetperf@X` and `jetperf-gpu@X`
share the hold name X, so the second to start is refused rather than
changing the first's clocks; give each holder its own name.

## Install on a Jetson

`jetperf.py` is stdlib-only, so it runs without the workspace:

```bash
sudo install -m 755 src/lhr_jetson/lhr_jetson/jetperf.py /usr/local/bin/jetperf
sudo install -m 644 src/lhr_jetson/systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
```

This also copies `lhr-car.service`, but nothing starts it before you
[enable it](#start-after-power-on).

It needs passwordless sudo for `jetperf` itself. jet-sone, the car
computer, already gives its `car` user passwordless sudo for everything; if
that is ever narrowed, keep `/usr/local/bin/jetperf` on the list.

## Gotchas

- **Stock is saved per power mode, per boot.** The first hold in each mode
  stores the stock clocks under `/run/jetperf/stock`. `jetson_clocks
  --restore` writes absolute limits, so one mode's snapshot restored under
  another would undo its caps. Living in `/run`, a snapshot never outlives a
  reboot, so nothing left over from an earlier boot or JetPack is restored.
  If `nvpmodel` reports no mode, `jetperf` refuses to save one. Within a
  boot, the first hold saves whatever it finds, and only pinned floors are
  refused. Don't take it while the memory clock is capped or cores are
  offlined by hand (`garage_idle.sh` undoes both before it exits); if that
  happened, reboot.
- **A hand-run `jetson_clocks` blocks that first save**, since there is no
  stock left to save. `jetperf` refuses and says so; reboot first. Once the
  snapshot exists, `jetperf off` also undoes a hand pin.
- **`kill -9` on a `run` leaves the clocks pinned** until the next `jetperf`
  command, which sees the process is gone and drops its hold.
  `jetperf status` is enough. So does a release that fails (sudo refusing,
  say): `run` warns and still returns the command's exit code.
- **`run` passes SIGTERM and SIGHUP to the command.** SIGINT it passes only
  when detached or in the background; at a terminal, Ctrl-C already reaches
  the command, and a second SIGINT makes `ros2 launch` kill instead of shut
  down. A signal that lands before the command starts cancels it. A signal
  the caller ignores stays ignored for the command, so `nohup jetperf run`
  works.
- **A pin that fails partway is undone.** `jetson_clocks` writes many files
  and can die after some of them, so a failed pin restores stock before the
  error surfaces. If that restore fails too, the next `jetperf` call retries
  it.
- **Record the clock state with benchmark results.** A pinned run and a
  governor run are different measurements.
- **Power modes still need a reboot.** `jetperf` changes clocks inside the
  current mode; it cannot stand in for `nvpmodel`.

## The car stack

`car.launch.py` starts perception, the EKF, the planners of all missions, `pure_pursuit`,
`mission_manager` and `safety_node`, all on the wall clock
([#652](https://github.com/LonghornRacingElectric/lhre/issues/652)). On the car computer,
from `ros2/`:

```bash
sudo systemctl stop lhr-car          # only if it started after power on
source scripts/car_env.sh
ros2 launch lhr_jetson car.launch.py
```

The car stays in `OFF`. One launch is enough for all the runs of a day
([#653](https://github.com/LonghornRacingElectric/lhre/issues/653)):

1. Put the car at the start. Close the shutdown circuit after the stack started. The mission
   manager must see that the brake is on while the circuit is open
   ([why](../lhr_mission_manager/README.md#the-shutdown-circuit-and-the-brake)). If the circuit
   was closed before, press a shutdown button, wait 1 s, and close the circuit again.
2. Select the mission. Until the car has a selector, do it from a shell on the car
   computer: `ros2 run lhr_mission_manager mission_command select autocross`. The car goes
   to `READY` alone, and stays there.
3. After 5 s, [send a go](#the-car-network). The car drives.
4. In `FINISHED` or `EMERGENCY`, send a reset:
   `ros2 run lhr_mission_manager mission_command reset`. This releases the brake request.
   Then start again at step 1.

[The mission manager](../lhr_mission_manager/README.md#select-a-mission-and-run-again)
has the rules for the selection and says what a reset clears.

| Argument | Default | Meaning |
| --- | --- | --- |
| `mission` | `manual` | The mission that is selected at the start: `acceleration`, `skidpad`, `autocross` or [`inspection`](../lhr_mission_manager/README.md#inspection). In `manual` and `ebs_test`, the car stays in `OFF` until a person selects another one. Another name stops the launch |
| `teleop` | `false` | Also start [`teleop_bridge`](../lhr_teleop/README.md), so that a person can drive the car from the pits in the mission `teleop` ([below](#teleop)) |
| `foxglove`, `foxglove_port` | `true`, `8765` | [The car network](#the-car-network) |

**Why the default mission does not drive.** A forgotten argument must not start a wrong
mission. With `manual`, you can look at the data of each node but the planners, and a go has no
effect.

**One stack on each computer.** With two, the heartbeat of one `safety_node` hides that the
other one tripped. So a second `car.launch.py` stops before it starts a node.

### One planner for each mission

| Planner | Mission | Why it is not the same node as the others |
| --- | --- | --- |
| `track_builder` | `autocross` | The track is 3.5 m wide |
| `track_builder_acceleration` | `acceleration` | The track is 5.128 m wide, and no parameter changes while a node runs |
| `skidpad_planner` | `skidpad` | It follows the figure eight of the rules |

All three run in each mission, on the same topic. Each one reads `/lhr/mission/selected` and
publishes nothing while another mission is selected. So two planners never send a path for one
run. The other nodes are the same for each mission.

- **At a change.** `mission_manager` sends the selection at 10 Hz, so the old planner stops
  after 0.1 s at most. A path counts for `READY` only 1 s after the selection.
- **With no mission.** No planner works, so `safety_node` reports `PATH_STALE` and sends no
  heartbeat. After the selection, `READY` needs a path and 2 s of heartbeats.
- **What stays from run to run.** The EKF goes on, and its origin stays where the launch
  started. No node needs the origin at the start line: the mission manager and the
  planners measure from the start pose. The cone map starts again at the reset, and again at
  the selection. `safety_node` drops its trip at the reset, and centers its geofence where the
  car arms.

### Teleop

With `teleop:=true`, the launch also starts `teleop_bridge` and
[the page of the operator](../lhr_teleop_page/README.md). Then select the mission `teleop`:

```bash
ros2 run lhr_mission_manager mission_command select teleop
```

- **The argument does not select the mission.** The other missions work as before in the same
  launch, and `teleop_bridge` is then silent.
- **Off by default**, because the rules do not allow teleop at a competition (DO.2.2). Without
  the argument, a car with the mission `teleop` stays in `OFF`.
- **One speed cap.** `TELEOP_MAX_SPEED` in `car.launch.py` goes to `teleop_bridge` and to
  `safety_node`. The page gets it too.
- **The page listens only on the car computer**, on port 8790. The operator connects with
  `ssh -L 8790:localhost:8790 <car>` ([the steps](../lhr_teleop_page/README.md#use)).
- **No camera, no teleop.** The page gives nobody control without a picture, and the driver of
  the ZED 2i is [missing](#what-is-missing).

### What is missing

These sources do not exist yet. The launch prints each one at the start:

| Missing | Topics | Effect |
| --- | --- | --- |
| Driver of the Mid-360 ([#358](https://github.com/LonghornRacingElectric/lhre/issues/358)) | `/lhr/lidar/points`, `/lhr/imu/data` | `OFF` |
| `vehicle_interface` ([#429](https://github.com/LonghornRacingElectric/lhre/issues/429)) | `/lhr/sensor/wheel_speeds`, `/lhr/vehicle/steering_measured` | `OFF` |
| The same, from the sense lines and the front brake pressure ([what they mean](../lhr_mission_manager/README.md#the-shutdown-circuit-and-the-brake)) | `/lhr/vehicle/shutdown_closed`, `/lhr/vehicle/brake_applied` | `OFF` |
| The same, from the mission selector ([#653](https://github.com/LonghornRacingElectric/lhre/issues/653)) | `/lhr/mission/select` | One run with the mission of the launch argument. For the next one, use a shell |
| The same | Nothing reads `/lhr/vehicle/cmd` and `/lhr/safety/heartbeat` | No actuator moves |
| Driver of the ZED 2i ([#359](https://github.com/LonghornRacingElectric/lhre/issues/359)) and its position on the car ([#435](https://github.com/LonghornRacingElectric/lhre/issues/435)) | `/lhr/sensor/zed2i/left/*`, `/tf_static` | The sides of the cones come from the LiDAR |

Without the data, `safety_node` sends no heartbeat, and the car cannot leave `OFF`. The reason
is in `/lhr/safety/status`. It names one fault at a time, for example `IMU_STALE` when no
sensor sends. For the shutdown circuit and the brake, the reason is in the log of
`mission_manager`. When you add a source, start it in `car.launch.py` and delete its line in
`NO_SOURCE`.

**The driver of the Mid-360 must send 10 scans each second** (`publish_freq: 10.0`), as in the
gate. The detector looks for cones in each scan alone. At 20 scans each second, a scan has half
of the points. In a simulation with this rate, the detector missed most of the cones in some
laps, and the car drove slowly or did not get to `READY`.

### The values

The nodes get the values of a [gate run](../../../testing/tools/gate/README.md). A parameter
that is not in `car.launch.py` keeps the default of its node. `DIFFERENCES` in that file is the
one place for each other value, with its reason. `test_car_launch.py` compares each parameter
of each node with the gate, and fails for a difference that is not in the list. For this, it
leaves out the planners that are quiet in the mission.

### When a node dies

The car stops, and it does not drive again before a person starts the stack again. Measured on
a desktop computer: the fake car of `test_car_launch.py` drove on the acceleration course (on the
skidpad for `skidpad_planner`), and each node got a `SIGKILL`. The times are from the kill, in
4 runs for each node.

| Dead node | Fault | Last heartbeat | Command of 0 m/s |
| --- | --- | --- | --- |
| `ekf_node` | `ODOM_STALE` | 0.19 s to 0.23 s | 0.30 s to 0.35 s |
| `lidar_cone_detector` | `PERCEPTION_STALE` | 0.91 s to 1.01 s | 1.00 s to 1.14 s |
| `camera_lidar_fusion` | `PERCEPTION_STALE` | 0.91 s to 0.96 s | 1.05 s to 1.10 s |
| `track_builder` | `PATH_STALE` | 0.39 s to 0.45 s | 0.50 s to 0.60 s |
| `skidpad_planner` | `PATH_STALE` | 0.51 s to 0.55 s | 0.60 s to 0.70 s |
| `pure_pursuit` | `CMD_STALE` | 0.21 s to 0.25 s | None. The commands end at the kill |
| `mission_manager` | `MISSION_STALE` | 0.41 s to 0.46 s | 0.55 s |
| `safety_node` | None. `mission_manager` misses the heartbeat | 0 s | 0.25 s to 0.35 s |

In each row but `mission_manager`, the mission goes to `EMERGENCY`.

- **On the car, the last heartbeat is what counts.** `vehicle_interface` must brake 0.25 s after
  it, as the [simulated plant](../lhr_sim_fmu/README.md#brakes) does. At 5 m/s, the car goes
  6 m before it brakes for a dead `lidar_cone_detector`.
- **After the death of `mission_manager`, the state stays `DRIVING`**, because nobody sends another
  one. `pure_pursuit` stops when the last state is
  [more than 0.6 s old](../lhr_control/README.md#a-mission-status-that-is-too-old).
- **The launch goes on without the dead node.** `pure_pursuit` still steers while the car brakes,
  and `/lhr/safety/status` still gives the reason. A dead viewer does not stop the car.
- **A node that dies in `READY` ends `READY`**, with the same faults
  ([measured](#when-a-node-dies-in-ready)).
- **No node starts again alone.** A new `mission_manager` or `safety_node` does not know about
  the emergency. A new EKF starts at a new origin, so the map is wrong.

If the launch itself ends, its nodes end too. If it gets a `SIGKILL` in a shell, its nodes run
on, and a new launch does not see them. Stop them first. With `lhr-car.service`, systemd stops
them.

### When a node dies in READY

The same test in `READY`, before a go, in 4 runs for each node (on the skidpad for
`skidpad_planner`). The times are from the kill.

| Dead node | Fault | Last heartbeat | New state |
| --- | --- | --- | --- |
| `ekf_node` | `ODOM_STALE` | 0.20 s to 0.22 s | `EMERGENCY` after 0.29 s to 0.30 s |
| `lidar_cone_detector` | `PERCEPTION_STALE` | 0.90 s to 0.92 s | `EMERGENCY` after 0.98 s to 1.00 s |
| `camera_lidar_fusion` | `PERCEPTION_STALE` | 0.91 s to 1.01 s | `EMERGENCY` after 0.99 s to 1.10 s |
| `track_builder` | `PATH_STALE` | 0.46 s to 0.55 s | `EMERGENCY` after 0.59 s to 0.70 s |
| `skidpad_planner` | `PATH_STALE` | 0.51 s to 0.57 s | `EMERGENCY` after 0.60 s to 0.70 s |
| `pure_pursuit` | `CMD_STALE` | 0.21 s to 0.23 s | `EMERGENCY` after 0.29 s to 0.30 s |
| `mission_manager` | `MISSION_STALE` | 0.46 s to 0.48 s | None. Nobody sends a state |
| `safety_node` | None. `mission_manager` misses the heartbeat | 0 s | `OFF` after 0.29 s |

Then the car got a reset and 8 goes, one each second. It did not drive in any of these runs. In
`OFF`, the missing heartbeat keeps it there until a person starts the stack again.

**On the skidpad, a dead `camera_lidar_fusion` does not stop the car**, in `READY` or later. The
planner there uses the colors only to
[refuse a wrong fit](../lhr_skidpad_planner/README.md#color-check), and it drives without them. In
4 of 4 runs the car went to `DRIVING` after a go, with no fault. No status tells the crew that
the colors stopped.

After the death of `mission_manager`, a display that shows only the last state still shows `READY`.
So a display must also look at the age of the state, or at the heartbeat.

### Start after power on

`lhr-car.service` starts the stack without a mission, so the car stays in `OFF` until a person
selects one. The service does not start again after it fails. The unit expects the user `car` and the repository in `~/lhre`.

1. Build the workspace: `./scripts/build.sh`.
2. Install the units ([install on a Jetson](#install-on-a-jetson)).
3. Keep the shared memory of the user after a logout: `sudo loginctl enable-linger car`.
   Without this, systemd deletes the files in `/dev/shm` when the last shell of the user closes
   (`RemoveIPC`), and a new program then cannot talk to the nodes.
4. Start it now and at each power on: `sudo systemctl enable --now lhr-car`.
5. Look at it: `journalctl -u lhr-car -f`. To disable it, use
   `sudo systemctl disable --now lhr-car`.

`journalctl` on the Jetson is in memory, so it has nothing from before a restart. After a restart,
read the files of the nodes in `~/.ros/log`. For example, `mission_manager_cpp_*.log` has each change
of the state.

`pure_pursuit` sends a command of 0 m/s in `OFF`, also in `manual`. `vehicle_interface`
([#429](https://github.com/LonghornRacingElectric/lhre/issues/429)) must not act on it there, or
the car brakes while a person drives it.

The unit starts after `time-sync.target`. That does not mean that the clock is right
([#434](https://github.com/LonghornRacingElectric/lhre/issues/434)). A step of the clock in `OFF`
is safe ([time sync](../../README.md#what-the-stack-needs-from-the-time-sync)).

### Time to READY

2.9 s to 4.3 s from `ros2 launch` to `READY` on the car computer, with recorded sensors that
already sent data. The clocks were stock at MAXN. Of this time, 0.9 s is the start of the nodes and
2.0 s is the time that `mission_manager` wants to see a heartbeat without a gap.

| Recording (Gazebo) | Runs | Time to `READY` |
| --- | --- | --- |
| Autocross | 6 | 2.9 s to 3.0 s |
| Skidpad | 6 | 2.9 s to 4.3 s |

**After a restart of the computer**, the car is in `READY` 27 s to 32 s after the kernel starts.
`lhr-car.service` started the stack in each of three restarts, with no login. A second program
played the autocross recording of the table above and selected the mission as soon as the state was
`OFF`:

| Restart | `OFF`, takes a selection | `READY` |
| --- | --- | --- |
| 1 | 29.6 s | 32.2 s |
| 2 | 24.5 s | 27.1 s |
| 3 | 27.5 s | 30.3 s |

Add about 20 s for the firmware, which runs before the kernel. That was the time without a network
in restarts 2 and 3. So allow 1 min from power on to `READY`.

Not measured: a start with the power off before it, and the start of the sensors. A go counts 5 s
after `READY`.

### Not decided yet

- Who gives the go, and on which computer.
- Where the mission selector is on the car, and which signal it gives. The same for the reset
  ([#653](https://github.com/LonghornRacingElectric/lhre/issues/653)).
- If the car may drive without the camera.
- The top speed of the first drives. Now it is the 5 m/s of the gate.
- How the clock gets the right time before the stack starts
  ([#434](https://github.com/LonghornRacingElectric/lhre/issues/434)).

## The car network

By default, each ROS computer on one network is in one graph. A go, a reset, a
heartbeat or a full demo from a laptop then works on the car
([#612](https://github.com/LonghornRacingElectric/lhre/issues/612)).

`config/car_network.env` is the one place that sets the ROS domain ID of the car, 227.
Laptops use domain 0, and no documented command uses 227. So a laptop, or a
second shell on the car computer, is not in the car's graph by accident. One test uses 227,
`test_car_launch.py`. Its nodes stay on one computer, and it fails at once if a car stack
runs there.

The file does not set `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`, which would also keep
out a computer that sets 227. On a test laptop with the kinematic simulator, 25 `ros2`
commands then gave message gaps of up to 0.7 s. `safety_node` tripped `ODOM_STALE` in 4 of
4 runs with it, and in 0 of 20 runs without it.

`car.launch.py` includes `car_base.launch.py` before it starts a node, because a node that
starts earlier stays in domain 0 and does not have the
[port lock library](../lhr_vehicle/README.md#dds-port-locks). Do the same in each other launch
file for the car.

To send a go or to look at a topic, open a shell on the car computer. Send the go
when the car has been READY for 5 s, because the
[mission manager](../lhr_mission_manager/README.md#go) ignores an earlier go:

```bash
source scripts/car_env.sh   # from ros2/, once in each shell
ros2 run lhr_mission_manager mission_command go
```

The shell also gets the [DDS profile](../lhr_vehicle/README.md#dds-profile). A tool without it can
stop the car. Open the shell and start your tools before you arm
([recording](../../README.md#recording-and-viewing-runs)).

Do not start a simulation in that shell, because the simulation joins the car's
graph. `safety_node` and `mission_manager` only
[give a warning](../lhr_cpp/README.md#second-publisher-warning) for it.

`car_base.launch.py` also starts `foxglove_bridge` on port 8765. A viewer sees all
topics, but it cannot publish, change a parameter or call a service. The launch file
gives the bridge only the capabilities `connectionGraph` and `assets`.

| Argument | Default | Meaning |
| --- | --- | --- |
| `foxglove` | `true` | Start `foxglove_bridge` |
| `foxglove_port` | `8765` | Its port |

The domain is not a password. A computer on the car's Ethernet that sets domain 227 can
still command the car.

## After a crash

A node that ends normally deletes its files in `/dev/shm`. A node that crashes or gets
`SIGKILL` cannot. Its files use 34 MB of memory until a reboot
([DDS profile](../lhr_vehicle/README.md#dds-profile)), so 12 killed nodes use 0.4 GB.

1. Stop what still runs of the car stack.
2. Start the car stack again. `car_base.launch.py` deletes the files of dead processes before
   the first node starts, and prints how much memory that gave back.

For a stack without `car_base.launch.py`, run `ros2 run lhr_jetson shm_clean` before you start
it. You can run it at any time. A process that runs holds a lock on its files, also when it is
of another user or in a container that shares `/dev/shm`, and `shm_clean` leaves locked files. It
also leaves the files of dead processes of another user, which it may not delete. If it cannot
clean, it prints why, and the car starts all the same. The gate and the fault matrix run it
between two runs.

A program that you did not start with the launch file can stay deaf when it did not run for 1 s
or more, for example after a debugger stopped it
([DDS port locks](../lhr_vehicle/README.md#dds-port-locks)). Start that program again.

Do not use `fastdds shm clean` while a node starts. In a test, nodes were killed and started
again and again. In 70 s that tool deleted 81 files of nodes that still ran, and `shm_clean`
deleted none.

Old files are not the reason for late messages. On the Orin, with 20 `ros2` commands in each run,
safety checks also failed with an empty `/dev/shm`:

| Settings | `/dev/shm` at the start | Runs with a failed check |
| --- | --- | --- |
| Default | Empty | 12 of 21 |
| Default | Files of a killed stack | 15 of 20 |
| DDS profile | Empty | 0 of 20 |
| DDS profile | Files of a killed stack | 0 of 20 |

The difference between the first two rows can be chance (p = 0.3). The profile is what
prevents the failed checks, so start each tool from a shell that has it.

## Tests

`colcon test --packages-select lhr_jetson`. `test_car_launch.py` compares the values of the car
with the gate. It then starts `car.launch.py` for real, without sensors, with the command of
`lhr-car.service`, beside a second one, and with a fake car that drives while a node dies. The
fake car is the kinematic simulator with a simulated LiDAR, IMU and wheels.

The `jetperf` tests run against fake
sysfs files and a fake `jetson_clocks`, so they need neither a Jetson nor root.
`test_car_base.py` checks the domain of a node after `car_base.launch.py` and of
a shell with `car_env.sh`, and that the node has the port lock library. It also connects to the bridge as a viewer and reads the
capabilities. `test_shm_clean.py` kills a real node and checks that its files go, also with
`car_base.launch.py`, and that a node that runs keeps its files and its messages.
