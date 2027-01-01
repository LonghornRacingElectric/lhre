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

The two files are separate because `vehicle/bundle.yml` hashes the bytes of
`vehicle.yml`. An autonomy edit in that file would change the bundle id. The
loader reads both files and gives one `Vehicle`, so a consumer does not see
the split.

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
- `lhr_lidar_cone_detector` uses the body dimensions for the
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
  from it, and `lhr_state_estimation` its wheel radius.
- `lhr_sim_fmu` refuses to start when BobSim's wheelbase, track or wheel
  radius disagrees with it, and records its hash in the plant provenance. It
  brakes at its `brakes` numbers (see [Brakes](#brakes)).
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

C++ node shells ([C++ node guide](../../../docs/plans/cpp-port.md)) read the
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
through `ament_cmake_python`, as in the other C++ packages
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)).

The tests: the `test_vehicle` gtest (also under `scripts/sanitize.sh`), the
`consumer` test, which builds a package that links `lhr_vehicle::vehicle`
against the install and runs it, the pytest folder (the Python loader, the
mesh, the moving parts and their transforms, and the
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

## DDS profile

`config/fastdds_profile.xml` sets how the nodes on one computer exchange messages through
shared memory. `install/setup.bash` sets `FASTRTPS_DEFAULT_PROFILES_FILE` to it, with the hook
in `env-hooks/`. So each program that starts from a shell of the workspace uses it: the launch
files, the scripts, the gate, `ros2 bag record` and `foxglove_bridge`. To use another profile,
set the variable before you source the workspace.

The profile is here because the nodes and the tools on the computer must use the same one, and
each package that starts a stack depends on this package.

| Setting | Default | Profile | Reason |
| --- | --- | --- | --- |
| `segment_size` | 0.5 MB | 32 MB | One camera image is 2.76 MB. Images push out the other messages of the same process |
| `port_queue_capacity` | 512 | 8192 | An image is 43 fragments, so 12 images fill the default queue |
| `healthy_check_timeout_ms` | 1000 ms | 150 ms | A new subscriber can stop a node for 1/3 of this time |

Measured on the Orin on 2026-12-24, with recorded drives and all nodes in C++:

| Test | Default | Profile |
| --- | --- | --- |
| Failed safety checks in 300 s with 250 new subscribers | 52 to 69 | 0 |
| Callbacks above 100 ms in the same test | 97 to 175 | 0 |
| Lost images without other load | 16% | 0 of 8752 |
| Oldest image in the simulator (limit 500 ms) | 623 ms | 25 ms |
| Oldest wheel speed with 24 busy loops (limit 250 ms) | 220 ms | 67 ms |

A longer test on the same day used the installed file. It was 2 h of driving with cameras, with
249 starts of `ros2 bag record` and 56 of `foxglove_bridge` with one client. No safety check failed,
no running reader counted as dead, and `safety_node` got all 71 674 scans. The longest callback
was 64 ms.

What to know:

- **The process that joins decides.** Fast DDS keeps the check time in the port of the process
  that reads. In one test drive, the recorders and bridges started from a shell without the
  profile. The 17th start blocked three nodes for 202 ms to 290 ms and ended the drive with
  `ODOM_STALE`.
- **All domains share the ports from 7000.** Each process also reads the first free port from
  7000. If a process without the profile ended a moment ago, on any domain, the next process can
  take its port with the default queue and check time. So also give the profile to the programs
  that run in another domain on the same computer.
- **Each process uses 34 MB of `/dev/shm`**, and this is real memory. The car stack with cameras
  has 12 processes, so it uses 0.4 GB. Docker gives a container only 64 MB. Start it with
  `--shm-size 2g`. With too little, Fast DDS prints `Failed to create segment` and uses its
  defaults or UDP, which loses images.
- **A stopped reader counts as dead sooner.** When a process joins while a reader does not run for
  more than 150 ms, Fast DDS deletes the port of the reader, and the reader makes a new one. The
  messages of the stop are lost. In a test with 26 stops of 300 ms while processes joined, this
  occurred 1 time and lost 33 messages at 100 Hz. It did not occur with the default (1000 ms).
- **Without the [port lock library](#dds-port-locks), a node that did not run for 1 s or more can
  stay deaf.** It runs and it publishes, but it gets no message until it starts again. `SIGSTOP`
  for a time gave this result:

  | Stop | Deaf with 150 ms (this profile) | Deaf with 1000 ms (default) |
  | --- | --- | --- |
  | 0.2 s to 0.5 s | 0 of 2640 | 0 of 2640 |
  | 1 s | 31 of 1695 | 0 of 1915 |
  | 2 s | 0 of 600 | 5 of 564 |
  | 3 s | 40 of 300 | 23 of 300 |

  The profile keeps 150 ms, because a blocked publisher also stops the car. With 1000 ms, a new
  subscriber blocked the nodes that publish to it for 333 ms. A reader that stopped for 1 s
  blocked them for about 1.0 s in 2 of 300 stops, and in 0 of 300 with 150 ms.
  A deaf node is safe: each node of the stack stops the car when its inputs are old. But a mission
  reset does not repair it. After a node did not run for 1 s, stop the car stack and start all of
  it again. In 5 of 15 cases, a node that started alone was deaf again.
- **A killed process leaves its files**, now 34 MB for each process.
  [`shm_clean`](../lhr_jetson/README.md#after-a-crash) deletes them, and the car stack runs it at
  each start. `fastdds shm clean` is not safe while a node starts.

`test/test_fastdds_profile.py` checks that a shell, a launched process and the start scripts get
the profile, and that a profile of the user wins. It also starts a node and reads the size of its
segment, the size of its ports, the wake time of its readers and its UDP sockets. It does not check
the port that all domains share. It does this with
`LOCALHOST` too, because `rmw_fastrtps` then adds its own transports to those of the profile.

## DDS port locks

`liblhr_dds_port_lock.so` repairs three faults of Fast DDS 2.14. No release has a fix
([#715](https://github.com/LonghornRacingElectric/lhre/issues/715)). In all of them, a process that
crashes blocks the processes that send to it:

| The process | Without the library, a process that sends to it | Fault |
| --- | --- | --- |
| Ends or crashes | Stops in `publish()` for 2 s, at the same moment as the others, and again and again for up to 20 s | [6569](https://github.com/eProsima/Fast-DDS/issues/6569) |
| Crashes while it reads a message | **Can stop in `publish()` and never continue** | [6485](https://github.com/eProsima/Fast-DDS/issues/6485) |
| Crashes while it has a lock of its port | Stops in `publish()` for 1 s to 3 s | [6727](https://github.com/eProsima/Fast-DDS/issues/6727) |

So a viewer that crashes can stop the heartbeat of `safety_node`, which stops the car. The first
fault also makes a node deaf that did not run for 1 s or more.

Each process has a port in shared memory, and the others write their messages there. The library
changes the locks of that port:

- **The lock with a name.** Fast DDS deletes the name together with the port. A process that waits
  for the lock at that moment keeps the old lock, and the next process makes a new one. Then two
  processes change the port at the same time. The library keeps the name. It deletes the name only
  after a wait of 2 s, because then the owner of the lock died.
- **The locks in the memory of the port.** Fast DDS makes normal locks. When the owner dies, the
  others wait for them for 1 s. To clean the port of a dead process, Fast DDS also takes one of
  them two times, and then it waits for itself without an end. The library makes them robust and
  recursive (`PTHREAD_MUTEX_ROBUST`, `PTHREAD_MUTEX_RECURSIVE`). A lock of a dead owner then fails
  at once, and Fast DDS makes a new port. A thread can take the same lock two times.

`car_base.launch.py`, `gazebo_demo.launch.py` and `mvs_demo.launch.py` put the library in
`LD_PRELOAD` with `lhr_vehicle.dds.keep_port_locks()`. In a new launch file that starts a stack, do
this before the first process:

```python
from lhr_vehicle.dds import keep_port_locks

LaunchDescription([keep_port_locks(), ...])
```

Measured on 2026-12-28 with nine processes that send to one process. "Only the name" is the library
without the change to the locks in the memory of the port:

| Test | Without the library | Only the name | With the library |
| --- | --- | --- | --- |
| `SIGKILL` of the process that receives: kills that blocked the others | 44 of 140 | 1 of 280, and that sender never continued | 0 of 280 |
| The same kills on the Orin, with eight tests at the same time | 54 of 200 | 11 of 200 | 0 of 200 |
| Longest time that a sender was blocked in the 20 s after a kill, on the Orin | 10.4 s | 3.0 s | 0.0 s |
| `SIGSTOP` of 3 s: process stayed deaf | 27 of 200 | 0 of 200 | 0 of 196 |
| `SIGSTOP` of 1 s: process stayed deaf | 11 of 200 | 0 of 200 | 0 of 196 |

What to know:

- **A process that is paused, but not dead, can block the others for 2 s.** This occurs when it has
  a lock of its port at that moment: in 3 of 392 pauses. The library cannot take the lock of
  a process that still runs.
- **One wait of 2 s can stay after a crash.** The lock with a name is not robust. If a process dies
  while it opens or closes a port, the next process that opens the port waits for 2 s one time.
- **The [DDS profile](#dds-profile) makes the first fault more frequent.** With the default settings
  of Fast DDS, 3 of 140 kills blocked the others. The profile is still better, because of the other
  results in its table.
- **A process that did not start from the launch file does not have the library**, for example
  `ros2 bag record` in another shell. With one such sender in the test, 1 of 140 kills blocked the
  others.
- **Each port leaves a lock file of 32 bytes in `/dev/shm`** until a reboot. The next process with
  that port uses it again.
- **Delete the library when Fast DDS has a fix for all three.** `test_fast_dds_still_has_the_fault`
  and `test_fast_dds_still_waits_for_a_dead_reader` in `test/test_dds_port_lock.py` then fail.

`test/test_dds_port_lock.py` starts real nodes. It checks that the locks of the ports stay, that a
node starts when the owner of its locks died, and that the library changes no other lock. It also
kills a reader during a message, and a reader that has a lock, and measures `publish()` of the
sender. `test/lock_hook.cpp` puts the two processes in that order, because it is rare without help.
The tests of the launch files check that the first process already has the library.

## Viewers

The nodes that draw the car are in
[`lhr_vehicle_viz`](../lhr_vehicle_viz/README.md), because they need `rclpy`
and this package runs on the car. This package keeps what they read: the
[meshes](meshes/README.md), `articulation.py`, which turns the plant's joints
into part poses, and `config/record_qos.yaml`.

## Stereo camera

The car uses one ZED 2i with the 2.1 mm wide lens. `sensors.stereo_camera`
contains its 0.12 m baseline, rig-center pose in `base_link`, and simulated
image size/rate/FOV. `load_vehicle().stereo_camera` exposes these values and
pixel intrinsics to the model generator and camera transforms. Invalid or
missing camera configuration fails explicitly; rebuild installed packages
after updating the YAML.

The Orion demo rig sits above the main hoop at (0.625, 0, 1.150) m in
`base_link`, 5° nose down. The housing top is 52 mm above the hoop, making
this mount non-compliant with DT.2.4.2.a. Select a mount inside the primary
structure for the 2028 competition car. A seated driver's helmet may block
the near track. [Camera mount study](../../../testing/2026-11-08-camera-mount-study/README.md).

Images use an ideal rectified pinhole with
zero distortion and square pixels, rather than a physical camera calibration.
At 1280x720, the 110-degree horizontal FOV implies about 77.6 degrees vertical;
manufacturer FOV values do not supply exact rectified intrinsics. Measure the
mount and obtain device calibration before matching the physical unit.
See the [stereo design](../../../docs/plans/zed2i-stereo.md) for scope.
