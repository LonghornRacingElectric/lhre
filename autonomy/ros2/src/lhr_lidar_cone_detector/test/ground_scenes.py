"""
Build seeded synthetic LiDAR scans of cones on tilted ground, in base_link.

The body rolls and pitches over the ground, or the ground has a grade. The
detector moves the scan into base_link through the fixed sensor mount, so
the scan tilts with the body and the ground in it is a tilted plane. Other
scenes have ground that is not one plane. Ground returns thin out with range
like a real scan, and each return has along-beam range noise, as
lhr_lidar_sim models it. Each cone gets a fixed number of returns on the side
that faces the sensor, so a far cone is never lost for lack of points: these
scenes test the ground model, not detection range.
"""

from collections.abc import Callable
from dataclasses import dataclass
import math

from lhr_vehicle import load_vehicle
import numpy as np

# FSAE small cone: 228 mm square base, 325 mm tall.
CONE_HEIGHT_M = 0.325
CONE_BASE_RADIUS_M = 0.114
CONE_RETURNS = 15
GROUND_RETURNS = 15000
RANGE_NOISE_STD_M = 0.02
# Body roll and pitch turn about this point in base_link: the sprung mass's
# centre, about half the wheelbase forward and 0.3 m up.
PIVOT = np.array([0.77, 0.0, 0.30])

# Track edges 3.2 m apart, ahead and behind, plus cones far to each side,
# where body roll lifts or drops the ground most.
CONES_XY = np.array([
    [3.0, 1.6], [3.0, -1.6], [7.0, 1.6], [7.0, -1.6],
    [11.0, 1.6], [11.0, -1.6], [15.0, 1.6], [15.0, -1.6],
    [4.0, 7.0], [4.0, -7.0], [9.0, 10.0], [9.0, -10.0],
    [14.0, 5.0], [14.0, -5.0], [-6.0, 2.0], [-6.0, -2.0],
])


@dataclass(frozen=True)
class Scene:
    """Body attitude over the ground, and the ground's own grade."""

    roll_deg: float = 0.0
    pitch_deg: float = 0.0
    # World ground: z = grade_x * x + grade_y * y.
    grade_x: float = 0.0
    grade_y: float = 0.0
    # A height over (x, y) on top of the grade, for ground that is not one plane.
    relief: Callable | None = None
    seed: int = 1

    def rotation(self) -> np.ndarray:
        """Return the body-to-world rotation, ROS roll then pitch, no yaw."""
        roll, pitch = math.radians(self.roll_deg), math.radians(self.pitch_deg)
        cr, sr = math.cos(roll), math.sin(roll)
        cp, sp = math.cos(pitch), math.sin(pitch)
        about_x = np.array([[1.0, 0.0, 0.0], [0.0, cr, -sr], [0.0, sr, cr]])
        about_y = np.array([[cp, 0.0, sp], [0.0, 1.0, 0.0], [-sp, 0.0, cp]])
        return about_y @ about_x

    def ground_z(self, x, y):
        """Return the world ground height at (x, y)."""
        height = self.grade_x * x + self.grade_y * y
        return height if self.relief is None else height + self.relief(x, y)

    def to_base(self, world: np.ndarray) -> np.ndarray:
        """Move world points into base_link, which rolls and pitches with the body."""
        return (world - PIVOT) @ self.rotation() + PIVOT

    def to_world(self, base: np.ndarray) -> np.ndarray:
        """Move base_link points into the world."""
        return (base - PIVOT) @ self.rotation().T + PIVOT

    def true_slopes(self):
        """Return the ground plane's (slope_x, slope_y, height) in base_link."""
        normal = self.rotation().T @ np.array([-self.grade_x, -self.grade_y, 1.0])
        point = self.to_base(np.zeros((1, 3)))[0]
        slope_x, slope_y = -normal[0] / normal[2], -normal[1] / normal[2]
        return slope_x, slope_y, point[2] - slope_x * point[0] - slope_y * point[1]


# The cases the ground model must handle. A 2 % grade is about 1.1 degrees.
SCENES = {
    'level': Scene(),
    'pitch_1p5': Scene(pitch_deg=1.5),
    'roll_1': Scene(roll_deg=1.0),
    'roll_1_pitch_1p5': Scene(roll_deg=1.0, pitch_deg=1.5),
    'grade': Scene(grade_x=0.02, grade_y=-0.01),
}
TILTED = [name for name in SCENES if name != 'level']


def rise(grade, start):
    """Return ground that is level up to start metres ahead of the front axle, then a grade."""
    first = load_vehicle().wheelbase_m + start
    return lambda x, y: grade * np.maximum(x - first, 0.0)


# Ground that one plane does not fit. The plane alone maps false cones on the rises, and loses
# real ones behind the crest and the fall (#610).
UNEVEN = {
    **{f'rise_{100 * grade:.0f}_from_{start}': Scene(relief=rise(grade, start))
       for grade in (0.02, 0.03, 0.05) for start in (5, 10)},
    'fall_5_from_5': Scene(relief=rise(-0.05, 5)),
    # 5 % at 15 m ahead of the base_link origin.
    'crest': Scene(relief=lambda x, y: -0.05 / 30.0 * np.maximum(x, 0.0) ** 2),
    'dip': Scene(relief=lambda x, y: rise(-0.05, 4)(x, y) + 2.0 * rise(0.05, 9)(x, y)),
    'side_slope': Scene(relief=lambda x, y: 0.05 * np.maximum(y - 3.0, 0.0)),
    'crown': Scene(relief=lambda x, y: -0.02 * np.abs(y)),
    'rise_and_tilt': Scene(roll_deg=1.0, pitch_deg=1.5, relief=rise(0.03, 5)),
}
# A step in the ground, 8 m ahead of the front axle.
STEPS = {
    f'step_{100 * height:.0f}cm': Scene(relief=lambda x, y, height=height: np.where(
        x > load_vehicle().wheelbase_m + 8.0, height, 0.0))
    for height in (0.09, 0.15)
}


def _with_range_noise(world, sensor, rng):
    """Move each return along its beam by the range noise."""
    beams = world - sensor
    beams /= np.linalg.norm(beams, axis=1, keepdims=True)
    return world + rng.normal(0.0, RANGE_NOISE_STD_M, (len(world), 1)) * beams


def _outside_car(xy):
    """Drop ground under the car, which the sensor cannot see."""
    vehicle = load_vehicle()
    front = vehicle.chassis_center_x_m + vehicle.body_length_m / 2.0
    half_width = vehicle.half_track_m + vehicle.wheel_width_m / 2.0
    return ~((xy[:, 0] > -vehicle.wheel_radius_m) & (xy[:, 0] < front)
             & (np.abs(xy[:, 1]) < half_width))


def scan(scene: Scene, ground_returns: int = GROUND_RETURNS, cones_xy=CONES_XY):
    """
    Return (ground, cones, cone_centres) in base_link.

    ``ground`` and ``cones`` are Nx3 returns. ``cones`` holds
    ``CONE_RETURNS`` returns per cone, in the order of ``cones_xy``.
    ``cone_centres`` is each cone's mid-height centre in base_link.
    """
    rng = np.random.default_rng(scene.seed)
    sensor = scene.to_world(np.array([load_vehicle().lidar_position_m]))[0]

    # Log-uniform range gives returns per square metre that fall as 1/r^2.
    radius = np.exp(rng.uniform(math.log(1.0), math.log(25.0), ground_returns))
    azimuth = rng.uniform(-math.pi, math.pi, ground_returns)
    xy = sensor[:2] + np.column_stack([radius * np.cos(azimuth), radius * np.sin(azimuth)])
    xy = xy[_outside_car(xy)]
    ground = np.column_stack([xy, scene.ground_z(xy[:, 0], xy[:, 1])])

    cones = []
    centres = []
    for cone_x, cone_y in cones_xy:
        base_z = scene.ground_z(cone_x, cone_y)
        height = rng.uniform(0.03, CONE_HEIGHT_M - 0.01, CONE_RETURNS)
        surface = CONE_BASE_RADIUS_M * (1.0 - height / CONE_HEIGHT_M)
        facing = math.atan2(sensor[1] - cone_y, sensor[0] - cone_x)
        around = facing + rng.uniform(-1.0, 1.0, CONE_RETURNS)
        cones.append(np.column_stack([cone_x + surface * np.cos(around),
                                      cone_y + surface * np.sin(around), base_z + height]))
        centres.append([cone_x, cone_y, base_z + CONE_HEIGHT_M / 2.0])

    ground = scene.to_base(_with_range_noise(ground, sensor, rng))
    cones = scene.to_base(_with_range_noise(np.concatenate(cones), sensor, rng))
    return ground, cones, scene.to_base(np.array(centres))
