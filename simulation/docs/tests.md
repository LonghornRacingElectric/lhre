# Tests

`make test` runs two checks in the container. Run it from `simulation/`
before you finish.

| Target | What it checks | Time |
| ------ | -------------- | ---- |
| `make smoke` | BobSim loads `vehicle/vehicle.yml` and its tires. It checks loading only. It does not check physics. | about 6 s |
| `make unit` | `pytest` runs the files in `tests/` and `beamng/tests/`, and one BobSim test. Then the target checks that `bobsim/` has no local changes. | about 31 s |
| `make test` | `make smoke`, then `make unit`. | about 40 s |

The times are from a Windows laptop with Docker Desktop, BobSim `fe03bab`.
The BobSim test takes about 6 s of `make unit`. The `beamng/tests/` files
took about 7 s on the host. We did not time them in the container.

## What the tests check

- `test_fmu_source.py`: matching exporter pins and Modelica trees, clean and readable dependency
  checkouts, and staging the current public generation plan without duplicate
  package-order entries. It also checks that `provenance.json` names what the
  exporter got. Native FMU checks run separately in the autonomy container; see the [FMU guide](fmu.md).

- `test_compare_fmu.py`: the comparison behind `make fmu-compare`, on small
  synthetic runs. Each output has a limit and fails alone above it. These
  cases also fail: an output that is not a number, a missing arm angle, a car
  that hardly moves, two FMUs that are not the two models of one car, and an
  old artifact. The fitted travel range is the range in BobLib.
- `test_vehicle_inputs.py`: a change to any number in `vehicle/vehicle.yml`
  changes the generated BobLib records. A short list in the test names the
  numbers that reach no record. The test does not show that a model reads the
  record. See [the numbers that the FMUs do not use](fmu.md#numbers-that-the-fmus-do-not-use).
- `test_bobsim_layout.py`: lhre code and docs use the BobSim names at the
  pin. Every import in `tools/` and `tests/` resolves. `studies/` is not
  checked, because a study only has to run when someone updates it. Our car stages into a copy of the pinned
  BobLib and leaves the pin clean.
- `test_bobsim_handoff.py`: what lhre gives BobSim arrives. Each number of a
  changed car lands in its own place in BobSim's Modelica record, on its own
  axle. BobSim builds the car that `BOBSIM_VEHICLE` names, in `BOBSIM_OUT`.
  It does not check the model, because BobSim and BobLib test that. If a pin
  bump fails here, BobSim reads our files or our variables in another way.
- `test_ci_contract.py`: the `make` targets and the CI jobs keep the
  shape on this page. `make init` and `make bump-bobsim` keep LF and long
  paths in the nested submodules.
- `test_study_gate.py`: each folder in `studies/` passes `study_gate.py`. See
  [The study gate](#the-study-gate).
- `test_study_records.py`: `make stale` compares a study with the current
  files. A stale study does not fail
  ([ADR-048](../../docs/architecture/048-study-records.md)).
- `test_new_study.py`: `make new-study` copies the template, and the
  template fills its own record. A rerun says if the answer changed, and a
  failed check keeps the old record. The target refuses a bad name and a
  name that exists.
- `test_car_wrapper.py`: `make car` on a small fake BobSim git repo that,
  like BobSim, reads `BOBSIM_VEHICLE` and writes only under `BOBSIM_OUT`.
  The target sees our vehicle and `bobsim/` stays untouched. A failed
  target and an interrupt still write a failed `identity.json`, also when
  the interrupt comes while the run folder is cleared or after the target
  stopped, a second signal comes, or the outputs cannot be copied. A SIGTERM sent to `car.py` alone,
  or a signal that comes as the target starts or during `Popen`, stops
  the target before that. A signal while `identity.json` is written or
  the run folder is opened still marks the run as interrupted. The run
  folder, `out/` and `out/car/` open to the host, also when
  `identity.json` cannot be written. A target that leaves `bobsim/`
  changed, or writes into an ignored file in it, fails. Ignored files from
  an earlier `make bobsim` run do not stop `make car`. The model cache
  lives under the run's `.bobsim/` folder, and the run reads the
  committed study configs. The build cache survives a rerun
  with the same image id. A new or unknown image id, or a run that did
  not finish, deletes it. Old
  results do not survive. No `.tir` file reaches the outputs. A candidate
  `VEHICLE` runs to its own folder. A candidate that fails the check stops
  before the target. `make bobsim` keeps BobSim's own car. It runs no
  Modelica.
- `test_four_post_acceptance.py`: the FourPost acceptance on small
  synthetic metrics files and run manifests. The metrics files use the
  `fe03bab` format, and a format with a `status` column.
- `test_vehicle_bundle.py`: the bundle rules of `make check-vehicle`.
- `test_vehicle_checks.py`: `tools/vehicle_checks.py` fails a bad vehicle
  with its key path: units, car mass, spring, bar and tire rates, missing
  hardpoints, the stored side, the frame and singular geometry. The bundle
  check runs these checks.
- `test_anti_oracle.py`: the analytical oracle in `anti_oracle.py` against
  closed forms. Cases: horizontal and inclined parallel links, known
  instant centers, front and rear signs, Fx sign reversal, inboard and
  outboard brakes, and wrench closure.
- `test_anti_paths.py`: `tools/anti_paths.py` against the oracle. A changed
  brake reaction alone does not change inboard-drive anti-squat. A negated
  sign fails.
- `test_parallel.py`: `STUDY_WORKERS` and the CPU count set the worker
  count, and `map_cases` keeps the case order, serial or in a pool.
- `beamng/tests/`: the BeamNG model of Orion. The generator keeps the mass,
  CG, inertia and pickup points of `vehicle/vehicle.yml`, and the JBeam
  names only nodes that exist. The mesh converter, the Blender-scene rules,
  the drive scripts and the BobSim comparison run without the game. See
  [the BeamNG README](../beamng/README.md#tests).

The anti tests check a model against an oracle. They do not validate the
car. See [anti-paths.md](anti-paths.md).

## The study gate

`tests/study_gate.py` reads only the study folder. So a BobSim, BobLib or
vehicle change cannot make it fail. Each rule protects one part of
[a good study](studies.md#what-a-good-study-is).

| Rule | It protects | It cannot see |
| ---- | ----------- | ------------- |
| The record shows the question, the answer, the checks, the date and the versions. | A reader knows what the answer holds for. | If the answer is right. |
| The record agrees with `provenance.json`, which names this study, and asks the question in `study.yml`. | Nobody types a version, or changes a question and keeps the old answer. | A number that is typed by hand, or an answer that is edited after the run. |
| `study.yml` has a `decision` and a `rule`. | A rerun can say if the answer flipped. | If the rule is fair, or came before the run. |
| Each entry under `assumptions`, and each other `value` in `study.yml`, has a `status` and a `source`. | No assumption without a source. | A car number under `parameters` or `sweep`, or in a `.py` file. |
| No study imports another study. | Shared code goes to `tools/`. | Code that was copied, or loaded with `importlib` or a file path. |
| No `TODO` stays. | A template does not merge. | |

To change a rule, change `study_gate.py`, its bad example in
`test_study_gate.py` and this table in one PR. Delete a rule that stops good
studies.

## Coverage

CI runs `make unit COVERAGE=1` and puts the line coverage of `tools/` on
the run's summary page. It's a report, not a gate: aim high on the code you
change, and say why in the PR if a new tool goes untested. To get the same
report locally, download the wheels the container can't fetch itself:

```bash
pip download --no-deps --only-binary=:all: --platform any --python-version 3.11 \
  --implementation py --require-hashes -r coverage-requirements.txt -d out/wheels
make unit COVERAGE=1   # writes out/coverage.md
```

`car.py` and `car_identity.py` are left out: `test_car_wrapper.py` runs
them from a copy, which coverage can't tie back to the files.

CI also runs a failed test one more time
([flaky tests](../../docs/testing.md#flaky-tests)). `COVERAGE=1` turns that
on too, because its plugin comes with the same wheels.

## Add a test

- Put the file in `tests/` and name it `test_<topic>.py`. Do not put tests
  in a study folder or in `tools/`.
- Keep each test fast. Do not compile or run Modelica. Do not run a study.
- Use small synthetic inputs. Do not put restricted tire data in a test.
- Write files only under the pytest `tmp_path`. `make unit` fails when
  `bobsim/` changes.
- Import BobSim. Do not copy BobSim code into a test.

## Git in the container

Some tests and `tools/provenance.py` run git in the container. In a git
worktree, the `.git` file of the submodule points to a host path. The
container cannot see that path. Those checks then skip and show the reason.

`LHRE_REQUIRE_GIT=1` changes that skip into a failure. CI sets it.

`make unit` checks `bobsim/` again on the host after `pytest`. That check
works in a worktree too.

## CI

The repo's `.github/workflows/ci.yml` runs the simulation checks on pull
requests, in the merge queue, on pushes to `main`, every Monday and by
hand. Its `Changes` job
decides which jobs run. All three jobs are part of the required `All checks passed`
check. The full run of every standard evaluation is in
`.github/workflows/simulation.yml`.

### fast

The `Simulation fast checks` job runs when a change touches
`simulation/`, `vehicle/`, `.gitmodules`, `ci.yml` or `tools/ci/changes.py`.

1. Build the image with the GitHub Actions layer cache. A layer is built
   again only when the BobSim `Dockerfile`, `pyproject.toml` or `uv.lock` changes.
   Only then does CI download from the OpenModelica servers, so an
   OpenModelica outage blocks only a run that changes the image.
2. Check that BobSim loads the vehicle: `make smoke`.
3. On a pull request, in the merge queue and on a push to `main`, check
   that a changed bundle member has a new `bundle_id`. On a pull request,
   the step fetches the base branch, then runs
   `make check-vehicle BASE=origin/<base branch>`. In the merge queue, it
   fetches the merge group's parent commit (`merge_group.base_sha`) and
   compares with that. The parent commit has every PR merged since the
   PR's own run, so a `bundle_id` that one of them took fails in the
   queue, not on `main`. On a push to `main`, it compares with the commit
   before the push (`github.event.before`). An admin merge skips the
   queue, so this catches its `bundle_id` clash. Other branches can lose
   that commit to a force-push, so their pushes skip the check.
4. Run the unit and contract tests: `make unit`.

The job runs no Modelica target and no study. `test_ci_contract.py` fails
if the job runs a `make` target other than `build`, `smoke`, `unit` or
`check-vehicle`. It also fails if pull requests, the merge queue or pushes
to `main` do not run the step 3 check.

### four-post

The `FourPost` job builds the image from the same GitHub Actions layer
cache as the fast job, which runs on every change this one does and is
the one that writes the cache. It then runs FourPost on our car:
`make car T=standard-eval-four-post`, then `make four-post-acceptance`. See
[bobsim.md](bobsim.md#run-a-bobsim-target-on-our-car).

It runs when a pull request, a merge queue run or a push changes `vehicle/`, the BobSim pin,
`simulation/tools/`, `simulation/Makefile`, `simulation/docker-compose.yml`,
`ci.yml` or `tools/ci/changes.py`. If the `Changes` job fails, it runs anyway and `All checks passed`
fails. A manual run of `ci.yml` always runs it. The weekly run does not,
because `full-regeneration` covers FourPost.

At BobSim `999dc84` the acceptance accepts our car. FourPost runs our
spring tables and anti-roll bar rates. See
[bobsim.md](bobsim.md#run-a-bobsim-target-on-our-car).

### lite-fmu

The `Lite FMU` job builds the image from the same cache. It runs
`make fmu-source`, `make fmu`, `make fmu-legacy` and `make fmu-compare`. The
comparison drives both FMUs with the same commands and fails above the limits
in `tools/compare_fmu.py`. See [fmu.md](fmu.md#comparison).

It runs when a change touches `vehicle/`, the BobSim pin, `build_fmu.py`,
`compare_fmu.py`, `fmu_model.py`, `invalidation.py`, `simulation/Makefile`,
`simulation/docker-compose.yml`, `tools/ci/init_bobsim.sh`, `ci.yml` or
`tools/ci/changes.py`. A change to only the autonomy image digest in `ci.yml` does not
run it. The weekly run and a manual run of `ci.yml` also run it.

### full-regeneration

This job is in `simulation.yml`. It runs every standard evaluation on our car:
`make car T=standard-eval-all`, then `make four-post-acceptance`. It runs
every Monday, and on a manual run with `full_regeneration` set. It runs
no optimization, envelope, lap or study target.

### Artifacts

`four-post` and `full-regeneration` upload `out/car/`: `identity.json`,
`four_post_acceptance.json`, the executed `vehicle.yml`, the logs, the
metrics, and the manifest, overrides and `run.log` of each Modelica run.
`four-post` also uploads the FourPost result CSVs. No job uploads a
`.tir` file. `lite-fmu` uploads only `out/fmu-compare.json`, because an FMU
holds the tire coefficients.
