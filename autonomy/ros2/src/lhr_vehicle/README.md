# lhr_vehicle

One file, `config/vehicle.yaml`, holds Orion's physical parameters
(wheelbase, track, wheel radius, masses, steering limits, the LiDAR mount)
and every consumer reads it from there:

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
  disagrees with it, and records its hash in the plant provenance.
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
0.7 rad), and none of the numbers had a stated origin.

## Frame

`base_link` is the rear-axle center at ground level, x forward, y left,
z up. Sensor positions are given in that frame.

The LiDAR mount (`sensors.lidar.position_m` and `rpy_rad`) is the 11/8
study's design: just inside the main hoop, upside down (roll π), 7° nose down
([mount study](../../../testing/2026-11-08-lidar-mount-study/README.md)). It is
`ASSUMED` until the bracket is built and measured. The old mount at
(1.8, 0, 0.55) sat inside the nose.

## Fingerprinting the file

`vehicle_sha256()` hashes the file's bytes. Anything derived from these
numbers stamps it, so a stored result says which car description produced
it. A commit id does not cover that, because the file is often edited
without being committed.

```python
from lhr_vehicle import vehicle_sha256

vehicle_sha256()   # 'd364f17c...', 64 hex characters
```

Same formula as `simulation/tools/provenance.py`, so a sim run and a
BobDyn study are comparable on that one field. `lhr_metrics` writes it on
every row.

## Provenance

Each value carries a tag in the YAML: `BobSim` for numbers derived from
VMOD's [BobDyn/BobSim](https://github.com/BobDyn/BobSim) `vehicle.yml` for
Orion, `CAD` for numbers measured on the team's CAD of Orion (see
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
at half the wheelbase, because the Gazebo chassis mass and the IMU sit
there. Use `body_front_x_m` and `body_rear_x_m` (Python and C++) for the
ends of the box. These read the box:

- the LiDAR detector's own-car crop, whose front is the nose plus 0.25 m;
- the course footprint in `lhr_metrics`, which scores cone hits and
  excursions;
- the staging distance of the acceleration and skidpad worlds and the
  skidpad planner, which measure to the foremost point;
- the Gazebo dynamics model's collision box (above the wheel centres only,
  see [Regenerating the Gazebo model](#regenerating-the-gazebo-model));
- the `vehicle_viz` chassis box.

`mass.chassis_inertia_kg_m2` holds BobSim's sprung-mass inertia about its
CG, principal moments only. The Gazebo model used to take the inertia of a
solid box of the collision size. With the CAD box that would be 2.5 times
BobSim's yaw inertia, so the model now takes BobSim's numbers.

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
mirrors the Python dataclasses field for field, with the same names and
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
`vehicle.yaml` needs no test change. yaml-cpp hands back text, so the C++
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
mesh and the cross-language cases), and clang-format and clang-tidy.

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

After editing `vehicle.yaml`:

```bash
cd ros2
python3 src/lhr_gazebo/scripts/generate_vehicle_model.py
./scripts/build.sh
```

Regenerate all four models after editing the YAML. Both the Gazebo dynamics
and FMU variants have a stereo and a camera-free model. Commit the changed
SDFs alongside the YAML. The dynamics models' chassis collision is the body
box cut off at the wheel centres. The CAD box reaches the ground, and a
rigid chassis that touches it would hold the car off its wheels. The cut
box still meets a 0.325 m cone. The generator's `--check` flag and the
`lhr_gazebo` tests check all four against the source YAML and templates.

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
set in the committed `lhr_sim` layout). STL has no up-axis metadata;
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
`use_mesh:=false`.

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
