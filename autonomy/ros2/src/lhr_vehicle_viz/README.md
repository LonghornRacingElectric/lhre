# lhr_vehicle_viz

Two Python viewer nodes that draw Orion in Foxglove, for the sims and for
bags. `vehicle_viz` draws the still car, and `vehicle_scene` moves its CAD
parts with the FMU plant.

They have a package of their own because the nodes that run on the car link
[`lhr_vehicle`](../lhr_vehicle/README.md), and nothing on the car may need
`rclpy`. The numbers, the meshes and the linkage math stay in `lhr_vehicle`,
because the car and the sims read them too.

## Seeing the car

`vehicle_viz` publishes the car on `/lhr/vehicle/body`, in `base_link`. It
exists because a 3D viewer otherwise shows a grid, a line and a cloud,
with nothing to say where the car is or which way it points.

```bash
ros2 run lhr_vehicle_viz vehicle_viz
```

By default it draws Orion's actual CAD, as a `MESH_RESOURCE` marker
pointing at [`meshes/orion.stl`](../lhr_vehicle/meshes/README.md). The mesh is in metres
and its origin is the front axle, so the marker's whole transform is a
translation of one wheelbase along x, read from the vehicle files rather
than hardcoded.

In Foxglove, set **3D panel → Scene → Mesh up-axis → Z-up** (already
set in the committed master layout). STL has no up-axis metadata;
loading this Z-up CAD as Y-up rolls the car onto its side. Existing
layouts need that setting changed or the updated layout imported.

```bash
ros2 run lhr_vehicle_viz vehicle_viz --ros-args -p use_mesh:=false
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
[Provenance](../lhr_vehicle/README.md#provenance)). The chassis box is the CAD
[body box](../lhr_vehicle/README.md#body-box), so it shows the space the car takes, main hoop
included, not its shape. The mesh shows the shape, and
[`meshes/README.md`](../lhr_vehicle/meshes/README.md) records where it came from and the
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
ros2 run lhr_vehicle_viz vehicle_scene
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
override and one with it. `lhr_vehicle`'s `config/record_qos.yaml` pins the scene to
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
holds all of this as plain Python, so `lhr_vehicle`'s `test_articulation.py` checks
each physical fact without ROS, through the published frames as the viewer
composes them: a wheel spins about its own centre and rolls forward for a
positive angle, a steered wheel points at the FMU's heading and its ball
joints stay put, 1.85 degrees of roll draws as 1.85 degrees, and the rest
pose is the CAD unmoved. Across travel, steer and body motion, both arms'
outboard ends stay on the upright's ball joints, every pivot stays on the
chassis, the pushrod, tie rod and toe link keep their length with both ends
on what they join, the damper telescopes by exactly the spring travel, and
bump lifts the wheel. `test_parts.py` there checks the linkage against
`vehicle/vehicle.yml`.

In Foxglove, the 3D panel needs **Mesh up-axis → Z-up**, as for
`orion.stl`; the master layout sets it, shows `/lhr/vehicle/scene` and
hides every part frame's axes.
