# vehicle/loader

The shared loaders for the car files in [`vehicle/`](../README.md). They
read `autonomy.yml` and the `vehicle.yml` in the same folder and give one
`Vehicle`. They do not use ROS, so any package in the repo can use them.

| Folder | What it holds |
| ------ | ------------- |
| `python/vehicle_loader/` | The Python loader. Needs PyYAML. |
| `cpp/` | The C++ loader, namespace `vehicle_loader`. Needs yaml-cpp and C++20. |

The two loaders give the same numbers bit for bit and the same refusal
messages. `lhr_vehicle`'s `test/test_cross_language.py` checks this on the
real files and on about 230 edited copies.

The C++ loader does not accept all of the YAML that Python accepts. It
refuses these, and a file that needs them fails loudly:

- Explicit tags other than `!!str`, for example `!!float 1.5`.
- YAML merge keys (`<<`).
- An image wider than `INT_MAX`.
- A number too small for a double, for example `1.0e-400`. Python reads it
  as 0. C++ reads it as infinity, and the range checks refuse it.

Both loaders refuse an integer too large for a double, but with different
messages. Python stops with an `OverflowError`. C++ reads the integer as
infinity, and the range checks refuse it. No vehicle file uses any of these.

## Use it

Python:

```python
from vehicle_loader import load_vehicle, source_config_path

veh = load_vehicle(source_config_path())
veh.wheelbase_m, veh.track_m, veh.front_wheel_mass_kg
```

`load_vehicle()` with no path reads `source_config_path()`. That is
`vehicle/autonomy.yml` in the checkout that holds the loader, or
`/opt/lhr/vehicle/autonomy.yml` in the dev container.

C++:

```cpp
#include "vehicle_loader/vehicle.hpp"

const vehicle_loader::Vehicle vehicle =
    vehicle_loader::load_vehicle("vehicle/autonomy.yml");
```

The C++ loader always takes a path. It does not look for the files.

## Who builds it

Only autonomy builds the loaders today. The `lhr_vehicle` colcon package
compiles `cpp/src/vehicle.cpp` into its library and installs
`vehicle_loader` as a Python package. It adds the ament lookup of the
installed files and keeps the `lhr_vehicle` names that the nodes use. See
[lhr_vehicle](../../autonomy/ros2/src/lhr_vehicle/README.md).

Bazel has no target for the loaders. Its pip hubs have no PyYAML and it has
no yaml-cpp. Add those first if a Bazel package needs the car numbers.

The BeamNG generator in `simulation/beamng/` loads the Python loader from
its file path, with no install. It takes the steering lock and rate from
`autonomy.yml` ([simulation/beamng](../../simulation/beamng/README.md#how-the-model-maps-vehicleyml)).
BobSim does not use these loaders. It reads `vehicle.yml` with its own
loader, through `BOBSIM_VEHICLE`.

## Change it

1. Change both loaders in the same PR. Keep the field names, units and
   error messages the same.
2. Run `lhr_vehicle`'s tests in the autonomy container:
   `colcon test --packages-select lhr_vehicle`.
3. Format the C++ with the repo's `.clang-format` (`bazel run //tools/format`).
   The autonomy style does not apply here.
4. Run `make test` from `simulation/`. The BeamNG generator tests load the
   Python loader on the real files.

`lhr_vehicle`'s ament flake8 and pep257 tests also check
`python/vehicle_loader/`, so the Python follows the autonomy Python style.
The root `ruff` checks it too.

A change here runs the autonomy CI jobs and Simulation fast checks, which
test the BeamNG generator. It does not run FourPost
([tools/ci](../../tools/ci/README.md)).

## Gotchas

- The C++ build uses `-ffp-contract=off`. Without it, GCC on the Orin can
  fuse a multiply-add that Python rounds twice, and the loaders then differ
  in the last bit.
- `lhr_vehicle` compiles this source with autonomy's warning set and runs
  autonomy's clang-tidy on it.
