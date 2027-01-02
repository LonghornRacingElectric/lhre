# VCU software-in-the-loop (SIL)

The unmodified VCU app (`vcu::App`, the same `:vcu_app` library the firmware
links) driving a car model. Every tick the car model's state reaches the app
as the sensor voltages and CAN frames the car would give it, and the app's
`INVERTER_TORQUE_COMMAND`, decoded off the bus, drives the car model. Nothing
in `App/` knows it is in a simulation. The decision and the alternatives are
in [ADR-033](../../../docs/architecture/033-vcu-sil-fmu-host.md).

```
 scenario (driver, HVC, shutdown loop)
        │
        ▼
 vcusil host (Python) ──reads──▶ car model: OrionTorqueFMI.fmu (BobLib, fmpy)
        │                              ▲
        │ physical values              │ torque command, brake, steering
        ▼                              │
 libvcu_sil.so ── Rig: ADC volts, GPIO, CAN frames at spec rates
                  └─▶ vcu::App::Step() ──▶ INVERTER_TORQUE_COMMAND (decoded)
```

## The car model

The SIL needs a torque-input car: `OrionTorqueFMI`, BobLib's `VehicleFMI`
with its VCU replaced by one that takes `motorTorqueCommand` and
`regenTorqueLimitCommand`, so the firmware, not the model, turns pedal travel
into torque. `make fmu` does not build it yet: it builds the pedal-input
`OrionFMI`, which the host refuses ("FMU interface mismatch"). Today the
torque FMU is built by hand with BobLib's exporter, and its build needs two
OpenModelica runtime fixes that [ADR-016](../../../docs/architecture/016-fmu-artifact-boundary.md)
wants upstream first. Until then, get a copy built for your CPU from whoever
maintains the SIL, with the `provenance.json` its build writes beside it.

BobLib is GPL, so the FMU is never committed (ADR-016). It must also be built
for the CPU it runs on: OpenModelica files every 64-bit Linux build under
`binaries/linux64`, so the host reads the ELF header and refuses a mismatch.
It refuses an FMU without a matching `provenance.json` beside it unless given
`--allow-unverified-fmu`.

## Running it

Docker is the only prerequisite:

```bash
boards/VCU/sil/run.sh --fmu path/to/OrionTorqueFMI.fmu
```

That builds `//boards/VCU:libvcu_sil.so` and the CAN decode table from your
checkout in the SIL dev container ([Dockerfile](https://github.com/LonghornRacingElectric/lhre/blob/main/boards/VCU/sil/Dockerfile)),
runs the `launch` scenario and writes `boards/VCU/sil/out/<scenario>-<time>/`:

| File          | What                                                              |
| ------------- | ----------------------------------------------------------------- |
| `run.mcap`    | The whole run for Foxglove: every firmware signal, every CAN frame decoded, the car model's truth, event markers. See [Run log](#run-log). |
| `summary.txt` | States, time to DRIVE, speeds, faults, car-model warnings.        |
| `plot.png`    | Speed, torque (command vs model), DC power, pedals, VCU state.    |
| `trace.csv`   | One row per 3 ms step: model outputs, driver inputs, firmware internals, what the model was given, then the model truth as `truth_*`. Floats round-trip exactly. |
| `console.log` | The firmware's own debug-UART log (state changes, build stamp).   |
| `fmu.log`     | The OpenModelica runtime's output; the cause of a model failure.  |
| `meta.json`   | Status and provenance: FMU and library hashes, firmware build stamp, git state, whether the FMU's `vehicle.yml`, tire files and BobSim pin match the checkout. |

Exit status: 0 the run completed, 1 the car model failed, 2 anything else
(a firmware that does not build, a wrong FMU, bad options, a harness bug).
What a failed run leaves depends on how far it got:

- **It fails mid-run** (the car model: 1; the firmware or the harness: 2).
  The run's files are written as usual, with `trace.csv` and `run.mcap`
  ending at the failing step, and `meta.json` says what failed.
- **It fails before the first step** (a car model that won't start: 1; a
  wrong FMU or library: 2). Only `meta.json`, saying what failed, and
  `fmu.log` if the car model got as far as loading. An unexpected exception
  also writes `meta.json` when it can, beside whatever was written before.
- **The firmware doesn't build, or an option is wrong** (2). Nothing is
  written. Nothing is cleared either: the host deletes the previous run's
  files only once it starts, so in a reused `--out` every file there,
  `meta.json` included, is the earlier run's. run.sh prints its `wrote`
  line whenever a `meta.json` is there once the container exits, so a
  failed build or an option `vcusil` rejects still announces the old files;
  an option run.sh rejects itself stops it before that line. The default
  `--out` is new for every run; reuse a directory only if you check the
  exit status.

Other options pass through to `python -m vcusil`:

| Option | Default | What |
| ------ | ------- | ---- |
| `--scenario` | `launch` | Power up, ready to drive on the brake, full pedal from rest for 4 s, coast. |
| `--soc` | 0.9 | Initial state of charge, 0..1. At 1.0 the model's pack sits at `V_dc_max` and accepts no regen. |
| `--event-mode` | 0 | lhre `EventMode`: 0 boots like the car (ENDURANCE); 1-4 pick that event's parameter set. |
| `--brake-psi-full` | 1500 | Line pressure that is full brake in the car model (see below). |
| `--allow-unverified-fmu` | off | Run an FMU without a matching `provenance.json`. |
| `--no-plot` | off | Skip `plot.png`. |
| `--out DIR` | `out/<scenario>-<time>` | Where the run goes (a run.sh option). |
| `--can-table` | set by run.sh | The decode table; without it `run.mcap` keeps frames undecoded on `/can/raw`, and `/vcu/status` has no `loop_state_name` or `event_mode_name` (they read `?`). |

`run.sh`'s own options (`--fmu`, `--scenario`, `--out`, `--view`, `--port`)
take their value after a space or an `=`.

To see a firmware change, edit `App/` and run again: the library rebuilds
from the checkout. For example, set `PowerLimitParams::limit_w` in
`App/config/params.hpp` to 40 kW: the power cap engages, its trim settles
the model's DC power at 40.0 kW, and top speed falls from about 32.5 to
26.9 m/s.

```bash
boards/VCU/sil/run.sh --test --fmu path/to/OrionTorqueFMI.fmu
```

runs the C++ tests below and the host's pytest suite. Without `--fmu` the
tests that need the car model skip.

## Targets

| Target              | What                                                          |
| ------------------- | ------------------------------------------------------------- |
| `:vcu_sil_rig`      | `vcu::sil::Rig`: the app on `test/bench.hpp`'s fakes, fed physical values. Host only. |
| `:vcu_sil_rig_test` | The rig against the real app: startup into DRIVE, sensor round trips, frame rates, torque decoding, bounded buffers, determinism, a toy car. CI runs it on Linux, on Windows and under UBSan and ASan. |
| `:vcu_sil_api`      | The C header, [vcu_sil.h](https://github.com/LonghornRacingElectric/lhre/blob/main/boards/VCU/sil/vcu_sil.h). Linux only. |
| `:libvcu_sil.so`    | The rig behind that C ABI. Exports only `vcu_sil_*`; libc++ is linked in, so it needs only glibc. Linked with `-z defs` so it can't leave a symbol unresolved, except under `--config=asan`: ASan code calls a runtime that only the executable links. Linux only. |
| `:vcu_sil_test`     | The ABI as a host sees it, linked against the `.so`: validation, layout table, snapshot, frame capture, symbol hiding. CI also runs it under UBSan and ASan, where it supplies the ASan runtime the `.so` calls. Linux only. |
| `:vcu_sil_handle_test` | `vcu_sil.cpp` linked into a test with the app, for what no call through the ABI reaches. A handle that an internal error broke returns `VCU_SIL_ERR_INTERNAL` from every call except `vcu_sil_read_console()`. Linux only. |

They are declared in `boards/VCU/BUILD.bazel`, not in a `sil/` package,
because `:vcu_app` is private to `//boards/VCU`. Nothing under `sil/` is in
the firmware: the `firmware_project` macro only globs `App/`, `Board/`,
`Core/` and `USB_Device/`.

Two files in `sil/` belong to a different harness,
[tools/sil](../../../tools/sil/README.md): `vcu_node_sim.cpp` and
`vcu_bringup_node_sim.cpp`. They wrap the VCU apps as nodes for its
multi-board tests.

The host decodes captured frames with the CAN decode table,
`//lib/codegen/can_table:can_table` ([lib/codegen/can_table](../../../lib/codegen/can_table/README.md)).
It is not a SIL target, because it covers the whole spec. `run.sh --test`
also runs its `:gen_can_table_test`.

## Run log

`run.mcap` holds the run as JSON messages, one topic per subsystem, stamped
in simulated time from 0. Copies of the run's `meta.json` and `summary.txt`
are attached, and its metadata names the scenario, status, firmware build
(and whether the tree was dirty) and FMU hash. No wall-clock time goes in:
the attached copies leave out `wall_s`, the wall time in the summary, and
the message counts (`mcap`, known only once the log is written). So the same
run writes a byte-identical file. The one exception is an output directory
inside the checkout that git does not ignore: `meta.json` records the
checkout's `git status`, so an earlier run's files there show up as changes.
`run.sh`'s default, `out/`, is ignored.

| Topic | What |
| ----- | ---- |
| `/driver`, `/rest_of_car` | The scenario's inputs. |
| `/vcu/status` | The firmware's state with its name and last transition reason, faults (as a mask, and as one flag for each fault code that the library names), shutdown loop, event mode, motor rpm, torque command. |
| `/vcu/pedals`, `/vcu/steering`, `/vcu/analog`, `/vcu/digital_in`, `/vcu/digital_out`, `/vcu/torque`, `/vcu/battery`, `/vcu/wheel_control` | The rest of the firmware's control snapshot (`ControlSnapshot`, all 111 fields), stamped at its control tick. |
| `/vcu/inverter_command` | The torque command as the inverter decodes it, and the rig's saturation flags. |
| `/can/vcu/<MESSAGE>` | Every frame the VCU sent, decoded by the spec. |
| `/can/car/<MESSAGE>` | Every frame the rig sent the VCU as the rest of the car, decoded. |
| `/can/raw` | Frames the decode table has no entry for, as bytes: IDs not in the spec, and messages it lists as `unsupported`. Without `--can-table`, every frame. |
| `/model/outputs`, `/model/inputs` | The car model's outputs (plus `dcPower`, V x I) and what it was given. |
| `/model/truth` | What the car's sensors cannot see: chassis velocity and acceleration, tire loads, tire slip states, steer angles, halfshaft and brake torque, SOC, pack and inverter limits, the model's own torque limits. |
| `/events` | `foxglove.Log` markers: state changes with their reason, faults raised and cleared, saturation, the model turning backward, the BSPD condition, the end of the run. |

To look at a run:

```bash
boards/VCU/sil/run.sh --view boards/VCU/sil/out/<run>
```

serves it with [`foxglove/vcu_sil.json`](https://github.com/LonghornRacingElectric/lhre/blob/main/boards/VCU/sil/foxglove/vcu_sil.json)
in Lichtblick (an open-source Foxglove fork, pinned by digest) on
`127.0.0.1:18080` (`--port` picks another). In the Foxglove app, open `run.mcap` as a local file and
import that layout (Layouts, Import from file). The layout puts model truth
beside what the firmware sees: true speed against the firmware's wheel-speed
estimate, true tire slip against its slip estimate, the torque path stage by
stage. An end-to-end test checks every topic and field the layout names
against a real run, so a rename shows up as a failing test, not an empty
panel.

Model truth comes from the FMU's internal variables, looked up by name. A
rebuilt FMU may rename some; `meta.json` lists the ones not found
(`plant.truth_missing`) and the run goes on without them; `plant.truth_units`
gives each one's unit. A value that is not finite is logged as null, a gap in
the plot. Brake torque is one corner per axle (`brakeTorqueFL`,
`brakeTorqueRL`): BobLib gives each wheel half its circuit's torque.
`motorModelTorqueCommand` is the torque the model's motor was asked for,
after its own limits. Tire slip `kappa_*` (unitless) and slip angle `alpha_*`
(rad) are derived from the tire deformation states, using BobLib's 0.5 m
relaxation length, only when the FMU's `PTX1`/`PTY1` are 0
(`plant.slip_from_states`). Tire Fx and Fy are not exported: BobLib keeps
them in a protected part of the chassis, so they need a BobLib change.

## How a step works

The host steps in 3 ms, the control period (`App::kControlPeriodMs`). At
t = 3k ms it:

1. reads the car model's outputs at t. Several outputs feed through directly
   from its inputs, so it reads before it sets anything;
2. calls `vcu_sil_advance(inputs, 3)`: the rig holds the inputs for three
   1 ms passes. Each pass completes both ADC scans, sends the frames due at
   that ms, calls `App::Step()`, then drains every host buffer. The control
   tick runs on the first pass, so it sees the car at t. The call returns
   what only the rig sees (`vcu_sil_outputs`): its clock, the decoded torque
   command, frame counts and saturation;
3. reads the firmware's control snapshot (everything the firmware computed)
   and every captured frame, then
   applies that tick's torque command to the car model over [t, t + 3) and
   steps it.

Time is virtual and nothing is threaded, so a run is deterministic: the same
inputs give the same trace, bit for bit.

## Signals

The rig converts with the firmware's own calibration (`App/config/params.hpp`),
so each sensor reads back what the car model reports.

| Firmware input | Source | Path |
| -------------- | ------ | ---- |
| APPS1/2 | driver pedal travel | both sensors, `AppsParams` endpoints |
| BSE1 / BSE2 | driver brake psi, front / rear | `BseParams` transfer function |
| BSE_3 (PDU, 100 Hz) | rear psi | the model has no line lock |
| Hard-brake pin | both BSE pins over `hard_brake_pin_v` | comparator trimmed to the firmware threshold, computed from the same ADC counts |
| Line lock readback | `Linelock_Ctrl AND NOT Hard_braking` | the board's gate, not valve feedback |
| Other BSPD pins, brake flags, motor disconnect | low | |
| Steering | steering angle, deg | inverse of `ComputeSteering()`; clamped short of the sensor's wrap |
| RTD switch, shutdown loop | scenario | the switch is a toggle: releasing it leaves DRIVE |
| CONTACTOR_STATUS (100 Hz) | scenario HVC state | the model has no HVC |
| BATTERY_CELL_LIMITS (10 Hz) | `dcBusVoltage` / `Ns` | per-cell voltage under load |
| INVERTER_SPEED (333 Hz) | `motorSpeed` rad/s → signed rpm, `motorTorqueActual`, `dcBusVoltage` | |
| INVERTER_VOLTAGE (100 Hz), INVERTER_CURRENT (10 Hz) | `dcBusVoltage`, `dcBusCurrent` | positive = discharge on both sides |
| INVERTER_FAULTS / DETAILS (100 Hz), INDICATORS (10 Hz), DUI (10 Hz) | zeros | |
| Wheel speeds (Data, 333 Hz) | `wheelSpeedFL..RR` | magnitude: a toothed-wheel sensor has no direction |

Each node sends at its spec rate (`longhorn::PeriodMs` of the generated
`kFrequencyHz`). Car-model values and the steering angle are clamped to what
their sensor or CAN field can carry, and flagged in `outputs.saturated`. The
other driver and rest-of-car values must be in range, or the call fails:
those are scenario bugs.

The car model gets the torque request only while the frame's `enable` is set,
the frame's `torque_limit` as its regen limit, the driver's brake directly
(it never passes through the VCU), and the steering angle in radians. A
reverse `direction` is refused: the model cannot take it.

## Assumptions and known limits

- **Brake scale.** The model has no hydraulics. Its brake input is 0..1 of
  BobLib's `mechanicalBrakeTorqueLimit`, 1500 N·m. `--brake-psi-full` maps
  line pressure onto it. It is a placeholder, not a measured constant. The
  real value needs the caliper piston area, the pad mu and the effective
  rotor radius of each axle. `vehicle.yml` has none of them. The torque FMU
  splits the brake torque 0.55/0.45 (BobLib's default), not
  `brake.front_bias` (0.84).
- **The car model may not be this commit's car.** `meta.json` and the summary
  say when the FMU's `vehicle.yml`, tire files or BobSim pin differ from the
  checkout. When git cannot read the checkout, the pin is not compared.
  `bobsim_pin_matches_fmu` in `meta.json` is then `null`, and the summary does
  not warn. This occurs when `run.sh` runs from a linked git worktree, because
  the container mounts only the worktree.
- **Model behaviour to know before blaming the firmware** (BobLib):
  - the rear driveline rings after a torque step from rest. In the launch
    its period shortens from about 100 to 55 ms (10 to 18 Hz) as speed
    builds, and it dies out over about 0.7 s. The motor and rear wheels turn
    backward in 18 of the 3 ms steps between 2.067 and 2.166 s. The firmware
    sees `|w|` and a signed rpm; the summary reports the backward spin;
  - at or near full model brake the car reverses (measured on this FMU:
    full brake from 15 m/s ends at -2.6 m/s after 1 s), so scenarios stay
    well under `--brake-psi-full`. The summary warns when the brake goes
    past 2/3 of `--brake-psi-full`;
  - with no brake and no torque the car creeps backward (about 1 m in 30 s);
  - BobLib's own VCU stage still caps the command at 230 N·m and 80 kW of
    torque times speed before the motor, and the motor and inverter add
    their own limits; `torqueLimitFlags` in the trace shows which acted;
  - after 120 s of simulated time the motor peak timer derates it to 109.8 N·m;
  - the model's pack is 140s4p; `RegenParams` assumes 132s3p.
- **Not modelled:**
  - the BSPD, apart from its hard-brake comparator: no power sense, timer,
    latch or relay, so `BSPD_TRIPPED` never happens. The summary and the
    event log warn when hard braking with more than 5 kW lasted 500 ms. That
    would trip the car. `cosim.bspd_stretch_ms` counts it for both;
  - the line lock valve, so regen cannot be tested: BSE3 always equals BSE2
    and the model keeps braking the rear wheels hydraulically. Regen is off
    in every event set;
  - the RTOS: `App::Step()` stands in for the FreeRTOS tasks, so task
    priorities and scheduling jitter are absent;
  - coolant (the TSM is silent, which raises nothing), `INVERTER_STATUS` (the
    speed fallback), CAN latency and loss, and the inverter's own response
    (torque applies within the step).

## Python host (`host/`)

`vcusil` is a plain package, not a Bazel target; it runs in the dev container.

- `firmware.py`: ctypes binding. Loading checks the ABI version, every
  struct field's offset against `vcu_sil_layout()`, and `VCU_STATES`
  against `vcu_sil_state_name()`. So a header or state change that is not
  mirrored fails at load. The fault flags get their names and their count
  from `vcu_sil_fault_name()`, so a new fault needs no host change.
- `plant.py`: the FMU. Checks the interface and the binary's CPU, sets
  `SOC_start`, reads `Ns` (an Integer), captures the runtime's output.
- `scenario.py`, `cosim.py` (the loop), `report.py`, `provenance.py`.
- `candecode.py`: decodes captured frames with the generated table.
- `events.py`, `mcaplog.py`: the event markers and `run.mcap`.
- `tests/`: pytest. `VCU_SIL_LIB`, `VCU_SIL_CAN_TABLE` and `VCU_SIL_FMU`
  select the library, the decode table and the FMU; `run.sh --test` sets
  them. Only the tests that need the FMU skip
  without it. CI does not run this suite yet.

### Python dependencies

`host/requirements.txt` names what `vcusil` and its tests import, pinned
with `==`. uv makes `host/requirements_lock.txt` from it. The lock adds every
package that those packages need, and the hash of every file. The dev image
installs only the lock, with `pip --require-hashes --only-binary=:all:`. To
change a version, edit `requirements.txt`, then run this in `host/`:

```bash
uv pip compile requirements.txt -o requirements_lock.txt --generate-hashes \
  --python-version 3.12 --python-platform x86_64-manylinux_2_39
```

uv keeps the versions that are already in the lock. To move one, add
`--upgrade-package NAME`. Python 3.12 is the Python of the dev image
(Ubuntu 24.04). The lock holds the hash of the file for each platform, so one
lock serves arm64 and x86-64 images. `tests/test_requirements.py` fails if
the lock and `requirements.txt` disagree, or if the host imports a package
that `requirements.txt` does not name.

## Gotchas

- Change `vcu_sil.h` and `host/vcusil/firmware.py` together, and bump
  `VCU_SIL_ABI_VERSION`. The layout check catches a missed field, not a
  changed meaning. The saturation bits are copied by hand three times:
  `vcu_sil.cpp` checks the rig's `Saturation` against `VCU_SIL_SAT_*` at
  compile time, and `test_firmware.py` checks the binding's
  `SATURATION_BITS` against the bit each clamp sets.
- `VCU_STATES` in `firmware.py` copies the spec's `VcuStateMachine` by
  hand. If the spec gets a new state, every run fails at load until
  `VCU_STATES` and the state plot axis in `report.py` name it.
- One thread at a time, across all handles in a process: the host FreeRTOS
  port keeps process-wide state.
- The wide `vcu_sil_snapshot` struct is not mirrored by hand. The binding
  builds it from the layout table's field types. The layout table, the
  snapshot struct and `FromSnapshot()` in `vcu_sil.cpp` must list the same
  fields:
  - A `static_assert` in `vcu_sil.cpp` counts the members of
    `ControlSnapshot` and of the structs in it. A field added there fails
    the build until the table lists it. A new struct inside
    `ControlSnapshot` also needs its own term in that count.
  - `:vcu_sil_test` checks that the table leaves no gap wider than
    alignment padding, and that `vcu_sil_read_snapshot()` writes every
    field that the table lists.
- `trace.csv` keeps its `fw_*` column names from before ABI 3. Six of them
  come from `vcu_sil_outputs` and the rest from the snapshot
  (`cosim.FROM_SNAPSHOT`), so traces from before and after still compare.
- Lichtblick and Foxglove keep a layout in browser storage once loaded. After
  the layout file changes, import it again (or clear the site's storage).
  After seeking, Lichtblick's Log panel shows only the latest event: press
  play from the start to see them all. Its "high frequency topics" alert is
  about the 333 Hz topics and is harmless.
- Some CAN spec units look wrong (`%` for values the firmware sends as a
  0..1 fraction, such as `ACCELERATOR_PEDAL.accelerator_pedal_travel` and
  `BRAKES.brake_bias`). The decoder logs the spec's values as they are.
- `run.sh` mounts the repo read-only and keeps Bazel's cache in the
  `lhre-sil-bazel-<uid>` Docker volume (several GB). It measures the disk
  that holds that volume from a container of the SIL image. If an earlier
  image is there, it measures before it builds the image. A first build has
  no image to measure from, so it measures after that build. It stops if
  the disk has 10 GB or less free. On macOS, that disk is a disk image file
  on the Mac's own disk, and the file grows as Docker writes. A full Mac
  disk stops Docker. So on macOS, the Mac's disk (the one that holds
  `$HOME`) must also have more than 10 GB free. `docker system df` shows
  what Docker keeps. `tests/test_run_sh.py` runs `run.sh` with a stub
  `docker` to test this check.
- The rig and its test build on any host. The `.so` and its test are Linux
  only. On a Mac, use `run.sh`.
