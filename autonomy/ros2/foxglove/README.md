# Foxglove layout

`lhr_master.json` is the team's only Foxglove layout. It has one tab per
area: Drive, Perception, State estimation, Control, Mission and safety,
Sim, and Mid-360 bench. The same file serves the Gazebo stack, the
kinematic demo and the bare Mid-360 bench tools. See
[Master layout](#master-layout).

## Viewing a run

Foxglove is the stack's only viewer
([ADR-036](../../../docs/architecture/036-foxglove-only-viewer.md)). Once per
computer:

1. Install the Foxglove desktop app from
   [foxglove.dev/download](https://foxglove.dev/download). It runs natively on
   Ubuntu, macOS and Windows, so a Mac connects to the
   [Docker container](../docker/README.md) without its noVNC desktop.
2. Sign in with your utexas.edu email. Foxglove's Academic plan is free with
   it and has no limit on users, so the whole team can use it.
3. Open the **Layouts** menu, choose **Import from file...** (some versions
   show **Add > Import Personal Layout**) and select
   `autonomy/ros2/foxglove/lhr_master.json` from this checkout. In Ubuntu's
   file picker, Ctrl-L accepts a pasted absolute path. Import it again after
   pulling a change to it.

Then, for each run:

1. Start the stack with `foxglove_bridge`. `./scripts/run_gazebo_demo.sh`
   starts it by default. The kinematic demo needs
   `./scripts/run_demo.sh foxglove:=true`, and so does a bare `ros2 launch`
   of either launch file.
2. Click **Open connection**, select **Foxglove WebSocket**, enter
   `ws://localhost:8765` (or the port you gave `foxglove_port:=`) and click
   **Open**. From another computer, use the host's address instead of
   `localhost`: a team machine's tailnet name, or the Orin's address on the
   car's Ethernet. The car's bridge is
   [read-only](../src/lhr_jetson/README.md#the-car-network): a viewer cannot
   publish or change a parameter there.
3. Select the master layout. A live connection updates on its own; there is
   no play button to press.

A recorded MCAP opens directly (**Open local file**) with the same layout,
with no bridge and no ROS install. A bare Mid-360 on the bench connects
differently: see [The Mid-360 bench tab](#the-mid-360-bench-tab). A bench
session that runs the stack on the live Mid-360 and ZED 2i
([bench kit](../../testing/2026-12-06-bench-session/README.md#watch-it-in-foxglove))
publishes the stack's topic names, so the Drive and Perception tabs draw it.

## Master layout

`lhr_master.json` is meant to be the one viewer everyone uses, so a run looks
the same on every laptop and nobody keeps a private layout for long. It has
seven tabs today and is expected to grow: if you have panels you use for your
lane, add them here as a tab instead of keeping them in a personal layout.
Do not commit a second layout file. Add a tab here instead.

It was built against the Gazebo FMU stack (`foxglove:=true`, stereo, fusion,
color classifier) and an MCAP recorded with `--use-sim-time`. Import it the
same way as in the steps below; it works on a live Gazebo run unchanged.

| Tab | What it shows |
| --- | --- |
| Drive | The car on the course: cloud, fused cones, truth, planned path, lookahead and trails; speed, steering, mission and safety; both ZED images, with fused cones projected on the left. On the FMU plant the car is the moving CAD model (see [The moving car](#the-moving-car)). |
| Perception | Top down: cloud, LiDAR detections, classified sides and truth; the color classifier's labels; cones per map and points per frame; live node parameters, which move the [kinematic Mid-360](#the-kinematic-demo). |
| State estimation | X, Y and yaw against truth, position, heading and speed error, EKF 1-sigma, body velocity, yaw rate, IMU acceleration and wheel speeds. |
| Control | Top down path and lookahead; curvature, steering (command against measured, and the FMU's left and right road-wheel angles), steering rate, speed and scored cross-track error. |
| Mission and safety | Mission, safety and lap indicators, state transitions, lap progress, safety heartbeat, safety status and run metrics tables, and `/rosout`. |
| Sim | FMU solve time per step, sensor pose lag, recorded frame interval, FMU speed against truth, body roll and pitch, heave and spring travel, and sim provenance. |
| Mid-360 bench | A bare Mid-360 with no ROS: the cloud in `livox_frame` colored by intensity, gyro, accel, lost packets per second and the health record. See [The Mid-360 bench tab](#the-mid-360-bench-tab). |

Its user scripts publish derived topics under `/foxglove_script/*`: the
estimate and truth trails, EKF error against truth, the run metrics as
numbers, FMU step timing, sensor pose lag, and the mission and safety state.

### Old mission and safety messages

An indicator panel keeps its last value when the messages stop. So the Mission and Safety
indicators, on the Drive and the Mission and safety tab, read a script. It shows
`MISSION STATUS OLD` or `SAFETY STATUS OLD` in orange when the last message is more than 1 s old.
`mission_manager` sends each 0.1 s and `safety_node` each 0.05 s.

Foxglove runs a script only when a message arrives, so another topic must be the clock: the
odometry for both, and also the mission status for Safety. This has limits:

- When all of these topics stop together, the indicators do not change. If the bridge or the
  network stops, Foxglove shows the lost connection.
- When one of these topics does not exist, the script does not run. The indicator then says
  `no mission status` or `no safety status`. An example is a recording of the sensor bench, which
  has no odometry. After a node ends, Foxglove can remove its topics, and `OLD` can change to
  this label.
- In a simulation at 0.1 times real time or less, 1 s passes between two messages, and `OLD` can
  flash.

`state_scripts.test.mjs` runs both scripts with Node: `node --test foxglove/state_scripts.test.mjs`
from `ros2/`.

The image panels read `/compressed` topics: the ZED wrapper on the car publishes
compressed images, and the recordings the layout was built on carry compressed copies.
A live Gazebo run with `foxglove:=true` publishes them too, compressing each
raw image only while something subscribes to the copy
([how](../src/lhr_gazebo/README.md#compressed-images-for-foxglove)). A panel
is blank only when its source is off: the ZED images need
`enable_stereo_camera:=true` and the Perception image also needs
`enable_camera_color_classifier:=true`.

- `/lhr/sensor/zed2i/left/image_rect/compressed` (Drive image, frame-interval plot)
- `/lhr/sensor/zed2i/right/image_rect/compressed` (Drive image, frame-interval plot)
- `/lhr/perception/cone_colors/debug_image/compressed` (Perception image)

To add or change a tab:

1. Import `lhr_master.json` and make your changes in Foxglove. Keep one tab per
   area, and name panels after what they show.
2. Use the stack's topic names (the [topic reference](../README.md)), not ones
   remapped for your machine, so the tab works for everyone.
3. Export the layout over `lhr_master.json` and open a PR. Say in it which tab
   you added or changed and what you checked it against (live run or recording).

### The kinematic demo

`./scripts/run_demo.sh foxglove:=true` feeds the Drive and Perception tabs.
Its truth cones are on `/lhr/track/cones`, and both tabs draw them beside the
Gazebo viewer truth, `/lhr/viewer/cones_truth`. Perception also draws the
cones that the demo detects, `/lhr/sensor/cones_detected`. The cloud and the
Mid-360 marker need `lidar:=true` or `perception:=lidar`.

The parameter panel on the Perception tab edits node parameters over a live
connection. Set the `mount_*` parameters of `/lidar_sim` there to move the
kinematic Mid-360. The next cloud frame comes from the new pose
([how](../src/lhr_lidar_sim/README.md#moving-the-sensor-without-restarting)).

Panels for sources that the demo does not have stay blank: the ZED images,
the fused and classified cones and most of the Sim tab. In Gazebo with
`perception:=sim`, both truth topics exist, so the truth cones draw twice in
the same place.

### The Mid-360 bench tab

The [Livox bench tools](../../testing/tools/livox/README.md) talk to a bare
Mid-360 with no ROS. `livox_live.py` serves Foxglove at `ws://127.0.0.1:8765`.
Connect to `127.0.0.1`, not `localhost`, and select the Mid-360 bench tab.

- The 3D panel follows `livox_frame`. The frame appears after the
  streamer's first `/tf`.
- The plots read `/livox/imu` (gyro in deg/s, accel in g) and
  `/livox/health` (lost packets per second).
- The streamer's MCAP recordings open with the same tab.

The bench sends none of the stack's topics, so the other tabs stay blank. A
stack run leaves this tab blank. That includes a live sensor bench session
with `bench.launch.py`, which uses the Drive and Perception tabs.

### The moving car

With `plant:=fmu`, the three 3D panels draw Orion from
`/lhr/vehicle/scene`: the CAD body, uprights, wheels and suspension links,
moved by one `orion_*` TF frame each from the FMU's joints. The body rolls,
pitches and heaves at true scale, the A-arms, pushrods, rockers and
dampers follow the FMU's spring lengths, the front wheels steer to the
FMU's road-wheel angles, and every wheel spins, with one white stripe so
the spin cannot alias. `show_driver:=true` adds the seated driver. The meshes are inside the recording, so an MCAP replays the moving
car in Foxglove desktop with no stack and no checkout. `vehicle_scene` runs
on every FMU launch, so that includes the gate and fault runners' bags and
`mvs_demo record:=true`. On the other plants
the panels draw `/lhr/vehicle/body` as before; the layout enables both and
only one is ever published. All 38 part frames' axes are hidden. Keep the
panels' mesh up-axis at Z-up, or the car lies on its side. Details are in
[lhr_vehicle_viz](../src/lhr_vehicle_viz/README.md#moving-parts-in-foxglove).

The Sim tab plots the same joints: roll and pitch in degrees, and heave
and spring travel in millimetres from the car at rest. Body motion on
Orion is small: on the 12/7 FMU, roll peaked near 1.9 degrees in a steady
turn and pitch near 1.5 degrees under braking, so in the 3D view it is
subtle. That is the real motion; nothing scales it.

## Live Gazebo run

Build and source the workspace as described in [Getting started](../GETTING-STARTED.md).
Its `rosdep install` step brings `foxglove_bridge` and, for the camera images,
`compressed_image_transport`. From `autonomy/ros2`:

```bash
./scripts/run_gazebo_demo.sh \
  track_style:=autocross seed:=1 perception:=lidar estimator:=ekf \
  lidar_source:=mid360 foxglove:=true foxglove_port:=8767 \
  gui:=false auto_go:=true safety:=true
```

1. Open Foxglove on the same computer as the simulator.
2. Click **Open connection**, select **Foxglove WebSocket**, enter
   `ws://localhost:8767`, then click **Open**.
3. Select the master layout. If this computer does not have it, import it
   first, as in [Viewing a run](#viewing-a-run).
4. Live data updates automatically. Wait for startup and `DRIVING`; no playback
   button is needed for a live connection.

Keep metrics enabled (the default). Run one simulator at a time. To inspect
the GPU source, stop the first run and repeat with `lidar_source:=gazebo`.
If local GPU delivery trips the unchanged freshness gate,
`safety_lidar_timeout_s:=1.5` is a diagnostic override, not default-timeout
acceptance; see the [retained timing limitation](../src/lhr_gazebo/README.md#gpu-grid-rollback).

| Tab and panel | What to check |
| --- | --- |
| Drive, 3D | Translucent blue, yellow and orange cylinders are nominal truth cone envelopes read from the selected SDF. Purple is the fixed truth centerline. Green is the planner's changing path. Orange arrows and trails are the estimate, and cyan ones are truth. With fusion on, the fused cones show their camera colors. |
| Perception, 3D | Bright orange spheres are unclassified LiDAR detections. Optional side classification changes their colors. |
| Drive, Speed | Command, estimated and truth longitudinal speeds update while driving and fall to zero after completion. |
| Drive, Steering angle | Command and measured steering angle, in radians. |
| State estimation, X, Y and yaw | Estimated and true position and heading in the map frame. Yaw wraps at ±π rad. |
| Mission and safety, Mission | The current state, including `DRIVING`, `FINISHED` or `EMERGENCY`, or `MISSION STATUS OLD`. |
| Mission and safety, Run metrics | Named CTE, off-track distance, contacts, progress, duration and estimator errors. Units are metres, seconds and radians. A blank error means unavailable, not zero. |

The Drive and Perception 3D panels show the raw cloud, `/lhr/lidar/points`.
The Control 3D panel hides it. A source's cloud frame must have a valid
transform. If it does not, inspect the header and TF ownership. Do not add a
competing static transform. The stack's 3D panels need only the `map` and
`base_link` transforms.

The pose comparison expects `estimator:=ekf`: truth mode has no separate
`/lhr/vehicle/odom_truth` stream. The metrics summary stops updating when the
scorer ends; mission state and speed continue to show the final stop. Truth
cones use `/lhr/viewer/cones_truth`; the fixed reference path uses
`/lhr/viewer/centerline_truth`. Neither feeds perception or planning.

## Record and check the layout

Gazebo has no `record:=true` argument. While it runs, use another sourced
terminal to record all layout inputs (MCAP stays under ignored `data/`):

```bash
ros2 bag record -s mcap -o data/bags/gazebo-layout --all-topics \
  --exclude-regex '(/image_rect$|/debug_image$)'
```

The image panels read the `/compressed` copies, so the exclusion drops only
the raw images. Stop the recorder with Ctrl-C after driving and stopping,
then run:

```bash
./scripts/check_layout.sh data/bags/gazebo-layout \
  Drive Perception "State estimation" Control "Mission and safety"
```

The script prints each panel's topics and frames, with `MISS` on each one
that the bag does not have. For a topic that a script of the layout makes, it checks the
topics that the script reads. It fails when a panel has no topic at all in the
bag. Such a panel is blank in Foxglove. Its source was off in that run (for
example the ZED images without `enable_stereo_camera:=true`), or a topic was
renamed. Add `Sim` for a `plant:=fmu` run. With no tab named, it checks
every tab.

Use a new output directory for each run. Open the recorded `.mcap` in
Foxglove with the master layout. `check_layout.sh` checks topic and frame
names. It does not prove that fields update or that panels render correctly.
It reads ROS 2 bags only, so it cannot check a bench streamer recording.

## Visual acceptance for #107

#107 is closed. This checklist used the former single-page Gazebo layout,
`lhr_gazebo.json`, which the master layout replaced. In the master layout,
the detected cones are on the Perception tab.

Check both `gazebo` and `mid360` sources with LiDAR perception and EKF:

1. Import the committed layout; confirm every panel opens without schema or TF errors.
2. Confirm both truth cones and detected cones appear, with distinct appearance.
3. Follow a driving vehicle; distinguish the fixed truth centerline from the updating planned path.
4. Confirm estimated/truth poses and X/Y/orientation plots populate and agree reasonably.
5. Confirm live metrics and mission state populate, then watch speed reach zero.
6. Confirm the run is understandable from Foxglove alone, with no other viewer open.

Record the tested revision, source, launch arguments and any diagnostic timeout
with the result. Protocol/topic checks alone are insufficient to close #107;
the graphical checklist needs a person to verify it in Foxglove.

## Previous bounded checks

Before the temporary worktree was cleared by a reboot, PR #133 base `3a1ddef`
plus these changes built the 12 packages needed by `lhr_gazebo`, passed 298
affected-package checks and strict MkDocs. The two headless LiDAR/EKF
autocross seed-1 recordings passed `check_layout.sh` and checks of every
plotted field against deserialized messages. Both reached `FINISHED` with
zero truth speed and command:

| Source | LiDAR timeout | Valid lap | Max CTE | Cone contacts |
| --- | --- | --- | --- | --- |
| `mid360` | 0.3 s | 33.6147 s | 0.2423 m | 0 |
| `gazebo` | 1.5 s, diagnostic | 33.6047 s | 0.2484 m | 0 |

An initial 150 s wall-limited attempt was interrupted before completion and
exposed a shutdown publication error. The guard was fixed and regression-tested.
A late Mid-360 WebSocket probe missed metrics within its message limit and
was not counted as a pass; updating metrics and the terminal summary were
present in the recording. Live SDK subscriptions received the new viewer data.

These are historical bounded simulator results, not a full acceptance gate.
The old `/tmp` recordings no longer exist. The restored layout (the former
`lhr_gazebo.json`) matched its previous SHA-256: `49abcb0f8b7a2cbfc91754ce3e3e02fa2791e1f9760d4435849dfef061ecc7d6`.
**Graphical acceptance remains pending the user's checklist above.**

After restoration in the persistent worktree, the 12-package build and all
298 affected-package checks pass again, as does strict MkDocs. A stationary
startup check negotiated `foxglove.sdk.v1` and received LiDAR, live metrics,
truth odometry, truth cones and the fixed truth centerline. This confirms
startup and transport after recovery, not graphical or renewed driving
acceptance.

Integration with main `028ac75` builds all 16 ROS packages. The selected
Gazebo, metrics, caster, demo and FMU interface checks have 437 passes,
zero failures and two skips: the native-FMU checks require an explicitly
supplied compiled artifact. Strict MkDocs passes. This integration run
does not repeat the historical driving circuits or the full workspace
suite; graphical acceptance is still pending.
