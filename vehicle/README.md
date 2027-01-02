# vehicle

The parameters of the current car. This is the one source of truth for
simulation and autonomy. Other packages can use it too.

| File | What it holds |
| ---- | ------------- |
| `vehicle.yml` | Mass, CG, inertia, suspension, tires, aero and powertrain. Schema `boblib.vehicle.v1`. |
| `bundle.yml` | Which car `vehicle.yml` is, and how much of that is known. Schema `lhre.vehicle-bundle.v1`. See [The bundle](#the-bundle). |
| `private/` | A place for a private tire file, which git ignores. See [private/README.md](private/README.md). |
| `autonomy.yml` | The numbers that BobSim does not use: body box, wheel width, steering and speed limits, brakes and sensor mounts. Autonomy reads all of them. The BeamNG model reads the steering limits. Schema `lhr.vehicle.v2`. Not a bundle member. |
| `loader/` | The Python and C++ loaders for `autonomy.yml` and `vehicle.yml`, with no ROS. See [loader/README.md](loader/README.md). |

## Use it

- **Simulation:** `make test` and studies read this file through the
  `BOBSIM_VEHICLE` environment variable. To run a BobSim target on this
  file, use `make car T=...`, which hands it to BobSim the same way.
  `make bobsim T=...` runs BobSim's own car. See
  [simulation/README.md](../simulation/README.md).
- **Autonomy:** `lhr_vehicle` reads `autonomy.yml` and takes the
  wheelbase, track, wheel radius, sprung mass, sprung centre of mass,
  sprung inertia and wheel masses from `vehicle.yml`. It does this with the shared loaders in
  [`loader/`](loader/README.md). See
  [lhr_vehicle](../autonomy/ros2/src/lhr_vehicle/README.md).
- **BeamNG:** the generator in `simulation/beamng/` reads `vehicle.yml`.
  It takes the steering lock and rate from `autonomy.yml`, through the
  Python loader in [`loader/`](loader/README.md). See
  [simulation/beamng](../simulation/beamng/README.md#how-the-model-maps-vehicleyml).
- **Bazel:** depend on `//vehicle:vehicle.yml` or `//vehicle:bundle.yml`.
  Both are public.

## The bundle

`bundle.yml` identifies the car that `vehicle.yml` describes. It records the
SHA-256 of each member file, the front and rear revisions, the source of the
coordinates, the frame, the datum, the mirror rule, CAD and SVN references,
the tire license, the setup and the torque topology.

- `bundle_id` names one set of member files. When the bytes of
  `vehicle.yml` or a tire change, the bundle needs the new `sha256` and a
  new `bundle_id`.
- `status` is `draft`, `candidate`, `released` or `superseded`.
- Each metadata entry is `{value, status, source}`. `source` says where the
  value comes from, or why it is unavailable.

| Evidence status | Meaning |
| --------------- | ------- |
| `measured` | Measured on the car or on a rig. |
| `cad_export` | Exported from CAD with no hand edit. |
| `declared` | A named document or owner states it. |
| `assumed` | Inferred from a named source. Nobody confirmed it. |
| `guessed` | Copied, estimated or typed by hand with no check. |
| `unavailable` | Not known. The value is `null`. |

Write an unknown value as `{value: null, status: unavailable, source: <why>}`.
Do not delete the key. A missing key fails the check. Do not write a
revision, a URL, a datum or an approval that no source states.

### What `make check-vehicle` checks

Run it from `simulation/`. It runs `python tools/bundle.py check` in the
container.

1. Each member hash matches the file bytes. The hash basis is the file as
   committed, with LF line ends. A source file outside git records the
   hash of its own bytes and `stored: external`. The check cannot read it.
2. The tires that `vehicle.yml` loads are the bundle tires, byte for byte.
3. `tools/vehicle_checks.py` checks `vehicle.yml` against the bundle
   `frame`. It checks units (key suffix and plausible range), that every
   hardpoint exists, that every stored point is on the left side (y > 0),
   the mirror rule, the datum declaration and singular geometry: a
   zero-length member, a ball joint on its hinge axis, a tie rod with no
   steering arm and wishbones that do not locate the upright. Each failure
   names the key path, for example `vehicle:rear.suspension.lower_aft_i_m`.
   The output also gives the datum status of each axle.

   The check does not copy BobSim's schema. A key that lhre does not read
   passes, so a new BobSim field does not fail it. A key with a foreign
   unit suffix, such as `radius_mm`, still fails. So does a near miss of a
   known key that is itself missing, such as `spring_tabel` in place of
   `spring_table` (`unknown_key`). A similar key beside the known one, such
   as `spring_tables` next to `spring_table`, is taken as a new field and
   passes. Each shock must include `spring_table` and `free_length_m`.
   If either key is absent, the check reports `missing_key` with the full
   path of the required key. The check uses BobSim to resolve each shock's
   damper curves and reports its errors as `bobsim_rejects`. With corner
   damper support, a candidate can add `damper_by_side` with a `left` and
   `right` curve. Keep one shared `damper` or `damper_table` for that axle.
4. BobSim loads `vehicle.yml`.
5. A `draft` or `candidate` bundle can hold `assumed`, `guessed` and
   `unavailable` entries. The check lists them. A pass ends with
   `candidate: software checks passed. Not hardware approval.`
6. A `released` bundle needs `release.approved_by`, `release.decision_ref`
   and `release.date`. Every entry must be `measured`, `cad_export` or
   `declared`. Only `vehicle/vehicle.yml` can be released.
7. An axle source of kind `hand-entered` must be `guessed`. A hand
   transcription of hardpoints therefore cannot be released.
8. With `BASE=<git ref>`, the check fails when a member hash changed and the
   `bundle_id` did not. A released bundle can only change to `superseded`.
   In a git worktree, the container cannot read the `.git` link. Run a
   `BASE=` check in a normal clone. CI runs it on a pull request, against
   the base branch.

The tool never writes `bundle.yml`. Only a person sets `released`, and only
with a release decision to cite. A passed check is a software result. It is
not hardware approval.

### Tire data

The committed car loads the tire file in the BobSim submodule. lhre holds
no copy, because BobSim is GPL-3.0 and lhre is MIT. To run on a tire that
cannot be public, put it in [private/](private/README.md).

A tire is restricted unless its license is `public` with status `measured`,
`cad_export` or `declared`. A missing license means restricted. Run
`python tools/bundle.py restricted` in the container to list the restricted
files. Do not upload them as CI artifacts. Record their hashes instead.

An FMU of the car holds the tire numbers too. Only the
[ready-made Lite FMU](../simulation/docs/fmu.md#ready-made-lite-fmu) can be
shared, because its build leaves them out and checks that.

### The current bundle

`orion-baseline-5` is a `candidate`. Its tire is BobSim's synthetic
example, a placeholder with no measured data. Do not use it for lap time,
grip limits or setup choices. `orion-baseline-4` and earlier had another
tire, so their results do not compare with this one. `vehicle.yml` equals the BobSim
`4da577a` baseline ("Orion" in BobSim) except `paths`,
`modelica_initialization`, `diff_kineticFrictionRatio` and the dampers. That
ratio is 1, the BobLib default since BobLib #61. 0.85 drove a stick-slip
limit cycle in steady cornering. `orion-baseline-1` had 0.85. The dampers
equal BobSim `999dc84`: Öhlins TTX25 C12/R12, 6 compression and 10 rebound
clicks from closed, 4.3 high-speed turns from open, on both axles. That is
BobSim's setting, `assumed` for our car. The Orion pre-event checklist lists
other clicks per corner, but BobSim's TTX25 dataset has no measured curve
for them. `orion-baseline-2` had linear `damper_table` rows.

No record gives a suspension revision, CAD or
SVN reference, z datum, setup name or torque reaction. The driven axle and the regen axle are `assumed` rear from the
BobSim driveline record. Run `make check-vehicle` to list every open entry.

## Change it

1. Edit `vehicle.yml`. Keep SI units and the unit suffix in each key
   (`_m`, `_kg`, `_n_per_m`).
2. Edit `bundle.yml`. Set `members.vehicle.sha256` to the new hash and set a
   new `bundle_id`. Update the entries that the change affects, with their
   source.
3. Run `make test` and `make check-vehicle` from `simulation/`. Both must
   pass.
4. Regenerate the Gazebo models from `autonomy/ros2/`:
   `python3 src/lhr_gazebo/scripts/generate_vehicle_model.py`. Commit the
   four SDFs in `lhr_gazebo/models/fsae_vehicle/`. The `lhr_gazebo` tests
   fail if one is stale. Do this step also after an edit to `autonomy.yml`.
5. Say in the PR what changed and why. A study result is the best reason.

To check a changed car without a commit, see
[edit-vehicle](../simulation/docs/skills/edit-vehicle/SKILL.md#check-a-candidate).

## Gotchas

- Entries under `paths:` resolve from the BobSim root (`simulation/bobsim`),
  not from this directory. That is why the tire path is
  `bobsim/vehicle/tires`, the folder of BobSim's example tire. A BobSim pin
  bump can change that file. Then `make check-vehicle` fails until the
  bundle has the new hash and a new `bundle_id`.
- `modelica_initialization: legacy` sets how the Modelica model of this
  car starts. See
  [simulation/docs/bobsim.md](../simulation/docs/bobsim.md#modelica-initialization).
- A change to the wheelbase, track, wheel radius or masses in `vehicle.yml`
  also changes the autonomy car. Regenerate the Gazebo models
  ([lhr_vehicle](../autonomy/ros2/src/lhr_vehicle/README.md#regenerating-the-gazebo-model))
  and commit them in the same PR. `lhr_gazebo`'s tests fail until you do.
- `autonomy.yml` is not in `bundle.yml`, so an autonomy edit does not
  change the bundle id or the FMU. Keep autonomy-only numbers out of
  `vehicle.yml` for that reason.
- Files here are LF on every OS (`.gitattributes`). This keeps the
  `vehicle_sha256` in study provenance and the bundle hashes the same on
  Windows and Linux.
