---
campaign:
  question: >-
    Does the perception stack run on the live Mid-360 and ZED 2i on jet-sone
    and meet the #358 and #359 Bench Prep lines?
  status: >-
    Kit for live sessions (launch, recorder, scorer). 12/6: both sensors and
    the stack ran live on jet-sone, nothing recorded or scored. Dry run on a
    10/4 recording: the LiDAR path works, and the latency p95 line reads
    UNSURE until the detector tags its scan
  data: Upload pending
---
# Bench session: live Mid-360 and ZED 2i on the Orin

**Owner: Celina (perception).** This folder is the kit for a live sensor
session on the bench: a launch file, a recorder and a scorer. It is a
starting point to build on, not a finished tool. The first session was on
2026-12-06.

## Question

Does the perception stack run on the live Mid-360 and ZED 2i on jet-sone
(Jetson AGX Orin 64 GB) and meet the Bench Prep pass lines for
[#358](https://github.com/LonghornRacingElectric/lhre/issues/358) (Mid-360
into the stack) and
[#359](https://github.com/LonghornRacingElectric/lhre/issues/359) (ZED 2i
live and fused)? The lines are in the
[Bench Prep pass criteria](../../docs/plans/bench-prep-pass-criteria.md#sensors-on-the-orin).
`record.sh` is the first piece of
[#362](https://github.com/LonghornRacingElectric/lhre/issues/362) (record
bench sessions). [Replay regression](#replay-regression) compares the outputs.

## Answer

Pending: fill in after the first scored session. The 12/6 session ran every
piece live on jet-sone but recorded nothing (see the last section). The
[dry run](#dry-run) replayed a 10/4 Mid-360 recording through the launch,
recorder and scorer. The LiDAR path works end to end. The dry run also
showed that this kit cannot settle the #358 latency p95 line until the
detector tags which scan each cone map came from.

## What is here

| File | What it does |
| --- | --- |
| [`bench.launch.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/bench.launch.py) | The Livox driver and the ZED wrapper (each optional) on the stack's topic names, fixed transforms from the taped mount, the detector and `camera_lidar_fusion` with the gate stack's settings, and `safety_node` (optional). `replay:=<bag>` plays a recording instead of the drivers |
| [`record.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/record.sh) | Records the bench topics to MCAP, plus a sidecar: commit, launch arguments, the detector's parameters, `jetperf status`, `nvpmodel -q`, the layout, tegrastats |
| [`measure.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/measure.py) | Scores a recording against the #358 and #359 lines and prints PASS, FAIL, UNSURE or SKIP for each |
| [`replay.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/replay.py) | The replay mode's player: sensor topics only, restamped to the wall clock |
| [`compare_replay.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/compare_replay.py) | Compares replay measurements with a reference report and exits with an error if a metric fails |
| [`mid360_config.json`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/mid360_config.json) | livox_ros_driver2's network config: host 192.168.1.50, sensor 192.168.1.134 |
| [`zed_params.yaml`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/zed_params.yaml) | ZED wrapper overrides: HD720, 15 Hz published, depth and tracking off |
| [`layout.example.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/layout.example.csv) | The layout file's format, with a suggested layout |

The kit has no Foxglove layout of its own. The team's master layout draws a
bench session (see [Watch it in Foxglove](#watch-it-in-foxglove)).
`lhr_gazebo`'s `test_bench_launch.py`, `test_bench_measure.py` and
`test_bench_replay.py` test the launch file, the scorer and the replay's
restamping in `colcon test`. The
[12/5 headroom test](../2026-12-05-orin-headroom/README.md)'s `player.py`
uses the same restamping, and `test_bench_replay.py` tests that too.

**Why the stack runs this way.**

- The sensors sit still and there is no EKF, so every transform is fixed:
  `map` to `base_link` is identity (the car at the origin, never moving),
  and `base_link` is the floor directly under the Mid-360. `base_link` to
  `livox_frame` and to the ZED's root frame come from tape measurements.
- The detector and fusion nodes come out of `gazebo_demo.launch.py`
  evaluated with the gate stack's arguments
  ([`stack.args`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/tools/gate/stack.args)),
  the way the [12/5 headroom test](../2026-12-05-orin-headroom/README.md)
  took them, so they cannot drift from the gate: no scan stacking, 1-point
  clusters, a 0.15 to 1.05 m height band and the rest. The one change is
  `lidar_sensor_transform_source:=tf`, so the detector reads the taped
  mount instead of `vehicle.yaml`'s. `test_bench_launch.py` fails if the
  bench's detector or fusion parameters differ from a gated run's in any
  other way.
- **Ground model: `plane`, as in the gate.** The detector fits the floor in
  each scan and measures heights above it
  ([ground model](../../ros2/src/lhr_perception/README.md#ground-model)).
  A Mid-360 on a stand sees a real, flat floor, so the fit has the ground it
  needs. With `band`, heights come from `base_link`, which is only as good
  as the tape and the phone. A pitch error of 1 degree lifts the floor
  0.15 m at about 8.6 m, and the floor there becomes cones. The fit accepts
  a floor up to 5 degrees and 0.15 m away from `base_link`, so it absorbs a
  mount error of that size. Its records, on `/lhr/perception/ground_plane`,
  also show the mount error: on a still bench with a level floor, the
  fitted roll, pitch and offset are near zero when the taped mount is
  right.
- A scan uses the `base_link` band when its fit fails. That happens when
  the floor is past those limits, or when there is too little floor 1 to
  15 m from the sensor. An upright Mid-360 on a 0.92 m table sees the floor
  only from about 7.5 m out, so a small room gives no fit. Hang it upside
  down to see the floor from about 1 m. `lidar_ground_model:=band` runs the
  band on every scan, for a comparison.
- **Camera topics.** `bench.launch.py` remaps the ZED wrapper's rectified
  left and right images, their `camera_info` and their compressed copies to
  the stack's names, `/lhr/sensor/zed2i/left/...` and `.../right/...`.
  Fusion reads the left image and its `camera_info`. The master Foxglove
  layout reads all of them. A remap matches whole topic names only, so each
  compressed copy needs its own remap.
- The Mid-360's IMU stays on `/livox/imu` and is only recorded. The driver
  reports acceleration in g, not the m/s^2 the EKF's `/lhr/imu/data`
  expects, and nothing on the bench reads it.
- **`safety_node` reads only the LiDAR here.** The bench has no
  odometry, controller, planner, wheel speeds or car IMU, so it would trip on
  all of them. Worse, `ODOM_STALE` and `CMD_STALE` rank above `LIDAR_STALE`, so
  its status would never show a stale LiDAR. `bench.launch.py` sets those two
  timeouts and the one of the path to 10^6 s, so they never trip, and disables
  the IMU and wheel checks. Since 12/24 the node also shows `LIDAR_BLIND` for a
  covered window. The LiDAR check keeps the gate's 0.3 s. It still shows
  `STEER_TRACKING` (no steering measurement) and never arms, so it never
  latches. `measure.py` counts the ticks whose live fault is `LIDAR_STALE`.

## Equipment and power

- jet-sone, its power supply, and a laptop with Foxglove on the tailnet.
- Livox Mid-360 on its split cable: power leads to a bench supply, RJ45 to
  the switch. The Mid-360 takes 9 to 27 V and draws about 18 W at startup.
  Set 12 V with the current limit at 2 A or more. It needs about 7 s from
  power to data.
- ZED 2i on its 3 m locking USB cable, into a USB 3 port (blue) on the
  Orin. A USB 2 port drops frames.
- The switch, with jet-sone's wired port on it.
- Tape measure (5 m or more), masking tape, marker, a phone inclinometer
  for pitch, a plumb bob or level for the floor mark, and cones: blue,
  yellow and orange.

## Network

The Mid-360 has a static address, 192.168.1.134. It is set on the sensor,
and the 10/4 acceptance test used it. The sensor sends to 192.168.1.50,
which `mid360_config.json` tells it on every driver start. jet-sone needs
192.168.1.50/24 on its wired interface.

jet-sone (JetPack 7.2) names its wired port `end0`, and since 12/6 it has a
saved NetworkManager profile, `bench-lidar`, that gives `end0`
192.168.1.50/24 whenever it has a link. The profile never takes the default
route, so Wi-Fi (a phone hotspot at Pickle, which has no wired internet)
stays the way to the tailnet.

```bash
ip -br addr show end0           # 192.168.1.50/24 once the cable has link
ping -c 3 192.168.1.134         # the sensor answers once powered for about 10 s
```

On another Orin, add the same profile:
`sudo nmcli con add type ethernet ifname end0 con-name bench-lidar ipv4.method manual ipv4.addresses 192.168.1.50/24 ipv4.never-default yes`.
If the switch is also on a network that uses 192.168.1.0/24, disconnect it
from that network, so that only the Mid-360 and jet-sone share it.

## Install checks on jet-sone

Once it is on the tailnet (`ssh car@jet-sone`):

```bash
source /opt/ros/jazzy/setup.bash
ros2 pkg prefix livox_ros_driver2 || echo 'no livox_ros_driver2'
grep -h PACKAGE_VERSION /usr/local/zed/zed-config-version.cmake || echo 'no ZED SDK'
ros2 pkg prefix zed_wrapper || echo 'no zed_wrapper'
ros2 pkg prefix foxglove_bridge || echo 'no foxglove_bridge'   # the stack's rosdep step installs it
ls ~/livox_ws ~/zed_ws 2> /dev/null   # overlays from an earlier install
```

**livox_ros_driver2**, if missing. It needs Livox-SDK2 first:

```bash
git clone https://github.com/Livox-SDK/Livox-SDK2.git ~/src/Livox-SDK2
cd ~/src/Livox-SDK2 && mkdir -p build && cd build && cmake .. && make -j8 && sudo make install
mkdir -p ~/livox_ws/src && cd ~/livox_ws/src
git clone https://github.com/Livox-SDK/livox_ros_driver2.git
cd livox_ros_driver2 && source /opt/ros/jazzy/setup.bash && ./build.sh humble   # its ROS 2 build; works on Jazzy
```

**ZED SDK 5.6**, if missing or older: download the Jetson installer that
matches `cat /etc/nv_tegra_release` (JetPack 7.2) from
[Stereolabs](https://www.stereolabs.com/developers/release), then
`chmod +x ZED_SDK_*.run && ./ZED_SDK_*.run -- silent`. Connect the camera
and check it with `/usr/local/zed/tools/ZED_Explorer` (needs a display) or
`ZED_Diagnostic`.

**zed_ros2_wrapper**, if missing (after the SDK):

```bash
mkdir -p ~/zed_ws/src && cd ~/zed_ws/src
git clone --recursive https://github.com/stereolabs/zed-ros2-wrapper.git
cd ~/zed_ws && source /opt/ros/jazzy/setup.bash
rosdep install --from-paths src --ignore-src -r -y
colcon build --symlink-install --cmake-args=-DCMAKE_BUILD_TYPE=Release
```

**The stack**: in the repo checkout (`~/lhre`), check out `main`, then
`cd autonomy/ros2 && ./scripts/build.sh`. jet-sone's checkout has no GitHub
remote, because jet-sone has no GitHub login. To run a branch, push it from
a machine that has one: `git push car@jet-sone:lhre <branch>`.

**Getting jet-sone online at Pickle**: the building has no live wired drop,
so use a phone hotspot. From its USB-C serial console (`screen
/dev/cu.usbmodem* 115200` on a Mac) or a monitor, log in and run
`sudo nmcli dev wifi connect "<hotspot>" --ask`. Without `sudo`,
NetworkManager refuses a serial login.

Every terminal then needs, in this order:

```bash
cd ~/lhre/autonomy/ros2 && source scripts/_ros_env.sh
source ~/livox_ws/install/setup.bash; source ~/zed_ws/install/local_setup.bash
source install/setup.bash
cd ../testing/2026-12-06-bench-session
```

## Tape the layout and measure the sensors

1. **Floor mark.** Mark the floor directly under the middle of the Mid-360
   (plumb bob). That point is `base_link` and the map origin.
2. **x axis.** Tape a line from the mark along the Mid-360's forward
   direction, out past the farthest cone. x is forward along it, y to the
   left. Confirm forward in Foxglove later: in the Drive tab's 3D panel, a
   cone straight ahead must appear on the +x axis of `base_link`. If it
   appears behind, the sensor faces the other way: `lidar_yaw_deg:=180`.
3. **LiDAR mount.** `lidar_height`: floor to the middle of the Mid-360's
   window band, to the centimetre. `lidar_upside_down:=true` if it hangs
   as on the car (recommended: see below). `lidar_pitch_deg`: phone on the
   sensor's flat face, positive nose down. `lidar_yaw_deg`: 0 if the x tape
   runs straight out from the sensor's front. The Mid-360's cable connector
   is on its back (-x), so read the yaw off the connector: pointing away
   from the cones 0, on the left -90, on the right 90, toward the cones 180
   (12/6: connector on the left, `lidar_yaw_deg:=-90` put the cone at +x).
4. **Camera mount.** `camera_x`, `camera_y`: from the floor mark to the
   point under the ZED's mounting screw (on its underside), along and
   across the x tape. `camera_z`: floor to the ZED's underside.
   `camera_pitch_deg` (phone on the camera's top, positive nose down) and
   `camera_yaw_deg`. The wrapper's URDF hangs its frames off
   `zed_camera_link`, which should sit at that screw. Before you trust the
   numbers, check it in the Drive tab's 3D panel, which draws the axes of
   each TF frame.
5. **Cones.** Place them with the tape and write each one's x, y (metres,
   to the centimetre) and colour into a CSV like
   [`layout.example.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/layout.example.csv).
   The #358 accuracy line assumes about 5 cm tape accuracy. Measure to the
   middle of each cone's base. Three rules:
   - **Outside the car box.** The detector drops everything with x between
     -0.50 and 2.80 m and |y| under 0.80 m. That is the car's own body
     around `base_link`, from `vehicle.yaml`'s CAD body. On the bench,
     `base_link` is under the Mid-360.
   - **Inside the detector's range**, 0.8 to 20 m, and in the field of
     view. Upright, the Mid-360 sees 7 degrees below level (plus any nose
     down pitch), so a 0.33 m cone vanishes closer than about 8 x (height -
     0.33) m: 4.8 m from a 0.92 m table. Upside down, as on the car, it sees
     52 degrees below level and the blind zone is under 1 m. Hang it upside
     down if the stand allows.
   - **Nothing else cone-sized in range.** The map counts every cluster:
     chair legs, bins and cables within 20 m and 1 m of the floor become map
     cones, and the "no map cone more than 0.5 m from a taped one" line
     fails. Clear the area, or note what stayed.
   For #359 put blue on the left (y > 0), yellow on the right, a few orange,
   all in the camera's view (110 degrees wide on the 2.1 mm lens).

## Run it

Terminal 1, the stack (LiDAR only first):

```bash
ros2 launch ./bench.launch.py lidar_height:=0.92 lidar_upside_down:=true \
    lidar_pitch_deg:=0 safety:=true
```

Terminal 2, checks before recording:

```bash
ros2 topic hz /lhr/lidar/points                 # about 10 Hz
ros2 topic echo --once /lhr/sensor/cones_detected | grep -c 'x:'   # cones in the map
ros2 topic echo --once /lhr/safety/status       # live: not LIDAR_STALE
ros2 topic echo --once /lhr/perception/ground_plane   # reason ok, small roll, pitch and offset
jetperf status; nvpmodel -q                     # MAXN, clocks stock (pass criteria)
```

Look at the map in Foxglove (see [Watch it in Foxglove](#watch-it-in-foxglove)).
Each taped cone should be one marker on its spot. If cones sit off by a
constant angle, fix `lidar_yaw_deg`. Check `lidar_pitch_deg` and
`lidar_height` if the ground fit's roll, pitch or offset is not near zero,
or if its `reason` is `tilt` or `offset`. Then the taped mount is off, or
the floor is not level. A scan whose fit fails uses the `base_link` band,
and the floor can then appear as cones.

Record 10 minutes (the #358 line asks for a 10-minute session), then score:

```bash
./record.sh lidar-1 layout.csv 600
python3 measure.py ~/lhr-test-data/2026-12-06-bench-session/lidar-1 \
    --json ~/lhr-test-data/2026-12-06-bench-session/lidar-1/measure.json
```

Then the camera. Stop terminal 1 and relaunch with it:

```bash
ros2 launch ./bench.launch.py lidar_height:=0.92 lidar_upside_down:=true \
    camera:=true camera_x:=0.05 camera_y:=0.0 camera_z:=1.02 camera_pitch_deg:=5 \
    safety:=true
ros2 topic hz /lhr/sensor/zed2i/left/image_rect        # 15 Hz
ros2 topic echo --once /lhr/perception/cones_fused | grep 'ns:'   # blue_cones, yellow_cones ...
./record.sh fused-1 layout.csv 600
python3 measure.py ~/lhr-test-data/2026-12-06-bench-session/fused-1
```

If `/lhr/sensor/zed2i/left/image_rect` has no publisher, check what the
wrapper publishes (`ros2 topic list | grep left`). If it uses other names,
pass them as `zed_image_src:=` and `zed_info_src:=`, and the right pair as
`zed_right_image_src:=` and `zed_right_info_src:=`. If the remap does not
reach the wrapper's container at all, point fusion at the wrapper's own
topics instead with `camera_image_topic:=` and `camera_info_topic:=`.
Then record with `CAMERA_IMAGE=... CAMERA_INFO=... ./record.sh ...` and
score with `--image ... --info ...`. Fusion needs the rectified left image
with a distortion-free `camera_info` of the same stamp. Otherwise it warns
and colours nothing.

**Scan stamps and PTP.** Without time sync the Mid-360's packets have its
own clock (time since power-on). `livox_ros_driver2` does not use that time.
It gives each packet the host's time at arrival, so the header stamp and the
point times are on the host clock without PTP. This was checked on 2026-12-23
on jet-sone: the packets read 338316 s while each cloud's stamp was the host
time of its first packet, and the last point time was 99 to 102 ms later. So
`measure.py` can score latency from the scan's stamp. If a scan's stamp is
more than 1 s from its receive time, `measure.py` measures receive to
receive and says so. PTP (`sudo ptp4l -i end0 -S -m`, package `linuxptp`)
would replace the arrival times with the sensor's own times. It is untested.

**Replay.** Any recording, a bench one or a 10/4 one, plays through the
same stack with `replay:=<bag>` (and `camera:=true` if it has images),
with the same mount arguments as when it was recorded (`launch.txt` in its
folder). Record and score the replay like a live run. The replay moves the
stamp and the point times of each cloud together. The detector's
[deskew](../../ros2/src/lhr_perception/README.md#deskew) drops a cloud whose
point times are more than 1 s from its stamp.

## Watch it in Foxglove

The team's master layout,
[`lhr_master.json`](../../ros2/foxglove/README.md#master-layout), draws a
bench session, because `bench.launch.py` publishes the stack's topic names.

1. On jet-sone, in another terminal with the environment above, start the
   bridge: `ros2 run foxglove_bridge foxglove_bridge`. It serves
   `ws://<jet-sone>:8765`.
2. On the laptop, import the master layout once
   ([how](../../ros2/foxglove/README.md#viewing-a-run)).
3. Open a Foxglove WebSocket connection to `ws://jet-sone:8765` and select
   the master layout.

| Tab | What it shows on the bench |
| --- | --- |
| Drive | The cloud, the fused cones and the TF axes in 3D. The ZED left image with the fused cones projected on it, and the right image |
| Perception | The cloud and the detector's cones from above, cones per map and points per frame |
| Mission and safety | `safety_node`'s status and the log, with `safety:=true` |

The panels for the car, the path and the truth stay blank. The image panels
read the compressed copies, which a slow link can carry. `record.sh`
records only the raw left image, for `measure.py`. A recording that you
open in Foxglove shows no images, but its 3D panels and plots work.

## Read the results

`measure.py` prints what it found, then one line per pass line: `PASS`,
`FAIL`, `UNSURE` (latency only, below), or `SKIP` when the recording cannot
score it (no camera, no safety status).

- **Detector handles at least 99% of scans**: cone maps over scans
  received in the same window. The detector publishes one map per scan it
  processes.
- **Latency p95 and max**: a range, not a number, when the recording has no
  `/lhr/sensor/cones_detected/scan_received`. Without that topic the
  detector does not tag which scan a map came from. With static transforms it takes the newest
  scan it has when its 10 Hz timer fires, so while its ticks take under
  100 ms (the processed share says so), the scan behind a map is either the
  newest one received before the map or the one before it. The range runs
  from the first to the second, about 100 ms wide. `PASS` means even the
  upper end passes, `FAIL` that even the lower end fails, `UNSURE` that the
  line falls inside the range. Pairing with the newest scan alone, as a
  first version did, caps the reading near 100 ms while scans keep coming,
  so the 300 ms line could never fail. A detector with #417 publishes the
  receive time of the scan behind each map on that topic, and `record.sh`
  records it. `measure.py` then takes the scan the recorder received nearest
  that time, and both ends of the range are the same number.
- **Per cone**: in how many maps (ticks) a map cone sits within 0.5 m of
  the taped cone, and the median distance. Cones it cannot count are listed
  with the reason (range, car box).
- **Far map cones**: every map cone ever more than 0.5 m from all taped
  cones, with its position, so you can tell clutter from a ghost.
- **`safety_node`**: ticks whose live fault is `LIDAR_STALE`.
- **Ground fit**, a report and not a pass line: how many scans used the
  fitted floor, why the others used the band, and the fitted floor's median
  roll, pitch and offset. On a still bench with a level floor they are near
  zero when the taped mount is right.
- **IMU tilt vs taped mount**, a warning: the angle between the Mid-360's
  mean gravity on `/livox/imu` and the up vector of the taped mount in
  `/tf_static`. It says WARN above 1°, not FAIL. On the 10/4 tripod bags
  it read 0.99° to 1.42°. Its accuracy is not known yet
  ([lhr_perception](../../ros2/src/lhr_perception/README.md#mount-check-from-the-imu)).
  It uses the IMU samples from `--skip-s` seconds after the first one, and
  drops non-finite samples. It says SKIP when the sensor was not still. The
  limit is a spread over mean of 0.05: the RMS distance of the samples from
  their mean vector, over the length of that mean. A still Mid-360 gives
  about 0.017. A 0.3 g push for 0.5 s in a 3.5 s window gives about 0.105.
  The JSON key `imu_tilt` holds `roll_deg`, `pitch_deg` and `error_deg`.
- **Camera**: image rate and dropped frames from the image stamps. Each
  coloured cone in the camera's view (projected through `/tf_static` and
  `camera_info`) and the colour that fusion gave it in the final map. Any
  coloured fused cone more than 0.5 m from all taped cones.

Not scored here: the ZED's own CPU, GPU and power for
[#363](https://github.com/LonghornRacingElectric/lhre/issues/363) are in
`tegrastats.log` in the session folder, run with and without the camera.

## Dry run

On red-mesa (x86, not the Orin) on 12/6, before any hardware, on commit
b5127587 with the fixes in the later commits of PR #411. The detector ran
the `band` ground model, the default then. The input was the 10/4
recording `cone_05m_level`: the Mid-360 upright on a tripod at 0.58 m in the
LHR garage, a large orange cone 5.18 m behind it (bearing 179.1 degrees,
from that run's row in the 10/4 `runs.csv`), 10 s long. The made-up layout
had that cone (`real`, at x -5.18, y 0.08) and one that was not there
(`fake`, at 4.0, 1.5), to see both verdicts. The stack was
`bench.launch.py replay:=<bag> lidar_height:=0.58 safety:=true`, recorded
with `record.sh` and scored with `measure.py`.

| Run | Input | Scans / maps | Latency p50, p95, max (ms) | `real` in ticks, median error | Far map cones | `LIDAR_STALE` |
| --- | --- | --- | --- | --- | --- | --- |
| replay-1 | the 10/4 recording, 8 loops, 57 s recorded | 566 / 566 | 41-141, 92-192 (UNSURE), 100-218 | 100%, 0.005 m | 38 | 0 of 1138 ticks |
| replay-2 | replay-1's own recording, replayed again | 475 / 476 | 45-145, 97-197 (UNSURE), 104-223 | 100%, 0.005 m | 37 | 0 of 956 ticks |

- **The LiDAR path works end to end**: the replay, fixed transforms, the
  gate-settings detector with TF mounts and `safety_node` run. `record.sh`
  writes the bag and sidecar. `measure.py` reads a single MCAP and a
  recorded rosbag2 folder. The `fake` cone fails both of its lines, the
  session-length line fails (under a minute), and the camera lines skip.
- **The 0.005 m error checks plumbing, not accuracy**: the "taped" position
  came from the same sensor's own measurement on 10/4.
- **The 37 to 38 far map cones are the garage**: walls, shelves and
  equipment within 20 m. The live bench needs a clear area.
- **The latency p95 line is UNSURE** on both runs, so this kit cannot pass
  #358's latency line yet (see [Read the results](#read-the-results)).
- **Two replays of one recording differ** (37 against 38 far cones, 1 extra
  map): the detector runs on the wall clock, so which scans it takes
  depends on timing. #362 asks that two replays agree exactly, which needs a
  replay that steps the detector scan by scan, not this one.
- **The camera path is only wired, not tested**: with `camera:=true` in
  replay mode, fusion starts with the gate's settings and republishes the
  LiDAR map (39 cones, all `unknown_cones`, since the 10/4 bag has no
  image). No recording with a ZED image and a LiDAR together exists yet, so
  colours, the camera lines of `measure.py` and everything about the ZED
  wrapper wait for the bench.
- On red-mesa the ros2 CLI's daemon did not see nodes started with
  `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`. `record.sh` lists nodes and
  dumps parameters with `--no-daemon`. If a `ros2 topic` check sees nothing
  at the bench, run `ros2 daemon stop` and try again.
- A script that starts `ros2 launch` in the background needs `set -m`
  first: without job control the shell starts background jobs with SIGINT
  ignored, the launch's children ignore the shutdown signal, and they
  outlive it. Interactive Ctrl-C is unaffected.

The dry run's folders are on red-mesa under
`~/lhr-test-data/2026-12-06-bench-dryrun/` (a 10/4 input, so nothing new to
upload).

### Replay with each ground model, 12/8

The same 10/4 input and made-up layout, on hil (x86, in Docker), on main
3fa1111e with this kit's 12/8 changes. One run for each ground model:
`bench.launch.py replay:=<bag> replay_loops:=8 lidar_height:=0.58
safety:=true lidar_ground_model:=<model>`, 60 s recorded with `record.sh`
and scored with `measure.py`.

| Run | Scans / maps | Latency p50, p95, max (ms) | `real` in ticks, median error | Far map cones | `LIDAR_STALE` | Ground fit |
| --- | --- | --- | --- | --- | --- | --- |
| plane | 577 / 576 | 35-135, 90-190 (UNSURE), 109-222 | 100%, 0.005 m | 39 | 0 of 1177 ticks | 0 of 586 scans fitted, all `too_few_points` |
| band | 577 / 575 | 33-133, 90-190 (UNSURE), 108-221 | 100%, 0.005 m | 38 | 0 of 1165 ticks | none, band only |

- **The plane never fitted on this recording.** The Mid-360 stood upright
  at 0.58 m, so its lowest beams reach the floor only from about 4.7 m out,
  at a grazing angle. Each scan held about 300 points within 0.3 m of
  `base_link`'s floor and 1 to 15 m out. That is about 100 after the fit's
  sampling, and the fit needs 200. Every scan used the band, so the two
  runs differ only as much as two replays of one recording do. At the
  bench, hang the sensor upside down so that the fit sees the floor, as it
  will on the car.
- **The recorder can subscribe to the cloud late.** In a first attempt,
  while `colcon test` loaded the machine, it subscribed to the cloud about
  3 s after the cone maps. `measure.py` counted the early maps against
  scans that were not in the bag and reported 104% of scans handled. It
  now starts at the first map that has a recorded scan before it.
- **`ros2 param dump` did not find the detector** through a daemon that
  had just started, so `detector.yaml` held only "Node not found".
  `record.sh` now dumps the parameters with `--no-daemon`.

The scores, sidecars and logs, without the bags, are on hil under
`~/lhr-test-data/2026-12-08-bench-replay/`. The bags are replays of a 10/4
input, so nothing new to upload.

## First live session (12/6)

On jet-sone at Pickle, indoors, then outdoors in the asphalt alley. Nothing
was recorded or scored: one cone, no tape layout, and time ran out. It is
the first time every piece ran live on the Orin.

| Check | Result |
| --- | --- |
| Mid-360 into jet-sone (through the switch) | 10.0 Hz clouds, frames 98 to 101 ms apart. IMU 200 Hz |
| ZED 2i | SDK 5.6.0 (`l4t39.2_trt11`) and wrapper, left and right at 15 Hz |
| Bench stack, camera on | detector 10 Hz, fusion running, one copy of each node |
| One 12 in orange cone, about 4 m straight ahead | in the map at (4.25, 0.15) and fused `orange_cones` |
| Mount | Mid-360 upright at 0.46 m, `lidar_yaw_deg:=-90`. ZED beside it, pose estimated, not measured |

- **Clutter.** The map held 90 to 250 cones outdoors: bins, bushes, the
  building edge and the people behind the setup. Fusion coloured four of
  them yellow, on a wall under a yellow porch light. Clear the layout and a
  metre around it, and expect anything cone-sized in range to count.
- **USB 3 port.** On the first USB-A port the ZED enumerated at 480M
  (`lsusb -t`), and the wrapper timed out ("Camera detection timeout").
  Another port gave 5000M. Check the link speed before blaming the SDK.
- **Fusion's image.** Wrapper 5.6 advertises `left/color/rect/image` only
  with `video.publish_left_right` on. `zed_params.yaml` sets it now.
- **Power.** jet-sone was on the switch's power strip and rebooted every
  time the switch went off. Give it its own outlet, and shut it down
  (`sudo poweroff`) before pulling power.
- **Network.** See [Network](#network). The Mac's Realtek USB Ethernet
  adapter dropped link for seconds every few minutes all evening, which cut
  remote commands (not the stack). Use a better adapter, and start long runs
  on jet-sone itself (`nohup`, `set -m`) so a dropout can't end them.
- **Restarts.** Stop the launch with Ctrl-C, or `pkill -INT` the
  `ros2 launch` process and wait. Killing it harder leaves its children
  (detector, transforms, the ZED container holding `/dev/video0`) running,
  and the next launch fails to open the camera.

## Replay regression

Use a recorded bench session as input to `bench.launch.py` in replay mode.
Use the session's mount and detector settings. Record the replay with the
same taped layout. Use the same input bag and window for every comparison.
Generate an expected report from a reviewed reference replay. Generate a
second report from the new replay with the same scorer options:

```bash
python3 measure.py /path/to/reference-replay --json expected.json
python3 measure.py /path/to/new-replay --json replay.json
python3 compare_replay.py expected.json replay.json tolerances.json
```

The tolerance file maps slash-separated metric keys to maximum absolute
differences. Use the units of the measurement field. For example, a file for
a LiDAR session with a taped cone named `blue.1` can contain:

```json
{
  "processed": 0.02,
  "cones/blue.1/rate": 0.05,
  "cones/blue.1/median_error_m": 0.02,
  "far_map_cones": 1
}
```

These are example tolerances. Set the tolerances from repeat runs of the
reference build and record the reason for each value. Include cone detection
rate and position error for each taped cone in range. For a camera
recording with valid fusion output, include `colour_correct` and
`coloured_ghosts`. A missing or unscored metric stops the comparison.
The tool returns 1 when any metric exceeds its tolerance. Invalid input
returns 2.

Keep the input recording, expected report, tolerance file and replay
settings together in the session folder on SharePoint. Record the reference
commit and replay command with the report. The report compares measured
perception outputs over the recording. Timer-driven replay can select
different scans, so the tool compares measurements within tolerances.

## Data

Session folders go to SharePoint under
[Test Data](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data)
in a `2026-12-06-bench-session` folder, never git. The 12/6 live session
recorded nothing, so the first upload is the first scored session.
