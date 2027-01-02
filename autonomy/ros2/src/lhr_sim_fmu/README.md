# lhr_sim_fmu

Run Orion's full BobLib Modelica vehicle through FMI 2.0 co-simulation.
The upstream CVODE solver advances the model. The existing ROS simulator
interface publishes `/clock`, rear-axle odometry and TF after accepted steps.
The MVS default plant remains kinematic. The Gazebo launcher also supports
`plant:=fmu`, with Gazebo rendering sensors at the FMU pose; its default
remains `plant:=gazebo`. The gate stack selects `plant:=fmu` for every gated
run of the gate and fault runners
([what a gated run needs](../../../testing/tools/gate/README.md#what-a-gated-run-needs)).

## Build and run

Build the artifact in the simulation container, then build the ROS workspace:

```bash
make -C simulation fmu
# In the autonomy ROS container, from autonomy/ros2:
colcon build --symlink-install --packages-up-to lhr_demo
source install/setup.bash
scripts/run_headless.sh plant:=fmu track_style:=oval v_max:=5 timeout_sec:=180
```

Install `fmpy==0.3.32` with pip in a native ROS environment. The autonomy
Docker image includes it after rebuilding. Building the artifact needs
OpenModelica 1.27.1 and CMake from the simulation image; running it does not.
The standard Docker mount resolves the artifact at
`/opt/lhr/simulation/out/fmu/OrionFMI.fmu`. With a native checkout, set
`BOBSIM_ROOT` to the absolute `simulation/bobsim` checkout and
`BOBSIM_VEHICLE` to the absolute `vehicle/vehicle.yml`. An empty `fmu_path`
resolves from `BOBSIM_ROOT` to the adjacent `out/fmu/OrionFMI.fmu`.
The plant refuses a legacy FMU at that default path.

The default is the [Lite FMU](../../../../simulation/docs/fmu.md#lite-fmu). To
skip the build, get the
[ready-made one](../../../../simulation/docs/fmu.md#ready-made-lite-fmu) with
`make -C simulation fmu-download`.

The [legacy FMU](../../../../simulation/docs/fmu.md#legacy-fmu) is the same car
with every suspension joint solved, and it is slower. Build it with
`make -C simulation fmu-legacy` and select it with `fmu_path`. To run the gate
on it, put the argument in `EXTRA`:

```bash
EXTRA="fmu_path:=/opt/lhr/simulation/out/fmu-legacy/OrionFMI.fmu" ../testing/tools/gate/run_gate.sh
```

`run_faults.sh` marks every run with `EXTRA` as diagnostic, so it cannot pass
acceptance. For an accepted fault matrix, add the argument as a line of
[`stack.args`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/tools/gate/stack.args)
instead.

With BobLib `b4a4621`, the Lite FMU passed the same gate as the legacy FMU on
`hil`: 22 of 22 default runs and 71 of 71 fault runs with each FMU
([results](https://github.com/LonghornRacingElectric/lhre/pull/589#issuecomment-8161301719)).
A 20 ms step took a mean of 20 ms with the Lite FMU and 59 ms with the legacy FMU.
The gate drives at 5 m/s, so it does not compare them near the grip limit.
These results are from the tire that the car had before #799. Run the gate again on the
synthetic tire, which has less than half of that grip. On it, the spring brake reaches
4.61 m/s² with each FMU, below its 6 m/s² floor. So the native brake test fails with both,
and the stop distances of the fault runs can fail too.
With BobLib `c0ec9bd`, both FMUs gave the same outputs as the FMUs of that gate, in the
five maneuvers of `make fmu-compare`
([check](https://github.com/LonghornRacingElectric/lhre/pull/589#issuecomment-8142425333)).
BobLib `9568ab8` adds the faster event check (BobLib #138). On a cloud machine, a mean
step of each FMU then takes about a third less time. In the five maneuvers, each FMU
stays within 0.8 mm of the same FMU at `c0ec9bd`.

| Node parameter | Default | Meaning |
| --- | --- | --- |
| `external_clock` | false | Subscribe to Gazebo time instead of using the MVS timer |
| `fmu_path` | empty | Artifact path; adjacent `provenance.json` is required |
| `pedal_gain` | 0.1 | Pedal demand per m/s of speed error |
| `input_ramp` | `false` | Ramp each command over its step; see [Input ramp](#input-ramp) |
| `private_tire` | `false` | Drive on the tire in `vehicle/private/`; see [Private tire](#private-tire) |
| `command_timeout_sec` | 0.5 | Brake toward zero speed after commands expire |
| `ebs_heartbeat_timeout_s` | 0.25 | Heartbeat silence, once armed, that fires the spring brake; see [Brakes](#brakes) |
| `shutdown_open_at_start` | `false` | Start with an open shutdown circuit and the brake on; see [the shutdown circuit](#the-shutdown-circuit). Gazebo sets it with `safety:=true` |
| `publish_sensors` | `false` | Gazebo enables this in EKF mode |
| `imu_noise` | `false` | Enable configured gyro and accelerometer noise and startup bias |
| `imu_startup_bias` | `true` | With `imu_noise`, draw the startup bias; `false` keeps the white noise only |
| `imu_seed` | `1` | Seed the FMU IMU error generator |
| `gyro_bias` | `0.0` | Additional signed z-axis gyro bias in rad/s |
| `wheel_scale_error` | `1.0` | Multiply the four modeled wheel speeds by this value |
| `wheel_speed_noise_std` | `0.05` | White noise on each wheel speed in rad/s, `inertial_sim`'s default |

The MVS launcher exposes `fmu_path`, `fmu_pedal_gain`, `fmu_input_ramp` and
`fmu_private_tire` with typed startup checks in both perception and estimator
modes. It records all but `fmu_path` in metrics. Shared initial pose, clock, odometry and EKF remappings match the
other plants. Changing parameters is a startup operation, not live tuning.

### Private tire

The FMU has the synthetic tire of BobSim, which has less than half of the grip of
a race tire. To drive the car on the team's tire, put its file in
[`vehicle/private/`](../../../../vehicle/private/README.md) and add
`fmu_private_tire:=true` to the Gazebo or MVS launch:

```bash
scripts/run_headless.sh plant:=fmu fmu_private_tire:=true
```

It needs no other FMU. Each tire number is a parameter of the FMU, and `FmuPlant`
sets all of them before the FMU initializes. This works for the Lite FMU, the
ready-made Lite FMU and the legacy FMU. Each one then gives the same outputs, bit for
bit, as an FMU that was built with that tire.

The run uses the grip in the file as it is. It does not scale the tire to the
friction of a road, as the front Ackermann study and BeamNG do. A tire fit holds
the grip of its test rig, which can be higher than the grip of our pavement. So do
not use these runs for limit speeds or braking distances.

The switch is off by default, so that the gate and a shared result never use a
private tire. The metrics CSV records it in the `fmu_private_tire` column, and the
provenance in its `private_tire` entry. Do not share the bags, metrics or logs of a
private run.

## Gazebo clock mode

See the [Gazebo guide](../lhr_gazebo/README.md#fmu-motion) for launch flags,
sensor limitations and observed pose-lag logging. Both perception branches
forward artifact, pedal gain and command timeout with explicit ROS types.
`external_clock=true` cancels the inherited timer and cannot be combined with
`publish_clock=true`. The first positive Gazebo clock stamp anchors native
FMU time zero. Each complete 20 ms interval advances the plant once; duplicate
clock samples do nothing. Odometry and TF carry the accepted integration time,
which never exceeds the received clock. Rewinding the world fails the node;
restart the launch to create a fresh FMI instance.

The fixed-step catch-up loop preserves elapsed simulation time; it is not a
real-time speed guarantee. There is no second `/clock` publisher in FMU Gazebo
mode. Each accepted external-clock step publishes its applied bicycle-model
steering angle on `/lhr/vehicle/steering_measured` (`sensor_msgs/JointState`),
stamped at the same integration time as odometry. Initial pose comes from the world's saved vehicle spawn.

## Gazebo timing report

Gazebo FMU mode now defaults to `fmu_lockstep:=true`. The coordinator pauses
simulation time while the plant solves and its pose is sent to Gazebo. It
allows the next interval only after that handshake. `fmu_step_sec:=0.02`
sets both the plant integration interval and the coordinated physics batch.
It must be a positive integer multiple of the world's physics step and less
than 0.1 s. Missing states, failed control/pose requests and backward time
jumps fail the run. `fmu_lockstep:=false` selects the earlier asynchronous
comparison mode. MVS behavior and the default Gazebo dynamics plant are unchanged.

`/lhr/sim/fmu_step_timing` publishes one JSON record per accepted step. Its
wall duration includes the driver adapter, native FMI call and output mapping;
it excludes waiting for Gazebo and rendering. Slow steps are reported, not
hidden. The report shows their mean, nearest-rank p95, maximum, deadline
misses and simulated seconds per plant-compute second. Its observed real-time
factor also includes the coordinator and Gazebo overhead.

Start the observer before the launch, in separate terminals with the same
`ROS_DOMAIN_ID` and the workspace sourced:

```bash
ros2 run lhr_sim_fmu timing_report --seconds 135 \
  --output data/fmu-timing/cameras-off.json
# Other terminal, with a display available to the renderer:
timeout -s INT -k 15 130 ros2 launch lhr_gazebo gazebo_demo.launch.py \
  plant:=fmu perception:=lidar estimator:=ekf safety:=true \
  safety_lidar_timeout_s:=1.5 gui:=false enable_metrics:=false keep_lapping:=true
```

The 1.5 s LiDAR watchdog is the existing CPU-rendering diagnostic setting;
the launch default remains 0.3 s. It does not change the 0.1 s pose-age
acceptance limit.

Repeat with observer `--stereo` and launch `enable_stereo_camera:=true`.
For the gate's `lidar_source:=mid360`, also pass observer `--lidar-source mid360`:
pose-age acceptance must use Gazebo's rendered `/lhr/lidar/gazebo_points`,
not the synthetic caster's `/lhr/lidar/points`. A missing selected stream fails.
Reports include artifact provenance and raw timing/pose-age samples. Keep
these files in ignored run-data storage. `timing_passed` requires measured
4–5 m/s motion, an explicit FMU clock origin, each selected sensor stream,
no unmatched frames after its first observed accepted integration step, and a maximum observed age below 0.1 s. A missing stream or an empty
speed band fails; a slow solver can pass when simulation time waits for it.
Frames before the first observed accepted integration step are retained and
counted as `pre_start`. This excludes the initial two-tick clock handshake
and sensor frames rendered before any FMU step is available. The boundary
is the recorded clock origin plus the first observed accepted FMU time. A missing timebase
fails acceptance.

This checks the sampled pose-age diagnostic from the Gazebo guide, not
per-ray/per-pixel sensor truth or a full driving gate. The gate scores the
same per-frame records from every run's bag
([gate tools](../../../testing/tools/gate/README.md#fmu-pose-lag)).
`fmu_pose` publishes a frame's record once Gazebo's next pose sample has
reached it, so records can trail their frames by one FMU step.

### Mac container result (2026-11-06)

Two autocross seed-1 measurements used 135 s observer windows and 130 s
launch deadlines, including shutdown. Both used LiDAR/EKF, the gate's default
5 m/s speed limit, `fmu_lockstep:=true` and `fmu_step_sec:=0.02`. Each launch
used a different automatically generated Gazebo transport partition. Both
passed the sampled timing check. Safety stayed enabled with the existing
1.5 s CPU LiDAR watchdog override. The 0.3 s default still tripped
`LIDAR_STALE` in an earlier READY run; that stationary report failed its
unmeasured-speed check. This work does not establish sensor throughput or
fix that separate freshness failure.

| At 4–5 m/s | Cameras off | Stereo on |
| --- | --- | --- |
| Accepted steps in speed band | 849 | 968 |
| Plant call mean | 26.24 ms | 27.51 ms |
| Plant call p95 | 47.27 ms | 50.54 ms |
| Plant call maximum | 95.35 ms | 241.11 ms |
| Calls over the 20 ms interval | 511 | 615 |
| Plant-compute speedup | 0.762x | 0.727x |

Overall observed simulation/wall-time ratios were 0.230x with cameras off and
0.247x with stereo on. These include startup, waiting and driving.

| Sensor pose-age observations | Count | Mean | Maximum |
| --- | --- | --- | --- |
| Cameras-off LiDAR | 137 | 19.00 ms | 19.00 ms |
| Stereo-on LiDAR | 139 | 19.00 ms | 19.00 ms |
| Stereo left | 362 | 28.64 ms | 38.00 ms |
| Stereo right | 350 | 28.10 ms | 38.00 ms |

No post-bootstrap observations were unmatched. The stereo report retained
1 LiDAR, 4 left-image and 3 right-image bootstrap frames as `pre_start`.
Pose age is sampled from Gazebo's model-pose observations; camera observation
age can add up to 19 ms. These are bounded timing measurements, not a lap,
a full gate pass, a guaranteed real-time rate or per-pixel sensor validation.
These runs predate the modeled IMU and wheel speeds (#205), and the native
pull-away solver failure is independent of them.

Those runs used artifact `fe1aadc873f7852993faf0691467093d78e83f9730f4efc52f79f83ceed2328b`,
BobSim `f58f932`, BobLib `75b6e03` and canonical vehicle hash
`c4dc19eb29749755054802385e6930261e6ec3720bc7e4730fb217cdc4acaaa0`.
The JSON reports retain complete artifact provenance, timing samples and pose
samples in ignored `data/issue203/` storage. Both runs kept the same settings;
no solver tolerance or model input was changed to meet the pose-age limit.

### Mac container result (2026-11-28)

Both autocross seed 1 runs passed the timing check at 4–5 m/s. The launch
used a 5 m/s speed limit, a 20 ms FMU step, and lockstep. The observer
measured the rendered Mid-360 cloud and ran for 215 wall seconds per run.
Stereo was the only launch setting that differed between the two runs.
Camera LiDAR fusion was off in both runs. Safety used the
`safety_lidar_timeout_s:=1.5` setting for CPU rendering.

| Measurement | Cameras off | Stereo on |
| --- | ---: | ---: |
| Accepted steps at 4–5 m/s | 1,715 | 1,930 |
| Mean plant step at 4–5 m/s | 27.91 ms | 27.00 ms |
| p95 plant step at 4–5 m/s | 47.69 ms | 49.45 ms |
| Maximum plant step at 4–5 m/s | 91.70 ms | 159.92 ms |
| Plant steps over 20 ms at 4–5 m/s | 1,176 | 1,196 |
| Observed real-time factor | 0.230x | 0.251x |
| Maximum LiDAR pose age | 19 ms | 19 ms |
| Maximum stereo pose age, each camera | — | 38 ms |

Gazebo waited for each accepted FMU step. Pose age stayed below the 100 ms
limit on all measured streams. The observer counted zero unmatched frames
after bootstrap in both runs.

The test used OrbStack on Apple Silicon, native Linux arm64 containers,
and the Mesa llvmpipe renderer. The FMU used BobSim `999dc84`, BobLib
`2935955`, and vehicle bundle `orion-baseline-3` with the TTX25 dampers.
The FMU hash was `be13afcfdeb930ec9241afc5ad9f6910398d4cb83ce06a595801fb9dddde6487`.
The local run directory `data/issue203-mac-2026-11-28/` contains the JSON
reports, launch settings, and full provenance.

## Vehicle and command contract

[The build](../../../../simulation/docs/fmu.md) uses the single canonical
`vehicle/vehicle.yml` and tire files. It supports Orion's bellcrank/stabar
front and rear axles. It binds the generated record to the driver-input-only
VehicleFMI entry point. Driver, VCU, motor, battery, brakes, tires and chassis
remain inside the full model. It does not use VehicleSim's built-in maneuver.

The speed adapter applies exclusive accelerator/brake pedals in [0, 1].
`fmu_pedal_gain` is a proportional driver gain, not a commanded acceleration.
The brake pedal is capped at regen and the spring brake overrides both
pedals; see [Brakes](#brakes).
The P-only driver can settle below the requested speed, and brake demand
fades as speed approaches zero. Stops can take longer than in the kinematic
plant; do not reuse its stopping-distance baseline.
The driver uses the model longitudinal velocity as ideal speed feedback.
Speed-sensor errors in this actuation loop are not modeled.
Road-wheel steering uses the rack travel that BobSim gives for the canonical
vehicle (`car.py`), and the rack travel per handwheel revolution. YAML
steering angle/rate and speed limits bound requests. Actuator response remains
inside Modelica. No state is clamped to zero at rest, so settling and small
creep remain observable.

The wrapper uses the rear axle midpoint (y=0 at the nominal wheel-center
height), projected into XY. It exports heading and twist from the chassis
frame. The loader checks that reference against the canonical vehicle.
Odometry and TF stay planar. Roll, pitch, heave, steer, wheel spin and
spring travel go out separately, for the viewer only
([body and wheel motion](#body-and-wheel-motion)). One fixed map transform places the native start at the requested
ROS pose. The adapter does not integrate yaw rate or velocity to invent pose.
In MVS mode the simulation clock starts at ROS time 1 s, while the FMU starts at 0 s;
accepted step increments are identical.

The loader rejects an altered artifact, and one that this checkout would build
differently ([when to rebuild](../../../../simulation/docs/fmu.md#when-to-rebuild)).
It publishes the complete manifest plus the autonomy
vehicle hash on transient-local `/lhr/sim/provenance`. Keep that message or
the manifest with study outputs; CSV alone does not carry the FMU hash.
`bobsim_sha`, `vehicle_sha256` and `tires` in the manifest are from the build.
The checkout can be newer, and the plant reads the steering curve from it. So
`autonomy_vehicle_sha256` and the lhre commit name the inputs of a run.
The plant reads the BobLib commit with Git. It trusts only that path for the
command, so a container can read a host-owned mount.

## Brakes

Orion brakes with rear regen in normal driving. Its emergency brake (EBS)
is a spring preloading the pedal behind a front line valve that opens when
the hardware safety loop drops
([on-car architecture](../../../docs/plans/on-car-architecture.md)). The
plant models both on the FMU's inputs, not in pursuit, so the controller's
command and the car's response stay separate
([#199](https://github.com/LonghornRacingElectric/lhre/issues/199)). The
numbers are the requirements in `lhr_vehicle`'s
[`brakes`](../lhr_vehicle/README.md#brakes): regen gives at most
3 m/s², and the spring brake comes on after its whole 200 ms reaction
allowance, sized to just clear its 6 m/s² floor. These are close to the
slowest stops the car is allowed to make, which is what the fault matrix's
stop-distance formula assumes.

The FMU's only brake input is the friction pedal. Its VCU has a regen path,
but the build compiles it off (`vcu.enableRegenerativeBraking` is false).
BobLib scales the pedal to one combined torque,
`pVehicle.controller.mechanicalBrakeTorqueLimit` (1500 N·m in the 11/29
artifact; `pVehicle.pVCU.…` in older exports), and splits that torque by
the compiled front bias, `pVehicle.brakes.frontBrakeBias`. The loader reads
the start values of both from the artifact. It refuses an artifact that
lacks them, has regen on, or has a bias that differs from
`vehicle/vehicle.yml`. Both brakes are therefore pedal torques sized
as mass × deceleration × wheel radius. The mass comes from the FMU's own
vehicle file: every body, the driver that BobSim keeps in the model, and
the tires, halfshafts, differential and motor rotor referred to the wheel.
The provenance message records the sizing under `brakes`.

- **Service braking.** The proportional driver keeps its gain, but its brake
  pedal stops at the regen torque. When the mission completes, pursuit
  commands speed 0 at once, and it does the same in `EMERGENCY`; the
  plant's command timeout does too. Each of these is a speed step, so it
  now brakes at 3 m/s², and a stop after the finish takes about v²/6 m. The
  11/29 gate stops of 4.38 m (autocross) and 4.20 m (acceleration) match
  that. Before, the pedal asked for several times the grip of the tires.
- **EBS.** When the EBS fires, the accelerator and the regen go to zero at
  once, because the open loop removes torque enable. Nothing brakes for
  `ebs_reaction_s`. Then the pedal holds a fixed spring torque until a
  reset. The controller's command has no effect during this time. The
  torque is sized for `EBS_SIZING_MARGIN` (1.05) times `ebs_decel_mps2`,
  6.3 m/s² on paper. Sized exactly for the floor, the 11/29 artifact gave a
  5.956 m/s² mean, because the vehicle file misses some of the inertia the
  brakes spin down. The 5% covers that error, the way a spring is sized to
  clear its floor. The plant does not regulate on the measured
  deceleration: a real spring cannot, and doing so would hide a sizing
  error. A sizing error larger than the margin shows up as a native test
  failure.

The interface has one pedal and a compiled axle split, so there are these
approximations:

- Regen acts on the rear axle, but the sim's service brake puts 84% of its
  torque on the front. Straight-line stops match. Braking in a corner is
  more stable in the sim than on the car. Rear-only regen is the reason
  that requirement SB5 caps it.
- The spring brake acts on the front circuit only, but the sim's EBS puts
  16% of its torque on the rear. The total deceleration and the stop
  distance match. The front wheels have more lockup margin in the sim.
- The model does not include regen fade near standstill (an open check on
  VCU behavior below about 5 km/h) or the regen limit at high state of
  charge.
- The EBS torque starts as a step after a dead time. It is not a pressure
  rise.

Follow-up: the artifact already carries what a closer model needs. With
`vcu.enableRegenerativeBraking` on, `pVehicle.controller.regenTorqueLimit`
(220 N·m at the motor) and `regenBrakeBlend` would put service braking on
the rear motor, and a front bias of 1.0 would make the EBS front-only.
They are fixed parameters, not inputs: the session could set them before
initialization, or a rebuild could bind them. Either way needs a check that
the VCU honors them under pedal control. Until then the pedal cap above
stands in.

### What fires the EBS

On the car, the hardware loop opens. The plant stands in for that loop
([`brakes.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_sim_fmu/lhr_sim_fmu/brakes.py)).
It reads what the stack publishes, and the reason goes on the report:

| Reason | Input | Why |
| --- | --- | --- |
| `safety_latch` | `true` on `/lhr/mission/emergency` | `safety_node` maps a latched fault onto the loop |
| `mission_emergency` | `EMERGENCY` on `/lhr/mission/status` | The emergency state is the EBS state |
| `heartbeat_lost` | No `/lhr/safety/heartbeat` for `ebs_heartbeat_timeout_s` | The watchdog catches a dead or hung `safety_node` |
| `mission_finished` | `true` on `/lhr/mission/hold_brake` | A finished car stands still, and the EBS must hold it (DO.1.1.1) |
| `remote_stop` | `true` on `/lhr/sim/remote_stop` | The relay of the remote stop opens the circuit, and the stack sends nothing ([below](#the-shutdown-circuit)) |

A lost heartbeat brakes with everything the car has, the spring brake
included. That is the intended design (Gray, 11/29), not a stand-in. The
[on-car architecture](../../../docs/plans/on-car-architecture.md) still
has the VCU watchdog only drop torque enable when the Jetson heartbeat
stops, which lets the car coast, while only the relay chain opens the
front valve. That page has to be reconciled with ELC so the car brakes
too. No hardware number exists for the watchdog yet, so the 0.25 s default
is the gap that `mission_manager` already refuses at arming: five missed
beats at 20 Hz. The latch and the watchdog
count only in `READY` and `DRIVING`. `safety_node` and `mission_manager`
use the same rule, so the tail of a trip after a reset cannot brake the
next run. The last mission status persists, so a dead `mission_manager`
still counts as armed. After `MISSION_STALE`, the latch stops the car on
this plant: on 12/20 the spring brake fired on `safety_latch` in all six
`mission_kill` runs of the fault matrix. On the Gazebo plant, `joint_cmd_adapter` stands in for
the same watchdog
([heartbeat stop](../lhr_gazebo/README.md#heartbeat-stop),
[#290](https://github.com/LonghornRacingElectric/lhre/issues/290)). The
watchdog arms on the first heartbeat. Without `safety:=true`, only an
`EMERGENCY` status or a finished run fires the EBS.

A clean run fires the EBS one time, with the reason `mission_finished`, after
the car stops at the end. The request counts only in `DRIVING` and `FINISHED`.
With speed 0 as the only command, the pedal fades to zero near standstill, and
the stopped car rolled up to 1.0 m in 30 s. With the EBS on, the pedal holds the
car. If an emergency then ends `FINISHED`, the EBS stays on and the reason stays
`mission_finished`, because the plant reports the first reason. The
[gate](../../../testing/tools/gate/README.md) fails a clean run without this
record, and a run with any other record.

The loop stays open until `mission_manager` goes to `OFF`: from `EMERGENCY` or
`FINISHED` on a reset, or from `READY` when the heartbeat stops there. A lost heartbeat
in `DRIVING` also sends `mission_manager` to `EMERGENCY`, at the same 0.25 s
limit, so the reason can be `heartbeat_lost` or `mission_emergency`. A
heartbeat that comes back does not close the loop. Each change goes
to the log and to transient-local `/lhr/sim/ebs` as JSON (`engaged`,
`reason`, `fmu_time_sec`, `speed_mps`). Each record on
`/lhr/sim/fmu_step_timing` also carries `ebs`, the reason or null.

#### The shutdown circuit

The plant reports what the car will measure
([#649](https://github.com/LonghornRacingElectric/lhre/issues/649)), after each step:

- `/lhr/vehicle/shutdown_closed` is `false` while a contact is open that the stack
  does not open itself. The reasons in the table above do not change it, but for
  `remote_stop`.
- `/lhr/vehicle/brake_applied` is `true` while the spring brake holds, so 0.2 s after the
  circuit opens (`ebs_reaction_s`).

[`mission_manager`](../lhr_mission_manager/README.md#the-shutdown-circuit-and-the-brake)
wants to see the brake work before `READY`. So with `shutdown_open_at_start`, the plant
starts as a car after power on, with the circuit open and the brake on. It closes the
circuit 2 s after the first mission status, as the crew does. This opening makes no record
on `/lhr/sim/ebs`, because it does not stop a car that drives.

When the relay of the remote stop closes again, the brake releases only if
`mission_manager` did not go to `EMERGENCY`. The fault case
[`remote_stop`](../../../testing/tools/fault_injection/README.md) tests that it did.

The watchdog counts plant time, as the command timeout does. In lockstep
mode the plant reads each heartbeat before the next step. With
`fmu_lockstep:=false`, a slow plant can do several steps for one clock
message, and it can read a live heartbeat as late.

## Modeled IMU and wheel speeds

With `plant:=fmu estimator:=ekf`, Gazebo launch enables the FMU sensor publisher.
Run `make -C simulation fmu` to rebuild older artifacts with sensor outputs.
The node publishes the following messages at each accepted FMU step, both
stamped with the step's odometry time.

| Topic | Type | Frame | Values |
| --- | --- | --- | --- |
| `/lhr/imu/data` | `sensor_msgs/Imu` | `imu` | Specific force in m/s² and angular rate in rad/s, on all three axes |
| `/lhr/sensor/wheel_speeds` | `sensor_msgs/JointState` | `base_link` | Hub speed in rad/s for `fl`, `fr`, `rl` and `rr` |

The FMU evaluates the IMU at the chassis link origin, where the Gazebo model
also puts it: half the wheelbase forward of the rear axle and `chassis_z_m`
up (0.7747 m from `vehicle.yml`, 0.35 m from `autonomy.yml`). A reading there carries the
centripetal and angular-acceleration terms of that 0.775 m lever arm, so it
is not a `base_link` reading, and the message says `imu`. The node puts
`base_link -> imu` on `/tf_static` at that offset with no rotation, the design
mount; the model's body roll and pitch stay inside the FMU, as they do for the
rendered sensors. The EKF reads only `linear_acceleration.x` and
`angular_velocity.z` and ignores the lever arm, as its
[README](../lhr_state_estimation/README.md#not-done-yet) records, so the
frame changes nothing it computes. The readings are in the body axes (x
forward, y left, z up) and include gravity, so a car at rest reads +9.81 m/s²
on z. The IMU message marks orientation unavailable. The wheel rates come
directly from the hubs, slip included; a forward-rolling wheel is positive.

`imu_noise:=true` uses the gyro and accelerometer settings in `autonomy.yml`.
The FMU draws a fixed bias for each axis at startup and independent white noise on each sample.
The noise bandwidth is the smaller of the configured bandwidth and half the FMU sample rate.
At the default 20 ms step, that limits the bandwidth to 25 Hz.
The message covariance describes the white noise. The startup bias stays fixed for the run.
`imu_startup_bias:=false` zeroes that bias but still draws it, so the seed's
white noise is the same either way; the Sim v2 gate runs that way until the
EKF estimates bias (#87).
`imu_seed` repeats the FMU error sequence. `gyro_bias` adds a signed z-axis offset with noise on or off.
`wheel_speed_noise_std` (default 0.05 rad/s, `inertial_sim`'s value) adds
independent white noise to each hub speed after `wheel_scale_error`. Its
stream is seeded from `imu_seed` too, separately, so wheel noise never shifts
a seed's IMU draws. The noise and bias model is
[`sensors.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_sim_fmu/lhr_sim_fmu/sensors.py),
which has no ROS dependency, so `test_sensors.py` pins it without a ROS
graph or the native FMU.
Metrics record the IMU settings; FMU provenance records those and the wheel noise.

## Body and wheel motion

The node publishes `/lhr/vehicle/joint_states` (`sensor_msgs/JointState`)
at every accepted step and at the initial state, stamped like odometry, in
every mode. `vehicle_scene` turns it into one TF frame per CAD part, so
Foxglove shows the body roll, pitch and heave, the suspension follow the
springs, and the wheels steer and spin
([moving parts](../lhr_vehicle_viz/README.md#moving-parts-in-foxglove)). It is
its own topic, not TF, because this node's `/tf` becomes `/tf_truth` in EKF
mode, and recordings drop `/tf_truth`. Every value is at true scale.
Nothing in the driving stack reads it.

| Joint | Unit | From the FMU | Stand-in when the artifact lacks it |
| --- | --- | --- | --- |
| `body_heave` | m | `heave` minus its first sample | 0 |
| `body_roll` | rad | `roll` | 0 |
| `body_pitch` | rad | `pitch`, positive nose down | 0 |
| `steer_fl`, `steer_fr` | rad | `leftSteerAngle`, `rightSteerAngle`: each wheel's heading relative to the body, positive left | The applied bicycle angle, on both |
| `spin_fl` to `spin_rr` | rad | `wheelSpinAngleFL` to `RR`, unwrapped, growing when rolling forward | The trapezoidal integral of `wheelSpeedFL` to `RR` |
| `travel_fl` to `travel_rr` | m | First sample of `springLengthFL` to `RR` minus the current one, positive in bump | None: left out of the message, and `vehicle_scene` derives it from the body |

`roll` and the steer angles come from BobLib's `VehicleFMI`, so every
artifact has them. `pitch`, `heave`, the spin angles and the spring lengths
come from the wrapper since the #454 rebuild
([FMU build](../../../../simulation/docs/fmu.md)). The plant reads whichever
of these outputs the artifact has, refuses one with the wrong unit, and logs
the missing ones once, so the two changes can land in either order. The
wrapper defines roll and pitch as REP-103 angles of the chassis frame and
heave as the rise of the rear-axle reference point, so roll and pitch turn
the body about that point.

Heave and travel are measured from the first sample, the car at rest, so
the drawn car at rest is the CAD's design pose rather than the FMU's
settled one. Travel is the one joint with no stand-in: a zero would hold
the springs still while the body rolled, so the corners would tilt with
the body and lift the wheels off the road. The node publishes a corner's
`travel_*` only when the artifact has its spring length, and the viewer
then solves the travel that keeps the wheel at its design height. The integrated spin drifts: on a 10 s drive of the 12/7 artifact it
was 0.84 rad off the exported angle after braking, which is why the
artifact exports the angle. Either way a wheel turns up to about 84 degrees
per 20 ms step at 15 m/s, so the wheel meshes carry one stripe that cannot
alias.

On the 12/7 artifact through settle, launch, a steady 1.6 rad handwheel
turn and braking (BobSim `999dc84`, vehicle `06295995`), roll reached 1.85
degrees, braking pitch 1.46 degrees and heave -11 to +24 mm, and a spring
length spanned up to 26 mm. In the left turn the left (inside) wheel
steered 0.388 rad and the right 0.423 rad. The same drive on the 11/29
artifact gave the same roll and steer, so the new outputs leave the model
unchanged. The 12/8 rebuild on BobSim `eed0aba` and BobLib `f3d2ccb`
(#418) has the same outputs. On the same 14 s of inputs its viewer outputs
moved by at most 0.19 mm of spring length and heave and 0.03 degrees of
roll, all under braking, where the front-left wheel locked at a slightly
different time. It ran 2.2 times faster.

### Body pose for the sensors

The node also publishes `/lhr/sim/body_pose` (`nav_msgs/Odometry`, `map` to
`body`, pose only, twist unset) at every accepted step and the initial
state, stamped like odometry. It is the planar truth pose carried by the
body: roll and pitch turn it about the rear-axle reference point, at
`vehicle.yml`'s wheel radius above the rear axle, and heave lifts it, with
the `body_roll`, `body_pitch` and `body_heave` values above
(`body_pose.py`, which has no ROS). At rest it coincides with `base_link`, so
a sensor mount from `autonomy.yml` is also its mount on the body. Gazebo's
sensor rig and the Mid-360 caster ride it
([the sensor rig](../lhr_gazebo/README.md#the-sensor-rig)). Odometry, TF and
the estimator stay planar. Like the joints it is a topic, not TF.

The body moves only when the artifact exports both `pitch` and `heave`.
Without them, as on the 11/29 artifact, the pose stays planar even though
`roll` is there, since a body that rolled but never pitched or heaved would
be half a model. The node logs that once. `body_motion:=false` (launch
argument `fmu_body_motion`) keeps it planar on any artifact. Provenance
records the setting.

### Stuck tilt

A car at rest sits level on its springs. In 41 healthy FMU gate runs on
12/8, the body tilted at most 0.044 degrees while the car stood still and
at most 0.30 degrees while it drove. Two runs did not settle:
`autocross_s5_r1` of one campaign and `autocross_s1_r1` of the next. After a
step in the FMU's suspension state, the body held about 0.69 degrees of
pitch with the car stopped, and the Mid-360 saw the ground as cones
([#462](https://github.com/LonghornRacingElectric/lhre/pull/462)). The same
course on the same artifact gave a level car in other runs. Driven alone
with one run's exact inputs, the FMU repeats the step. It comes when
OpenModelica fails to solve the rear anti-roll bar's kinematic loop, and
one extra output read at the start is enough to make it go away. So it
depends on the solver's history, not on the driving.

The node watches for this (`stuck_tilt.py`, which has no ROS). An episode
starts when roll or pitch stays above `stuck_tilt_deg` while the FMU's speed
stays below `stuck_tilt_speed_mps` for `stuck_tilt_hold_s`. The node logs
one warning for each episode. The episode ends when the car moves or the
tilt drops to the limit. The node does not change the tilt. The sensors and
perception still see what the FMU gives.

| Parameter | Launch argument | Default |
| --- | --- | --- |
| `stuck_tilt_deg` | `fmu_stuck_tilt_deg` | 0.25 degrees |
| `stuck_tilt_speed_mps` | `fmu_stuck_tilt_speed_mps` | 0.1 m/s |
| `stuck_tilt_hold_s` | `fmu_stuck_tilt_hold_s` | 2.0 s of FMU time |

0.25 degrees is more than five times the healthy tilt at rest and about a
third of the stuck tilt. 0.1 m/s is the gate's own standstill speed. The
hold keeps a single sample from counting.

`/lhr/sim/stuck_tilt` (`std_msgs/String`, latched) carries the count as
JSON: `episodes`, `worst_deg` (the largest tilt in any episode, in degrees),
the current roll and pitch, and the limits. The node publishes it at
startup, at each change and once each FMU second. The gate records it and
fails a run with an episode
([gate](../../../testing/tools/gate/README.md#stuck-tilt)).

## Verify wheel slip and sensor routing

Build the FMU and source the ROS workspace. From `autonomy/ros2`, run:

```bash
slip_dir="$(mktemp -d)"
LHR_TEST_FMU=/opt/lhr/simulation/out/fmu/OrionFMI.fmu \
  python3 -m pytest src/lhr_sim_fmu/test/test_native_fmu.py \
  -k hard_braking --basetemp="$slip_dir" -q
find "$slip_dir" -name fmu-slip.csv
```

Use the built artifact's path on your machine. The test uses raw model signals and records `fmu-slip.csv` in its pytest temporary directory.
It engages the spring brake after the cruise phase and leaves the speed request at 5 m/s.
Plot `truth_mps` and `rear_wheel_mps` against `t_s`. The CSV also records the phase and four hub rates.
The test compares braking with cruise to distinguish slip from a steady tire-radius offset.
It requires a gap more than 0.05 m/s above the cruise median while both speed estimates are forward.

Run the [Gazebo smoke test](../lhr_gazebo/README.md#fmu-motion) with `plant:=fmu estimator:=ekf`.
Compare sensor and truth-odometry header stamps in the bag. Check that each sensor topic has one publisher.
Use the [fault runner](../../../testing/tools/fault_injection/README.md) for `imu_drop` and `wheel_drop`.
Check for `IMU_STALE` and `WHEEL_STALE`, respectively.

## Solve speed

The numbers in this section are from the [legacy FMU](../../../../simulation/docs/fmu.md#legacy-fmu).
On hil, its solve took about 177 ms of each 20 ms step, about 0.1x
real time
([hil speed test](../../../testing/2026-12-02-fmu-speed-hil/README.md)).
The [FMU real-time test](../../../testing/2026-12-03-fmu-realtime/README.md)
measured where that time goes and what makes it faster:

- Command jumps cost about 60% of the model evaluations, and the steering
  carries most of that cost. `FmuPlant` holds the commands by default. With
  `input_ramp:=true` it ramps them over each step, which removes the jumps
  and makes a step 1.8 to 2.3 times as cheap. See [Input ramp](#input-ramp)
  for what it costs in fidelity.
- A causal steering ramp at the rate limit gives no speed, but it is more
  faithful where the rate limit binds. On a 0.3 rad steering step, the
  zero-order hold ends 119 mm from a 1 ms reference, and the ramp 0.064 mm.
  The rate limit is ASSUMED. That decision is open.
- The speed comes from BobLib's FMU exporter, which edits OpenModelica's
  runtime sources inside the FMU. `FMU_BOBLIB_SHA` in `simulation/Makefile`
  is BobLib `9568ab8`, which has the edits (BobLib #89). Run `make fmu` again
  to get them. See the study for the measured speedups and their accuracy
  cost. The study measured them on BobLib `2935955`. BobLib `9568ab8` also
  has #71 and later driving-solver changes, so measure again on this model
  before you rely on the ratios. BobLib `9568ab8` also applies input
  derivatives inside each CVODE call (BobLib #125), which the
  [input ramp](#input-ramp) needs. It starts the solver again at each jump of a
  held command (BobLib #129), which changes a held run by solver error. The
  FMU's physics also changed
  ([what this BobLib changes](../../../../simulation/docs/bobsim.md)), so a run
  does not match one on an older FMU.
- The solver tolerance stays at 1e-6 (`FmiSession`). Tolerance 1e-5 is
  faster, but it costs wheel speed and acceleration accuracy, and the team
  closed [#364](https://github.com/LonghornRacingElectric/lhre/pull/364),
  which proposed it.

### Input ramp

The ramp is off by default. On 2026-12-22 the default gate and its fault
runs passed with both held and ramped commands (see
[Gate run](#gate-run-2026-12-22)), but in the gate the ramp is only about
1.2 times faster. Turn the default on in a separate change.

With `input_ramp:=true`, each step starts at the last step's handwheel and
pedal commands and moves in a straight line to the new ones. `FmiSession`
sets the start values and passes the change as FMI input derivatives.
BobLib's exporter applies those derivatives inside each CVODE call
([BobLib #125](https://github.com/BobDyn/BobLib/pull/125)). CVODE then never
sees a jump at the step boundary.

The [FMU real-time test](../../../testing/2026-12-03-fmu-realtime/README.md)
of 2026-12-03 concluded "No ramp for speed", because a ramp over the whole
step acts like 10 ms of extra command delay. That result still stands. The
measurements below give the same delay. What changed is that BobLib now
applies the derivatives with no lab switch, so the ramp is an option for
runs that need the speed more than they need the timing of each command.

Measured on 2026-12-22 on a cloud x86 machine, one CPU, with
`realtime_bench.py` from that test, at BobLib `218d021` and tolerance 1e-6.
Its `held` and `ramp` feeds run `FmuPlant` and `FmiSession.step` as they
ship, with the pedal holds below. Its `slalom` and `brake` profiles give the
two rows. CPU time is per 20 ms step, two runs each for the slalom:

| Profile | Held commands | Ramp | Speedup | Pose vs held, worst |
| --- | --- | --- | --- | --- |
| 30 s slalom | 35.4, 35.1 ms | 15.5, 14.9 ms | 2.3x | 210 mm |
| 30 s stops, relaunches and a 0.3 rad steering step | 30.9 ms | 17.2 ms | 1.8x | 206 mm |

- A command takes full effect at the end of its step, so the ramp acts
  like a command delay of 10 ms on average. The pose difference comes from
  that delay. It is not solver error.
- On the slalom, the steering ramp causes most of it. The 2026-12-03 data
  gives 261 mm for the steering ramp alone and 51 mm for the pedal ramp
  alone. On the stops profile, the steering ramp alone gives 170 mm. The
  pedal ramp alone, without the holds, gives 427 mm. The drive and brake
  hold below brings the shipped ramp down to 206 mm.
- The wheel speeds differ most on a pull-away from rest. There, the rear
  wheel speed of the held run swings from -14 to 43 rad/s in 0.3 s, and
  the ramp's swings less. Compare wheel speeds there only as a trend.
- With the ramp, the solve takes about 16 ms of each 20 ms step on this
  machine, about 1.3 times faster than real time. Held, it takes about
  33 ms. In closed-loop driving the gain is much smaller (see
  [Gate run](#gate-run-2026-12-22)).
- The EBS does not ramp. While it is engaged, and on the step that re-arms
  it, the pedals jump to their new values and only the handwheel ramps. The
  open loop removes torque enable at once ([Brakes](#brakes)), and a ramp
  there would add drive and stop distance.
- The pedals also jump on a switch between drive and brake. A ramp there
  would press the accelerator and the brake together for one step, which
  held commands never do.
- `fmu_input_ramp:=true` on the Gazebo and MVS launches (or `input_ramp:=true`
  on the node) turns the ramp on. The metrics CSV records it in the
  `fmu_input_ramp` column, and the provenance in its `input_ramp` entry.
  Compare a ramped run only with another ramped run.
- The session refuses `input_ramp` on an FMU whose CVODE runtime does not
  apply input derivatives. On such an FMU each command would arrive a whole
  step late. Rebuild with `make -C simulation fmu`.

#### Gate run (2026-12-22)

Gray ran the gate on hil and jet-sone at lhre `fbd9bc0`, BobLib `218d021`,
with the same seeds in both modes
([#578](https://github.com/LonghornRacingElectric/lhre/pull/578)). That
commit ramped by default. Later commits changed the default, the metrics,
the bench, the tests and the docs, but not the ramp. The car model and the
tire changed after that (BobLib `9568ab8`, synthetic tire), so these results
and the bench numbers above are not for the current FMU. Every run passed on
its first attempt:

| Stage, hil | Held | Ramp |
| --- | --- | --- |
| Default gate | 21/21 | 21/21 |
| Faults at 3, 5 and 8 m/s | 48/48 | 48/48 |

| Worst value, hil | Held | Ramp | Limit |
| --- | --- | --- | --- |
| Cross-track error | 0.354 m | 0.346 m | 1.0 m |
| EKF error | 0.110 m | 0.109 m | 0.5 m |
| Stop distance, `mission_kill` at 8 m/s | 9.97 m | 10.13 m | 11.96 m held, 11.97 m ramp |
| Autocross lap | 36.18 s | 36.16 s | 52.3 s |

- The mean stop distance differs by 0.03 m, which is inside the scatter
  between runs.
- The EKF error was higher with the ramp in all 15 autocross runs, by 1 mm
  to 13 mm. The cause was not found.

Speed, one autocross run of seed 1 alone on each machine, jet-sone at
stock clocks:

| Machine | Held, plant step | Ramp, plant step | Held, real-time factor | Ramp, real-time factor |
| --- | --- | --- | --- | --- |
| hil | 65 ms | 53 ms | 0.205 | 0.233 |
| jet-sone | 59 ms | 48 ms | 0.21 | 0.24 |

- In the gate the ramp is about 1.23 times faster, not 2 times. On both
  machines the slalom bench still gives 2.3x, at about 31 ms of CPU for
  each 20 ms step with the ramp.
- The cause was not measured. In closed-loop driving, sensor noise and the
  EKF change the slope of the commands at each step, so the solver still
  sees a kink at each step boundary. That is a probable cause.
- Neither machine runs in real time in either mode.
- Not covered: the Sim v2 courses (rules, extreme, FSG and FSI), a dead
  `safety_node`, and the full gate on jet-sone. The default gate drives at
  5 m/s. Tighter courses leave less margin for a 10 ms command delay.

## Tests and limitations

```bash
colcon test --packages-select lhr_sim_fmu lhr_demo --return-code-on-test-failure
# Opt in to the actual compiled-model test; no substitute model is used:
LHR_TEST_FMU=/opt/lhr/simulation/out/fmu/OrionFMI.fmu \
  colcon test --packages-select lhr_sim_fmu --return-code-on-test-failure
# With the ROS and workspace setup sourced, check the aero test on its own:
LHR_TEST_FMU=/opt/lhr/simulation/out/fmu/OrionFMI.fmu \
  python3 -m pytest src/lhr_sim_fmu/test/test_native_fmu.py -k aero -q
```

CI runs interface/error/provenance tests without building a large native FMU.
`test_brakes.py` drives the real pedal mapping against a point mass that
obeys only the FMU's pedal contract, and the real ROS node with an injected
plant. It covers the regen cap, the EBS reaction and floor, each trigger,
the reset, and a clean run that fires the EBS only at the finish.
The native test skips unless `LHR_TEST_FMU` is set; if set, a missing or stale
artifact fails. It covers waiting, launch, both steering directions, stopping and
relaunch. It also checks that compiled aero references and front brake bias match our
car rather than the BobLib defaults. Its brake case checks the sizing on the
compiled car. It ramps up to speed at 2 m/s² as pursuit does, because a
speed step from rest fails the 11/29 artifact's solver within 0.04 s. The
older launch case, which steps to 5 m/s after waiting, fails at 5.02 s as in
the [earlier native result](../../../../simulation/docs/fmu.md#earlier-native-result-2026-11-06).
Regen stays near 3 m/s². From more than 5 m/s, the EBS coasts
through its reaction, its mean fully developed deceleration (80% to 10% of
the onset speed) is at least 6 m/s², and it stops within the fault matrix's
distance plus two steps for the tires to build force. A 4 s hold at
standstill on the spring brake follows, which must step cleanly and stay
under 0.5 m/s. Launch tests evaluate flags and start the node with an injected
plant to check types and EKF routing without pretending to test physics.

The sensor outputs are pinned on both sides of that line. CI runs
`test_sensors.py` (setting validation, seeding, the separate wheel stream,
pass-through of gravity and every sign, the IMU mount) and the node tests in
`test_contract.py` (the `imu` frame and its transform, the mount the plant
gives the FMU, published wheel noise, settings refused before the FMU loads).
`simulation/tests/test_fmu_source.py` pins the wrapper's equations: gravity
subtracted from the specific force, the rigid lever arm and the hub rates.
The native file then checks the compiled model: +9.81 m/s² on z at rest,
positive hub speeds near the true speed when rolling forward, a gyro that
matches the exported heading's rate in both turns, lateral force into the
turn, and wheel slip under the spring brake.

Any rejected FMI step or nonfinite state fails the process. Native resources
are released, and that step publishes neither odometry nor clock. A failed
plant exits the launch; the headless runner cannot count an incomplete row
as a pass.

### FMU follow-up issues

These observations use the `orion-baseline-3` artifact with BobSim `999dc84`
and BobLib `2935955`. Its SHA-256 starts with `34bb5e573d01`.

- **Rear wheels reverse under a large raw brake pedal request.** The first
  measurements used the adapter before #330 added the service brake cap and
  spring brake. To reproduce the raw FMU profile, use a 20 ms step. Hold
  zero pedals for 1 s. Ramp the speed request at 0.75 m/s² to 5 m/s, then hold
  it until 11 s. Use a pedal gain of 0.25. At 11 s, set the accelerator to zero
  and command a brake pedal of `min(1, 0.25 * max(0, forward_speed_mps))`.
  At 11.12 s the rear wheels nearly stop
  while the chassis still moves at 2.99 m/s. Then the rear wheel-derived speed
  moves from +8.20 m/s to −3.75 m/s in 40 ms while the chassis moves forward.
  The front-left hub also reaches 127.2 rad/s. The forward IMU output swings
  from −23.2 m/s² to +5.8 m/s² during the stop.
  The reversal also occurs with a 10 ms step, reaching −4.22 m/s. A 20 ms run
  with a gradual speed request reduction of 3 m/s² keeps the absolute gap below
  0.015 m/s during braking. These are raw FMI outputs. Investigate the brake,
  tire and driveline behavior near zero wheel speed and check solver sensitivity.
  The current spring-brake test records a 0.131 m/s gap while the chassis
  moves at 4.806 m/s. Its rear wheel-derived speed stays forward while the
  chassis exceeds 1 m/s. Near rest it reaches −0.253 m/s.
- **Abrupt pull-away aborts the native drive test.** Start the native
  wait/launch/turn/stop/relaunch test. After 5 s at rest, the 5 m/s speed request
  causes `fmi2DoStep` status 3 at a last accepted time of 5.02 s. OpenModelica
  reports nonlinear system 12557 at about 5.034 s for this build. This reproduces
  the earlier pull-away failure in the [FMU build notes](../../../../simulation/docs/fmu.md#earlier-native-result-2026-11-06).
- **Wheel speed and acceleration oscillate at low speed during pull-away.**
  In a render-disabled Gazebo oval run, use a 3 m/s speed limit, a pedal gain
  of 0.1 and IMU noise off. At 4.161 s the chassis moves at 0.382 m/s and
  the rear wheels imply 0.591 m/s. The forward IMU value also oscillates.
  The car continues to accelerate. The cause of the oscillation remains open.

BobLib [issue 32](https://github.com/BobDyn/BobLib/issues/32) still documents
motor-latch chatter on some brake-hold/relaunch commands. Our tested drive
profile passing does not resolve that issue. OpenModelica can report a failed
nonlinear iteration and recover with a smaller internal step; an accepted
FMI step is the runtime boundary. Arm64 FMPy may also print that its optional
logger proxy is unavailable; native solver messages are still visible.

This is a Linux/CPU-specific plant, not hardware correlation or proof of a
gate pass. The Sim v2 gate stack selects it; the MVP gate ran on the Gazebo
plant.
