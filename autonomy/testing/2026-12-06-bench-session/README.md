# Bench session: live Mid-360 and ZED 2i on the Orin, 2026-12-06

**Owner: Celina (perception).** This folder is the kit for the first live
sensor session and a starting point to build on, not a finished tool.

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
bench sessions); the replay comparison it asks for is not here yet.

## Answer

Pending: fill in after the session. Nothing here has run on a live sensor
yet. The [dry run](#dry-run) replayed a 10/4 Mid-360 recording through the
launch, recorder and scorer on red-mesa: the LiDAR path works end to end,
and it showed that this kit cannot settle the #358 latency p95 line until
the detector tags which scan each cone map came from.

## What is here

| File | What it does |
| --- | --- |
| [`bench.launch.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/bench.launch.py) | The Livox driver and the ZED wrapper (each optional), fixed transforms from the taped mount, the detector and `camera_lidar_fusion` with the gate stack's settings, `safety_node` optional; `replay:=<bag>` plays a recording instead of the drivers |
| [`record.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/record.sh) | Records the bench topics to MCAP, plus a sidecar: commit, launch arguments, the detector's parameters, `jetperf status`, `nvpmodel -q`, the layout, tegrastats |
| [`measure.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/measure.py) | Scores a recording against the #358 and #359 lines and prints PASS, FAIL, UNSURE or SKIP for each |
| [`replay.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/replay.py) | The replay mode's player: sensor topics only, restamped to the wall clock |
| [`mid360_config.json`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/mid360_config.json) | livox_ros_driver2's network config: host 192.168.1.50, sensor 192.168.1.134 |
| [`zed_params.yaml`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/zed_params.yaml) | ZED wrapper overrides: HD720, 15 Hz published, depth and tracking off |
| [`layout.example.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/layout.example.csv) | The layout file's format, with a suggested layout |
| [`bench_foxglove.json`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/bench_foxglove.json) | Foxglove layout for watching a session: the cloud and fused cones in 3D, and the ZED's left and right compressed images (raw ones swamp a slow link). Import it from Foxglove's layout menu, then connect to `ws://<jet-sone>:8765` (`foxglove_bridge`, started separately) |

**Why the stack is set up this way.**

- The sensors sit still and there is no EKF, so every transform is fixed:
  `map` to `base_link` is identity (the car at the origin, never moving),
  and `base_link` is the floor directly under the Mid-360. `base_link` to
  `livox_frame` and to the ZED's root frame come from tape measurements.
- The detector and fusion nodes come out of `gazebo_demo.launch.py`
  evaluated with the gate stack's arguments
  ([`stack.args`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/tools/gate/stack.args)),
  the way the [12/5 headroom test](../2026-12-05-orin-headroom/README.md)
  took them, so they cannot drift from the gate: no scan stacking, 1-point
  clusters, a 0.15 to 1.05 m height band in `base_link` and the rest. The
  one change is `lidar_sensor_transform_source:=tf`, so the detector reads
  the taped mount instead of `vehicle.yaml`'s.
- The Mid-360's IMU stays on `/livox/imu` and is only recorded. The driver
  reports acceleration in g, not the m/s^2 the EKF's `/lhr/imu/data`
  expects, and nothing on the bench reads it.
- **`safety_node` reads only `LIDAR_STALE` here.** The bench has no
  odometry, controller, wheel speeds or car IMU, so it would trip on all of
  them. Worse, `ODOM_STALE` and `CMD_STALE` rank above `LIDAR_STALE`, so its
  status would never show a stale LiDAR. `bench.launch.py` puts those two
  timeouts out of reach and turns the IMU and wheel checks off; the LiDAR
  check keeps the gate's 0.3 s. It still shows `STEER_TRACKING` (no
  steering measurement) and never arms, so it never latches. `measure.py`
  counts the ticks whose live fault is `LIDAR_STALE`.

## Equipment and power

- jet-sone, its power supply, and a monitor or a laptop on the tailnet for
  RViz.
- Livox Mid-360 on its split cable: power leads to a bench supply, RJ45 to
  the switch. The Mid-360 takes 9 to 27 V and draws about 18 W at startup;
  set 12 V with the current limit at 2 A or more. It needs about 7 s from power to data.
- ZED 2i on its 3 m locking USB cable, into a USB 3 port on the Orin (blue
  port; a USB 2 port drops frames).
- The switch, with jet-sone's wired port on it.
- Tape measure (5 m or more), masking tape, marker, a phone inclinometer
  for pitch, a plumb bob or level for the floor mark, and cones: blue,
  yellow and orange.

## Network

The Mid-360 has a static address, 192.168.1.134 (set on the sensor; the 10/4
acceptance test used it), and sends to 192.168.1.50, which
`mid360_config.json` tells it on every driver start. jet-sone needs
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
If the switch is also on a network that uses 192.168.1.0/24, take it off
that network so only the Mid-360 and jet-sone share it.

## Install checks on jet-sone

Once it is on the tailnet (`ssh car@jet-sone`):

```bash
source /opt/ros/jazzy/setup.bash
ros2 pkg prefix livox_ros_driver2 || echo 'no livox_ros_driver2'
grep -h PACKAGE_VERSION /usr/local/zed/zed-config-version.cmake || echo 'no ZED SDK'
ros2 pkg prefix zed_wrapper || echo 'no zed_wrapper'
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
`chmod +x ZED_SDK_*.run && ./ZED_SDK_*.run -- silent`. Plug the camera in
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

**The stack**: in the repo checkout (`~/lhre`), check out this branch
(`main` once it is merged), then `cd autonomy/ros2 && ./scripts/build.sh`.
The bench changes no package, so a build of `main` is fine too. jet-sone's
checkout has no GitHub remote (it has no GitHub login), so push the branch to
it from a machine that does: `git push car@jet-sone:lhre <branch>`.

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
   left. Confirm forward in RViz later: a cone straight ahead must show up
   at +x with `base_link` as the fixed frame. If it shows behind, the sensor
   faces the other way: `lidar_yaw_deg:=180`.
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
   `zed_camera_link`, which should sit at that screw; check it in RViz with
   the TF display before trusting the numbers.
5. **Cones.** Place them with the tape and write each one's x, y (metres,
   to the centimetre) and colour into a CSV like
   [`layout.example.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-06-bench-session/layout.example.csv).
   The #358 accuracy line assumes about 5 cm tape accuracy; measure to the
   middle of each cone's base. Three rules:
   - **Outside the car box.** The detector drops everything with x between
     -0.50 and 2.12 m and |y| under 0.80 m: that is the car's own body
     around `base_link`, and on the bench `base_link` is under the Mid-360.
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
jetperf status; nvpmodel -q                     # MAXN, clocks stock (pass criteria)
```

Look at the map in RViz (fixed frame `map`; `/lhr/lidar/points`,
`/lhr/sensor/cones_detected`, TF). Each taped cone should be one marker
on its spot. If cones sit off by a constant angle, fix `lidar_yaw_deg`; if
the floor shows as points, fix `lidar_height` or `lidar_pitch_deg`.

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
pass them as `zed_image_src:=` and `zed_info_src:=`. If the remap does not
reach the wrapper's container at all, point fusion at the wrapper's own
topics instead with `camera_image_topic:=` and `camera_info_topic:=`, and
record with `CAMERA_IMAGE=... CAMERA_INFO=... ./record.sh ...` and score
with `--image ... --info ...`. Fusion needs the rectified left image with a
distortion-free `camera_info` of the same stamp; it warns and colours
nothing otherwise.

**Scan stamps and PTP.** Without time sync the Mid-360 stamps scans on its
own clock (time since power-on). The stack copes: the transforms are
static, and the detector and `safety_node` use receive times. But the
pass line's latency is from the scan's stamp, which needs the Mid-360 on
the host clock: `sudo ptp4l -i eth0 -S -m` (package `linuxptp`) makes
jet-sone a PTP master the sensor follows. Untested; without it,
`measure.py` measures receive to receive and says so.

**Replay.** Any recording, a bench one or a 10/4 one, plays through the
same stack with `replay:=<bag>` (and `camera:=true` if it has images),
with the same mount arguments as when it was recorded (`launch.txt` in its
folder). Record and score the replay like a live run.

## Read the results

`measure.py` prints what it found, then one line per pass line: `PASS`,
`FAIL`, `UNSURE` (latency only, below), or `SKIP` when the recording cannot
score it (no camera, no safety status).

- **Detector handles at least 99% of scans**: cone maps over scans
  received in the same window. The detector publishes one map per scan it
  processes.
- **Latency p95 and max**: a range, not a number. The detector does not tag
  which scan a map came from. With static transforms it takes the newest
  scan it has when its 10 Hz timer fires, so while its ticks take under
  100 ms (the processed share says so), the scan behind a map is either the
  newest one received before the map or the one before it. The range runs
  from the first to the second, about 100 ms wide. `PASS` means even the
  upper end passes, `FAIL` that even the lower end fails, `UNSURE` that the
  line falls inside the range. Pairing with the newest scan alone, as a
  first version did, caps the reading near 100 ms while scans keep coming,
  so the 300 ms line could never fail. To settle `UNSURE` the detector has
  to say which scan it used, for example in its map's stamp or a debug
  topic; that is a perception change, not part of this kit.
- **Per cone**: in how many maps (ticks) a map cone sits within 0.5 m of
  the taped cone, and the median distance. Cones it cannot count are listed
  with the reason (range, car box).
- **Far map cones**: every map cone ever more than 0.5 m from all taped
  cones, with its position, so you can tell clutter from a ghost.
- **`safety_node`**: ticks whose live fault is `LIDAR_STALE`.
- **Camera**: image rate and dropped frames from the image stamps; each
  coloured cone in the camera's view (projected through `/tf_static` and
  `camera_info`) and the colour fusion gave it in the final map; any
  coloured fused cone more than 0.5 m from all taped cones.

Not scored here: the ZED's own CPU, GPU and power for
[#363](https://github.com/LonghornRacingElectric/lhre/issues/363) are in
`tegrastats.log` in the session folder, run with and without the camera.

## Dry run

On red-mesa (x86, not the Orin), before any hardware, on branch commit
b5127587 with the fixes in this PR's later commits. The input was the 10/4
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
  gate-settings detector with TF mounts and `safety_node` run; `record.sh`
  writes the bag and sidecar; `measure.py` reads a single MCAP and a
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
  `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`; `record.sh` lists nodes with
  `--no-daemon`. If a `ros2 topic` check sees nothing at the bench,
  `ros2 daemon stop` and retry.
- A script that starts `ros2 launch` in the background needs `set -m`
  first: without job control the shell starts background jobs with SIGINT
  ignored, the launch's children ignore the shutdown signal, and they
  outlive it. Interactive Ctrl-C is unaffected.

The dry run's folders are on red-mesa under
`~/lhr-test-data/2026-12-06-bench-dryrun/` (a 10/4 input, so nothing new to
upload).

## First live session (12/6)

On jet-sone at Pickle, indoors, then outdoors in the asphalt alley. Nothing
was recorded or scored: one cone, no tape layout, and time ran out. It is
the first time every piece ran live on the Orin.

| Check | Result |
| --- | --- |
| Mid-360 into jet-sone (through the switch) | 10.0 Hz clouds, frames 98 to 101 ms apart; IMU 200 Hz |
| ZED 2i | SDK 5.6.0 (`l4t39.2_trt11`) and wrapper, left and right at 15 Hz |
| Bench stack, camera on | detector 10 Hz, fusion running, one copy of each node |
| One 12 in orange cone, about 4 m straight ahead | in the map at (4.25, 0.15) and fused `orange_cones` |
| Mount | Mid-360 upright at 0.46 m, `lidar_yaw_deg:=-90`; ZED beside it, pose estimated, not measured |

- **Clutter.** The map held 90 to 250 cones outdoors: bins, bushes, the
  building edge and the people behind the setup. Fusion coloured four of
  them yellow, on a wall under a yellow porch light. Clear the layout and a
  metre around it, and expect anything cone-sized in range to count.
- **USB 3 port.** On the first USB-A port the ZED enumerated at 480M
  (`lsusb -t`), and the wrapper timed out ("Camera detection timeout").
  Another port gave 5000M. Check the link speed before blaming the SDK.
- **Fusion's image.** Wrapper 5.6 advertises `left/color/rect/image` only
  with `video.publish_left_right` on; `zed_params.yaml` sets it now.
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

## Data

Session folders go to SharePoint under
[Test Data](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data)
in a `2026-12-06-bench-session` folder, never git. The 12/6 live session
recorded nothing, so the first upload is the first scored session.
