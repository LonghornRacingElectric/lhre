"""Sizes of Orion and of the cones that the course tools need: the footprint for virtual cone hits and the clearance
of the fallback line. All come from the generator's inputs (vehicle.yml, the tire files and the shell boxes) and from
the cone sizes that lhr_trackgen uses."""
import json
from dataclasses import dataclass
from functools import lru_cache

from beamng.course.layout import KINDS
from beamng.course.place import orion_offsets
from beamng.paths import BEAMNG


@dataclass(frozen=True)
class CarGeometry:
    """Distances in m along the car from the rear-axle centre (forward is positive) and across it."""
    ref_ahead: float
    nose: float
    tail: float
    half_width: float


@lru_cache(maxsize=1)
def car_geometry():
    from beamng.generator import build
    from beamng.generator import tire
    from beamng.generator.model import corner_point, load_car

    car = load_car()
    rear = corner_point(car, "rl", "wc")
    shell = json.loads((BEAMNG / "generator" / "data" / "orion_shell.json").read_text(encoding="utf-8"))
    boxes = shell["boxes"].values()
    tail = float(rear[0]) - min(float(b["min"][0]) for b in boxes)
    # The widest part is the outside of a tire: half the track and half the tire width.
    wheel_edge = max(abs(float(corner_point(car, c, "wc")[1])) +
                     tire.read_tir(build.TIRE_DIR / f"{car.axles[axle].tire_template}.tir")["WIDTH"] / 2
                     for c, axle in (("fl", "front"), ("rl", "rear")))
    shell_edge = max(max(abs(float(b["min"][1])), abs(float(b["max"][1]))) for b in boxes)
    offsets = orion_offsets()
    return CarGeometry(ref_ahead=offsets["ref"], nose=offsets["nose"], tail=tail,
                       half_width=max(wheel_edge, shell_edge))


@lru_cache(maxsize=1)
def cone_radii():
    """Half the base width of each cone kind, in m, from the cone sizes of lhr_trackgen."""
    from beamng.mesh.cones import load_cone_geometry

    specs = load_cone_geometry().CONE_SPECS
    return {kind: float(specs[kind].radius_m) for kind in KINDS}
