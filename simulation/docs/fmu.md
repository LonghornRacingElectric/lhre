# Orion FMU artifact

`make fmu` builds Orion's driver-input-only full vehicle for the
[autonomy FMU plant](../../autonomy/ros2/src/lhr_sim_fmu/README.md).
Run it from `simulation/`. Use `make build` first if the image is missing.
The output stays in ignored `out/fmu/`.

## Source and build

`make fmu-source` clones BobLib into `out/fmu/boblib-source` and checks out
`b4a46214de0266fefe4bc9b424796dd090ceb6be`, the reviewed VehicleFMI exporter pin.
This step needs GitHub access. It refuses local source changes. The subsequent
container build has no network, as with the rest of simulation. The build
refuses a modified BobSim checkout or a different upstream Modelica tree,
so a future dependency update needs review instead of silently mixing models.

The exporter and BobSim `00cddf3` use the same BobLib `b4a4621` model
tree. BobSim's generation plan embeds the TTX25 force–velocity curves from the
canonical vehicle configuration in the generated record. The wrapper reads
the rear-axle reference from `pVehicle.chassis.rearAxle.geometry`. The parent binds the selected vehicle's
chassis record. The wrapper also binds `brake.front_bias` to
`pVehicle.brakes.frontBrakeBias`; this value is not stored in the generated
vehicle record. No BobSim or BobLib source changes are required.

The build calls public `bobsim.build.modelica_generator.plan_modelica_stack` on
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
| `springLengthFL` to `RR` | m | Spring length at each corner, from the chassis bus (`controlBus.chassisBus`) |

`VehicleFMI` declares its chassis as replaceable, constrained by
`BobLib.Chassis.Interfaces.DynamicBase`. The wrapper reads only what that
interface declares, so it compiles with any chassis formulation. The spring
lengths are not in the interface, so the wrapper reads them from the bus.

The wrapper measures the rear-axle point and the IMU mount from the sprung CG,
`pVehicle.chassis.frame.mass.rCM`, because `chassisFrame` sits there. Do not
use `chassisReferencePosition` for this. It only places the car at the start,
lower than the design position by the static tire deflection.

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
- `provenance.json`, schema `lhre.fmu.v1`. It names the [inputs](#when-to-rebuild)
  that the plant checks. For information, it also has the BobSim commit and the
  hashes of `vehicle.yml` and the tire files at the build.

### When to rebuild

The plant compares the FMU with the one that your checkout would build now
([`fmu_model.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/simulation/tools/fmu_model.py)).
Rebuild when it refuses the FMU. It checks these inputs:

| Input | In `provenance.json` | It changes when |
| --- | --- | --- |
| The car's record, which BobSim generates | `record_sha256` | A number for the model changes in `vehicle.yml`, a tire file or a damper table, or BobSim writes the record differently |
| The wrapper, with the front brake bias | `model_sha256` | `model_text` or `brake.front_bias` changes |
| BobLib and its exporter | `boblib_sha` | The BobLib pin moves. The plant also refuses a BobSim checkout with another BobLib |
| OpenModelica | Not there. The FMU names its compiler | BobSim's image has another version. Run `make build` before `make fmu` |

A BobSim pin that changes none of these needs no rebuild. Neither does a
comment or a path in `vehicle.yml`. For example, `provenance.json` names BobSim
`d89184e` for an FMU that still runs on `c3af773`, because both write the same
record.

### Build for ARM (the Orin)

`make fmu` builds for the CPU of the machine that runs it. Docker runs the
image for the host's architecture, so on an aarch64 host such as the Jetson
AGX Orin (jet-sone) the same command gives an aarch64 FMU. There is no cross
build. To get the Orin's artifact, run the build on the Orin or another arm64
Linux host:

```bash
make -C simulation fmu
```

An x86 and an aarch64 artifact with the same pins differ only in the native
library. FMI 2.0 has no platform name for 64-bit ARM, so both keep it at
`binaries/linux64/OrionFMI.so`, and `provenance.json` does not record the
architecture. Keep the two in directories named for their architecture, for
example `fmu-artifacts/<date>-aarch64` and `fmu-artifacts/<date>-x86_64`.
Check the library before you use an artifact:

```bash
unzip -p simulation/out/fmu/OrionFMI.fmu binaries/linux64/OrionFMI.so > /tmp/OrionFMI.so
file /tmp/OrionFMI.so   # "ARM aarch64" on the Orin, "x86-64" on a PC
```

A library for the wrong CPU fails when the plant opens it.

The first aarch64 build was on 12/2 at main `1bda4219` (BobSim `999dc84`,
BobLib `2935955`). It passed 109 of 110 `lhr_sim_fmu` tests. The one failure
is the known pull-away failure, the same as on x86. The gate with
`plant:=fmu` passed 21 of 21 runs on the Orin at MAXN, at 0.10x real time
([Orin benchmark](../../autonomy/testing/2026-12-02-jetson-orin-benchmark/README.md)).
When the plant asks for a rebuild, build the Orin's artifact on the Orin.

The loader checks identities before executing native code. An old
`VehicleSim.fmu` cannot be substituted: it has a different public interface
and may retain the built-in controller.
See the [FMU sensor contract](../../autonomy/ros2/src/lhr_sim_fmu/README.md#modeled-imu-and-wheel-speeds).
The source checkout and installed nested dependency
remain clean; generated records never reach the submodule for this target.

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
