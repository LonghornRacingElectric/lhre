import math
from dataclasses import dataclass

import numpy as np

from beamng.drives.rig import Pose
from beamng.drives.shared import load

VIEWS = 6
PIXELS = 1024
VIEW_FOV_DEG = 72.0
# The Mid-360 sees from -7 to 52 deg, so the views look at the middle of that band.
VIEW_PITCH_DEG = 22.0
NEAR_M, FAR_M = 0.05, 1000.0
SLICE_MS = 20
FRAME_MS = 100
LINES = 4
FIELDS = (("x", 0, 7), ("y", 4, 7), ("z", 8, 7), ("intensity", 12, 7), ("tag", 16, 2), ("line", 17, 2),
          ("timestamp", 18, 8))
POINT = np.dtype([("x", "<f4"), ("y", "<f4"), ("z", "<f4"), ("intensity", "<f4"), ("tag", "u1"), ("line", "u1"),
                  ("timestamp", "<f8")])
ROUNDS = 4
SETTLED_M = 0.02


@dataclass(frozen=True)
class View:
    """One depth camera of the ring in the LiDAR frame. The columns of its rotation are ahead, left and up."""
    rotation: np.ndarray

    @property
    def ahead(self):
        return self.rotation[:, 0]


def ring(views=VIEWS, pitch_deg=VIEW_PITCH_DEG):
    p, out = math.radians(pitch_deg), []
    for k in range(views):
        a = 2 * math.pi * k / views
        ahead = np.array([math.cos(p) * math.cos(a), math.cos(p) * math.sin(a), math.sin(p)])
        left = np.array([-math.sin(a), math.cos(a), 0.0])
        out.append(View(np.stack([ahead, left, np.cross(ahead, left)], axis=1)))
    return out


def _bilinear(inverse, col, row):
    """The inverse depth between pixel centres. A plane is linear in it. Across an edge, the nearest pixel counts."""
    n = inverse.shape[0]
    c0 = np.clip(np.floor(col).astype(int), 0, n - 2)
    r0 = np.clip(np.floor(row).astype(int), 0, n - 2)
    fc, fr = np.clip(col - c0, 0, 1), np.clip(row - r0, 0, 1)
    q = np.stack([inverse[r0, c0], inverse[r0, c0 + 1], inverse[r0 + 1, c0], inverse[r0 + 1, c0 + 1]])
    w = np.stack([(1 - fr) * (1 - fc), (1 - fr) * fc, fr * (1 - fc), fr * fc])
    smooth = q.max(axis=0) - q.min(axis=0) < 0.05 * q.max(axis=0)
    return np.where(smooth, (q * w).sum(axis=0), np.take_along_axis(q, w.argmax(axis=0)[None], axis=0)[0])


class Panorama:
    """The depth all around the LiDAR at one instant."""

    def __init__(self, views, depths, fov_deg=VIEW_FOV_DEG):
        self.views = views
        with np.errstate(divide="ignore"):
            self.inverse = [1.0 / np.asarray(d, np.float32) for d in depths]
        self.pixels = self.inverse[0].shape[0]
        self.focal = self.pixels / 2 / math.tan(math.radians(fov_deg) / 2)

    def range(self, directions):
        """The distance to the first surface along each unit direction, or infinity."""
        best = np.argmax(np.stack([directions @ v.ahead for v in self.views]), axis=0)
        out = np.full(len(directions), np.inf)
        middle = (self.pixels - 1) / 2
        for k, view in enumerate(self.views):
            m = np.flatnonzero(best == k)
            d = directions[m] @ view.rotation
            ahead = np.maximum(d[:, 0], 1e-6)
            col, row = middle - self.focal * d[:, 1] / ahead, middle - self.focal * d[:, 2] / ahead
            seen = (col > -0.5) & (col < self.pixels - 0.5) & (row > -0.5) & (row < self.pixels - 0.5)
            with np.errstate(divide="ignore"):
                out[m[seen]] = 1.0 / (_bilinear(self.inverse[k], col[seen], row[seen]) * ahead[seen])
        out[out > FAR_M * 0.99] = np.inf
        return out


def moving_ranges(panorama, at, directions, rotations, positions, on_car):
    """The range of each beam from its own LiDAR pose, from a panorama that was taken at the pose `at`.

    A guess at the range gives a point. The panorama gives the true distance in the direction of that point, and the
    difference corrects the guess. The car moves with the LiDAR, so a beam that hits it keeps its range.
    on_car(points) says which points in the LiDAR frame are on the car."""
    fixed = panorama.range(directions)
    with np.errstate(invalid="ignore"):
        car = np.isfinite(fixed) & on_car(directions * np.where(np.isfinite(fixed), fixed, 0.0)[:, None])
    world = np.einsum("nij,nj->ni", rotations, directions) @ at.rotation
    start = (positions - at.position) @ at.rotation
    r = panorama.range(world)
    for _ in range(ROUNDS):
        hit = np.isfinite(r)
        point = start[hit] + r[hit, None] * world[hit]
        distance = np.linalg.norm(point, axis=1)
        seen = panorama.range(point / distance[:, None])
        # A beam next to an edge can jump to the surface behind it. It keeps the first answer.
        step = np.where(np.isfinite(seen) & (np.abs(seen - distance) < 0.5), seen - distance, 0.0)
        r[hit] += step
        if not step.size or np.abs(step).max() < 1e-4:
            break
    return np.where(car, fixed, r)


class Sweep:
    """Livox's beam table, swept over each frame, with a range from the panorama of the slice that the beam is in."""

    def __init__(self, mount, noise_m, seed, on_car):
        self.table = load("lhr_mid360")
        self.config = self.table.Mid360Config(range_noise_std_m=noise_m)
        self.directions = self.table.table_directions()
        self.mount, self.on_car = mount, on_car
        self.rng = np.random.default_rng([seed, 2])
        self.beams = round(self.config.point_rate_hz * SLICE_MS / 1000)

    def slice(self, start_ms, panorama, track):
        """(points in the LiDAR frame at the time of each beam, beam time in ms). A beam with no return has range 0."""
        times = start_ms + np.arange(self.beams) * 1000 / self.config.point_rate_hz
        rows = self.table.table_rows(self.config, start_ms / 1000, self.beams)
        directions = self.directions[rows]
        body_r, body_p = track.poses(times)
        rotations = body_r @ self.mount.rotation
        positions = body_p + body_r @ self.mount.position
        at = track.at(start_ms + SLICE_MS / 2) @ self.mount
        ranges = moving_ranges(panorama, at, directions, rotations, positions, self.on_car)
        hit = np.isfinite(ranges)
        ranges = np.where(hit, ranges, 0.0)
        hit = self.table.apply_range_model(ranges, hit, self.config, self.rng)
        return directions * np.where(hit, ranges, 0.0)[:, None], times


def cloud(points, times_ms, epoch_ns, header):
    """The PointCloud2 of livox_ros_driver2 with xfer_format 0. Like the driver, it keeps the beams with no return as
    points at the origin, and `timestamp` is the absolute time of each point in ns."""
    out = np.zeros(len(points), POINT)
    out["x"], out["y"], out["z"] = points.T
    out["line"] = np.arange(len(points)) % LINES
    out["timestamp"] = epoch_ns + np.round(np.asarray(times_ms) * 1e6)
    return {"header": header, "height": 1, "width": len(out),
            "fields": [{"name": n, "offset": o, "datatype": d, "count": 1} for n, o, d in FIELDS],
            "is_bigendian": False, "point_step": POINT.itemsize, "row_step": POINT.itemsize * len(out),
            "data": out.tobytes(), "is_dense": True}


def car_box(car, margin=0.12):
    """Whether points in base_link are on the car: inside the body box and the wheels, with a margin."""
    lo = np.array([min(car.body_rear_x_m, -car.wheel_radius_m) - margin,
                   -max(car.body_width_m / 2, car.half_track_m + car.wheel_width_m / 2) - margin, 0.03])
    hi = np.array([car.body_front_x_m + 2 * margin, -lo[1], car.body_height_m + margin])

    def inside(points):
        return np.all((points > lo) & (points < hi), axis=1)
    return inside


def lidar_on_car(car, mount: Pose):
    inside = car_box(car)
    return lambda points: inside(mount.apply(points))
