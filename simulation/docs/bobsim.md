# BobSim

[BobSim](https://github.com/BobDyn/BobSim) is the runtime for every study.
It is a git submodule at `simulation/bobsim`, pinned to one commit. BobSim
brings [BobLib](https://github.com/BobDyn/BobLib), the Modelica vehicle
library, as its own submodule.

BobSim is GPL-3.0. lhre is MIT. The submodule keeps the two apart. Do not
copy BobSim code into lhre.

## Tiers

| Tier | What it is | Typical targets | Needs OpenModelica |
| ---- | ---------- | --------------- | ------------------ |
| Geometry | Corner solver (`bobsim/vehicle/corner_solver.py`, `wishbone.py`) | `shark-overlay` | No |
| Lite | BobLib's compact vehicle, compiled to an FMU | `lap-eval`, `envelope-ggv`, `envelope-ymd` | Yes |
| High fidelity | BobLib multibody vehicle, compiled | `standard-build`, `standard-eval-*` | Yes |

Run any target with `make bobsim T=<target>`. `make bobsim T=help` lists
all of them.

## How long targets take

Measured on a Windows laptop with Docker Desktop, BobSim `7ff5191`:

| Command | Time |
| ------- | ---- |
| `make init` on a fresh clone (image cached) | 1 min 35 s |
| `make test` | about 40 s at BobSim `fe03bab` (see [tests.md](tests.md)) |
| `make bobsim T=standard-build` | 2 min 20 s to 2 min 35 s |

Start long targets in the background. CI runs only the standard
evaluations, through `make car`. See [tests.md](tests.md#ci).

## Our vehicle and BobSim

- `make test` and studies load `vehicle/vehicle.yml` through
  `BOBSIM_VEHICLE`.
- BobSim reads its car from `BOBSIM_VEHICLE` and writes its outputs under
  `BOBSIM_OUT` when they are set, and both of its Modelica builds compile
  a staged copy of BobLib that holds that car's records. Nothing about our
  car lives in BobSim. See
  [Bring your own car and output folder](https://github.com/BobDyn/BobSim/blob/35e7c243a86a017ad86e0b3eefaf5a7a26d94ce1/docs/workflows.md#bring-your-own-car-and-output-folder)
  in BobSim's workflows doc.
- compose sets `BOBSIM_VEHICLE` to our car for our tools. `make bobsim T=...`
  empties it, so that target runs BobSim's own `vehicle.yml`. To run a
  BobSim target on our car, use `make car T=...`. See
  [Run a BobSim target on our car](#run-a-bobsim-target-on-our-car).
- Relative paths in our car (`paths.boblib`, `paths.tire_templates`)
  resolve against the BobSim root, wherever the file is. So
  `tire_templates: bobsim/vehicle/tires` is BobSim's synthetic example
  tire. To run on a private tire, see
  [vehicle/private](../../vehicle/private/README.md).

### Run a BobSim target on our car

`make car` runs one BobSim target on one car file and keeps what it made
with a record of what ran. CI checks only the FourPost targets.

Since BobSim `d89184e` (#221), these targets read the car from
`BOBSIM_VEHICLE`, write under `BOBSIM_OUT` and read their generated
inputs, such as the FourPost metrics CSV, from `BOBSIM_OUT`:

- `standard-build`, `standard-build-four-post` and `standard-eval-*`
- `lap-eval`, `lap-eval-qss` and `lap-eval-transient`
- `envelope-ggv`, `envelope-ymd` and `envelope-all`, which runs both
- `opt-standard`, `opt-standard-setup`, `opt-standard-architecture`,
  `opt-solve` and `opt-trade`. They sample and compile our car from a
  staged BobLib copy under `BOBSIM_OUT`. `opt-standard*` write the sweep
  config to `bobsim/optimization/Build/_doe_config.yaml` there. `opt-solve` and
  `opt-trade` write their own config under
  `bobsim/optimization/Build/StandardSens/solve/` and `.../trade/` there.
- `opt-envelope`. It uses no sweep config. It sweeps the GGV and the YMD of
  our car.

BobSim's makefile makes the FourPost metrics before each target that reads
them.

So a run of one of them cannot mix two cars, and files that `make bobsim`
left in the checkout do not change it. CI runs only the FourPost targets,
so the others have no end-to-end run with our car yet. Other targets have
these gaps:

- `shark-overlay`, `knc-catalog` and the `visual-*` targets write into the
  checkout. `shark-overlay` also swaps BobSim's `vehicle.yml` in place.
  `make car` fails them (see below).
- The lap and envelope targets and `opt-envelope` do not run on our car yet. See
  [The Lite tier](#the-lite-tier).
- `opt-search` and `opt-refined` read results of an earlier run. `make car` empties `BOBSIM_OUT` before each
  run, so they do not find them.

The fix for each gap is in BobSim.

`car.py` checks that a target writes nothing into `bobsim/`.
`.gitignore` hides BobSim's output folders from `git status`. So before
the run, `car.py` records the size and mtime of each ignored file in
`bobsim/`, and after the run it compares them. A new, changed or deleted
file or folder makes the run fail and lists it. `__pycache__/` and
`node_modules/` are not checked. The check reads every other file in the
ignored folders, so a large leftover tree, such as an old `BuildBobLib/`,
makes it slower. `make bobsim T=clean` deletes BobSim's generated folders.

BobSim's app keeps edited study configs in
`bobsim/app/user_data/config/active/`, and BobSim reads such a copy in
place of the committed config. `make car` sets `BOBSIM_SEED_CONFIGS=1`,
so a run reads only the committed configs.

```bash
make car T=standard-eval-four-post
make four-post-acceptance T=standard-eval-four-post
```

`make car T=<target>` runs [`tools/car.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/simulation/tools/car.py)
in the container. It does these steps:

1. It stops if `bobsim/` has local changes, or if a candidate copy fails
   `bundle.py check`. Nothing is written then.
2. It clears `out/car/<target>/`, except the Modelica builds in
   `out/car/<target>/.bobsim/BuildBobLib/` and BobSim's compiled
   simulator cache in `out/car/<target>/.bobsim/model-cache/`, so an
   unchanged car does not recompile. It keeps those builds only for the same sim image. A new
   image can have another OpenModelica, so `car.py` deletes the builds
   when the image id differs from `.bobsim/image_id`, or when docker
   cannot give the id. It also deletes the builds when the last run did
   not finish with exit status 0 (`.bobsim/unfinished` is left). At
   BobSim `f2073e6`, staging writes the records before `BobLib.stamp`, so
   a run that stops between the two leaves a build that looks current.
   It deletes the old run results in those builds and the old
   metrics. At BobSim `fe03bab`, FourPost reads its spring free length from
   the metrics CSV of the previous run (`four_post_eval_sim.py`,
   `_metrics_csv_value`). A CSV from another car would change this run.
3. It copies the car to `out/car/<target>/vehicle.yml` and runs
   `make -C bobsim <target>` with `BOBSIM_VEHICLE` set to that copy,
   `BOBSIM_OUT` set to `out/car/<target>/.bobsim/`,
   `BOBSIM_MODEL_CACHE` set to `out/car/<target>/.bobsim/model-cache/` and
   `BOBSIM_SEED_CONFIGS=1`. BobSim stages our
   records in its own BobLib copy there and rebuilds only what changed.
4. It copies the outputs out of `.bobsim/`: the metrics, the manifest,
   overrides, `run.log` and result CSV (under 1 MiB) of each Modelica run,
   and the files in `bobsim/analyses/envelope/results/`,
   `bobsim/analyses/lap/results/` and `bobsim/optimization/results/` (a CSV
   only under 1 MiB). It also copies
   `bobsim/optimization/Build/StandardSens/solve/last_result.json` from
   `opt-solve`, and the CSV files and `summary.json` of each GGV, YMD and lap
   run in `bobsim/analyses/envelope/Build/native/`. It does not copy the
   builds or the solver caches beside them. These keep their path, for example
   `out/car/<target>/bobsim/analyses/lap/results/`. It never copies a `.tir`
   file, from the metrics folder or from these folders. Those stay under
   `.bobsim/`.
5. It fails if `bobsim/` has local changes after the run, or if the target
   wrote into an ignored file of `bobsim/` (see above).
6. It writes `out/car/<target>/identity.json` (schema `lhre.car-run.v2`):
   the lhre commit and dirty state, the BobSim and BobLib commits, the
   vehicle and tire sha256, the image id, the target, its exit status and
   the sha256 of each output. It does this also after a failure or Ctrl+C.
   On Ctrl+C, SIGTERM or SIGHUP, it stops the whole target first: SIGTERM,
   then SIGKILL after 5 s. The target runs in its own process group, so a
   signal sent to `car.py` alone (a CI cancel, `docker stop`) also stops it.
   A second signal, or a signal that comes after the target has stopped,
   does not stop the cleanup. Such a signal still marks the run as
   interrupted, also when it comes while `identity.json` is written or
   the run folder is opened. A failed output copy becomes a failure in
   `identity.json`. It opens the run folder to the host (see below) also
   when it cannot write `identity.json`.

The container writes the run folder as root, so `car.py` opens it to
everyone at the end and `make clean` works from a Linux host. It also
opens `out/` and `out/car/`, because the container makes them when they
are missing.

`make four-post-acceptance T=<target>` reads `out/car/<target>/`. It
writes `four_post_acceptance.json` there. It fails when one of these is
true:

- The run failed, or it was for another target or another vehicle file.
- The metrics CSV is missing, or it changed after the run.
- A required metric is missing or has no finite value.
- The CSV has a `status` column and a row has a status other than `ok`.
- The pin reports a static balance or equilibrium failure.
- A FourPost run manifest sets a spring table or an anti-roll bar rate
  that differs from the vehicle file of the run.
- A FourPost longitudinal jacking coefficient differs by more than 5 %
  (at least 1e-4 N/N) from the contact-patch coefficient that the
  `tools/anti_paths.py` computes from the `vehicle.yml` hardpoints, with no
  BobSim code. FourPost averages over the heave sweep. On
  our car they differ by 1.5 to 2.3 %.

A check that the pin cannot answer is `UNAVAILABLE`. It is not a pass.
At `999dc84` one check is unavailable: the CSV does not name its vehicle.
The acceptance is a software check. It is not a physical validation of
the car.

At `999dc84` our car passes the static balance closure. BobLib `75b6e03`
removed the closure drift that `1bd6d78` had (4.39 N at 118 s). So a
closure failure is now a `FAIL`, not a known upstream defect.

### Run a BobSim target on a candidate

A candidate is a changed copy of the car, for example with the frozen 2027
hardpoints. It lives in `out/<name>/` with its own `bundle.yml`. Do not
commit it. See
[edit-vehicle](skills/edit-vehicle/SKILL.md#check-a-candidate).

```bash
make car T=standard-eval-four-post VEHICLE=out/frozen-2027/vehicle.yml
make four-post-acceptance T=standard-eval-four-post VEHICLE=out/frozen-2027/vehicle.yml
```

`VEHICLE` is relative to `simulation/`. Without it, `make car` uses
`../vehicle/vehicle.yml`, which is `vehicle/vehicle.yml` at the repo root.
With it, `make car` changes these steps:

- It stops if `VEHICLE` is not a file directly in `out/<name>/`. A deeper
  folder is refused. The repo has one vehicle file. The container sees only the repo.
- After step 1, it runs the candidate check of `make check-vehicle` with
  `out/<name>/bundle.yml`. It stops on a problem, before it writes
  anything.
- BobSim stages the records of the candidate, not of `vehicle/vehicle.yml`.
- It writes the outputs to `out/car/<target>--<name>/`. `<name>` is the
  folder under `out/`. A run on
  `vehicle/vehicle.yml` writes to `out/car/<target>/`. `make car` refuses
  a target name with `--`, so two cars never
  share a folder. It also refuses a name that starts with `.` or `-`, so
  `T=..` cannot clear `out/`.
- `identity.json` names the candidate path and its sha256. It sets
  `vehicle.candidate` to `true`. The candidate is not the vehicle member
  of `vehicle/bundle.yml`. The `bundle` entry is `out/<name>/bundle.yml`.

`make four-post-acceptance` with the same `VEHICLE` reads
`out/car/<target>--<name>/`. It compares the executed setup with the
candidate. If you change the candidate after the run, the acceptance
fails.

### Modelica initialization

BobLib's `VehicleSim` starts from a solved quasi-steady-state (QSS) pose,
`pQSSInitialization`. That pose was solved for BobSim's own car. Since BobSim
`276e720` (#74), the generator keeps the pose only when the new record
matches the solved record exactly. Otherwise it stops and writes nothing,
unless the vehicle file sets `modelica_initialization: legacy`.

Our `vehicle/vehicle.yml` sets `legacy`. The reasons:

- Our car differs from the solved record, so the default (`preserve`)
  stops the generator. BobSim's own `vehicle.yml` also differs from it.
  BobSim's `tests/test_modelica_generator.py` expects that.
- With `legacy`, the generator writes a `VehicleSim` without the solved
  pose. The model starts from BobLib's settling start.
- At the old pin `4da577a`, the generator did the same, without a
  setting and without a message. So `legacy` keeps the start that our car
  had before the move.

A solved pose for our car needs a recalibrated BobLib record. That is
BobLib work. Until it exists, keep `legacy`.

## The Lite tier

BobSim `f8a35b7` (#228) replaced the DynPy lap, GGV and YMD models with
BobLib's compact vehicle. Three things to know:

- **Our car stops it.** The Lite vehicle needs
  `native.halfshaft_inertia_kg_m2`, and our `vehicle.yml` does not have it.
  BobSim's own car uses 0.02 kg m^2, with no source. Add a value to our car
  only with a named source.
- **It ignores `paths.tire_templates`.** It looks for the tire name in
  `bobsim/vehicle/tires/` only. So `make car` refuses a tire from another
  folder that has the name of a BobSim tire, and a Lite target stops on any
  other name. The fix is in BobSim.
- **The numbers change.** It is another model, so a GGV or a lap from DynPy
  does not compare with one from Lite. Name the BobSim commit with each
  result.

These need Lite: the `lap-eval*` and `envelope-*` targets, `opt-envelope` and
`python -m beamng.course.bobsim_lap`. The standard evaluations, the other
`opt-*` targets, the studies and the FMU for the autonomy stack do not.

## The pin

The pin is the submodule commit. To move it, follow
[bump-bobsim](skills/bump-bobsim/SKILL.md). One PR moves the pin and fixes
anything the move breaks.

After you pull a pin move, update your checkout from `simulation/`:

```bash
git -C bobsim submodule deinit -f --all
make init
```

The first command removes the nested submodules of the old pin. Without
it, a nested submodule that BobSim moved stays as an untracked folder, and
`make car` and `make fmu` refuse the checkout. If you ran `make init` first,
it names the folder and says how to recover.
`make init` gets the new submodules and builds the image again. The image
tag does not change with the pin, so an old image stays in use until you
build again.

### BobSim `00ce0b3` and BobLib `9568ab8`

This PR moves the pin from `1d9b382` to `00ce0b3`
([BobSim #224](https://github.com/BobDyn/BobSim/pull/224)). BobLib moves
from `6152838` to `9568ab8`. These commits can change a result for our car:

| Commit | Class | Effect |
| ------ | ----- | ------ |
| BobLib #134 | Model input | The road contact uses `tire.vertical_stiffness_n_per_m` and `tire.vertical_damping_n_s_per_m`. Before, it used 100,000 N/m and 750 N s/m for every car. Our car has 98,947 N/m and 115.844 N s/m, so the tires deflect about 1% more and damp roll and heave less. |
| BobLib #127 | Physics | The aero load acts at the design position of the aero reference. Before, it sat 41 mm to one side on our car. The default start pose has loaded tires. |
| BobLib #125 | Numerics | The FMU applies input derivatives inside each CVODE call. An importer that sets none gets bit-identical results. |
| BobLib #129 | Numerics | Every exported FMU starts its solver again at a jump of a held input. An input that triggers an event keeps its state reset. |
| BobLib #128, #130, #132, #133 | Numerics | Faster corner kinematics and event checks for the FMUs, and the Lite FMU. The assembled vehicle keeps its equations. |
| BobLib #138 | Numerics | An exported FMU checks for events with only the equations that its events need. Each step is about a third faster, and the result changes by solver error. |
| BobLib #122 | Model check | A push/pullrod or drop link that can no longer reach its bellcrank or bar arm stops the run with a named assertion. In the FMU the step returns `fmi2Error`. |
| BobSim #224 | Numerics | The Lite GGV and lap find limit points that they lost before. The default lap grids start at 5 m/s, and the default GGV stops at 8.2 m/s^2. |

BobLib #115 lets a gearbox change the drive ratio. Our car has a fixed ratio,
so no number moves. BobLib #143 lets the Lite build use the SUNDIALS 7
of our image. Run `make build` to get it. The other commits move files, tests
and docs.

### BobSim `1d9b382` and BobLib `6152838`

This PR moves the pin from the superseded `c3af773` history to BobSim
main `1d9b382`. BobSim rewrote its main history and now rejects the old
history in CI. The live pin brings BobLib `6152838`. Do not move BobLib
separately.

| Commit | Class | Effect |
| ------ | ----- | ------ |
| `b61c4ac` | Model input | The demonstration tire targets 1.05 peak friction. The default steady-state sweep keeps 22 settled points and stops at 8 m/s^2. Our car keeps its own tire files. |

`5b9d35e` (#233) fixes the Lite build and runs Lite studies in Docker.
`5cef878` documents the example tire. `b00ea95` and `1d9b382` reject
superseded histories and show the migration command. These commits do not
change our vehicle values.

### BobSim `c3af773`

This PR moves the pin from `d89184e` to `c3af773` (BobSim main). BobLib
stays at `7870671`. Its folder is now `external/BobLib`.

| Commit | Class | Effect |
| ------ | ----- | ------ |
| `f8a35b7` (#228) | Physics/model | KinPy and DynPy are gone. Lap, GGV and YMD targets run on [Lite](#the-lite-tier). The corner solver moves to `bobsim/vehicle/`. |
| `12c824b` (#226) | Model input | BobSim's own car loses six driveline fields that nothing reads. Our car still has them, and the generator still lists each one as unbound. |

#222 locks the Python packages with uv. #225, #227 and #229 to #232 move
files and docs. The table in [Old to new names](#old-to-new-names) maps
the names that lhre used.

We compared the parts that lhre uses, on our car, at both pins:

| Part | Poses or points | Largest difference |
| ---- | --------------- | ------------------ |
| Modelica records of our car | every record | 0 (same bytes) |
| Front corner geometry | 429 (wheel travel of 30 mm, rack travel of 40 mm, both ways) | 0 |
| MF5.2 tire forces | loads of 100 N to 1600 N, slip of 0.25 rad and 0.2, camber of 0.05 rad, both ways | 0 |
| GGV vehicle projection | each field | 0 |
| Road-wheel angle to rack travel | 1101 angles, 0.55 rad both ways | 0.55 um |

DynPy interpolated the rack travel from a table. BobSim now solves the
linkage for each angle, which gives the 0.55 um. That is 0.002 deg at the
handwheel.

### BobSim `22c5056` (autonomy, #91)

PR #91 advances `fe03bab` to `22c5056` (BobSim main). BobLib remains at
`1bd6d78`. No vehicle numbers change.

The following commits change physics or numerics since `fe03bab`:

| Commit | Class | Effect |
| ------ | ----- | ------ |
| `9d36539` (#121) | Physics/numerics | Close transient wheel torque and normal loads together; reject unresolved balance. |
| `9ebc220` (#122) | Physics | Balance planar corner loads for an off-center CG. |
| `61a5561` (#123) | Numerics | Preserve GGV feasibility during interpolation. |
| `22c9d66` (#124) | Physics/model input | Solve separate signed GGV branches. |
| `a765657` (#136) | Physics | Close planar roll/pitch moments at KinPy contact positions. |
| `304cb6e` (#142) | Model input | Require linked QSS inputs and retain envelope parameters. |
| `8c39a1a` (#143) | Model input | Preserve imported track widths and resample racing-line gates. |
| `e76475b` (#144) | Numerics | Use sparse analytic racing-line gradients. |

Other commits change packaging, replay, identity, reports and the analysis
workspace. `1acfe2d` (#139) changes the default lap reference to a fixed
minimum-curvature line. Old lap, envelope and autonomy study results are
historical until rerun at this pin. The ROS plant uses direct transient
stepping; it does not use BobSim's QSS lap planner.

### BobSim `d89184e`

This PR moves the pin from `35e7c24` to `d89184e` (BobSim main), the merge
of BobSim #221. BobLib stays at `7870671`.

#221 makes the `opt-*` targets sweep the car in `BOBSIM_VEHICLE` and
compile it from a staged BobLib copy. Before, they swept BobSim's own car and took only the
FourPost metrics from ours. It also keeps the `envelope-ymd` slice cache
under `BOBSIM_OUT`. A study that runs again in the same process stages the
car again when its vehicle file changes. No standard evaluation changes.

### BobSim `35e7c24` and BobLib `7870671`

This PR moves the pin from `d486bd3` to `35e7c24` (BobSim main). BobLib
moves from `4f627f8` to `7870671`. These commits change physics, numerics
or model inputs for our car:

| Commit | Class | Effect |
| ------ | ----- | ------ |
| `75206ad` (#207) | Physics/numerics | Moves BobLib to `7870671`. Transient response metrics use a uniform physical time grid. |
| BobLib `e54b507`, `517dba6` | Physics/numerics | Wheel compliance, clutch events, joint conditioning and differential equations change in the driving solver. |
| BobLib `4fd22b8` | Numerics | Inverter voltage limits and maneuver stops stay numerically consistent. |
| BobLib `b12ddb2` | Physics | Wheel alignment and brake transition calibration stay active. Constant-efficiency gearing is new. |
| BobLib `a70107c`, `ca8724b` | Model input | Steady steering runs in two rate-bounded stages. Steady-state targets continue in one vehicle process. |
| BobLib `c2e33b7`, `459b830` (#205) | Model input | Damper curves resolve per corner, with an axle fallback. |
| BobLib `9a3f6cf`, `3b482df`, `20567d3` (#206) | Model input | A motor speed curve can limit shaft torque. A speed-scheduled gearbox is new. Envelope studies read the motor curves and the gear schedule. |
| `eab5aaf` (#202), `1177924` (#203) | Numerics | Steady-state and step endpoints use physical time. Steady targets group by speed, and only validated holds count. |
| `2b92921` (#212) | Model input | The steady-state hold override now reaches the model. Its value is the BobLib default, 1.0 s, so no number moves. |
| `797210a` (#217) | Model input | The reduced models take pedal inputs through BobLib's VCU law. `ModelInputs` stays the plant actuation for QSS trims and the GGV. |
| `0d41307` (#219) | Numerics | KinPy solves each corner with Newton and an exact Jacobian. Positions match the old solver to 6e-12 m. |

These commits change where outputs go and how BobSim builds:

- `a4eff3a` (#191) sends the lap, envelope, vehicle review and
  optimization results through `BOBSIM_OUT`.
- `abdc1c9` (#168) caches compiled simulators by content in
  `.cache/bobsim/models`, relative to the folder that runs `make`.
  `BOBSIM_MODEL_CACHE` moves it.
- `30048d9` (#214) folds every `clean-*` target into one `make clean`.
  `clean-all` no longer exists.

The other commits add the native and DAE vehicle builds, the study runner
in the app, the autonomous lap driver, DOE tools, docs and CI. They do not
change our standard evaluations.

BobSim's `vehicle.yml` gained `architecture.differential`,
`architecture.front_brakes`, `architecture.rear_brakes` and
`native.halfshaft_inertia_kg_m2`. Our car does not set them. Only BobSim's
app and its native builds read them, and the app fills `ClutchLSD` (from
`diff_use_lsd`), `Outboard`, `Outboard` and 0.02 kg m^2 when they are
missing. The standard evaluations and DynPy do not read them, so no
number of ours moves. Add them to our car only with a named source.

The FMU exporter pin moves to BobLib `7870671` with this pin.
`VehicleFMI` now takes a replaceable chassis model. Its default is the
`DoubleWishbone` chassis that the wrapper used before.

### BobSim `d486bd3` and BobLib `4f627f8`

This PR moves the pin from `f2073e6` to `d486bd3` (BobSim main). BobLib
moves from `f3d2ccb` to `4f627f8`. These commits change physics, numerics
or model inputs for our car:

| Commit | Class | Effect |
| ------ | ----- | ------ |
| BobLib `5c17bc5` (#92) | Physics/numerics | Bellcrank and stabilizer-bar loops use closed-form joints. This prevents the nonlinear solver from selecting the alternate assembly and leaving the car nose-up. |
| `a648032` (#169) | Model input/numerics | Optimization runs can override 14 more alignment, mass, CG, inertia and frame-stiffness inputs without another compile. The pin includes a tool that checks whether each override changes the model. |

BobSim `d486bd3` also loads its agent rules and checks documentation
references. The FMU exporter pin moves with BobSim's nested BobLib pin.

### BobSim `f2073e6`

This PR moves the pin from `eed0aba` to `f2073e6`, the merge of
[BobSim #176](https://github.com/BobDyn/BobSim/pull/176). #176 adds
`BOBSIM_VEHICLE`, `BOBSIM_OUT` and the staged BobLib build that `make car`
needs. It changes no physics, numerics or model inputs. BobLib stays at
`f3d2ccb`.

### BobSim `eed0aba` and BobLib `f3d2ccb`

This PR moves the pin from `999dc84` to `eed0aba`, the merge of
[BobSim #189](https://github.com/BobDyn/BobSim/pull/189). BobSim's only
change is its BobLib pin, from `2935955` to `f3d2ccb` (BobLib main). These
BobLib commits change physics, numerics or model inputs for our car:

| Commit | Class | Effect |
| ------ | ----- | ------ |
| BobLib `282cffd` (#71) | Model input | Toe, camber, frame mass, CG and aero mount become run-time parameters. BobSim's TransientEval metrics move a little, for example step lateral-acceleration overshoot from 20.6 % to 19.4 %. |
| BobLib `f3d2ccb` (#89) | Numerics | The FMU exporter reuses LU factors in torn linear systems and keeps CVODE's Jacobian for up to 500 steps. The [FMU real-time test](../../autonomy/testing/2026-12-03-fmu-realtime/README.md) measured the Orion FMU 3.25 times faster on a cloud x86 machine, and 2.3 times faster on hil. |

BobLib `c3a8bf4` (#73) changes only BobLib's CI. The FMU exporter pin moves
with this pin, because `test_fmu_source.py` requires both to match.

### BobSim `999dc84` and BobLib `2935955`

This PR moves the pin from `f58f932` to `999dc84` (BobSim main). BobLib
moves from `75b6e03` to `2935955`. These commits change physics, numerics
or model inputs for our car:

| Commit | Class | Effect |
| ------ | ----- | ------ |
| `1af10a0` (#151) | Model input | A shock takes a named TTX25 setting (`damper:`) or a `damper_table`, not both. Damper curves load from a run-time table file, so a damper change needs no rebuild. BobSim's own car moves to TTX25 C12/R12 curves. |
| BobLib `2935955` (#31) | Model input | BobLib reads tabular damper curves from that file and reports damper output channels. |
| `ef98f2f` (#172) | Numerics | GGV polishes each boundary point with Newton steps across the drive/brake kink. Residuals fall from about 5e-5 to 1e-10 rad/s^2. |
| `17977c0` (#170) | Model input | The DOE damper knob scales the whole damper curve. It is the rate just below zero velocity. |
| `241a5ef` (#164), `999dc84` (#173) | Numerics | GGV uses a faster cross product and batched constraint Jacobians. BobSim reports bitwise-identical results for #164. |
| `7de6390` (#171) | Numerics | `lap-eval-qss` solves its GGV speed slices in worker processes. BobSim reports bitwise-identical results. |

Other commits change the build (`bcd6605` #163, `1dfca69` #167) and the
Modelica write step (`026667c` #162). #162 adds the public
`write_modelica_plan(plan, boblib_root=...)`, which writes a plan into a
staged copy of BobLib.

Our `vehicle/vehicle.yml` now uses the same `damper:` block as BobSim's
car: Yiming's TTX25 C12/R12 curves, 6 compression and 10 rebound clicks
from closed, 4.3 high-speed turns from open. It replaced linear
`damper_table` rows (850 N and 1300 N at 1 m/s), BobSim's values from
before #151. The setting is BobSim's, not a measured Orion setup. The Orion
pre-event checklist gives other clicks per corner, but `damper_curves`
only has curves at 4.3 high-speed turns (low-speed 0 to 25 clicks) or at 0
low-speed clicks (high-speed 0 to 4.3 turns), set per axle. Those settings
need new BobSim data before our car can run them.

A GGV, lap or DOE damper result made before this pin is historical. Run it
again before you use it.

### BobSim `f58f932` and BobLib `75b6e03`

PR #193 moves the pin from `22c5056` to `f58f932` (BobSim main). BobLib
moves from `1bd6d78` to `75b6e03`. These commits change physics, numerics
or model inputs for our car:

| Commit | Class | Effect |
| ------ | ----- | ------ |
| `fa62abc` (#153) | Model input | A runtime override that cannot take effect stops the run. |
| `0b96c31` (#154) | Model input | FourPost sends bar rates only to the rig bars that exist. |
| `cf9da89` (#155) | Numerics | FourPost measures static balance from executed signals. |
| `17ce5a8` (#158) | Model input | VehicleSim braking uses `brake.front_bias` from `vehicle.yml`. |
| `f58f932` (#160) | Physics/model input | BobLib nested records, new driveline (`ClutchLSD` law, halfshaft inertia, chassis-reacted drive), inboard rear brakes, quasi-static FourPost rig. |
| BobLib `6df65e6` (#61) | Physics | The LSD `slidingFrictionRatio` default is 1. 0.85 drove a stick-slip limit cycle. |

At #160 the generator maps `powertrain.pDriveline` through BobLib
`MIGRATION.md`. It stops on an unknown field, on unequal left and right
halfshaft values, and on `pVCU.finalDriveRatio`. Our file has none of
these. These fields of our file have no BobLib home and stay unbound:
`diff_T_capacity_max`, `diff_clutchEffectiveRadius`, `diff_w_transition`,
`diff_c_viscous`, `halfshaftLeftJEquivalent` and
`halfshaftRightJEquivalent`. The generator lists each one.

A Modelica result made before this pin is historical. Run it again before
you use it.

### Old to new names

BobSim `d446535` (#227) to `b9d385b` (#230) put the source in one package.
This table maps the names that lhre used.

| At `d89184e` | At `c3af773` |
| ------------ | ------------ |
| `common.{vehicle_io,damper_curves,yaml_io}` | `bobsim.vehicle.{vehicle_io,damper_curves,yaml_io}` |
| `common/tire_templates/` | `bobsim/vehicle/tires/` |
| `engines.kinpy.kinematics.CornerKinematics` | `bobsim.vehicle.wishbone.CornerGeometry` (no `curve_values`) |
| `engines.dynpy.tire.MF52Tire` | `bobsim.vehicle.mf52.MF52Tire` |
| `engines.dynpy.Vehicle`, `ModelInputs` | None. Use an FMU. |
| `app.tire_eval` | `app.server.tire_eval` |
| `app.modelica_generator` | `bobsim.build.modelica_generator` |
| `simulations.lap.core.*` | `bobsim.analyses.lap.core.*` |
| `simulations.envelope.{vehicle_loader,vehicle_yaml}` | `bobsim.analyses.envelope.{vehicle_loader,vehicle_yaml}` |
| `simulations/response/mbd/four_post/` | `bobsim/analyses/four_post/` |
| `simulations/response/mbd/` | `bobsim/analyses/response/mbd/` |
| `optimization/` | `bobsim/optimization/` |
| `requirements.txt` | `pyproject.toml` and `uv.lock` |
| BobLib at `engines/boblib` | BobLib at `external/BobLib` |

BobSim `6629ab8` (#82) and `6329270` (#97) moved its source. The pin moved
from `4da577a` to `fe03bab` in two steps. This table maps the names that
lhre used.

| At `4da577a` | At `fe03bab` |
| ------------ | ------------ |
| `_0_Utils.vehicle_io` | `common.vehicle_io` |
| `_0_Utils.kin_py.kinematics` | `engines.kinpy.kinematics` |
| `_0_Utils.dyn_py` | `engines.dynpy` |
| `_0_Utils.lap_sim.{qss,racing_line,track}` | `simulations.lap.core.{qss,racing_line,track}` |
| `_2_EnvelopeSim.{vehicle_loader,vehicle_yaml}` | `simulations.envelope.{vehicle_loader,vehicle_yaml}` |
| `_5_App.tire_eval` | `app.tire_eval` |
| `_5_App.modelica_generator` | `app.modelica_generator` |
| `_3_StandardSim/LapTimeEval/lap_time_eval_config.yml` | `simulations/lap/lap_time_eval_config.yml` |
| `_3_StandardSim/_modelica_runner.py` | `simulations/response/mbd/_modelica_runner.py` |
| `_3_StandardSim/generated_results/` | `simulations/mbd/generated_results/` |
| BobLib at `_0_Utils/external/BobLib` | BobLib at `engines/boblib` |

BobSim `f58f932` (#160) moved to the nested BobLib records. This table maps
the BobLib names that lhre used. BobLib `MIGRATION.md` has the full map.

| At `22c5056` | At `f58f932` |
| ------------ | ------------ |
| `Experiments/Standards/Templates/Vehicle/` | `Experiments/Standards/BobSimTemplates/` (generated package) |
| `Experiments/Standards/Templates/FourPost/` | `Experiments/Standards/BobSimTemplates/` (generated package) |
| `pVehicle.pFrAxleDW.*`, `pVehicle.pRrAxleDW.*` | `pVehicle.chassis.frontAxle.actuation.*`, `pVehicle.chassis.rearAxle.actuation.*` |
| `pVehicle.pFrStabar`, `pVehicle.pRrStabar` | `pVehicle.chassis.frontAxle.stabilizer`, `pVehicle.chassis.rearAxle.stabilizer` |
| `vcu.*` runtime overrides | `driver.*` |

FourPost still sends its bar rates to the rig bars `pFrStabar.barRate` and
`pRrStabar.barRate`.

`make test` fails if lhre code or docs outside `studies/` use a name from
the left column.

### What changed in BobSim from `4da577a` to `fe03bab`

The move takes 43 BobSim commits. These 21 change physics, numerics or
model inputs. A result made at `4da577a` is stale when it depends on one
of them. Run the study again before you use it.

| Commit | PR | What changes |
| ------ | -- | ------------ |
| `739143a` | #70 | FourPost front anti-dive report sign. lhre adopted it first, in its own pin move. |
| `bfebb33` | #71 | OpenModelica 1.26.3 to 1.27.1. FourPost does not compile at this commit alone. |
| `4f25698` | #72 | BobLib `e03da04`: new joint reference frame. 7 ramp-steer metrics leave tolerance. |
| `276e720` | #74 | Generator keeps a solved QSS pose only on an exact record match. |
| `8d66f07` | #75 | DynPy suspension rates come from the requested vehicle. |
| `dc248ef` | #83 | KinPy quarter-car solver replaces the corner solver. |
| `816ac5f` | #84 | Rack and corner travel couple through KinPy in DynPy and GGV. |
| `58c7f58` | #86 | MF5.2 force module. |
| `1e95049` | #87 | MF5.2 replaces the tanh tire and the 0.8 friction floor. |
| `37a0057` | #88 | Front and rear tire fits stay separate. |
| `9054512` | #90 | MF5.2 moments and the full tire wrench. |
| `6cfac24` | #91 | Centered QSS derivatives near zero. |
| `9a56d44` | #92 | Out-of-fit tire trims fail. GGV retries roots. |
| `e8436f3` | #93 | QSS path-frame and rolling acceleration targets. |
| `29b3c88` | #95 | QSS height and attitude stay stationary on level roads. |
| `40cd2da` | #99 | DynPy slip-root search starts at zero slip. |
| `87ae3ca` | #101 | DynPy ramp and step steer path. |
| `b6dcd1e` | #103 | Implicit solver Jacobian probes and a separate ramp end time. |
| `d0e3d00` | #105 | PI speed control and Radau for 10 and 14 DOF. |
| `c0537ff` | #106 | Live ride heights and CFD aero moments in DynPy. BobSim's own ride-height references change. |
| `95253a2` | #110 | BobLib `1bd6d78`: bellcrank visual pickups. Equation counts change. |

The other 22 commits change layout, build, docs, reports, cache identity
or the app. `9e463c8` (#80) can evict a stale lap GGV cache. That can
change a lap result without a physics change.

### Aero ride-height references

Our `vehicle/vehicle.yml` did not take the ride-height references from
#106. Its values need a named source before they change.

- Our references are BobSim's values from before #106. They are the
  wheel centers, with z = 0.1999 m.
- That is above both CFD grids. The front grid covers 0.03556 m to
  0.10668 m. The rear grid covers 0.04191 m to 0.12573 m.
- So aero from our points clamps at the grid corner. It does not change
  with ride height or pitch.
- The Modelica tier reads these points from our staged records. It clamped
  in the same way at `4da577a`. A Modelica result at speed for our car
  uses the corner of the map.
- At `fe03bab`, DynPy, GGV and the lap read these points too. At
  `4da577a`, DynPy used a fixed 76.2 mm ride height. No lhre target or
  study runs DynPy, GGV or the lap on our file today.
- Treat an aero-dependent DynPy, GGV or lap result for our car as invalid
  until a named source gives chassis ride-height points.
- BobLib's record for BobSim's car holds chassis points for the same aero
  map. A vehicle change that uses them for our car needs a named source
  that says they fit our chassis.

When the points move inside the grids, remove this section.

## Windows

- `make init` checks out the submodules with LF endings and long paths on.
  A CRLF checkout makes BobSim report every generated record as stale.
- Do not clone lhre with `--recurse-submodules` on Windows. If you did,
  run `git submodule deinit -f simulation/bobsim`, then `make init`.
