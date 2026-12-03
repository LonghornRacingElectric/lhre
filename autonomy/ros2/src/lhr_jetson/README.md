# lhr_jetson

Tools for the Jetson car computer. For now that is `jetperf`, which pins the
clocks only while a run or a mission needs them.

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

## Tests

`colcon test --packages-select lhr_jetson`. They run against fake sysfs files
and a fake `jetson_clocks`, so they need neither a Jetson nor root.
