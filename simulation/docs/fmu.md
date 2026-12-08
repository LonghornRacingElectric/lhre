# Orion FMU artifact

`make fmu` builds Orion's driver-input-only full vehicle for the
[autonomy FMU plant](../../autonomy/ros2/src/lhr_sim_fmu/README.md).
Run it from `simulation/`. Use `make build` first if the image is missing.
The output stays in ignored `out/fmu/`.

## Source and build

`make fmu-source` clones BobLib into `out/fmu/boblib-source` and checks out
`f3d2ccbd57b7a932ed9676400c482429e6b28973`, the reviewed VehicleFMI exporter pin.
This step needs GitHub access. It refuses local source changes. The subsequent
container build has no network, as with the rest of simulation. The build
refuses a modified BobSim checkout or a different upstream Modelica tree,
so a future dependency update needs review instead of silently mixing models.

The exporter and BobSim `eed0aba` use the same BobLib `f3d2ccb` model
tree. BobSim's generation plan embeds the TTX25 force–velocity curves from the
canonical vehicle configuration in the generated record. The wrapper reads
the rear-axle reference from `pVehicle.chassis.rearAxle.geometry`. The parent binds the selected vehicle's
chassis record. The wrapper also binds `brake.front_bias` to
`pVehicle.brakes.frontBrakeBias`; this value is not stored in the generated
vehicle record. No BobSim or BobLib source changes are required.

The build calls public `app.modelica_generator.plan_modelica_stack` on
`vehicle/vehicle.yml` with the pinned BobSim root. It writes the generated
records and every `(path, name)` package-order entry from the public plan
only into a temporary copy of BobLib. It creates missing package orders and
does not add duplicate entries. Tire data
comes from the canonical vehicle directory. It creates a small Modelica
binding wrapper for driver commands, rear-axle state, chassis IMU and four hub speeds. It calls the
upstream `Tests/modelica_fmu_export.py` public `export_fmu` function.
It does not copy or reimplement upstream compiler/runtime corrections.

The wrapper also exports the values that the autonomy viewer needs to move
the car body and wheels
([#454](https://github.com/LonghornRacingElectric/lhre/issues/454)). They
are read-only and do not change the model:

| Output | Unit | Value |
| --- | --- | --- |
| `pitch` | rad | Body pitch, `-asin` of the forward axis's vertical component. Positive is nose down, as in ROS. It pairs with the existing `roll` output |
| `heave` | m | Height of the rear-axle reference point minus its design height, `rearReferenceZ` |
| `wheelSpinAngleFL` to `RR` | rad | Hub flange angle, the integral of `wheelSpeedFL` to `RR`. It increases when the wheel rolls forward |
| `springLengthFL` to `RR` | m | Spring length at each corner, from the chassis signals |

The wrapper exports spring length, not travel. Travel needs a reference
length, and the length at rest depends on where the solver settles the car.
The autonomy plant measures travel from the first accepted sample. Roll,
pitch and heave together with the rear-axle pose give the body pose: roll
and pitch turn the body about the rear-axle reference point, and heave
lifts that point.

The exporter uses OpenModelica 1.27.1, CMake and the container's C compiler.
It produces FMI 2.0 co-simulation with CVODE, not fixed-step Euler. Each build
stage has the upstream 3600 s timeout. On a 4-vCPU x86 cloud VM, `make fmu`
took 576 s after the image was built
([FMU real-time test](../../autonomy/testing/2026-12-03-fmu-realtime/README.md)).
Output includes:

- `OrionFMI.fmu`, compiled for the build container's Linux CPU architecture.
- `provenance.json`, schema `lhre.fmu.v1`, with artifact, canonical vehicle,
  tire, generated-record and wrapper hashes plus BobSim and BobLib commits.

The loader checks identities before executing native code. An old
`VehicleSim.fmu` cannot be substituted: it has a different public interface
and may retain the built-in controller. Rebuild after vehicle, tire or
calibration-pin changes. Rebuild older artifacts to add the modeled sensor outputs.
See the [FMU sensor contract](../../autonomy/ros2/src/lhr_sim_fmu/README.md#modeled-imu-and-wheel-speeds).
The source checkout and installed nested dependency
remain clean; generated records need no `make records-undo` for this target.

## Validation

The actual native test and closed-loop commands are in the
[plant README](../../autonomy/ros2/src/lhr_sim_fmu/README.md). These tests run
in the ROS container with FMPy. `make test` still runs the normal simulation
smoke and unit suite; it does not compile or drive an FMU on every PR.

This build route implements the capability tracked by LHRe #98 without
waiting for BobSim to adopt the merged exporter. It does not change or close
that PR. See [ADR-016](../../docs/architecture/016-fmu-artifact-boundary.md)
for the dependency boundary. BobLib's known motor-latch failure on some
brake-hold/relaunch profiles remains upstream; do not treat one passing
profile as a general solver or hardware acceptance result.

## Earlier native result (2026-11-06)

The BobSim `f58f932` artifact built on Linux arm64. Its compiled aero reference
points and front brake bias match the canonical vehicle. The native drive
profile still fails on pull-away at FMU time 5.02 s. OpenModelica names a
battery/inverter nonlinear system; the cause is not confirmed. The test stays
failing when selected. See the [Gazebo checks](../../autonomy/ros2/src/lhr_gazebo/README.md#current-car-checks-2026-11-06)
for hashes and closed-loop results. A successful build is not solver acceptance.
