# lhr_vehicle

Orion's physical parameters live in the repo's `vehicle/` folder
([vehicle/README.md](../../../../vehicle/README.md)), and every autonomy
consumer reads them through this package:

- `vehicle/vehicle.yml` is the car that BobSim and the FMU also read. The
  loader takes the wheelbase, track, wheel radius, sprung mass, sprung
  inertia and each axle's wheel mass from it.
- `vehicle/autonomy.yml`, beside it, holds the numbers that only autonomy
  uses: the body box, wheel width, steering limits, speed limit, brakes and
  sensor mounts.

The two files are separate because the FMU and `vehicle/bundle.yml` hash
the bytes of `vehicle.yml`. An autonomy edit in that file would change the
bundle id and force an FMU rebuild. The loader reads both files and gives
one `Vehicle`, so a consumer does not see the split.

The parsing itself lives in the repo's shared
[`vehicle/loader/`](../../../../vehicle/loader/README.md), which has no ROS.
This package builds it and installs it as the `vehicle_loader` Python
package and as part of the `lhr_vehicle::vehicle` library. It adds the
ament lookup of the installed files (`config_path()`) and keeps the
`lhr_vehicle` names, so no node imports `vehicle_loader` directly.

- `lhr_control` (pure pursuit) and `lhr_sim_kinematic` take their
  `wheelbase` / `max_steer` parameter *defaults* from it. Launch-file
  overrides still work; the file only replaces the hardcoded fallbacks.
- `lhr_gazebo/joint_cmd_adapter` uses it for the Ackermann and
  differential-speed math.
- `lhr_perception/lidar_cone_detector` uses the body dimensions for the
  self-exclusion box. It takes its mount from TF by default and uses the
  LiDAR position and rotation for the sensor→`base_link` transform only with
  `sensor_transform_source:=vehicle_config`, which the Gazebo launch
  passes. `evaluate_recordings` uses the mount x/y and stamps the file's
  hash on its results.
- `lhr_lidar_sim` takes its default mount pose from it, and the generated
  Gazebo models place their GPU LiDAR with the same pose.
- `lhr_metrics` builds the whole-vehicle footprint envelope from the body
  and wheel dimensions, and stamps the file's hash on every row.
- `lhr_safety` takes its wheelbase and speed-limit defaults from it.
- `lhr_sensor_sim/inertial_sim` takes its wheel radius and track defaults
  from it, and `lhr_state_estimation/ekf_node` its wheel radius.
- `lhr_sim_bobsim` refuses to start when BobSim's wheelbase or wheel radius
  disagrees with it, and records the hash of both files in the plant
  provenance.
- `lhr_sim_fmu` brakes at its `brakes` numbers (see [Brakes](#brakes)).
- `lhr_gazebo` publishes the stereo camera transforms from it, and
  `generate_world.py` uses the body and wheel extents to stage the car's
  nose behind the acceleration start line.
- C++ node shells read it through `lhr_vehicle::load_vehicle()` (see
  [C++](#c)).
- The Gazebo models `lhr_gazebo/models/fsae_vehicle/model.sdf` and
  `model_stereo.sdf` are
  **generated** from it (see below); wheel poses, joint limits, masses and
  sensor poses all derive from the same numbers. The steering joints get
  the Ackermann *inner* angle at full lock, since that is what they see.

Why: before this package the wheelbase and the steering limit were repeated
in four places with four different steering values (0.45, 0.55, 0.69 and
0.7 rad), and none of the numbers had a stated origin. Until 12/15 the
package kept its own copy of the BobSim numbers in `config/vehicle.yaml`.
The copy agreed to rounding, except the wheel mass (8.5 kg on each wheel
against 9.03 kg front and 8.30 kg rear), so the loader now reads them from
`vehicle.yml`.

## Frame

`base_link` is the rear-axle center at ground level, x forward, y left,
z up. Sensor positions in `autonomy.yml` are given in that frame.
`vehicle.yml` puts x = 0 at the front axle, with the left wheels at y > 0.
The loader takes the wheelbase as the front wheel centre x minus the rear
one, and the track as twice the front wheel centre y. It refuses a file
whose rear axle is not behind the front axle, or whose front and rear track
or wheel radius differ by more than 1 mm (0.001 m).

The LiDAR mount (`sensors.lidar.position_m` and `rpy_rad`) is the 11/8
study's design: just inside the main hoop, upside down (roll π), 7° nose down
([mount study](../../../testing/2026-11-08-lidar-mount-study/README.md)). It is
`ASSUMED` until the bracket is built and measured. The old mount at
(1.8, 0, 0.55) sat inside the nose.

## Fingerprinting the file

`vehicle_sha256()` hashes the bytes of both files. Anything derived from
these numbers stamps it, so a stored result says which car description
produced it. A commit id does not cover that, because the files are often
edited without being committed. The digest is the SHA-256 of two lines in
`sha256sum` format, one for `vehicle.yml` and one for `autonomy.yml`.

```python
from lhr_vehicle import vehicle_sha256

vehicle_sha256()   # 'd364f17c...', 64 hex characters
```

`simulation/tools/provenance.py` hashes `vehicle.yml` alone. The BobSim
and FMU plants stamp that value too, as `dynamics_vehicle_sha256`, so a sim
run and a BobDyn study are comparable on that field. `lhr_metrics` writes
`vehicle_sha256()` on every row.

## Provenance

Each value in `autonomy.yml` carries a tag: `CAD` for numbers measured on the team's CAD of Orion (see
[Body box](#body-box)), `ASSUMED` for simulation placeholders that still
need measuring on the car, and `REQUIRED` for a requirement that the car's
design must meet but that nobody has measured yet. When you measure one,
replace the number and drop the tag.

## Body box

`body_length_m`, `body_width_m`, `body_height_m`, `body_center_x_m` and
`body_center_z_m` are the bounding box of Orion's sprung body in
`base_link`, main hoop included. They come from `sprung_body.stl` in the
12/7 CAD export of the 2026 season assembly (SVN r13248). That export keeps
the assembly frame (front axle at x = 0, ground at z = 0), so base_link x
is the CAD x plus the 1.5494 m wheelbase. The box runs from the rearmost
point at x = -0.3664 m to the nose at 2.5544 m, and from z = -0.0059 m to
the top of the main hoop at 1.1149 m. The body reaches 8.5 mm farther to
the right than to the left, so `body_width_m` is twice the widest point
(0.6976 m), and a centred box covers both sides. The export leaves out small hardware, wiring and
some aero parts, so the box can be a few millimetres small in places.

The box centre is not the chassis link origin. `chassis_center_x_m` stays
at half the wheelbase, because the Gazebo chassis link and the IMU sit
there. The chassis mass does not: it sits at `chassis_cg_m`. Use `body_front_x_m` and `body_rear_x_m` (Python and C++) for the
ends of the box. These read the box:

- the LiDAR detector's own-car crop, whose front is the nose plus 0.25 m;
- the course footprint in `lhr_metrics`, which scores cone hits and
  excursions;
- the staging distance of the acceleration and skidpad worlds and the
  skidpad planner, which measure to the foremost point;
- the Gazebo dynamics model's collision box (above the wheel centres only,
  see [Regenerating the Gazebo model](#regenerating-the-gazebo-model));
- the `vehicle_viz` chassis box.

`chassis_inertia_kg_m2` is the diagonal of `vehicle.yml`'s
`sprung_mass.inertia_kg_m2`, the sprung-mass inertia about its CG. The
loader drops the small cross terms. The Gazebo model used to take the inertia of a
solid box of the collision size. With the CAD box that would be 2.5 times
BobSim's yaw inertia, so the model now takes BobSim's numbers.

`chassis_cg_m` is `vehicle.yml`'s `sprung_mass.cg_m`, moved to the
autonomy frame: x forward from the rear axle, z up from the ground. For
Orion it is 0.6294 m forward and 0.25 m up, so about 41 % of the sprung
mass is on the front axle. The Gazebo model puts the chassis mass and
inertia there, not at the link origin. Both loaders refuse a centre of
mass that is not between the axles or not above the ground.

## Brakes

`brakes` holds the requirements on the brake design decided with DYN on
9/27 (Autonomous Orion Requirements in Notion). Rear regen is the service
brake. A spring that preloads the pedal behind a front line valve is the
emergency brake (EBS).

| Field | Value | Requirement |
| --- | --- | --- |
| `service_max_decel_mps2` | 3.0 | SB2 asks for at least 3 m/s² of regen. SB5 puts rear-only lockup at 0.35 to 0.5 g and the regen cap below it |
| `ebs_decel_mps2` | 6.0 | EB4: at least 6 m/s², target 8. A front-circuit-only design tops out near 6 to 7.5 |
| `ebs_reaction_s` | 0.2 | EB3: deceleration starts within 200 ms of the trigger |

The [FMU plant](../lhr_sim_fmu/README.md#brakes) brakes at these numbers:
it caps service braking at regen, and its EBS waits the whole reaction time
and then brakes with a spring sized 5% over the floor, which covers inertia
the FMU's vehicle file misses. These are close to the slowest stops the
requirements allow, which is what the Sim v2 fault matrix's stop-distance
formula assumes. The loader rejects a missing section, a value that is not finite,
a negative value, and a deceleration of zero. Replace each number with the
measured value when the hardware exists.

## Usage

```python
from lhr_vehicle import load_vehicle

veh = load_vehicle()
veh.wheelbase_m, veh.track_m, veh.max_steer_rad, veh.lidar_position_m
```

`sensors.lidar.range_noise_std_m` sets Gazebo's along-beam Gaussian range
noise standard deviation in metres, exposed as `veh.lidar_range_noise_std_m`.
The provisional default is 0.02 m, based on the 10/4 Mid-360 acceptance noise
scale and matching the kinematic Mid-360 simulator. Values must be finite and
non-negative; zero disables range noise. Regenerate the Gazebo model after
changing it. See [the noise model](../lhr_gazebo/README.md#range-noise) for
provenance and limits.

`load_vehicle()` finds the installed copy through the ament index, or the
source-tree copy when imported straight from the checkout. The model
generator always passes the source-tree path explicitly so an installed
copy can never be stale relative to the YAML being edited.

The build copies both files into the package's `share/` folder and builds
the loader from `vehicle/loader/`. CMake looks for the checkout's `vehicle/`
folder four levels above the package, and then in `/opt/lhr/vehicle/`, where
the [dev container](../../docker/README.md) mounts the repository. If
neither exists, the configure step stops. Build from a full lhre checkout, or set
`-DLHR_VEHICLE_DIR=<path to vehicle/>`.

Every number must be a finite int or float and `vehicle.name` a string. The
loader checks each field's type rather than passing it through `float()` or
`str()`, which take a quoted number, a boolean or a NaN, and the error names
the field.

## C++

C++ node shells ([porting guide](../../../docs/plans/cpp-port.md)) read the
same file, so a port can't bring back a hardcoded wheelbase. The shell links
the exported library and puts the numbers in its core's config struct; the
core never reads files.

```cmake
find_package(lhr_vehicle REQUIRED)   # package.xml: <depend>lhr_vehicle</depend>
lhr_add_shell(... LINK lhr_vehicle::vehicle ...)
```

```cpp
#include "lhr_vehicle/vehicle.hpp"

const lhr_vehicle::Vehicle vehicle = lhr_vehicle::load_vehicle();
config.wheelbase_m = vehicle.wheelbase_m;  // the parameter's default
```

[`include/lhr_vehicle/vehicle.hpp`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_vehicle/include/lhr_vehicle/vehicle.hpp)
takes the types from the shared
[`vehicle_loader/vehicle.hpp`](https://github.com/LonghornRacingElectric/lhre/blob/main/vehicle/loader/cpp/include/vehicle_loader/vehicle.hpp)
and adds `config_path()` and `load_vehicle()`. The types mirror the Python dataclasses field for field, with the same names and
units: `Imu`, `Brakes`, `StereoCamera` and `Vehicle`, `Vec3` as
`std::array<double, 3>`, and each Python property as a const member
function (`fx_px()`, `half_track_m()`). `config_path()` finds only the
installed copy, since a C++ node always runs from an install. A malformed
file throws `std::invalid_argument` with the Python loader's message; a file
that can't be read throws `std::runtime_error`.

**Held to the Python loader.** `test/test_cross_language.py` runs
`vehicle_dump` (built for tests only) and `load_vehicle()` on the real file
and on about 230 edited copies, and requires the same numbers bit for bit and
the same refusal message. Both parse the same decimal text, so exact
equality holds, and no vehicle number is written in a test: editing
either vehicle file needs no test change. yaml-cpp hands back text, so the C++
loader types each scalar the way PyYAML's YAML 1.1 rules do (`1e5` is a
string, `010` is 8, `yes` is true, `1:30` is 90), keeps the last of
duplicate keys, and quotes a bad schema value as Python's `repr` would. It
refuses two things Python loads, both pinned by a test: explicit tags other
than `!!str` (`!!float 1.5`), and an image wider than `INT_MAX`. YAML merge
keys (`<<`) aren't mirrored either; a file that needs them fails loudly.

The library builds with `lhr_cpp`'s warning set, spelled out in
`CMakeLists.txt` because `lhr_cpp`'s helpers make node cores and shells, not
an installed library, and with `-ffp-contract=off`, so GCC on the Orin can't
fuse a multiply-add that Python rounds twice. It uses yaml-cpp through the
`yaml-cpp` rosdep key (Ubuntu's `libyaml-cpp-dev`) rather than
`yaml_cpp_vendor`, which on Jazzy only depends on that key. Since the C++
loader, the package builds with `ament_cmake`: the Python package installs
through `ament_cmake_python` and `vehicle_viz` is the launcher in
`scripts/`, as in the other converted packages
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)).

The tests: the `test_vehicle` gtest (also under `scripts/sanitize.sh`), the
`consumer` test, which builds a package that links `lhr_vehicle::vehicle`
against the install and runs it, the pytest folder (the Python loader, the
mesh, the moving parts and their transforms, `vehicle_scene`, and the
cross-language cases), and clang-format and clang-tidy.

## Native Gazebo IMU

`sensors.imu` configures independent Gaussian white noise and constant startup
bias on all three gyro and accelerometer axes of both generated models.
[Livox identifies the Mid-360 IMU as ICM40609](https://www.livoxtech.com/mid-360/specs).
The component approximation uses
[TDK DS-000330 revision 1.2, tables 1 and 2](https://product.tdk.com/system/files/dam/doc/product/sensor/mortion-inertial/imu/data_sheet/ds-000330_icm-40609-d_v1.2.pdf).
The installed unit's chip suffix and firmware filtering are not confirmed.

| Quantity | Datasheet value | Model in SI units |
| --- | --- | --- |
| Gyro noise density | 4.5 mdps/√Hz | 0.00007853981634 rad/s/√Hz |
| Accelerometer noise density | 100 µg/√Hz | 0.000980665 m/s²/√Hz |
| Initial gyro offset tolerance | ±1 °/s | Startup bias σ = 0.00581776417331 rad/s |
| Initial accelerometer offset tolerance | ±40 mg | Startup bias σ = 0.130755333333 m/s² |

The one-sided conversion is `sample_sigma = density * sqrt(bandwidth_hz)`.
Acquisition stays at the existing 100 Hz. The assumed 50 Hz noise bandwidth
gives 0.0005553604 rad/s gyro sigma and 0.0069343487 m/s² acceleration sigma.
The ±offset scales are mapped to ±3σ as an assumed distribution, not a
manufacturer probability or a hard bound. Unit conversion uses 9.80665 m/s².
The loader rejects malformed/nonfinite/negative values, a nonpositive rate,
and bandwidth above Nyquist. Regenerate both SDFs after configuration edits.

This model does not implement sensor filtering, changing thermal bias,
scale-factor errors, cross-axis coupling or clipping. The IMU remains at
the chassis link origin. Its ideal orientation quaternion is not used by
the EKF. Wheel-slip fidelity and estimator improvements are separate work.
See [native IMU controls](../lhr_gazebo/README.md#native-imu-noise-and-bias).

## Regenerating the Gazebo model

After editing `vehicle.yml` or `autonomy.yml`:

```bash
cd ros2
python3 src/lhr_gazebo/scripts/generate_vehicle_model.py
./scripts/build.sh
```

Regenerate all four models after editing either file. Both the Gazebo dynamics
and FMU variants have a stereo and a camera-free model. Commit the changed
SDFs with the vehicle file. The dynamics models' chassis collision is the body
box cut off at the wheel centres. The CAD box reaches the ground, and a
rigid chassis that touches it would hold the car off its wheels. The cut
box still meets a 0.325 m cone. The generator's `--check` flag and the
`lhr_gazebo` tests check all four against the vehicle files and templates.

## Seeing the car

`vehicle_viz` publishes the car on `/lhr/vehicle/body`, in `base_link`. It
exists because a 3D viewer otherwise shows a grid, a line and a cloud,
with nothing to say where the car is or which way it points.

```bash
ros2 run lhr_vehicle vehicle_viz
```

By default it draws Orion's actual CAD, as a `MESH_RESOURCE` marker
pointing at [`meshes/orion.stl`](meshes/README.md). The mesh is in metres
and its origin is the front axle, so the marker's whole transform is a
translation of one wheelbase along x, read from this file rather than
hardcoded.

In Foxglove, set **3D panel → Scene → Mesh up-axis → Z-up** (already
set in the committed master layout). STL has no up-axis metadata;
loading this Z-up CAD as Y-up rolls the car onto its side. Existing
layouts need that setting changed or the updated layout imported.

```bash
ros2 run lhr_vehicle vehicle_viz --ros-args -p use_mesh:=false
```

`use_mesh:=false` falls back to the older primitives, a chassis box and
four cylinders. That fallback is kept deliberately: a mesh marker names an
asset the viewer has to **fetch**, which works against a live
`foxglove_bridge` but not when replaying a bag, because a bag has no asset
server. If a recorded run has to open as a visible car, record it with
`use_mesh:=false`. On the FMU plant, `vehicle_scene` draws a moving car
whose meshes travel inside the recording instead
([moving parts](#moving-parts-in-foxglove)).

Serving the mesh needs no bridge configuration. `foxglove_bridge`'s
`asset_uri_allowlist` already defaults to a pattern that allows
`package://<pkg>/<path>/<name>.stl`.

The demo launch starts the node, and `mvs_demo.launch.py` records the
topic. The markers are latched and published once rather than on a timer:
the car's shape does not change, and a marker array per tick would bloat
every bag for no information.

The primitives are still worth understanding, because `use_mesh:=false`
draws them and their two halves differ in provenance. The wheels and axles
are real: wheelbase, track and wheel radius all come from BobDyn (see
[Provenance](#provenance)). The chassis box is the CAD
[body box](#body-box), so it shows the space the car takes, main hoop
included, not its shape. The mesh shows the shape, and
[`meshes/README.md`](meshes/README.md) records where it came from and the
one body in it that is reconstructed rather than extracted.

## Moving parts in Foxglove

`vehicle_scene` draws Orion as 37 CAD parts (body, four uprights and
wheels, and per corner two A-arms, a pushrod, a rocker, a damper in two
halves and a tie rod or toe link) and moves them from the FMU plant's
joints: the body rolls, pitches and heaves, the suspension follows the
springs, the front wheels steer and every wheel spins, all at true scale.
A seated driver is a 38th part, off by default. The Gazebo launch and
`mvs_demo` start it on every FMU run (`plant:=fmu`), with Foxglove or
without, and leave out `vehicle_viz`. The gate and fault runners never open
a viewer, but their bags still replay the car.

```bash
ros2 run lhr_vehicle vehicle_scene
ros2 launch lhr_gazebo gazebo_demo.launch.py plant:=fmu foxglove:=true show_driver:=true
```

It runs without `use_sim_time`, on purpose. It reads no clock: its TF
carries each joint state's own stamp, and the scene's stamp is zero. On sim
time rclpy processes every `/clock` tick, about 600 a second in a slowed FMU
run, and that cost the node half a core on hil.

| Topic | Direction | Type | What |
| --- | --- | --- | --- |
| `/lhr/vehicle/joint_states` | in | `sensor_msgs/JointState` | The plant's joints ([table](../lhr_sim_fmu/README.md#body-and-wheel-motion)) |
| `/lhr/vehicle/scene` | out | `foxglove_msgs/SceneUpdate` | Latched once: one frame-locked entity per part, its GLB inside the message |
| `/tf` | out | `tf2_msgs/TFMessage` | One `orion_*` frame per part, stamped with the joint state |

| Parameter | Default | What |
| --- | --- | --- |
| `show_driver` | `false` | Add the seated driver to the scene and its frame to `/tf`. Off because whether the car runs with someone in the seat is open ([#449](https://github.com/LonghornRacingElectric/lhre/issues/449)). Read once at startup, since the scene is sent once. Both launches expose it as `show_driver` |

A joint state that lacks a joint moves the rest; one with a value that is
not finite is dropped and logged. One with no `travel_*` joints, from an
FMU without spring lengths, still draws a consistent car: the suspension
then takes up the body's roll, pitch and heave so the wheel centres stay at
their design height, as if the tyres were rigid, and the node warns once.

**Recording it.** Record all three topics: `/tf` carries the part frames.
The scene is sent once, so a recorder has to ask for it as transient
local. `ros2 bag record` infers each topic's QoS from its publishers and
asks for transient local only if every one of them offers it. With
`vehicle_scene` alone that works whichever starts first. One volatile
publisher on the topic makes it ask for volatile, though, and a recorder
that starts after the one publish then gets nothing. On hil on 12/7, every
start order recorded the scene with `vehicle_scene` alone; with a second,
volatile publisher and the recorder last, the bag had no scene without the
override and one with it. `config/record_qos.yaml` pins the scene to
reliable, transient local, depth 1. The gate and fault runners and
`mvs_demo` pass it with `--qos-profile-overrides-path`, and
`record_qos_path()` finds it the way `config_path()` finds `autonomy.yml`.
`test_vehicle_scene.py` checks it against the publisher, and that a
recorder subscribed before the node starts still gets the scene once.

**Why a scene with the meshes in it, and not a URDF.** A replay has to
show the moving car from the MCAP alone: no stack, no checkout and no asset
server. A URDF on `/robot_description` with joint states would get the
joints right, but its meshes are `package://` or URL references that the
viewer has to fetch, which is the same problem `use_mesh:=false` exists
for. The `SceneUpdate` carries the meshes' bytes, 3.37 MB once per
recording (3.54 MB with the driver), and the parts move by plain TF, which
every viewer and `tf2` understand. A URDF could not close the suspension's
loops anyway: the rocker, pushrod and arm form a four-bar that joint states
alone do not solve. The cost is that the scene is Foxglove-only: RViz does
not read `foxglove_msgs`, and the kinematic and BobSim plants, which
publish no joints, keep `vehicle_viz`. The plant's joints are on their own
topic rather than its TF because the FMU node's `/tf` becomes `/tf_truth`
in EKF mode, which recordings drop.

**Frames.** Every part frame sits, at rest, at the part's origin with
`base_link`'s axes, so each mesh needs only a translation into its frame:

| Frame | Parent | Origin | Moves by |
| --- | --- | --- | --- |
| `orion_body` | `base_link` | Rear-axle reference point: rear axle centre at wheel-centre height | Roll and pitch about its origin, then heave up |
| `orion_upper_arm_<corner>`, `orion_lower_arm_<corner>` | `orion_body` | Fore inboard joint | Turns about the line through its two inboard joints |
| `orion_rocker_<corner>` | `orion_body` | A point on its bore axis | Turns about the bore axis |
| `orion_pushrod_<corner>` | `orion_body` | Arm end | Two-point link between its arm and its rocker |
| `orion_tie_rod_fl`, `fr`, `orion_toe_link_rl`, `rr` | `orion_body` | Inboard rod end | Two-point link; at the front the inboard end slides across with the rack |
| `orion_damper_<corner>` | `orion_body` | Chassis eye | Turns about the chassis eye to aim at the rocker eye |
| `orion_damper_shaft_<corner>` | `orion_body` | Rocker eye | Rides the rocker eye along the same axis, so the damper telescopes |
| `orion_upright_<corner>` | `base_link` | Wheel centre | The body's pose, then the linkage's: on its ball joints, turned about them by steer or the toe link |
| `orion_wheel_<corner>` | `orion_upright_<corner>` | Wheel centre | Spin about the wheel's own axle, which keeps the CAD's 1 degree of static camber |
| `orion_driver` | `orion_body` | Rear-axle reference point | Rigid with the body; only with `show_driver` |

Each corner is solved in the body's frame from its spring inwards, as the
FMU's own linkage does. The damper is the CAD length less the plant's
spring travel, which sets the rocker's angle; the rocker sets the
pushrod's far end, and the pushrod's length sets the arm it rides on (the
lower arm at the front, the upper at the rear, where it is a pullrod). The
upright keeps its ball joints' spacing, which sets the other arm. At the
front the upright then turns about its ball joints until the wheel points
at the FMU's steer angle, which is the wheel's heading relative to the
body, and the rack slides to keep the tie rod's length; at the rear the toe
link's length sets that turn. Every step is closed form except the heading,
a few Newton steps. A sample takes about 0.25 ms in Python.

Body roll and pitch are the FMU wrapper's own definitions, which turn the
body about the same point, so the drawn body sits where the FMU's does.
The uprights hang off `base_link` because the wheels are unsprung, but
their pose now includes the body's and the suspension's, so a wheel moves
against the road only by what the springs do not take up, which is the
tyre's deflection: a few millimetres. Heave and travel are both measured
from the car at rest, so the drawn car at rest is the CAD's design pose.

The FMU's car (`vehicle/vehicle.yml`) has these exact joints, so the
linkage driven by the FMU's spring lengths should put each wheel where the
FMU's hub is. On hil on 12/7, the #458 FMU ran through acceleration, a
steady turn, a slalom and braking, with spring travel from -15 to +20 mm.
Compared every 20 ms with the hub frames inside the FMU, after one constant
offset common to all four corners (the two models' frame origins), the
drawn wheel centres stayed within 0.03 mm at the front and 0.94 mm at the
rear, and the uprights' rotation within 0.007 and 0.09 degrees. So the
plant needs no hub-pose outputs for this. The 12/8 rebuild on BobSim
`eed0aba` and BobLib `f3d2ccb` (#418) gave the same numbers.

[`articulation.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_vehicle/lhr_vehicle/articulation.py)
holds all of this as plain Python, so `test/test_articulation.py` checks
each physical fact without ROS, through the published frames as the viewer
composes them: a wheel spins about its own centre and rolls forward for a
positive angle, a steered wheel points at the FMU's heading and its ball
joints stay put, 1.85 degrees of roll draws as 1.85 degrees, and the rest
pose is the CAD unmoved. Across travel, steer and body motion, both arms'
outboard ends stay on the upright's ball joints, every pivot stays on the
chassis, the pushrod, tie rod and toe link keep their length with both ends
on what they join, the damper telescopes by exactly the spring travel, and
bump lifts the wheel. `test_parts.py` checks the linkage against
`vehicle/vehicle.yml`.

In Foxglove, the 3D panel needs **Mesh up-axis → Z-up**, as for
`orion.stl`; the master layout sets it, shows `/lhr/vehicle/scene` and
hides every part frame's axes.

## Stereo camera

The car uses one ZED 2i with the 2.1 mm wide lens. `sensors.stereo_camera`
contains its 0.12 m baseline, rig-center pose in `base_link`, and simulated
image size/rate/FOV. `load_vehicle().stereo_camera` exposes these values and
pixel intrinsics to the model generator and camera transforms. Invalid or
missing camera configuration fails explicitly; rebuild installed packages
after updating the YAML.

The Orion demo rig sits above the main hoop at (0.625, 0, 1.150) m in
`base_link`, 5° nose down. The housing top is 52 mm above the hoop, making
this mount non-compliant with DT.2.3.a. Select a mount inside the primary
structure for the 2028 competition car. A seated driver's helmet may block
the near track. [Camera mount study](../../../testing/2026-11-08-camera-mount-study/README.md).

Images use an ideal rectified pinhole with
zero distortion and square pixels, rather than a physical camera calibration.
At 1280x720, the 110-degree horizontal FOV implies about 77.6 degrees vertical;
manufacturer FOV values do not supply exact rectified intrinsics. Measure the
mount and obtain device calibration before matching the physical unit.
See the [stereo design](../../../docs/plans/zed2i-stereo.md) for scope.
