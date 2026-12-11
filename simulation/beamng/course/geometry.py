"""Sizes of Orion and of the cones that the course tools need: the footprint for virtual cone hits, the clearance of
the fallback line, and the wheelbase and steering lock for the path follower. All come from the generator's inputs
(vehicle.yml, the tire files and the shell boxes) and from the cone sizes that lhr_trackgen uses."""
import json
import math
from dataclasses import dataclass
from functools import lru_cache

from beamng.course.layout import KINDS
from beamng.course.place import orion_offsets
from beamng.paths import BEAMNG


@dataclass(frozen=True)
class CarGeometry:
    """Distances in m along the car from the rear-axle centre (forward is positive) and across it."""
    wheelbase: float
    ref_ahead: float
    nose: float
    tail: float
    half_width: float
    steer_max_rad: float
    steering_wheel_lock_deg: float

    @property
    def steering_ratio(self):
        """Handwheel angle over the mean road-wheel angle at full lock."""
        return self.steering_wheel_lock_deg / math.degrees(self.steer_max_rad)


@lru_cache(maxsize=1)
def car_geometry():
    from beamng.generator import build
    from beamng.generator import tire
    from beamng.generator.model import corner_point, load_car

    car = load_car()
    rear = corner_point(car, "rl", "wc")
    front = corner_point(car, "fl", "wc")
    shell = json.loads((BEAMNG / "generator" / "data" / "orion_shell.json").read_text(encoding="utf-8"))
    boxes = shell["boxes"].values()
    tail = float(rear[0]) - min(float(b["min"][0]) for b in boxes)
    # The widest part is the outside of a tire: half the track and half the tire width.
    wheel_edge = max(abs(float(corner_point(car, c, "wc")[1])) +
                     tire.read_tir(build.TIRE_DIR / f"{car.axles[axle].tire_template}.tir")["WIDTH"] / 2
                     for c, axle in (("fl", "front"), ("rl", "rear")))
    shell_edge = max(max(abs(float(b["min"][1])), abs(float(b["max"][1]))) for b in boxes)
    steer = build._steering(car, build._suspension(car))
    offsets = orion_offsets()
    return CarGeometry(wheelbase=float(front[0] - rear[0]), ref_ahead=offsets["ref"], nose=offsets["nose"],
                       tail=tail, half_width=max(wheel_edge, shell_edge), steer_max_rad=float(car.steer_max_angle),
                       steering_wheel_lock_deg=float(steer["steering_wheel_lock_deg"]))


@lru_cache(maxsize=1)
def cone_radii():
    """Half the base width of each cone kind, in m, from the cone sizes of lhr_trackgen."""
    from beamng.mesh.cones import load_cone_geometry

    specs = load_cone_geometry().CONE_SPECS
    return {kind: float(specs[kind].radius_m) for kind in KINDS}
