"""Sizes of Orion and of the cones that the course tools need: the footprint for virtual cone hits and the clearance
of the fallback line, and the pose of a cone that lies on its side. All come from the generator's inputs (vehicle.yml,
the tire files and the shell boxes) and from the cone sizes that lhr_trackgen uses."""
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


@lru_cache(maxsize=1)
def cone_heights():
    """The height of each cone kind, in m, from the cone sizes of lhr_trackgen."""
    from beamng.mesh.cones import load_cone_geometry

    specs = load_cone_geometry().CONE_SPECS
    return {kind: float(specs[kind].height_m) for kind in KINDS}


# The footprint of a lying cone ends in a circle of this radius at the tip, in m.
TIP_RADIUS_M = 0.02


@dataclass(frozen=True)
class LyingCone:
    """A cone at rest on one side face of its square pyramid (the 4 base nodes and the tip node of mesh/cones.py).
    The tip and two base corners touch the ground, so the axis tips down toward the tip by tilt. base is the plan
    position of the base centre, base_height its height over the ground, and yaw the plan direction from base to
    tip. All lengths in m."""
    kind: str
    tip: tuple
    yaw: float
    radius: float
    height: float

    @property
    def tilt(self):
        return math.atan2(self.radius, self.height)

    @property
    def reach(self):
        """Plan distance from the base centre to the tip."""
        return self.height * math.cos(self.tilt)

    @property
    def base(self):
        return (self.tip[0] - self.reach * math.cos(self.yaw), self.tip[1] - self.reach * math.sin(self.yaw))

    @property
    def base_height(self):
        return self.radius * math.cos(self.tilt)

    def axes(self):
        """The cone's own up axis (base to tip) and a second axis at right angles to it in the same upright plane,
        as level vectors. The spawn rotation takes the cone's z axis to the first and its y axis to the second."""
        c, s = math.cos(self.tilt), math.sin(self.tilt)
        ux, uy = math.cos(self.yaw), math.sin(self.yaw)
        return (c * ux, c * uy, -s), (s * ux, s * uy, c)

    def circles(self):
        """Circles (x, y, radius) whose union covers the plan view of the lying cone: a triangle from the base, as wide
        as the base, to the tip. Each circle reaches the next one along the edge of the triangle. The first one also
        covers the corners of the tilted base."""
        slope = self.radius / self.reach
        step = 1.6 * slope / (1.0 + slope * slope)
        bx, by = self.base
        ux, uy = math.cos(self.yaw), math.sin(self.yaw)
        out = [(bx, by, self.radius * math.hypot(1.0, math.sin(self.tilt)))]
        d = step * self.radius
        while self.radius - slope * d > TIP_RADIUS_M:
            width = self.radius - slope * d
            out.append((bx + d * ux, by + d * uy, width))
            d += step * width
        while d < self.reach:
            out.append((bx + d * ux, by + d * uy, TIP_RADIUS_M))
            d += TIP_RADIUS_M
        out.append((*self.tip, TIP_RADIUS_M))
        return out


def lying_cone(cone):
    return LyingCone(cone.kind, (cone.x, cone.y), cone.yaw, cone_radii()[cone.kind], cone_heights()[cone.kind])


def cone_circles(cone):
    """The plan footprint of a cone as circles (x, y, radius): the base of a standing cone, or the cover of a lying
    one."""
    if cone.lying:
        return lying_cone(cone).circles()
    return [(cone.x, cone.y, cone_radii()[cone.kind])]
