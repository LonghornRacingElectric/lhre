# lhr_gazebo

Gazebo Harmonic vehicle physics, sensor bridging, and demo launch. Run
`ros2 launch lhr_gazebo gazebo_demo.launch.py` in a supported ROS environment.
`perception:=sim` uses simplified cone detections; `perception:=lidar` uses
[lhr_perception](../lhr_perception/README.md) and boundary planning.
Both perception modes select open-path control: the track builder publishes
a forward prefix, so lookahead and curvature must not connect its ends.
See [the workspace reference](../../README.md) for launch arguments and
vehicle physics.

## FMU motion

`plant:=gazebo` remains the launch default; the gate stack selects
`plant:=fmu`. `plant:=fmu` runs the full BobLib plant
with either perception mode and either estimator. Build the artifact as described
in [lhr_sim_fmu](../lhr_sim_fmu/README.md), then run:

```bash
ros2 launch lhr_gazebo gazebo_demo.launch.py plant:=fmu \
  track_style:=autocross seed:=1 perception:=lidar estimator:=ekf \
  gui:=false
```

The FMU advances in 20 ms accepted steps up to Gazebo's `/clock`; pauses do
not integrate and a backward clock jump requires restarting the run. Its
odometry and TF own truth. With EKF selected they go to `odom_truth` and
`tf_truth`; the estimate still owns the driving topics. The spawn is read
from the saved world's vehicle include, which must be world-relative and
level (z, roll and pitch zero): the FMU starts on flat ground and takes only
x, y and yaw. The rig leaves z = 0 once the body moves, below.

### The sensor rig

Gazebo's car in FMU mode is a sensor rig: the generated `model_fmu.sdf` or
`model_fmu_stereo.sdf`, selected through a temporary resource overlay. These
share the normal model's template, YAML geometry and sensor mounts, and have
fixed joints and no collisions, IMU, drive controllers or Gazebo odometry.
Cone contacts remain geometric metrics, not modeled impact forces.

The rig rides the sprung body
([#460](https://github.com/LonghornRacingElectric/lhre/issues/460)).
`sim_fmu` publishes `/lhr/sim/body_pose` at every accepted step: the planar
truth pose carried by the body's roll, pitch and heave, the same values
Foxglove draws from `/lhr/vehicle/joint_states`
([body pose](../lhr_sim_fmu/README.md#body-pose-for-the-sensors)).
`fmu_pose` sends that pose through `set_pose`, so the cameras and Gazebo's
LiDAR roll, pitch and heave with the body, and the Mid-360 caster casts from
it too. The mounts in `autonomy.yml` are given in `base_link` at design ride
height, which makes them the mounts in the body frame as well. The sensors'
TF stays at those design mounts: as on the car, nothing tells the detector
or fusion how the body has moved, so ground removal and projection see the
tilt. Odometry, `base_link` and the estimator stay planar. The pose topic is
never routed through a fault.

The detector does not correct for that tilt yet. Its height band is fixed in
`base_link`, so 1 degree of roll lifts flat ground more than 8.6 m to the
side above the band's 0.15 m floor. In the 12/8 gate, one autocross run
(`autocross_s5_r1`) had a step to 1.0 degree of roll and later 0.75 degrees
of nose-up pitch in the FMU's body states. The states stayed at the new values
at standstill, so they may be solver jumps. The detector then mapped about
990 false cones 10 to 12 m from the nearest real cone, and the lap still
passed. Every other run stayed within 0.3 degrees.

An artifact built before
[#458](https://github.com/LonghornRacingElectric/lhre/pull/458) has roll but
no pitch or heave, and the rig then stays planar, as it was before. The
plant logs that once. `fmu_body_motion:=false` keeps the rig planar on any
artifact, for comparisons, and both perception branches forward it to
`sim_fmu` as a bool.

The rig carries Orion's CAD parts from `lhr_vehicle/meshes/parts`
([#459](https://github.com/LonghornRacingElectric/lhre/pull/459)) as
visuals on its chassis link: the body, the suspension links, the uprights
and the wheels at rest, without the driver, whose seat is still open
([#449](https://github.com/LonghornRacingElectric/lhre/issues/449)). The
overlay links that directory in as `fsae_vehicle/orion`, so the generated
models name `model://fsae_vehicle/orion/<part>.glb`. The left ZED image now
shows the nose, the front hoop, the front wing and both front wheels, and
Gazebo's GPU LiDAR (`lidar_source:=gazebo`) hits the body too. Nothing on
the rig articulates: the wheels neither steer nor spin, the links do not
follow travel, and the wheels ride with the body instead of staying on the
ground. Gazebo moves a static model as one piece, and articulating the parts
would cost a pose request per part on every FMU step. At 1.5 degrees of
braking pitch the front wheels drop about 4 cm. The parts keep their GLB
colours, so the body is burnt orange. Regenerate the models whenever the
parts change ([generated model](#generated-model)).

`fmu_lockstep:=true` starts Gazebo paused. The coordinator advances a small
batch of physics steps, waits for the corresponding accepted FMU state, sends
its pose through `set_pose`, and waits for the response before allowing the
next batch. It keeps at most one pose request and one world-control request
in flight. A slow solver increases wall time while simulation time waits.
The first two physics ticks bootstrap the FMU after its provenance and the
world's initial clock are available. Startup has a separate wall-time budget,
so a ready ROS service bridge alone cannot trigger stepping before Gazebo starts.
A missing state, lost/rejected request or exited FMU component
shuts down the launch. Manually playing or resetting the world is unsupported
in this mode; use the launch to restart a run.

`fmu_lockstep:=false` retains the asynchronous comparison mode: Gazebo runs
freely and the follower sends the newest available pose. It can render stale
states under load. The [FMU timing report](../lhr_sim_fmu/README.md#gazebo-timing-report)
records the selected mode and measures both cases.

FMU launches choose a unique Gazebo transport partition unless `GZ_PARTITION`
is already set. The launch logs that value and FMU provenance records it. This
keeps a different Gazebo session from serving this run’s clock or pose calls.
Set the same environment value when using native `gz` inspection tools; ROS
tools still use their ROS domain.

| Argument | Default | Meaning |
| --- | --- | --- |
| `fmu_lockstep` | true | Pause Gazebo between coordinated plant intervals |
| `fmu_step_sec` | 0.02 | FMU interval; an integer number of world physics steps, below 0.1 s |
| `fmu_path` | empty | Artifact and adjacent manifest; see the FMU package |
| `fmu_pedal_gain` | 0.1 | Proportional speed-to-pedal gain, recorded only for FMU runs |
| `fmu_command_timeout_sec` | 0.5 | Simulation seconds before braking on expired commands |
| `fmu_ebs_heartbeat_timeout_s` | 0.25 | Simulation seconds of `/lhr/safety/heartbeat` silence, once armed, that fire the spring brake |
| `fmu_pose_timeout_sec` | 5.0 | Wall seconds allowed for a pose response or steady-state world-control response |
| `fmu_startup_timeout_sec` | 60.0 | Total wall seconds for readiness and the first applied pose |
| `fmu_step_timeout_sec` | 30.0 | Wall seconds allowed for a coordinated FMU state after startup |
| `fmu_body_motion` | true | Move the rig and the Mid-360 caster with the body's roll, pitch and heave. False keeps them planar |
| `fmu_stuck_tilt_deg` | 0.25 | Degrees of roll or pitch that count as a [stuck tilt](../lhr_sim_fmu/README.md#stuck-tilt) when held with the car stopped |
| `fmu_stuck_tilt_speed_mps` | 0.1 | Speed in m/s below which the stuck-tilt watch counts the car as stopped |
| `fmu_stuck_tilt_hold_s` | 2.0 | Seconds of FMU time a tilt at standstill lasts before it is a stuck tilt |

The internal `world_name` and `physics_step_sec` pose-node parameters come
from the selected world, and `truth_topic` is always `/lhr/sim/body_pose`. The internal
`lidar_topic` follows the bridge's rendered-cloud remapping: `/lhr/lidar/gazebo_points`
with Mid-360, `/lhr/lidar/points` otherwise. All timeouts must be finite and positive. The
plant update rate is the inverse of `fmu_step_sec`. `external_clock` and
`publish_clock` are fixed by plant mode, so they are not user launch flags.
The gate and fault runners select `plant:=fmu` for every gated run through
the gate stack, `stack.args`; their
[gate README](../../../testing/tools/gate/README.md#what-a-gated-run-needs)
lists what such a run needs and gives the Gazebo-plant diagnostic, since
`EXTRA="plant:=gazebo"` alone does not override the stack. `steer_freeze` routes to the FMU command input, while safety
continues to compare feedback with the unmodified controller command.
`adapter_cmd_timeout_s` applies only to the Gazebo plant. The FMU instead
uses `fmu_command_timeout_sec` and proportional braking, so command-loss
stopping distances are plant-specific.

Braking is plant-specific too. The FMU plant caps service braking at regen
and fires the spring-brake EBS when the safety loop would open: on
`safety_node`'s latch, on `EMERGENCY`, or on a lost heartbeat
([brakes](../lhr_sim_fmu/README.md#brakes),
[#199](https://github.com/LonghornRacingElectric/lhre/issues/199)). The Gazebo plant has
neither. `joint_cmd_adapter` brings its wheels down no faster than the
spring brake's `ebs_decel_mps2` (6 m/s² in `autonomy.yml`) whatever stopped
the car, so its stops, including the service stop after the finish, stay
optimistic. It also stands in for the loop's heartbeat watchdog, but not
for the latch or `EMERGENCY` (see [Heartbeat stop](#heartbeat-stop)). Use
`plant:=fmu` for any stop distance that has to mean something. The Sim v2
gate and fault matrix do.
Both perception branches forward `fmu_ebs_heartbeat_timeout_s` to the plant
as a double.

In EKF mode the FMU publishes [modeled IMU readings and hub speeds](../lhr_sim_fmu/README.md#modeled-imu-and-wheel-speeds),
the IMU in its own `imu` frame at the chassis mount.
Use `imu_noise`, `imu_startup_bias`, `imu_seed` and `gyro_bias` to control the
FMU IMU errors (`imu_startup_bias` goes to `sim_fmu` as a bool), and
`wheel_speed_noise_std` (rad/s, default 0.05) for white noise on the hub
speeds. Both perception branches forward it to `sim_fmu` as a double; on the
Gazebo plant it goes to `inertial_sim`, whose default it matches. The gate
stack turns IMU noise on without the startup bias and names the wheel noise
([gate tools](../../../testing/tools/gate/README.md#sensor-noise)).
Both sensor dropout faults intercept `sim_fmu` in this mode.

`/lhr/sim/render_pose` reports Gazebo's model pose, sampled by the model's
pose publisher at 50 Hz of sim time. The follower matches each sample to an
accepted FMU body pose in all six degrees of freedom, so a render that kept
the position but not the pitch is unmatched. It scores each LiDAR/stereo frame against the latest sample
at or before its stamp, and logs cumulative mean/max `FMU pose lag` per
topic. `observation_age_s` is the gap from that sample to the sensor stamp.
Thus this is a sampled age diagnostic, not an exact per-ray/per-pixel pose
trace; repeated stationary poses match the newest identical FMU state.
Samples and frames reach the follower on separate topics, in no fixed order,
so a frame waits until a sample at or after its stamp has arrived; only then
is the latest one before it known. Without that wait, frames that beat their
samples matched one several FMU steps old. That is what the 11/30 gate's
isolated 103 to 167 ms frames were, though lockstep had stepped every FMU
state in turn; see the [gate tools](../../../testing/tools/gate/README.md#fmu-pose-lag).
Each record's `late_samples` counts the samples at or before the frame that
arrived after it: scoring on arrival would have read that many more FMU steps.
The sample cadence makes the number an upper bound: in lockstep the Mid-360
cloud reads 19 ms and a camera frame up to 38 ms, one FMU step more than the
pose Gazebo rendered when the frame falls between two samples. A frame whose
latest sample matched no FMU pose, or that has no sample before it, gets an
explicit unmatched record, never a zero-lag claim and never an older match.
`/lhr/sim/fmu_pose_lag` publishes the same per-frame observations as JSON for
the timing report and the gate scorer. Bootstrap frames are retained separately from acceptance using the explicit
FMU clock origin and first observed accepted integration step.
Keep the launch log and report with study data.

### Earlier asynchronous coupling checks (2026-11-06)

Local autocross seed 1 smoke runs reached DRIVING with the real compiled FMU:
LiDAR/EKF without cameras (70 s wall limit), and simulated cones/truth with
stereo enabled (50 s wall limit). Last logged cumulative pose-age values were:

| Run / sensor | Samples | Mean | Maximum |
| --- | --- | --- | --- |
| LiDAR/EKF: LiDAR | 151 | 18.53 ms | 38 ms |
| Stereo/truth: LiDAR | 151 | 19.59 ms | 38 ms |
| Stereo/truth: left image | 224 | 29.26 ms | 57 ms |
| Stereo/truth: right image | 225 | 29.03 ms | 57 ms |

These are bounded transport checks, not complete laps or a gate pass. They
used the existing historical artifact (`93654e50…`) with its matching BobSim
`22c5056` and vehicle hash `e024a5e3…` in an isolated temporary checkout;
provenance checks stayed enabled. They do **not** validate current main's
vehicle. The current-car build update below replaces that artifact for new runs.

### Current-car checks (2026-11-06)

The matching exporter now builds the current vehicle without changing BobSim
or BobLib source. The artifact hash is
`fe1aadc873f7852993faf0691467093d78e83f9730f4efc52f79f83ceed2328b`.
It uses BobSim `f58f932`, BobLib `75b6e03` and canonical vehicle hash
`c4dc19eb29749755054802385e6930261e6ec3720bc7e4730fb217cdc4acaaa0`.
Native tests verify the current aero ride-height references and front brake
bias (0.84). The model's public record layout and package-order API are now
handled by the [build tool](../../../../simulation/docs/fmu.md).

The native wait/step-steer/brake/relaunch profile fails on initial pull-away:
after 5 s waiting, its second 20 ms drive step returns FMI error status 3 at
FMU time 5.02 s. OpenModelica reports nonlinear system 12286, whose variables
are `battery.v` and `inverter.inverter.V_abs`, at 5.033734645 s. The root cause
is unconfirmed. This is not assumed to be the motor-latch defect in BobLib
#32. The failure remains in the native test; no retry, altered tolerance or
substitute plant hides it.

Before synchronized stepping, the default seed-1 gate subset completed its truth baseline in 35.2144 s,
with 0 cone contacts and 0.2268 m maximum CTE. Its LiDAR/EKF run failed in
READY on `LIDAR_STALE`, so the subset failed. Baseline sampled pose age
reached 198 ms during stopping in that asynchronous mode.
A completed baseline is not a full gate pass or a native solver acceptance.
These runs predate the FMU's own IMU and wheel speeds (#205).

A separate seed-1 diagnostic with the documented CPU-rendering override
`safety_lidar_timeout_s:=1.5` passed all selected MVP checks:

| Run | Lap | Cone contacts | Maximum CTE | Maximum EKF position error |
| --- | --- | --- | --- | --- |
| Truth baseline | 35.2149 s | 0 | 0.2269 m | — |
| LiDAR/EKF | 35.2048 s | 0 | 0.2345 m | 0.1934 m |

LiDAR/EKF stopped within 1.85 m after finish. Its last logged cumulative pose
age was 24.35 ms mean and 158 ms maximum, including stopping. This is one
seed with a timeout override, not the full MVP matrix or a default-configuration
pass. That run added `plant:=fmu` through `EXTRA`; the gate stack now
selects the FMU itself, so the same check on today's stack is, from the built
ROS workspace with a display available to Gazebo:

```bash
SEEDS=1 REPEATS=1 ACCEL_REPEATS=0 SKIDPAD_REPEATS=0 RUN_S=240 \
  EXTRA="safety_lidar_timeout_s:=1.5" \
  OUT="$HOME/lhr-test-data/fmu-gazebo-seed1-cpu" \
  ../testing/tools/gate/run_gate.sh
```

A 70 s wall-time stereo smoke run used the same current artifact, LiDAR/EKF
and CPU timeout override. It reached DRIVING without a safety trip. Last
logged cumulative pose-age measurements were 37.14 ms mean / 218 ms maximum
for LiDAR, 52.63 ms / 237 ms for left images, and 53.13 ms / 237 ms for right
images. It was bounded before a full lap and did not collect lap metrics.
These asynchronous spikes motivated the synchronized mode. See the
[Mac timing result](../lhr_sim_fmu/README.md#mac-container-result-2026-11-06)
for the coordinated stepping measurements.

The [gate runner](../../../testing/tools/gate/README.md) explicitly selects
`plant:=fmu perception:=lidar estimator:=ekf safety:=true lidar_source:=mid360
enable_stereo_camera:=true enable_camera_lidar_fusion:=true imu_noise:=true
wheel_speed_noise_std:=0.05`. This is the
gate's plant and sensor configuration; standalone launch defaults remain the
Gazebo plant and the GPU source with stereo, fusion and IMU noise off. Truth-stack
baselines explicitly keep those sensors off because Mid-360 and fusion require
LiDAR perception, and name no plant, so they run the Gazebo plant.
Combined-source launch tests check both truth/EKF modes, the caster's clean
plant pose, single cloud ownership, classified planner input and side fallback.

With `estimator:=ekf`, both perception modes run
[the EKF](../lhr_state_estimation/README.md).

## Detector

`perception:=lidar` runs
[lhr_lidar_cone_detector](../lhr_lidar_cone_detector/README.md) with both
cloud sources. `perception:=sim` starts no detector.

Set `trace_replay_lineage:=true` to log source stamps from the detector,
track builder, skidpad planner, and pursuit during a replay. The default
leaves tracing disabled.

## LiDAR coordinates

The LiDAR sits where vehicle YAML puts it: the 11/8 study's design mount,
just inside the main hoop at `base_link` (0.609, 0, 1.06), upside down and 7°
nose down ([mount study](../../../testing/2026-11-08-lidar-mount-study/README.md)).
The GPU sensor in the generated model and the Mid-360 caster both use that pose.
The detector reads it, position and rotation, from vehicle YAML rather than
requiring a static TF, and cuts height in `base_link` at ground level: the
sensor's own z is not height when it is flipped and pitched. The kinematic
demo uses scan-time TF and base-frame heights too. The values below apply to
either cloud source.

These LiDAR-only arguments are typed before node startup. They have no effect
in `perception:=sim`.

| Argument | Default |
| --- | --- |
| `lidar_ground_z_min` | `0.15` (launch refuses less for a moved Mid-360) |
| `lidar_ground_z_max` | `1.05` |
| `lidar_min_cluster_points` | `1` |
| `lidar_dedup_radius` | `1.5` |
| `lidar_min_cone_sightings` | `2` |
| `lidar_max_empty_scans` | `10` |
| `lidar_max_cluster_points` | `50` |
| `lidar_stack_window_sec` | `0.0` |
| `lidar_stack_max_frames` | `10` |
| `lidar_transform_wait_sec` | `0.5` |
| `lidar_sensor_transform_source` | `vehicle_config` |
| `lidar_height_filter_frame` | `base_link` |
| `lidar_ground_model` | `plane` |
| `lidar_ground_fit_max_points` | `5000` |
| `lidar_ground_fit_min_range` | `1.0` |
| `lidar_ground_fit_max_range` | `15.0` |
| `lidar_ground_fit_window` | `0.3` |
| `lidar_ground_fit_inlier_threshold` | `0.08` |
| `lidar_ground_fit_trim_passes` | `2` |
| `lidar_ground_fit_min_inliers` | `200` |
| `lidar_ground_fit_min_spread` | `1.0` |
| `lidar_ground_fit_max_tilt_deg` | `5.0` |
| `lidar_ground_fit_max_offset` | `0.15` |

For example, `perception:=lidar lidar_min_cluster_points:=2` overrides the
cluster threshold. The default `lidar_ground_model:=plane` measures the
height cut from the ground fitted to each scan, so body roll and pitch cannot
lift the ground into it. `lidar_ground_model:=band` cuts from the `base_link`
origin, and `lidar_height_filter_frame:=sensor` needs it. The
`lidar_ground_fit_*` arguments forward the detector's
`ground_fit_*` parameters. The launch file reads their defaults from the
detector's own table, so the two cannot differ. See the
[ground model](../lhr_perception/README.md#ground-model). A mount other than vehicle YAML's requires
`lidar_sensor_transform_source:=tf` and a published scan-time mount transform,
which the Mid-360 caster provides.

The default `lidar_source:=gazebo` retains main's repeating VLP-16-style grid:
1800 × 16 rays at 10 Hz, 360° horizontal and −15° to +15° vertical coverage,
0.9–100 m range and 0.003 m range resolution. Select the caster below for
imported Livox scan directions. Vendor-pattern GPU sampling is deferred to a
separate experiment.

### GPU grid rollback

**The experimental GPU grid has been reverted.** The 500 × 40 grid contacted
`cone_blue_10` in two isolated autocross seed-2 runs; the previous main GPU
model and the vendor-pattern caster passed that same world. The historical
official bounded gate also reports cone contacts on GPU seeds 2 and 3, while
the caster passes seeds 1–3 and acceleration. PR #133 now preserves main's
GPU sampling geometry; the underlying observation failure remains undiagnosed.
The historical failures use whole-vehicle/cone-base scoring, not measured
collision forces. Planner and detector defaults are retained. The local
integrated rollback passes focused seed-2 and seed-3 driving checks with the
diagnostic timeout; see the [integration results and retained failures](../../../testing/2026-10-24-pr133-integration/README.md#integrated-main-verification-2026-10-25).

The unchanged 0.3 s LiDAR timeout still trips `LIDAR_STALE` locally on both
the integrated rollback and clean main `0ab0357`, with 0.4–0.5 s acquisition
gaps. GPU runs using
`safety_lidar_timeout_s:=1.5` are diagnostics and do not pass the default-timeout
gate. The integrated tree retains main's camera-free default model and
startup-readiness gating; the remaining local delivery cause is not established. See
[#123](https://github.com/LonghornRacingElectric/lhre/issues/123) and the
[validation record](../../../testing/2026-10-24-pr133-integration/README.md).

### Range noise

The GPU LiDAR applies independent, zero-mean Gaussian noise along each beam
before publishing the point cloud. Its standard deviation comes from
`sensors.lidar.range_noise_std_m` in `vehicle/autonomy.yml`:
`0.02` m (2 cm) by default. This rounds the upper end of the 10/4 acceptance
test's 0.9-1.9 cm floor-patch residuals and matches the existing
[Mid-360 simulator](../lhr_lidar_sim/README.md)'s range-noise setting.
Floor-plane residuals are not a direct along-beam calibration; this is a
provisional noise scale, not a calibration of the GPU grid or caster.
See the [acceptance log](../../../testing/2026-10-04-mid360-acceptance/log.md#outdoors-driveway-in-front-of-the-garage-from-1637).

The setting must be finite and non-negative. Set it to `0.0` for an ideal-range
comparison, then regenerate the model and rebuild as below. It is model
configuration, not a ROS node parameter or launch argument. Sensor range
limits still apply; angular error, dropout and reflectivity are separate models.

#### Validation (2026-10-23)

Historical VLP-16-grid checks against main `1f694cc`, before the default
GPU grid replacement, in the ROS 2 Jazzy / Gazebo Harmonic container
on Apple Silicon with software OpenGL. In the stationary target fixture,
100 repeated central-beam ranges at 5 m had measured standard deviation
0.01966 m with the 0.02 m setting and zero with noise disabled.

Both seed-1 runs used `perception:=lidar estimator:=truth gui:=false
rviz:=false enable_stereo_camera:=false`, default control parameters, and
the generated 0.02 m noise model. Production metrics scored:

| Track | Outcome | Lap time | Maximum CTE | Off-track distance | Cone contacts |
| --- | --- | --- | --- | --- | --- |
| Oval | `lap` | 27.7521 s | 0.2049 m | 0 m | 0 |
| Autocross | `lap` | 33.6125 s | 0.2609 m | 0 m | 0 |

A zero-noise autocross comparison also completed a valid lap with zero
off-track distance and cone contacts. These are single-run smoke checks,
not a measured completion probability or validation of the real sensor.

## Generated model

Edit the template or vehicle YAML, then run
`python3 src/lhr_gazebo/scripts/generate_vehicle_model.py` from the ROS workspace.
Commit all four regenerated models (`model.sdf`, `model_stereo.sdf`,
`model_fmu.sdf` and `model_fmu_stereo.sdf`) alongside
the source. The two FMU models also take every CAD part in
`lhr_vehicle/meshes/parts/parts.json` except the driver, one visual each from
`templates/orion_part.sdf.in`, so a rebuilt or added part needs the same
regeneration. The model consistency tests
run with `colcon test --packages-select lhr_gazebo` and need no GUI.

## Competition cone assets

The four cone models are generated from
[lhr_trackgen](../lhr_trackgen/README.md)'s shared nominal dimensions and
profile. They include square feet, colored stripe meshes and enabled
collision meshes. Regenerate from the ROS workspace with
`python3 src/lhr_gazebo/scripts/generate_cone_models.py`, then commit the
SDF and all three meshes per cone. Tests compare every generated asset.

Cones are static: a vehicle can collide with them, but they do not tip or
move. The stored masses describe the nominal assets and are not dynamic
physics parameters. Existing world origins remain at half cone height;
the generated mesh offsets place their feet at ground level. The MVS
optional gate layout is not added to existing generated Gazebo worlds.

The seed-1 autocross and oval fixtures use the corrected closed-boundary
spacing from [trackgen](../lhr_trackgen/README.md). Regenerate worlds after
changing track generation so the Gazebo scene matches MVS track truth.

## Run

```bash
cd autonomy/ros2
./scripts/run_gazebo_demo.sh track_style:=autocross perception:=lidar estimator:=truth
```

`perception:=sim` uses labelled generator cones and color-aware Delaunay
(`boundary`) pairing. The default `constrained_greedy` chaining orders its
midpoints from the vehicle using distance and heading limits.
`perception:=lidar` clusters the simulated pointcloud and maps unclassified
cones by default. The track builder uses `boundary` pairing. Use
`estimator:=truth` to check perception without EKF drift, then repeat with
`estimator:=ekf`.

To opt into left/right inference while keeping geometry-only `boundary` pairing, run:

```bash
./scripts/run_gazebo_demo.sh track_style:=autocross perception:=lidar lidar_classify_sides:=true estimator:=truth
```

By default, mapped cones appear orange in Foxglove. The unclassified `boundary`
strategy can produce incorrect centerlines on sharp autocross turns; the
classifier remains opt-in while its sparse-map failures are investigated.

The geometry-based side classifier remains experimental. It now rejects
strong opposing boundary links and waits for independent travelled evidence
before accepting a side; sustained contrary evidence can correct it.
Planning stays in `boundary` mode with `boundary_use_color=false` so unknown
startup cones and temporarily wrong inferred labels cannot block that motion.
Camera fusion still sets `boundary_use_color=true` to use its measured colors.
The old live sparse-map failure is retained as historical evidence;
partial-map and marker-recovery regressions cover its mechanisms, while
physical sensing and occlusions still require driving validation.

The launch starts graphical Gazebo by default; use `gui:=false` for a
headless run. Foxglove is the only viewer
([ADR-036](../../../../docs/architecture/036-foxglove-only-viewer.md)):
`foxglove:=true` starts its bridge, and `run_gazebo_demo.sh` passes that
unless told `foxglove:=false`. The launch file's own default stays `false`,
so the gate and fault runners stay off the bridge. See the workspace
[README](../../README.md) for all launch arguments and topic diagrams.

Both perception branches run
[lhr_mission_manager](../lhr_mission_manager/README.md),
[lhr_track_builder](../lhr_track_builder/README.md) and
[lhr_control](../lhr_control/README.md). There is no launch switch for a
Python version of a node, and `ros2 launch` does not warn about an argument
that a launch file does not declare. So an old `*_impl:=python` argument
does nothing.

## Mid-360 cloud source and Foxglove

`lidar_source:=gazebo` selects the GPU sensor by default. To use the loaded
world with vendor-pattern casting and an optional viewer:

```bash
ros2 launch lhr_gazebo gazebo_demo.launch.py \
  track_style:=autocross perception:=lidar estimator:=ekf \
  lidar_source:=mid360 gui:=false foxglove:=true foxglove_port:=8767
```

Connect to `ws://localhost:8767` and select the master layout,
`autonomy/ros2/foxglove/lhr_master.json`.
See the [Gazebo steps](../../foxglove/README.md#live-gazebo-run) for panel meanings,
recording, validation and a visual checklist. The viewer includes primitive
car markers; no mesh server is needed. With `plant:=fmu`,
`vehicle_scene` replaces those markers: it draws Orion's CAD parts and moves
the body, suspension links, steering and wheels from the FMU's joints, with
the meshes inside its message, so no mesh server is needed there either
([moving parts](../lhr_vehicle_viz/README.md#moving-parts-in-foxglove)). It runs
on every FMU launch, `foxglove:=false` included, so the gate and fault
runners' bags hold the car too. `show_driver:=true` (default `false`) adds
the seated driver; whether autonomous runs carry one is open
([#449](https://github.com/LonghornRacingElectric/lhre/issues/449)). It
reaches the node as a bool, and the launch test checks the default, the
override and the node's startup on the sim and LiDAR stacks.

With `foxglove:=true`, `world_viz` reads the selected rendered world and
publishes translucent nominal cone envelopes on `/lhr/viewer/cones_truth`
and the fixed reference path on `/lhr/viewer/centerline_truth`.
These are viewer-only topics: LiDAR perception and planning still use
`/lhr/sensor/cones_detected`, and `/lhr/track/cones` remains absent in LiDAR
mode. World/acceleration selection is fixed by launch, not an independent
viewer setting. Foxglove works in either perception mode and defaults to
`foxglove:=false foxglove_port:=8765`. The layout's pose comparison expects
`estimator:=ekf`, and its run metrics panel expects `enable_metrics:=true`.
With stereo on, `foxglove:=true` also publishes compressed copies of the
camera images ([compressed images](#compressed-images-for-foxglove)).

Custom WebSocket clients should offer `foxglove.sdk.v1` as well as the legacy
`foxglove.websocket.v1`. The installed SDK-based bridge accepted the former
and streamed PointCloud2; a legacy-only probe received HTTP 400. The
[upstream handshake](https://github.com/foxglove/foxglove-sdk/blob/main/rust/foxglove/src/websocket/handshake.rs)
rejects clients without a supported subprotocol. This protocol check does not
verify the graphical layout.

`mid360` requires `perception:=lidar`. The caster reads the resolved SDF and
the plant's truth pose: Gazebo's odometry, or on the FMU the body pose the
rig rides ([the sensor rig](#the-sensor-rig)), so its cloud tilts with the
body. Perception still receives estimated odometry under EKF.
Unsupported caster worlds fail in launch setup before processes start; the
standalone sensor also validates them. Flat ground and nominal upright cone
includes are supported, not arbitrary obstacles or terrain.
An explicit missing `world:=...` fails instead of falling back to another track.
On the Gazebo plant with truth-mode odometry faults the caster reads the
bridge's clean `/lhr/vehicle/odom_raw`. With EKF it reads
`/lhr/vehicle/odom_truth`. On the FMU it always reads `/lhr/sim/body_pose`.
Only the driving odometry passes through the fault injector, so an odometry
fault cannot remove cones from the synthetic sensor's input scene.
Only the selected cloud owns `/lhr/lidar/points`; the GPU comparison moves to
`/lhr/lidar/gazebo_points`. The existing driving nodes and defaults are retained.
`lidar_drop` intercepts the selected producer, including Mid-360.

The internal read-only `world_sdf` is bound to launch's `world`, and `seed`
reaches the caster as an integer. Motion and clutter study settings are fixed
in world mode, and the mount is fixed once the run starts; see
[sensor limits](../lhr_lidar_sim/README.md#gazebo-world-input).

The following typed startup arguments affect only `lidar_source:=mid360`:

| Argument | Default |
| --- | --- |
| `mid360_frame_rate_hz` | `10.0` |
| `mid360_point_rate_hz` | `200000.0` |
| `mid360_max_range_m` | `40.0` |
| `mid360_range_noise_std_m` | vehicle YAML, currently `0.02` m |
| `mid360_dropout_rate` | `0.0` |
| `mid360_elevation_profile` | `livox` (`rosette` / `uniform` are approximations) |
| `mid360_return_profile` | `baseline` (`acceptance_overcast` is an empirical profile) |
| `mid360_mount_x_m`, `_y_m`, `_z_m` | vehicle YAML, currently `(0.609, 0, 1.06)` m in `base_link` |
| `mid360_mount_roll_rad`, `_pitch_rad`, `_yaw_rad` | vehicle YAML, currently `(π, 0.1222, 0)`: upside down, 7° nose down |
| `mid360_self_occlusion` | `surface`: a beam that meets the car returns the car's surface, as the real sensor does. `drop` returns nothing, and `none` passes through the car. See [self-occlusion](../lhr_lidar_sim/README.md#self-occlusion) |
| `mid360_self_occlusion_driver` | `false`. `true` also occludes with the seated driver from `lhr_vehicle`'s parts |

For example, `mid360_range_noise_std_m:=0 mid360_max_range_m:=30` starts the
caster with ideal ranges limited to 30 m. The noise default shares the GPU
sensor's vehicle-YAML value; this override affects only the caster. GPU noise
still requires model regeneration. Record the source and effective settings
with comparison results; the generic `max_range_m` controls `sensor_sim`, not
the caster. These modes do not share a physical accuracy guarantee.

A Mid-360 mount other than the vehicle YAML one only starts if the detector
reads it from tf: `lidar_sensor_transform_source:=tf`, with
`lidar_height_filter_frame:=base_link` and a `lidar_ground_z_min` of at least
0.15 m (both defaults). With `vehicle_config` the detector places the cloud at
the vehicle YAML mount, so a moved caster's cloud would land in the wrong place
with no error. A cut at 0.05 m lets range noise on the many ground returns near
the car through, and with one point per cluster each becomes a cone, which is
why launch refuses a lower cut. The old sim mount, upright and level in the nose:

```bash
ros2 launch lhr_gazebo gazebo_demo.launch.py perception:=lidar lidar_source:=mid360 \
  mid360_mount_x_m:=1.8 mid360_mount_z_m:=0.55 \
  mid360_mount_roll_rad:=0 mid360_mount_pitch_rad:=0 \
  lidar_sensor_transform_source:=tf
```

These arguments are for mount studies. The as-built mount goes in
`autonomy.yml` once the bracket exists. The caster models the car's own body
with a per-beam mask cast from the CAD parts at startup
([self-occlusion](../lhr_lidar_sim/README.md#self-occlusion)), and a moved
mount gets its own mask.

World mode exposes no motion-distortion or clutter launch controls: scans are
snapshots with no synthetic clutter. The internal world path follows `world`; the
0.1 m sensor minimum is fixed. Study those alternatives in marker mode instead.

On Wayland with X11 available, Gazebo selects `xcb` unless another backend
is explicitly chosen. Gazebo uses the packaged Fontconfig configuration;
an explicit `FONTCONFIG_FILE` takes precedence. These overrides are scoped
to the launched processes. The packaged font configuration caches under the
user's XDG cache directory rather than rescanning without a cache on each start.

Every argument the launch forwards to a node carries the node's declared
type, so a whole number like `v_max:=8` still reaches `pure_pursuit` as a
double. Untyped, launch_ros would guess from the text and hand the node an
integer, which kills it at startup. `test_launch_param_types.py` checks every
node the launch can start for a parameter fed by a bare `LaunchConfiguration`.
It does not see values the launch reads from `context.launch_configurations`
itself or wraps in another substitution such as `PythonExpression`; type
those by hand.

## Local path control

`path_timeout_sec` is a typed double launch argument (default `1.0`, matching
pursuit) in both perception modes, including `lidar_classify_sides:=true`.
For example, `path_timeout_sec:=2` changes the local-path expiry deadline.

`closed_path` is fixed to `false` in both Gazebo branches: each publishes a
car-anchored prefix, not a complete circuit. Lookahead and curvature do not
connect the endpoints. Tests check default/override startup, endpoint stopping,
and stale-path stopping; they do not establish Gazebo driving performance.

`planning_horizon_m`, `max_path_gap_m`, and `max_path_turn_deg` only affect
`boundary_graph`, which Gazebo does not select. They are intentionally not
Gazebo launch arguments. The current `boundary` / `classified` modes use
their chaining arguments documented above instead.

## Worlds

`worlds/` holds the generated tracks the launch picks by `track_style` and
`seed`: `autocross_seed1` to `seed5` (the MVP gate's seeds), `oval_seed1`,
`acceleration_seed1` and [`skidpad_seed1`](#skidpad). A missing world is an error, not a substitute:
any other world would disagree with the cones `publish_cones` generates
for that seed. Generate it from `autonomy/ros2`, then rebuild:

```bash
python3 src/lhr_gazebo/scripts/generate_world.py --style autocross --seed 6 \
    --output src/lhr_gazebo/worlds/autocross_seed6.sdf
```

`./scripts/run_gazebo_demo.sh` passes its arguments straight to the launch,
which picks the world the same way, so the world always matches the cones,
mission and pairing width.

`test_world_cones.py` fails when a committed world no longer holds exactly
the cones trackgen publishes for its style and seed, so regenerate after
changing a generator. The acceleration course is a fixed rules layout with
4.9 m clear between cone bases, staged with the nose 0.30 m behind the
start line. The nose is the front of `autonomy.yml`'s
[body box](../lhr_vehicle/README.md#body-box), so regenerate the
acceleration and skidpad worlds after the box changes. `track_style:=acceleration` always runs the acceleration
mission, whatever `mission:=` says, and `mission:=acceleration` on another
track fails the launch: the course only completes under its own mission.
It pairs cones at the course's 5.13 m center spacing, and the mission
brakes the car in the exit lane once the nose crosses the finish:

```bash
./scripts/run_gazebo_demo.sh track_style:=acceleration perception:=lidar estimator:=ekf
```

## Skidpad

`worlds/skidpad_seed1.sdf` is the [rules skidpad](../lhr_trackgen/README.md#skidpad),
generated with `generate_world.py --style skidpad`, with the car staged on
the entry lane, its foremost part 15 m before the timing line. The gate
runner runs skidpad because this file exists. `track_style:=skidpad` always
runs the skidpad mission and `mission:=skidpad` on another track fails the
launch, as with acceleration:

```bash
./scripts/run_gazebo_demo.sh track_style:=skidpad perception:=lidar estimator:=ekf
```

In either perception branch the skidpad mission starts the
[skidpad planner](../lhr_skidpad_planner/README.md#skidpad-planning) instead of
`track_builder`: it fits the layout from staging, then drives 2 right and
2 left laps and exits; the mission manager counts the laps and completes on
the finish line; metrics scores the run on the
[figure eight](../lhr_metrics/README.md#skidpad). Every planner parameter is
a launch argument named `skidpad_<parameter>` with the node's default and
type, in both branches. The planner reads cone positions from
`skidpad_cone_topic` (`/lhr/sensor/cones_detected`, the LiDAR detector's
map or `sensor_sim`'s). `skidpad_color_topic` is empty by default, which the
launch turns into fusion's `/lhr/perception/cones_fused` when
`enable_camera_lidar_fusion:=true` and into no color check otherwise, the
one mode-specific default. Pursuit, the detector and fusion keep their
defaults; the skidpad sets none of its own. The gate's skidpad results are
in [autonomy/testing](../../../testing/README.md).

## Measured steering

The vehicle model's joint state publisher reports both steering joints'
actual angles at 50 Hz, bridged to `/lhr/vehicle/steering_joint_states`.
`joint_cmd_adapter` turns them into the one bicycle-model angle the car's
steering encoder will report, `/lhr/vehicle/steering_measured`
(`sensor_msgs/JointState`, joint `steering`), which `safety_node`'s
`STEER_TRACKING` compares with the command
([#208](https://github.com/LonghornRacingElectric/lhre/issues/208)). The
plugin lives in `templates/model.sdf.in`, so both generated Gazebo dynamics
models carry it. With `plant:=fmu`, `sim_fmu` publishes the same message
after each accepted step using the plant's applied, rate-limited bicycle angle.
The rigid Gazebo model supplies no steering feedback in that mode.

The joints are only as good as Gazebo's contact solver. Until 11/29 the
adapter sent a stop command straight to the wheel joints, which lock at
any speed, so the car slid to a stop at about 1 g after the finish. The
sliding front tyres knocked the 0.1 kg steering knuckles to their ±0.68 rad
stops for about 0.4 s while the command held a few degrees, and
`STEER_TRACKING` tripped just after the finish of courses that end
mid-corner, `extreme_decreasing` most often. The adapter now ramps a falling speed command at the
spring brake's deceleration (braking on each plant is under
[FMU motion](#fmu-motion)), which keeps the tyres rolling and the knuckles
on their command. `test_wheel_braking.py` pins the ramp.

## Command timeout

`joint_cmd_adapter` stops the wheels when `/lhr/vehicle/cmd` has been silent
for `adapter_cmd_timeout_s` (0.3 s; `0` disables). Gazebo's joint controllers
would otherwise hold the last target and keep a car with a dead controller
driving.

## Heartbeat stop

On the car, a safety heartbeat that stops opens the hardware loop and fires
the spring brake, whatever software is still alive. The FMU plant stands in
for that loop ([brakes](../lhr_sim_fmu/README.md#brakes)). On the Gazebo
plant, `joint_cmd_adapter` stands in for the loop's heartbeat watchdog
([#290](https://github.com/LonghornRacingElectric/lhre/issues/290)). It
follows the FMU plant's heartbeat rule:

1. It arms on the first `/lhr/safety/heartbeat`, so without `safety:=true`
   it never acts.
2. It counts only while the last `/lhr/mission/status` is `READY` or
   `DRIVING`. The last status persists, so a dead `mission_manager` still
   counts as armed.
3. It opens when the heartbeat has been silent for more than
   `adapter_heartbeat_timeout_s` (0.25 s). A gap of exactly the timeout does
   not open it. A sim clock that jumps backwards opens it too.
4. It stays open until the mission status is `OFF`. That comes after a reset,
   or, when the heartbeat stops in `READY`, at `mission_manager`'s next tick
   ([lost heartbeat](../lhr_mission_manager/README.md#lost-safety-heartbeat)).
   A heartbeat that comes back does not close it.

While it is open, the adapter ignores the speed command. It ramps the wheels
down from the speed it last sent, at `ebs_decel_mps2` (6 m/s²) with no
reaction time. The ramp runs on the adapter's 20 Hz timer, so it does not
need commands to arrive. Steering still follows the command, and the command
timeout can still stop the wheels at once. The adapter logs once when the
stop opens, with the heartbeat gap, and once when it closes.

It does not read `/lhr/mission/hold_brake`, the brake request at
[the finish](../lhr_mission_manager/README.md#the-finish). `pure_pursuit`
commands speed 0 in `FINISHED`, and that holds this plant's wheels.

It does not open on `safety_node`'s latch or on `EMERGENCY`. On this plant
`mission_manager` stops the car first after every latch. It should reach
`EMERGENCY` within about one 10 Hz status, before the heartbeat gap, and the
stop does not count in `EMERGENCY`. So the heartbeat stop acts only when no
emergency arrives: a dead `mission_manager` (`mission_kill`), or a dead or
hung `safety_node`. After the second, `mission_manager` also goes to
`EMERGENCY` at the same 0.25 s limit. Its 10 Hz tick or the adapter's 20 Hz
timer can be first, and the wheels ramp down at the same 6 m/s² in both
cases. Every other trip stops as it did before. `test_heartbeat_stop.py` pins
the rule, the ramp and the launch wiring.

On 12/20 on hil, `mission_kill` stopped the Gazebo car at 3, 5 and 8 m/s,
where it used to drive on. The 20 Hz timer opened the stop at a gap of
0.30 s. At 8 m/s the stop was 11.42 m against the formula's 11.22 m. The
car's loop, like the FMU plant, brakes on the latch, and this stand-in only
on the heartbeat. In an `ekf_kill` run at 5 m/s the car stopped through
`mission_manager` and the heartbeat stop never opened.

| Argument | Default | Meaning |
| --- | --- | --- |
| `adapter_cmd_timeout_s` | 0.3 | Seconds without `/lhr/vehicle/cmd` before the wheels stop at once. `0` disables |
| `adapter_heartbeat_timeout_s` | 0.25 | Seconds of `/lhr/safety/heartbeat` silence, once armed, before the wheels ramp down at the spring brake's rate. `0` disables |

Both perception branches forward both arguments to `joint_cmd_adapter` as
doubles. `plant:=fmu` starts no adapter, so neither argument applies there.
The FMU plant uses `fmu_command_timeout_sec` and
`fmu_ebs_heartbeat_timeout_s` instead. Both heartbeat timeouts are 0.25 s
until [#200](https://github.com/LonghornRacingElectric/lhre/issues/200)
picks the car's.

## Phone e-stop

`phone_estop:=true` lets a phone, or the test sender, stop the simulated car
([#396](https://github.com/LonghornRacingElectric/lhre/issues/396)). It is for
tests of the [message format](../../../docs/plans/phone-estop-protocol.md),
which is a draft. It is off by default, and a default launch starts the same
nodes with the same parameters and topics as before.

The `phone_estop` node stands in for BEVO and its hardware timer. It runs the
[reference checker](../lhr_phone_estop/README.md) on a UDP port of localhost.

1. The launch moves `safety_node`'s heartbeat to `/lhr/safety/heartbeat_raw`.
2. The node passes a heartbeat on to `/lhr/safety/heartbeat` only while the
   checker feeds.
3. While the checker does not feed, the node publishes `/lhr/mission/emergency`.
4. It publishes `/lhr/mission/go` once for each accepted Go.

So a Stop or a lost link uses the stop paths that exist. `mission_manager`
goes to `EMERGENCY`. If `mission_manager` is dead, the
[heartbeat stop](#heartbeat-stop) brakes the car. If the node dies, the
heartbeat stops too.

To try it, make a throwaway key, start the car, then send from a second
terminal:

```bash
ros2 run lhr_phone_estop phone_estop_sender new-key ~/estop-keys ana
./scripts/run_gazebo_demo.sh safety:=true auto_go:=false phone_estop:=true \
  phone_estop_keys:=$HOME/estop-keys/phones.txt phone_estop_max_age_ms:=<ms>

ros2 run lhr_phone_estop phone_estop_sender run ~/estop-keys ana --port 47396 \
  --script "until can-arm, arm, until can-go, go, until driving, wait 5, stop, wait 5"
```

The first Arm needs no reset. The mission stays `OFF` until the phone holds the
car, because `mission_manager` waits for the heartbeat. After a Stop or a lost
link, the mission needs its own reset and
[a new selection](../lhr_mission_manager/README.md#select-a-mission-and-run-again).
Send these, then arm, and press Go when the car is ready. Select the mission of the
launch, because no other planner runs:

```bash
ros2 run lhr_mission_manager mission_command reset
ros2 run lhr_mission_manager mission_command select autocross
```

The first command sends until `mission_manager` and `safety_node` both have the reset
([how](../lhr_mission_manager/README.md#commands-from-a-shell)).
Arm does not send the reset, because that would also clear a trip of
`safety_node`.

Give each Go from the phone. If the mission changes to `DRIVING` while the phone
only holds the car armed, the checker stops the car with `NO_GO`. That occurs
when a person sends `/lhr/mission/go` from a terminal.

One Go is for one drive. If the car stops without a Stop from the phone, for
example after a trip of `safety_node`, the phone still shows `GO`. Press Stop, send
the reset and the selection, then arm and press Go. If the car starts to drive again with the old Go,
the checker stops it with `NO_GO`.

The step `give-up` in the script ends the hold, as the app does when it is not in front
of the operator. The checker then stops the car at once with `RELEASED`.

The car must be `READY` for 5 s before a Go, as on the real car. The phone offers Go
only then, and `until can-go` in the script waits for it. The checker refuses an earlier
Go with `NOT_READY`. After a Go, the car must change to `DRIVING` in 5 s at most. If it
does not, the checker stops it with `GO_UNUSED`. No launch argument changes these times.

Both times are real time, but `mission_manager` runs in sim time. So in a slow
simulation, the car is `READY` for less than 5 s of sim time before the Go. The launch
sets `ready_hold_sec` of `mission_manager` to 0 with the phone, also if you give another
value. Its own count of 5 s in sim time would drop a Go that the checker accepted.
`mission_manager` reports 10 times in each second of sim time, and the node takes a
report that is older than 1 s of real time as unknown. Unknown starts the 5 s again. So a
simulation at about 0.1 times real time or slower may never offer Go.

The simulation has no relay, so the node reports it as unknown. The checks of the
relay do nothing here.

| Argument | Default | Meaning |
| --- | --- | --- |
| `phone_estop` | `false` | Start the node. The launch refuses it without `safety:=true` and `auto_go:=false` |
| `phone_estop_max_age_ms` | 0 | Age limit of the phone link in milliseconds. 0 means not set, and the launch refuses it. [#200](https://github.com/LonghornRacingElectric/lhre/issues/200) picks the car's |
| `phone_estop_keys` | empty | Key list file with the public keys. The launch refuses a file that does not exist |
| `phone_estop_port` | 47396 | UDP port on 127.0.0.1 |
| `phone_estop_settle_ms` | 2000 | Milliseconds that the link must be fresh before an Arm |
| `phone_estop_log` | empty | File for the checker log, one JSON record in each line |

The node uses the real clock of the computer, not sim time. When a simulation
runs slower than real time, the car moves less during the age limit than the
real car would. So do not read a stop distance for the car from it.

`test_phone_estop.py` pins the wiring in both perception branches, the refused
combinations and the node.

## Fault injection

`fault:=<kind>` starts `fault_injector`, which breaks one thing
`fault_after_s` (30) after the mission reaches `DRIVING`, once the car is at
least `fault_min_speed_mps` (0 = any speed) fast, for `fault_duration_s`
(0 = until shutdown), and announces it on `/lhr/sim/fault`. The speed comes
from the plant's own odometry, the same clean pose the Mid-360 caster reads,
so an odometry fault cannot decide when it starts. A time alone is not
enough to test a speed: on the oval the 8 m/s tier was always at a tight
end, doing 5.3 m/s, when 25 s came round
([#207](https://github.com/LonghornRacingElectric/lhre/issues/207)).

With `fault_min_curvature` (1/m, 0 = also on a straight) the fault also waits
for a turn. The curvature is the yaw rate of the same plant odometry divided by
its speed. Below 0.5 m/s it counts as 0. A car that stops in a corner shows if
it stays on the course. A car that stops on a straight does not show this.

When the delay is over but the car is too slow or not in a turn, the injector
logs it once. The log line has the speed and the curvature of the plant, and
says if no plant odometry arrived. So a gate that never opens shows in the
launch log. The injector exists to test `lhr_safety`
([#117](https://github.com/LonghornRacingElectric/lhre/issues/117)); without
`fault:=` nothing is rewired.

| Kind | How |
|---|---|
| `ekf_kill`, `controller_kill` | `pkill -9` the node |
| `controller_pause` | `SIGSTOP` the controller, `SIGCONT` after `fault_duration_s` (with the default 0 it stays frozen). After 1 s or more, the controller can [stay deaf](../lhr_vehicle/README.md#dds-profile). Then it sends no command, because it gets no `/clock`, and the run fails. |
| `odom_nan`, `odom_spike` | The odometry producer (the EKF, or the bridge under `estimator:=truth`) publishes `/lhr/vehicle/odom_raw`; the injector relays it, corrupted |
| `lidar_drop` | The selected source publishes `/lhr/lidar/points_raw`; the injector stops relaying |
| `lidar_blind` | As `lidar_drop`, but the injector relays each cloud with all points at the origin. A Mid-360 with a covered window sends such clouds. |
| `lidar_old` | As `lidar_drop`, but the injector relays each cloud with its stamp and its point times 2 s earlier. |
| `cmd_nan` | `pure_pursuit` publishes `/lhr/vehicle/cmd_raw`; the injector relays it with NaN steering |
| `steer_freeze` | `joint_cmd_adapter` reads `/lhr/vehicle/cmd_actuated`, which the injector holds at the fault's steering angle |
| `imu_drop` | The bridge or FMU publishes `/lhr/imu/data_raw`. The injector stops relaying it. |
| `wheel_drop` | `inertial_sim` or the FMU publishes `/lhr/sensor/wheel_speeds_raw`. The injector stops relaying it. |
| `mission_kill` | `pkill -9` `mission_manager`. It trips `MISSION_STALE`, and no `EMERGENCY` follows. The FMU plant's spring brake fires on the latch. On the Gazebo plant the [heartbeat stop](#heartbeat-stop) brakes the car (see [lhr_safety](../lhr_safety/README.md#not-done-here)) |
| `planner_kill` | `pkill -9` the planner of the course: `track_builder` or `skidpad_planner` |
| `detector_kill` | `pkill -9` `lidar_cone_detector`. The planner still sends a path, from the last cone map that it got. |
| `fusion_kill` | `pkill -9` `camera_lidar_fusion`, the last node of the cone chain |
| `phone_stop`, `phone_lost` | The injector only sends the event. [`phone_go.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/tools/gate/phone_go.py), which plays the phone in the matrix, then presses STOP or goes silent |
| `remote_stop` | The injector tells the FMU plant on `/lhr/sim/remote_stop` to open the relay of the remote stop, and to close it after `fault_duration_s`. The stack gets no emergency message ([the shutdown circuit](../lhr_sim_fmu/README.md#the-shutdown-circuit)) |

`ekf_kill`, `imu_drop` and `wheel_drop` need `estimator:=ekf` (there is no
`ekf_node` otherwise, and `safety_node` only watches its inputs under it) and
`lidar_drop`, `lidar_blind`, `lidar_old` and `detector_kill` need `perception:=lidar` (`safety_node` only watches the LiDAR
there). `fusion_kill` also needs `enable_camera_lidar_fusion:=true`. The two phone faults need
[`phone_estop:=true`](#phone-e-stop), and `remote_stop` needs `plant:=fmu` and `safety:=true`. The launch refuses any other combination rather than run a fault
that cannot trip. The `/lhr/sim/fault` event goes out before the signal, and the
injector logs an error if `pkill` finds no process.

The matrix runner and scoring are in
[`autonomy/testing/tools/fault_injection`](../../../testing/tools/fault_injection/README.md).

## Safety monitor

`safety:=true` adds `lhr_safety`'s `safety_node`, which trips the mission
on stale odometry, commands or LiDAR, a LiDAR that sees nothing, a dead
planner, a diverged EKF, a planner cone map that stops advancing, leaving the geofence, or a measured steering angle
that does not follow the command. It is off by default while the thresholds
are tuned; each one is a `safety_*` launch argument. See
[lhr_safety](../lhr_safety/README.md).

With safety on, the mission manager also waits for the safety heartbeat to
be steady for `safety_settle_s` (2.0) before READY, so safety only arms
once every stream it watches is flowing. That follows `safety:=` rather
than being its own argument: without `safety_node` there is no heartbeat.

With safety on and `plant:=fmu`, the mission manager also follows the shutdown circuit and the
brake of the plant (`require_shutdown_circuit`). READY then needs a brake that was seen to work,
so the plant starts with the brake on
([the shutdown circuit](../lhr_sim_fmu/README.md#the-shutdown-circuit)). The Gazebo plant has
no such circuit.

## Teleop

With `mission:=teleop`, a person drives the simulated car
([#438](https://github.com/LonghornRacingElectric/lhre/issues/438)). The launch adds
[`teleop_bridge`](../lhr_teleop/README.md), which limits the commands on
`/lhr/teleop/command`, and [the page of the operator](../lhr_teleop_page/README.md). The planner
runs, but it is quiet, as on the car.

```bash
./scripts/run_gazebo_demo.sh mission:=teleop safety:=true estimator:=ekf perception:=lidar
```

| Argument | Default |
| --- | --- |
| `teleop_max_speed` | `1.4` m/s. `safety_node` gets the same value |
| `teleop_max_accel` | `1.0` m/s² |
| `teleop_max_steer_rate` | `0.5` rad/s |
| `teleop_command_timeout_s` | `0.25` s |
| `teleop_max_extra_delay_s` | `0.25` s |
| `teleop_page` | `true`. With `false`, another program must send `/lhr/teleop/command` |
| `teleop_page_port` | `8790` |

- Open `http://localhost:8790` in Chrome
  ([the steps](../lhr_teleop_page/README.md#use)). It needs a wheel with pedals or a game
  controller.
- **The page turns the ZED camera on**, as `enable_stereo_camera:=true` does. Without a picture,
  it gives nobody control.
- `track_style:=acceleration` and `track_style:=skidpad` always run their own mission, so
  teleop needs another course.
- The run has no finish. It ends with an emergency or with Ctrl-C.
- **The times of `teleop_bridge` are sim times.** When Gazebo runs slower than real time, 0.25 s
  of sim time is more than 0.25 s for the operator. The page counts in real time.

## Visual check

In Foxglove, inferred left cones are blue, inferred right cones are yellow, and
cones awaiting evidence are orange. During a sharp turn:

1. each physical cone should have one marker;
2. a marker should remain fixed in the map frame;
3. old orange markers should disappear when their side becomes known; and
4. the green centerline should remain a single ordered band without branches.

## Verification

```bash
cd autonomy/ros2
colcon test --packages-select lhr_gazebo
colcon test-result --verbose
```

Source tests cover typed startup, truth/EKF wiring, unique TF ownership,
cloud-to-detector output, supported geometry and active-source fault injection.
Culling tests match unculled intersections exactly. Live checks cover motion,
Foxglove and emergency stops; they do not establish full-lap acceptance.
Reported scan rates use simulation time; wall-time rates depend on Gazebo speed.

Node cleanup tolerates an already-stopped ROS context after launch shutdown.
Interrupt-time callback tracebacks remain observable in unchanged main-branch
nodes, including the default GPU source configuration.

Camera classifier launch tests cover defaults and overrides in both perception
and estimator modes. Evaluated parameters use JSON encoding for ROS CLI startup
so arrays keep their type. Each case shuts down ROS even if node startup fails,
so a startup error does not cascade into later cases.

## Stereo model

The default generated `models/fsae_vehicle/model.sdf` has no cameras, so
LiDAR-only runs pay no camera initialization or rendering cost.
`model_stereo.sdf` adds one ZED 2i rig with the 2.1 mm lens: two ideal
RGB pinhole sensors, parallel axes, and a 0.12 m local-y separation. Both
sensors share `zed2i_link`, so rotating the mount preserves Gazebo's stereo
baseline calculation. Geometry and optics come from `lhr_vehicle`'s YAML;
regenerate all four models after changing them:

```bash
cd autonomy/ros2
python3 src/lhr_gazebo/scripts/generate_vehicle_model.py
python3 src/lhr_gazebo/scripts/generate_vehicle_model.py --check
./scripts/build.sh
```

Commit all four generated SDFs. The generator and freshness tests check every
variant against `autonomy.yml` and the templates.

The camera-only link has no collision and uses 0.001 kg mass / 0.000001 kg m2
diagonal inertia for simulation bookkeeping. The mount is the
[camera mount study](../../../testing/2026-11-08-camera-mount-study/README.md)'s
simulation pose, above the main hoop at (0.625, 0, 1.150) m in `base_link`
and 5° nose down. The LiDAR remains at (0.609, 0, 1.06) m; mount and
optics still await measurement and physical device calibration.

## Stereo images in ROS and Foxglove

Enable the camera independently of perception and state estimation:

```bash
./scripts/run_gazebo_demo.sh track_style:=oval perception:=lidar \
  estimator:=truth enable_stereo_camera:=true
```

`enable_stereo_camera` defaults to `false`. Enabling it selects the stereo
model, starts a separate lazy image/calibration bridge, and publishes the
rig's static optical transforms. The master Foxglove layout's Drive tab shows
both images. The option
works with both `perception:=sim` / `lidar` and `estimator:=truth` / `ekf`.
The launch prepends a temporary model resource directory that maps the existing
`model://fsae_vehicle` URI to `model_stereo.sdf` and the shared meshes. It removes
that directory on shutdown. Worlds, including custom `world:=...` files, keep
their existing vehicle URI; the installed default model is never modified.
Camera geometry and optics are model configuration, not ROS node parameters:
edit `vehicle/autonomy.yml`, regenerate, rebuild, and relaunch.

| ROS topic | Type |
| --- | --- |
| `/lhr/sensor/zed2i/left/image_rect` | `sensor_msgs/msg/Image` |
| `/lhr/sensor/zed2i/right/image_rect` | `sensor_msgs/msg/Image` |
| `/lhr/sensor/zed2i/left/camera_info` | `sensor_msgs/msg/CameraInfo` |
| `/lhr/sensor/zed2i/right/camera_info` | `sensor_msgs/msg/CameraInfo` |

Use sensor-data QoS (best effort, volatile) for consumers. Images retain
Gazebo timestamps and optical frame IDs. Both views are ideal rectified RGB;
`CameraInfo` describes those rendered intrinsics, with right `P[3] = -fx * B`.
The static chain is `base_link -> zed2i_link -> left/right camera frames ->
optical frames` (optical x right, y down, z forward). The mount transform
continues to attach to the estimator-owned `base_link` in EKF mode. With
`foxglove:=true` each image also has a `/compressed` copy
([compressed images](#compressed-images-for-foxglove)).

The 30 Hz configured rate is in simulation time. Software rendering can
reduce wall-clock throughput. The lazy bridges stop requesting images without
subscribers, but enabled cameras still render in Gazebo. Disable stereo to
remove that load entirely.
Camera color segmentation and opt-in LiDAR inspection-map fusion consume the
left stream. In fusion mode, classified camera/LiDAR labels feed boundary planning.

### Camera color debug view

Opt into labeled blue/yellow/orange candidate regions:

```bash
./scripts/run_gazebo_demo.sh enable_stereo_camera:=true \
  enable_camera_color_classifier:=true
```

`enable_camera_color_classifier` defaults to `false` and requires
`enable_stereo_camera:=true`. It starts
[`camera_color_classifier`](../lhr_camera_color_classifier/README.md)
in either perception mode and with either estimator.
The master Foxglove layout's Perception tab shows
`/lhr/perception/cone_colors/debug_image` through its `/compressed` copy,
which `foxglove:=true` publishes. It receives no frames until classification
is enabled.

All classifier settings are forwarded through launch: `cone_color_min_region_area`
(integer, default `25`), `cone_color_blue_hsv` (default
`[100, 100, 50, 130, 255, 255]`), `cone_color_yellow_hsv` (default
`[20, 100, 50, 35, 255, 255]`), and `cone_color_orange_hsv` (default
`[5, 100, 50, 19, 255, 255]`). HSV bounds are six-element integer arrays.
See [classifier usage and limitations](../lhr_perception/README.md#camera-color-classification)
for overrides and input/output details. These image labels do not yet change
the cone map or driving behavior.

The model explicitly publishes vehicle TF on `/model/fsae_vehicle/tf` to
match the bridge. Harmonic's default is `/model/fsae_vehicle/pose`; leaving
that implicit prevents `map -> base_link` from reaching ROS in truth mode.

### Camera–LiDAR inspection map

After rebuilding, run:

```bash
./scripts/run_gazebo_demo.sh perception:=lidar estimator:=truth \
  enable_stereo_camera:=true enable_camera_lidar_fusion:=true
```

`enable_camera_lidar_fusion` defaults to `false`. It requires stereo and
`perception:=lidar`, works with truth or EKF estimation, and independently
consumes raw left images, matching CameraInfo, stamped TF, and LiDAR maps.
It does not require the debug classifier. The master Foxglove layout's Drive
and Perception tabs show `/lhr/perception/cones_fused` (reliable,
transient-local QoS). Hide the original cone topic in the 3D panel when
inspecting the colored markers. In fusion mode the planner reads
`/lhr/perception/cones_classified` with color-aware boundary pairing. This
output prioritizes fresh confirmed camera observations and falls back to
the current LiDAR side.
Enable **ClassifiedCones** to inspect it. Fusion automatically enables the
existing geometry classifier for fallback, including when the explicit
`lidar_classify_sides` argument is false. Without fusion, the planner topic
and pairing/side-inference choices retain their previous behavior. Confirmed
orange cones keep their LiDAR side/unknown namespace in planning, including
during camera loss. Their physical color remains orange on the inspection map;
finish and exit-lane cones are not removed from the acceleration path.

All node settings are exposed with `fusion_` prefixes; color thresholds and
minimum area reuse `cone_color_*` with or without the debug classifier.
For example, add `fusion_pixel_margin:=3 fusion_max_color_range_m:=12`.
`fusion_camera_max_age_sec` defaults to `0.5` ROS seconds; after this interval
without a usable camera match, the timer republishes the LiDAR fallback even
without a new map. Missing/ambiguous matches use the current LiDAR side sooner.
See the [fusion contract and complete parameter table](../lhr_perception/README.md#cameralidar-inspection-map).
Launch tests cover disabled behavior, invalid combinations, and typed defaults
and overrides with both estimators. The synthetic image-and-TF-to-planner
integration runs the fusion and track builder cores on messages. The node's
[shell gtest](../lhr_camera_lidar_fusion/README.md#tests) covers its topics,
TF and timer. These tests run in the isolated Docker environment. Manual camera-color and autocross/EKF visuals were also
confirmed; the [validation record](#fusion-planner-validation-2026-11-01) states
the remaining limits.

### Compressed images for Foxglove

With `foxglove:=true`, each image this launch publishes also gets a
`sensor_msgs/msg/CompressedImage` copy at `<topic>/compressed`. Those are the
names the car's ZED wrapper and the recordings use, so the
[master layout](../../foxglove/README.md#master-layout) works live without
editing topics. There is no separate argument; the copies follow `foxglove`.

| Raw topic | Copied when |
| --- | --- |
| `/lhr/sensor/zed2i/{left,right}/image_rect` | `enable_stereo_camera:=true` |
| `/lhr/perception/cone_colors/debug_image` | also `enable_camera_color_classifier:=true` |

One `image_transport` `republish` node per topic does the JPEG compression with
`compressed_image_transport`'s defaults. Jazzy's republish subscribes to its
raw input only while the copy has a subscriber, and the stereo bridge is lazy
too, so an image nobody watches costs nothing beyond rendering. On red-mesa
(2026-12-07) an idle node used 0.1% of a core; with `ros2 topic hz` attached,
encoding at the 11 to 13 Hz the cameras reached in wall time took 12% to 22%.
The nodes leave `use_sim_time` off, since following `/clock` (about 900 Hz)
cost each one 7% while idle. To do the same by hand:

```bash
ros2 run image_transport republish --ros-args \
  -p in_transport:=raw -p out_transport:=compressed \
  -p qos_overrides./lhr/sensor/zed2i/left/image_rect.subscription.reliability:=best_effort \
  -r in:=/lhr/sensor/zed2i/left/image_rect \
  -r out/compressed:=/lhr/sensor/zed2i/left/image_rect/compressed
```

Jazzy takes the transports as parameters, not Humble's positional arguments.
The compressed plugin advertises `out/compressed`, so that is the name to
remap. Both sources publish best effort and republish subscribes reliable by
default, which matches no publisher, hence the QoS override.
`test/test_foxglove_images.py` pins which branches start which copies and
checks that every `/compressed` topic in `lhr_master.json` is among them.

## Stereo validation

### Disabled-camera rendering regression

Checked on 2026-10-20 for [#123](https://github.com/LonghornRacingElectric/lhre/issues/123)
in the Apple Silicon Docker/Colima environment (6 CPUs, 8 GiB, software OpenGL).
Both runs used `track_style:=oval perception:=lidar estimator:=ekf`,
`gui:=false rviz:=false enable_metrics:=false enable_stereo_camera:=false`.
After 10 simulation seconds of warmup, `/lhr/lidar/points` header timestamps
were measured for about 90 simulation seconds:

| Model | LiDAR rate | Longest gap | Gazebo camera topics |
| --- | --- | --- | --- |
| Previous committed model, cameras always present | 6.26 Hz | 1.30 s | 4 |
| Camera-free default model | 7.97 Hz | 0.70 s | 0 |

The fixed run had no ROS camera messages either. These are same-session
measurements; absolute rates depend on host load and software rendering.
An enabled-stereo run delivered both 1280x720 RGB streams and both calibration
streams. Intrinsics, the right projection's baseline, and both optical
transforms from `base_link` and `map` passed runtime checks.
The full workspace build and 248 tests passed, including enabled/disabled
launch selection in both perception and estimator modes, shutdown cleanup,
and rejection of either stale generated SDF. Both models passed `gz sdf -k`.

### Original stereo interface check

Checked on 2026-10-11 in the repository's Ubuntu 24.04 / ROS 2 Jazzy /
Gazebo Harmonic Docker image on Apple Silicon with software OpenGL:

- Full workspace `colcon test`: 208 tests, no errors/failures/skips.
- Generated model passes `gz sdf -k` and the model freshness check.
- Launch evaluation covers enabled/disabled/default stereo across both
  perception modes and truth/EKF estimation; 15 stereo integration tests pass.
- A stationary dynamic vehicle in a zero-gravity target scene yielded 100
  exact-timestamp sets of both 1280x720 RGB images and both calibration messages.
  Intrinsics, distortion/rectification, optical headers, and baseline passed.
  Both optical frames were reachable from `base_link` and `map`.
- The original oval track with LiDAR perception and EKF yielded another 100
  matching image/calibration sets with optical TF reachable from `map`.
  RViz displayed both rendered cone views.
- A 1 m green target face at 5 m yielded 11 px horizontal disparity against
  10.76 px predicted, with zero vertical disparity. RViz showed both images
  and a valid map fixed frame.

The 100 paired sets took 20.94 wall-clock seconds including startup. This
measures matched-set delivery through the checker, not sensor generation
frequency; dropped samples and software rendering limit throughput. Target
scene statistics reported a real-time factor near 1 after startup. The
oval/EKF run delivered 100 matched sets in 30.36 wall-clock seconds with
RViz active. After RViz and the checker stopped, Gazebo reported no image
subscribers, confirming the lazy bridge disconnected. Physical
calibration, rolling shutter/exposure effects, and performance on the eventual
compute platform remain unvalidated. This is camera-interface acceptance,
not validation of camera-based cone detection or driving behavior.

On the stationary target fixture (`test/stereo_target.sdf`), Gray measured
11.0 px horizontal disparity at the 1.125 m rig height and 5° down,
against 10.80 px predicted. The target spanned rows 275–364 in both eyes
and its centre was at row 319.5 (320.8 predicted). The 1.150 m rig and
target moved up together by 25 mm, and the same measurement at that height
on 11/29 gave the same result: 11.0 px against 10.80 px predicted, rows
275–364 in both eyes, centre row 319.5.
[Gray's review](https://github.com/LonghornRacingElectric/lhre/pull/246#pullrequestreview-5987306970).

To repeat the fixture from the ROS workspace on a machine with a display:

```bash
ros2 launch lhr_gazebo gazebo_demo.launch.py \
  world:="$(pwd)/src/lhr_gazebo/test/stereo_target.sdf" \
  enable_stereo_camera:=true auto_go:=false estimator:=truth
```

The fixture disables gravity to hold the dynamic vehicle stationary while
its odometry plugin publishes TF. Its green target front face is at world
x=5.625 m, 5 m in front of the rig center and centred at its height, so
changed mount geometry requires recomputing the measured target distance.
The 10/11 check listed above (11 px against 10.76 px) used the earlier level
mount at x=1.8 m. The 11/19 and 11/29 checks used the 5° pitched rig, where
the face is no longer square to the optical axis.

Camera extrinsics are fixed relative to `base_link`. The existing vehicle
state/TF is planar, so the map-frame camera pose does not fully represent
physics roll/pitch. Future 3D projection/fusion needs a 6-DoF vehicle pose.

## Reference scoring

Metrics uses the actual selected world file, including an explicit `world:=...`
override, as its fixed truth source. The supported generated worlds contain
ordered `cone_blue_N` and `cone_yellow_N` includes. Metrics never uses the
planner's path or feeds this reference back to perception/control.

| Argument | Default | Meaning |
| --- | --- | --- |
| `reference_world` | empty | Empty resolves to the selected world; override only for a matching reference file |
| `reference_closed` | mission/style dependent | False for acceleration, true for circuits; explicit overrides remain supported |
| `off_track_threshold` | `2.0` | Legacy progress-continuity scale, metres; validity uses truth boundaries and the vehicle envelope |
| `start_radius` | `2.0` | Fixed crossing-gate half-width, metres |
| `min_lap_time` | `5.0` | Minimum simulation seconds after driving onset |
| `min_progress_fraction` | `0.98` | Required signed circuit progress |
| `lap_start_speed` | `0.1` | Speed at which driving timing starts, m/s |
| `max_odom_gap_sec` | `1.0` | Maximum gap during a scored circuit |
| `output_csv` | `data/metrics.csv` | Run row, including reference hash and invalidation reason |

Scoring arguments are typed and forwarded in both perception branches and
with truth or EKF estimation. EKF mode scores `/lhr/vehicle/odom_truth`; truth
mode scores the plant-owned `/lhr/vehicle/odom`. Estimates only feed error
measurements. Rows also record the mission the launch actually runs (always
acceleration on the acceleration track), Gazebo's scenario, plant, seed, track style,
waypoints, perception, estimator, selected estimator perturbations, and the
speed limits `pure_pursuit` drives under (`lookahead_dist`, `a_lat_max`,
`v_min`, `v_max`, `max_accel`, `max_decel`), which the gate's reference lap
reads. `reference_closed:=false` scores an open course
without inventing a return segment or a circuit lap. Missing or invalid world
geometry fails rather than silently using a different course. See the
[metrics contract](../lhr_metrics/README.md#reference-and-lap-contract).

Metrics counts conservative geometric contacts against nominal cone bases,
including orange cones, and checks the whole YAML vehicle envelope against the
selected world boundaries. This uses truth poses, not Gazebo contact forces;
see the [scoring model](../lhr_metrics/README.md#footprint-boundaries-and-contacts).

### Fusion planner validation (2026-11-01)

An isolated Docker ROS 2 Jazzy workspace built the 11 packages through
`lhr_gazebo`. `colcon test` for `lhr_perception`, `lhr_track_builder`,
`lhr_gazebo`, and `lhr_vehicle` reported **465 tests, zero errors/failures/skips**.
This includes actual launch parameter evaluation/node startup in truth/EKF
modes and synthetic image/TF callbacks whose classified output travels over
DDS into the planner. The input callbacks are exercised directly in that test;
it does not verify camera/LiDAR ingress QoS or `/clock` delivery by itself.

A separate 40-second stationary oval check used `auto_go:=false`,
`perception:=lidar enable_stereo_camera:=true enable_camera_lidar_fusion:=true`,
truth odometry, software rendering on an isolated virtual display, and no
Gazebo GUI/RViz windows. The observer received 448 images, 985 calibrations,
617 inspection maps, 631 classified maps, and 162 planner paths. Inspection
maps included `blue_cones`, `yellow_cones`, and `unknown_cones`. Occasional
future-TF requests retried while map/path output continued. These are message
counts, not scored color accuracy or a throughput guarantee. The run was
stationary and did not verify moving-track or live camera-interruption behavior.

Celina subsequently confirmed the camera-color visual check in RViz and
reported that the manual autocross/EKF test looked good. This is user-reported
visual confirmation; no scored accuracy or driving metrics were recorded.
A separate outcome for live camera pause/resume has not been recorded here.

Review follow-up: a single late camera image now drops without clearing the
map, confirmed-orange evidence, or dynamic TF. Regression tests cover small
and large delays, duplicate frames, and continued processing of fresh frames;
map and ROS-clock regressions still reset the previous epoch. The affected
ROS suites passed **467 tests, zero errors/failures/skips** after this fix.

### Acceleration orange-geometry correction

The initial fusion planner output excluded confirmed orange cones. On the
acceleration course this removed the finish gate and the exit-lane corridor:
a generated-course regression reproduced a path endpoint at x=72.027 m,
before the 75 m finish. Orange now retains the detector's `left_cones`,
`right_cones`, or `cones` namespace for planning; its physical color remains
orange on the inspection topic. Blue/yellow camera priority is unchanged.

The regression confirms colors on the full generated acceleration layout and
checks that the path continues beyond the finish with both side-classified
and unclassified orange inputs. In a separate headless acceleration/EKF run
with fusion enabled, the mission reached `FINISHED` in 70.7 wall seconds. The
observer saw up to 18 confirmed orange cones on the inspection map, no
`orange_cones` on the classified topic, and planner paths extending to x=96 m.
Final estimated speed was 0.0024 m/s. This was one moving completion check
with safety/metrics disabled, not a repeated/scored MVP gate campaign; the
reviewer's full acceleration gate rerun is still needed.

## Rules-compliant courses

`track_style:=rules_autocross` uses the seeded piece-based
[track generator](../lhr_trackgen/README.md#rules-compliant-autocross).
Generate the matching world with `generate_world.py --style rules_autocross`
and pass its absolute path as `world:=...`. `width_m` (default 3.5) and
`cone_spacing_m` (default 2.0) reach the simplified cone publisher as typed
floats. Match them to the world's `--width` and `--cone-spacing` values.
For this style width is clear space between cone bases; both perception
branches give the planner the corresponding cone-center pairing width.
Legacy styles keep their width conventions and defaults. The generated
ground plane grows when necessary to contain long courses. Existing worlds
within the original 200 m plane serialize unchanged.
Metrics scores the actual world's paired centerline without a style-specific
route shortcut. These courses can expose failures in perception and planning;
passing the geometry checks does not imply the autonomy gate passes.

## Fixed extreme worlds

The [world catalog](worlds/README.md#extreme-autocross-set) provides seven
committed, rules-checked `extreme_*_seed1.sdf` scenes for #212. Select their
style directly through `track_style`; both perception branches retain the
same fixed scene and pairing width, and metrics uses that saved reference.
`generate_world.py --style <name>` regenerates each scene with ten-decimal
XY coordinates and validates its serialized geometry. Other styles retain
their prior precision. Rebuild after regeneration; freshness and geometry
checks run in `lhr_gazebo`'s tests. The catalog lists usage and the intended
failure modes; a valid scene is not a successful autonomy gate run.

## Imported competition worlds

`track_style:=amz_fsg` and `track_style:=amz_fsi` select fixed source layouts
(`seed:=1` only). See [competition data](worlds/competition/README.md) for
provenance, normalization, importer commands and measured envelope flags.
`allow_noncompliant_track:=false` rejects flagged imports by default; set it
to `true` to acknowledge the logged violations, including in acceptance runs.

The world and its hash-bound `.reference.json` must stay together. An explicit
`world:=...` import must use its metadata's `layout_id` as `track_style`.
In `perception:=sim`, `world_cones` replaces the procedural publisher and
publishes only the original physical cones to `/lhr/track/cones`, where
`sensor_sim` applies visibility. Its typed `world_sdf` node parameter derives
from the existing `world` selection rather than a second, independent launch
argument. LiDAR mode does not start this publisher. The inferred centerline
is available only to metrics and viewer truth. Imported nominal width is the
median aligned gate width for auditing, not a planner input. The planner keeps
its normal configured width; procedural width/spacing knobs do not move cones.

## Native IMU noise and bias

Gazebo's physics IMU supplies the EKF; `inertial_sim` still publishes wheel
speeds with `publish_imu:=false`. Native gyro/accelerometer white noise and
startup bias now come from `sensors.imu` in autonomy.yml. See the
[component specifications and assumptions](../lhr_vehicle/README.md#native-gazebo-imu).
The estimator, wheel-speed source, sensor cadence, actuator model and gate
thresholds retain their existing behavior.

**With `plant:=gazebo`, the default, the IMU does not show when the car speeds up**
([#719](https://github.com/LonghornRacingElectric/lhre/issues/719)). The wheel controllers set
the wheel speed in steps, so the acceleration is one pulse of 1 ms, and the IMU reads one
physics step out of ten. In a recorded lap, the car went from 0 to 4.5 m/s, and the sum of the
forward acceleration gave 0.17 m/s. The yaw rate and the lateral acceleration are correct, and
hard braking shows. So use `plant:=fmu`, as the gate does, for each test that needs the forward
acceleration.

- `imu_noise:=false` is the Gazebo default and zeros native
  nominal noise and startup bias for a clean control. Use `imu_noise:=true`
  to opt into the configured errors. The noisy EKF gate failures on the
  Gazebo plant are retained in the
  [validation record](../../../testing/2026-11-08-native-imu/README.md).
- `imu_startup_bias:=false` (default `true`) keeps that white noise and drops
  the startup bias: the launch overlay sets each axis's `bias_stddev` to 0
  here, and `sim_fmu` zeroes its draw on the FMU plant. The Sim v2 gate stack
  runs `imu_noise:=true imu_startup_bias:=false` until gyro-bias estimation
  (#87) lands.
- `gyro_bias:=<rad/s>` adds a signed native z-gyro offset in either mode;
  an explicit bias remains active when nominal noise is disabled.
- `seed:=` selects the track and existing synthetic wheel stream.
  `imu_seed:=<uint32>` (default `1`) independently selects Gazebo's random
  seed. This seeds all native Gazebo sensors, not an isolated IMU stream.
  Matching seeds does not guarantee identical scheduling, trajectories or
  random-number consumption. Use different `imu_seed` values on the same
  track to sample noise and startup bias independently of track geometry.
- Launch-local overlays preserve both standard and stereo sensors and do
  not modify installed SDFs. Concurrent launches do not share mutable models.
- Metrics record `imu_noise`, `imu_seed`, track `seed`, `gyro_bias` and the
  vehicle YAML fingerprint. The launch and metrics defaults match for
  `imu_noise` (`false`) and `imu_seed` (`1`). The FMU uses the same seed value
  for its own IMU error generator. The gate runner assigns a distinct seed to each gated run;
  see the [gate tools](../../../testing/tools/gate/README.md#running).

From the ROS workspace after building and sourcing `install/setup.bash`:

```bash
python3 src/lhr_gazebo/scripts/validate_imu.py data/imu-fidelity-stationary
```

This checks actual bridged six-axis signals while parked: white-noise spread,
startup offsets, clean output, cadence and both signs of `gyro_bias`.
To compare the current gate with identical settings except nominal IMU noise,
run the campaigns separately so an expected failed gate does not suppress the
second run. The gate stack sets `imu_noise:=true` after `EXTRA`, so the clean
campaign runs a copy of the stack without that line, which makes it
diagnostic, never acceptance:

```bash
clean_stack=$(mktemp)
grep -v '^imu_noise:=' ../testing/tools/gate/stack.args > "$clean_stack"
SEEDS="1 2 3" REPEATS=1 ACCEL_REPEATS=1 SKIDPAD_REPEATS=0 GATE_STACK_FILE=$clean_stack \
  OUT="$PWD/data/imu-fidelity-clean" EXTRA="imu_noise:=false gyro_bias:=0.0" \
  ../testing/tools/gate/run_gate.sh
SEEDS="1 2 3" REPEATS=1 ACCEL_REPEATS=1 SKIDPAD_REPEATS=0 \
  OUT="$PWD/data/imu-fidelity-native" EXTRA="gyro_bias:=0.0" \
  ../testing/tools/gate/run_gate.sh
python3 src/lhr_gazebo/scripts/compare_imu.py data/imu-fidelity-comparison \
  --campaign clean=data/imu-fidelity-clean --campaign native=data/imu-fidelity-native
python3 src/lhr_gazebo/scripts/verify_imu_bags.py data/imu-fidelity-bag-check.csv \
  --campaign clean=data/imu-fidelity-clean --campaign native=data/imu-fidelity-native
```

These are bounded diagnostic campaigns. Use the gate runner's full default
seed/repeat/event matrix for a full acceptance claim. Keep safety and sensor
settings identical; any machine-specific timeout override must be applied to
both modes and recorded explicitly. The gate runner cleans up Gazebo/ROS
processes between runs: use a dedicated simulation session.

The comparison retains missing values, failed checks and early stops. Bars
are hatched for any failed gate check, even if the mission finished; a
baseline-only campaign writes an empty CSV and a plot saying no gate rows
were scored. `imu_seed` is blank in historical CSVs that predate the field.
The independent bag checker recomputes timestamp-aligned errors without
reusing the metrics alignment code. An unreadable bag, missing truth or
unknown scored interval produces a failed row with an `error` reason,
without stopping later runs; its exit status remains nonzero if any row
fails. It never invents a lap start or reports missing error as zero. See
the [retained historical evidence and current validation limits](../../../testing/2026-11-08-native-imu/README.md).
