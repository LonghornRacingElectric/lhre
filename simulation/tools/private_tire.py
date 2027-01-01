"""make private-tire: write a copy of the committed car that loads the .tir file in vehicle/private/.

The copy is a candidate in out/private-tire/, so make car and the studies take it through BOBSIM_VEHICLE like any
other candidate.
"""

import hashlib
import sys
from pathlib import Path

import yaml
from bobsim.vehicle.vehicle_io import load_yaml, repo_root, require_side, tire_template_name, tire_templates_root

REPO = Path(__file__).resolve().parents[2]
NAME = "private-tire"
PRIVATE = Path("vehicle/private")
EXAMPLES = "bobsim/vehicle/tires"
AXLES = ("front", "rear")


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find_tire(folder):
    found = sorted(Path(folder).glob("*.tir"))
    if len(found) != 1:
        names = ", ".join(path.name for path in found) or "none"
        raise ValueError(f"{folder} must hold one .tir file. Found: {names}. See vehicle/private/README.md.")
    return found[0]


def check_name(tire):
    """Refuse a tire that has the name of another tire in BobSim.

    BobSim's Lite targets look for the name in BobSim's own folder and ignore paths.tire_templates, so they would run
    on BobSim's file with no message. With a name that BobSim does not have, they stop.
    """
    example = repo_root() / EXAMPLES / tire.name
    if example.is_file() and example.read_bytes() != tire.read_bytes():
        raise ValueError(f"{tire} has the name of another tire in BobSim, and some BobSim targets would load that one. "
                         "Rename the file.")


def check_names(vehicle_path):
    vehicle = load_yaml(vehicle_path)
    for axle in AXLES:
        name = tire_template_name(vehicle, require_side(vehicle, axle))
        check_name(tire_templates_root(vehicle) / f"{name}.tir")


def write_candidate(repo, out):
    tire = find_tire(repo / PRIVATE)
    check_name(tire)
    vehicle = yaml.safe_load((repo / "vehicle/vehicle.yml").read_text(encoding="utf-8"))
    # Relative to the BobSim root, so the copy loads in the container and on the host.
    vehicle["paths"]["tire_templates"] = f"../../{PRIVATE.as_posix()}"
    for axle in AXLES:
        vehicle[axle]["tire"]["template"] = tire.stem
    if (vehicle.get("aero") or {}).get("tire_template"):
        vehicle["aero"]["tire_template"] = tire.stem
    out.mkdir(parents=True, exist_ok=True)
    path = out / "vehicle.yml"
    path.write_text(yaml.safe_dump(vehicle, sort_keys=False), encoding="utf-8", newline="\n")

    bundle = yaml.safe_load((repo / "vehicle/bundle.yml").read_text(encoding="utf-8"))
    digest = _sha256(tire)
    unknown = {"value": None, "status": "unavailable", "source": "A local file in vehicle/private/. Do not share it."}
    bundle["bundle_id"] += f"-{NAME}-{digest[:8]}"
    bundle["status"] = "candidate"
    bundle["members"]["vehicle"]["sha256"] = _sha256(path)
    bundle["members"]["tires"] = [{
        "id": tire.stem, "path": (PRIVATE / tire.name).as_posix(), "sha256": digest, "axles": list(AXLES),
        "license": dict(unknown), "source": dict(unknown),
    }]
    (out / "bundle.yml").write_text(yaml.safe_dump(bundle, sort_keys=False), encoding="utf-8", newline="\n")
    return path


def describe(vehicle_path):
    """Name each tire that a car loads, and say if it is BobSim's synthetic one."""
    vehicle = load_yaml(vehicle_path)
    folder = tire_templates_root(vehicle).resolve()
    if folder == (REPO / PRIVATE).resolve():
        kind = "private, do not share the outputs"
    elif folder == (repo_root() / EXAMPLES).resolve():
        kind = "synthetic placeholder from BobSim, not for lap time, grip limits or setup choices"
    else:
        kind = f"from {folder}"
    names = dict.fromkeys(tire_template_name(vehicle, require_side(vehicle, axle)) for axle in AXLES)
    return f"Tire: {', '.join(names)} ({kind})"


def main():
    try:
        path = write_candidate(REPO, Path("out") / NAME)
    except ValueError as error:
        print(f"make private-tire: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {path}. {describe(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
