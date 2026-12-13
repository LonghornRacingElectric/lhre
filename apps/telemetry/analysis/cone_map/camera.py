"""Camera geometry of the roll hoop GoPro: pixels of the car-fixed view to points on the ground, and back.

Frames:

- GoPro body: x right, y up, z back. The lens looks along -z. The car-fixed
  view (HyperSmooth undone, see overlay_video/stabilize.py) is in this frame.
- Car: x forward, y left, z up, with the origin at the centre of the front
  axle on the ground. This is the frame of the BeamNG roll hoop camera fit
  and of the telemetry GG config.
- Ground: metres east (e) and north (n) of a local origin, with the ground
  as the plane under the car. A heading is the direction of the car's x axis,
  counterclockwise from east.

The ground plane is the plane that the car stands on. So a uniform slope of
the car park does not change the result. Body pitch and roll in the
suspension do, by about the range times their angle.
"""

from dataclasses import dataclass, field

import numpy as np

# The roll hoop GoPro on Orion, from the BeamNG PnP fit of the parked 12/08/2026 frame (simulation/beamng README,
# "Roll hoop and chase cameras"): lens position in the car frame, in m.
LENS_XYZ_M = (-1.012, 0.035, 1.208)
# The point that the car's GPS reported on 12/08/2026: 0.56 m ahead of the rear axle (x = -1.549 m) and 0.11 m
# left, from the motor against GPS speed fit in orion_steering (README, "GPS reference point"). It is the
# reference point that the LocusLock receiver reports. The antenna itself was the puck by the dash, at about
# (-0.04, 0.17). The first value, (-1.2, 0.1), came from the telemetry GG config. "Antenna" in this package
# means this GPS point.
ANTENNA_XY_M = (-0.99, 0.11)
# The GoPro's own GPS (GPS5) is in the camera body, at the lens.
GOPRO_GPS_XY_M = LENS_XYZ_M[:2]
# HERO10 Black, Linear lens, 2.7K: the focal length that fits the HyperSmooth crop (overlay_video README).
FOCAL_PX = 1550.0
SOURCE_SIZE = (2704, 1520)


def antenna_xy(gps):
    """The (x, y) in the car frame of the GPS that gave the track: "car" (the telemetry GPS) or "gopro" (GPS5)."""
    if gps not in ("car", "gopro"):
        raise ValueError(f"gps must be 'car' or 'gopro', not {gps!r}")
    return ANTENNA_XY_M if gps == "car" else GOPRO_GPS_XY_M


def _unit(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def mount_rotation(up_cam, yaw_deg=0.0):
    """The rotation from GoPro body axes to car axes.

    up_cam is the up direction in GoPro body axes when the car stands level,
    for example the mean GoPro GRAV vector while parked. yaw_deg turns the
    camera's forward direction to the left of the car's x axis.
    """
    z = _unit(up_cam)
    fwd = np.array([0.0, 0.0, -1.0])
    x = _unit(fwd - (fwd @ z) * z)
    y = np.cross(z, x)
    a = np.radians(yaw_deg)
    # The car's x axis is the camera's horizontal forward direction turned by -yaw.
    xc = np.cos(a) * x - np.sin(a) * y
    yc = np.cross(z, xc)
    return np.vstack([xc, yc, z])          # rows: car axes in body coordinates


@dataclass
class Camera:
    """The car-fixed view at one frame size, on the car."""
    up_cam: tuple
    size: tuple = SOURCE_SIZE
    focal_px: float = FOCAL_PX              # at SOURCE_SIZE width
    lens_xyz: tuple = LENS_XYZ_M
    antenna_xy: tuple = ANTENNA_XY_M
    yaw_deg: float = 0.0
    rot: np.ndarray = field(init=False, repr=False)

    def __post_init__(self):
        self.rot = mount_rotation(self.up_cam, self.yaw_deg)
        self.f = self.focal_px * self.size[0] / SOURCE_SIZE[0]
        self.cx, self.cy = self.size[0] / 2, self.size[1] / 2

    def rays_car(self, u, v, focal_scale=1.0):
        """Unit rays in car axes for pixels (u, v) of the car-fixed view."""
        u, v = np.broadcast_arrays(np.asarray(u, float), np.asarray(v, float))
        f = self.f * focal_scale
        body = np.stack([(u - self.cx) / f, -(v - self.cy) / f, -np.ones_like(u)], -1)
        return _unit(body @ self.rot.T)

    def lens_world(self, pose):
        """Lens position (e, n) for a car pose (antenna e, antenna n, heading)."""
        e, n, h = (np.asarray(a, float) for a in pose)
        dx = self.lens_xyz[0] - self.antenna_xy[0]
        dy = self.lens_xyz[1] - self.antenna_xy[1]
        return e + np.cos(h) * dx - np.sin(h) * dy, n + np.sin(h) * dx + np.cos(h) * dy

    def to_ground(self, u, v, pose):
        """Ground points (e, n) and the horizontal range from the lens, in m. NaN where the ray does not go down."""
        r = self.rays_car(u, v)
        down = r[..., 2] < -1e-6
        s = np.where(down, self.lens_xyz[2] / np.where(down, -r[..., 2], 1.0), np.nan)
        xc, yc = s * r[..., 0], s * r[..., 1]
        h = np.asarray(pose[2], float)
        le, ln = self.lens_world(pose)
        e = le + np.cos(h) * xc - np.sin(h) * yc
        n = ln + np.sin(h) * xc + np.cos(h) * yc
        return e, n, np.hypot(xc, yc)

    def height_above(self, u_base, v_base, u_top, v_top):
        """Height in m of the top pixel over the ground point of the base pixel, for an upright object."""
        rb, rt = self.rays_car(u_base, v_base), self.rays_car(u_top, v_top)
        hb = np.hypot(rb[..., 0], rb[..., 1])
        rng = self.lens_xyz[2] / np.maximum(-rb[..., 2], 1e-9) * hb
        ht = np.hypot(rt[..., 0], rt[..., 1])
        return self.lens_xyz[2] + rng / np.maximum(ht, 1e-9) * rt[..., 2]

    def to_pixels(self, e, n, pose, z=0.0):
        """Pixels (u, v) of ground points, and a flag for points in front of the lens and inside the frame."""
        e, n = np.asarray(e, float), np.asarray(n, float)
        h = float(pose[2])
        le, ln = self.lens_world(pose)
        de, dn = e - le, n - ln
        xc = np.cos(h) * de + np.sin(h) * dn
        yc = -np.sin(h) * de + np.cos(h) * dn
        p = np.stack([xc, yc, np.full_like(xc, z) - self.lens_xyz[2]], -1)
        b = p @ self.rot                    # body coordinates
        ahead = b[..., 2] < -1e-6
        zz = np.where(ahead, -b[..., 2], 1.0)
        u = self.cx + self.f * b[..., 0] / zz
        v = self.cy - self.f * b[..., 1] / zz
        inside = ahead & (u >= 0) & (u < self.size[0]) & (v >= 0) & (v < self.size[1])
        return u, v, inside
