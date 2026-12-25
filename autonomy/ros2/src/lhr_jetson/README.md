# lhr_jetson

Tools for the Jetson car computer:

- `jetperf` pins the clocks only while a run or a mission needs them.
- `car_base.launch.py` keeps other computers out of the car's ROS graph and
  serves the graph to Foxglove read-only ([the car network](#the-car-network)).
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

## The car network

By default, each ROS computer on one network is in one graph. A go, a reset, a
heartbeat or a full demo from a laptop then works on the car
([#612](https://github.com/LonghornRacingElectric/lhre/issues/612)).

`config/car_network.env` is the one place that sets the ROS domain ID of the car, 227.
Laptops use domain 0, and no test or documented command uses 227. So a laptop, or a
second shell on the car computer, is not in the car's graph by accident.

The file does not set `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`, which would also keep
out a computer that sets 227. On a test laptop with the kinematic simulator, 25 `ros2`
commands then gave message gaps of up to 0.7 s. `safety_node` tripped `ODOM_STALE` in 4 of
4 runs with it, and in 0 of 20 runs without it.

The car has no launch file yet. The first one must include `car_base.launch.py`
before it starts a node, because a node that starts earlier stays in domain 0:

```python
IncludeLaunchDescription(os.path.join(
    get_package_share_directory('lhr_jetson'), 'launch', 'car_base.launch.py')),
```

To send a go or to look at a topic, open a shell on the car computer. Send the go
when the car has been READY for 5 s, because the
[mission manager](../lhr_mission_manager/README.md#go) ignores an earlier go:

```bash
source scripts/car_env.sh   # from ros2/, once in each shell
ros2 topic pub --once /lhr/mission/go std_msgs/msg/Bool "{data: true}"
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
clean, it prints why, and the car starts all the same.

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

`colcon test --packages-select lhr_jetson`. The `jetperf` tests run against fake
sysfs files and a fake `jetson_clocks`, so they need neither a Jetson nor root.
`test_car_base.py` checks the domain of a node after `car_base.launch.py` and of
a shell with `car_env.sh`. It also connects to the bridge as a viewer and reads the
capabilities. `test_shm_clean.py` kills a real node and checks that its files go, also with
`car_base.launch.py`, and that a node that runs keeps its files and its messages.
