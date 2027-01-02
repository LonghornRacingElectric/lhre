# simulation

Vehicle dynamics studies for the current car. The runtime is
[BobSim](https://github.com/BobDyn/BobSim), pinned as a git submodule at
`simulation/bobsim`. BobSim brings the BobLib Modelica library with it.

This directory is outside Bazel
([ADR-012](../docs/architecture/012-simulation-outside-bazel.md)).
`bazel test //...` does not build or test anything here. Make and Docker do.

## Requirements

You need `make` and Docker on every OS. Every target runs in the container,
except `make fmu-download`, which needs only Python 3 on your machine.

| OS | Install |
| -- | ------- |
| Linux | `sudo apt install make` and Docker Engine |
| macOS | `xcode-select --install` and Docker Desktop |
| Windows | `winget install ezwinports.make` and Docker Desktop. Run `make` from Git Bash. |

## Start

```bash
cd simulation
make init    # get BobSim and BobLib, build the image
make test    # check that BobSim loads //vehicle, then run the fast tests
```

## Targets

| Target | What it does |
| ------ | ------------ |
| `make init` | Get the submodules and build the image |
| `make build` | Rebuild the image, for example after a BobSim bump |
| `make shell` | Open a shell in the container |
| `make test` | Run `make smoke`, then `make unit` |
| `make smoke` | Check that BobSim loads `vehicle/vehicle.yml` and its tires. It checks loading only. |
| `make unit` | Run the fast unit and contract tests in `tests/`. Then check that `bobsim/` has no local changes. `COVERAGE=1` also writes a coverage report of `tools/` ([how](docs/tests.md#coverage)). See [docs/tests.md](docs/tests.md). |
| `make fmu` | Build the Lite FMU of Orion, the default, into `out/fmu/` with the exporter matching the pinned nested BobLib; see [FMU](docs/fmu.md) |
| `make fmu-legacy` | Build the legacy FMU, the same car with every suspension joint solved, into `out/fmu-legacy/`; see [FMU](docs/fmu.md#legacy-fmu) |
| `make fmu-download` | Get the ready-made Lite FMU of this car with no build; see [FMU](docs/fmu.md#ready-made-lite-fmu) |
| `make fmu-ready` | Build the Lite FMU that CI shares, with no tire numbers in it, into `out/fmu-ready/` |
| `make fmu-ready-compare` | Fail when that FMU does not drive exactly like the one in `out/fmu/` |
| `make fmu-compare` | Drive both FMUs with the same commands and fail when they differ. `ARGS="--tolerance 1e-6"` times them at the tolerance of the plant. The differences then hold solver error too, and can fail the limits |
| `make fmu-source` | Fetch the separately pinned exporter source into ignored build space |
| `make bobsim T=<target>` | Run a BobSim make target on BobSim's own car. `T=help` lists them. |
| `make car T=<target>` | Run a BobSim make target on `vehicle/vehicle.yml`. BobSim never writes into `bobsim/`. Outputs and `identity.json` go to `out/car/<target>/`. `VEHICLE=out/<name>/vehicle.yml` runs a candidate copy to `out/car/<target>--<name>/`. See [docs/bobsim.md](docs/bobsim.md#run-a-bobsim-target-on-our-car). |
| `make four-post-acceptance T=<target>` | Check the FourPost outputs of `make car T=<target>`. `T` defaults to `standard-eval-four-post`. Pass the same `VEHICLE` as `make car`. |
| `make new-study S=<name>` | Copy the study template in `tools/study_template/` to `studies/<name>/`. See [docs/studies.md](docs/studies.md). |
| `make study S=<name>` | Run `studies/<name>/run.py`. If it succeeds, write outputs to `out/<name>/`, update the record in `studies/<name>/`, and say if the answer changed. `STUDY_WORKERS=n` limits the CPUs for parallel cases. `ARGS=... V=<name>` runs a variant to `out/<name>--<V>/`. |
| `make stale S=<name>` | Show if the inputs of a study changed since it ran. It informs you. It fails no CI job. Without `S`, check every study. See [docs/studies.md](docs/studies.md#check-a-result). |
| `make bump-bobsim REF=<ref>` | Move the BobSim pin to a commit, tag or branch |
| `make clean` | Delete `out/` |

## Layout

```text
simulation/
  Makefile            # every target runs in Docker
  docker-compose.yml  # the image is built from bobsim/Dockerfile
  bobsim/             # submodule, pinned SHA
  studies/<name>/     # the newest record of one question
  tools/              # smoke, car and FMU builds, vehicle and bundle checks, study helpers
  tests/              # make unit: fast unit and contract tests
  beamng/             # GPL-3.0: the BeamNG model of Orion (beamng/README.md)
  docs/               # detail and agent skills
  out/                # gitignored outputs
```

## The container

- It mounts the repo root at `/lhre`. The working directory is
  `/lhre/simulation`.
- `BOBSIM_VEHICLE=/lhre/vehicle/vehicle.yml` and
  `PYTHONPATH=/lhre/simulation/bobsim:/lhre/simulation`. Studies import
  BobSim modules and `tools.<module>`.
- It has no network (`network_mode: none`). Only the image build uses the
  network.

## Known limits

- `make bobsim T=...` runs BobSim on its own `vehicle.yml` and writes
  results inside `bobsim/`, which BobSim's `.gitignore` covers. Use
  `make car T=...` for our car.
- The Modelica tier compiles `.mo` records, not `vehicle.yml`. BobSim
  writes our car's records into a staged copy of BobLib under
  `out/car/<target>/.bobsim/`, never into the submodule.

More detail is in [docs/](docs/README.md).
