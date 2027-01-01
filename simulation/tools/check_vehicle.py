import os
import sys
from pathlib import Path

from bobsim.analyses.envelope.vehicle_loader import load_active_envelope_inputs
from bobsim.vehicle.vehicle_io import load_yaml, repo_root, tire_templates_root

from tools.private_tire import describe

SCHEMA = "boblib.vehicle.v1"


def main() -> int:
    path = Path(os.environ["BOBSIM_VEHICLE"])
    data = load_yaml(path)
    if data.get("schema") != SCHEMA:
        print(f"{path}: schema is {data.get('schema')!r}, expected {SCHEMA!r}")
        return 1

    boblib = repo_root() / data["paths"]["boblib"]
    if not (boblib / "package.mo").is_file():
        print(f"{path}: paths.boblib {data['paths']['boblib']!r} has no package.mo under {repo_root()}")
        return 1

    tires = tire_templates_root(data)
    for side in ("front", "rear"):
        template = data[side]["tire"]["template"]
        if not (tires / f"{template}.tir").is_file():
            print(f"{path}: {side} tire {template!r} is not in {tires}")
            return 1

    inputs = load_active_envelope_inputs(path)
    print(f"OK: {data['vehicle']['name']} loads in BobSim ({type(inputs).__name__}). {describe(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
