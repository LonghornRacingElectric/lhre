import math
from dataclasses import dataclass

import numpy as np

from beamng.drives.rig import Pose

GRAVITY = 9.80665
WHEELS = ("fl", "fr", "rl", "rr")


def fit(rest, mass, points):
    """The rigid motion that takes the rest points to the points, by weighted least squares (Kabsch)."""
    w = np.asarray(mass, float) / np.sum(mass)
    a, b = w @ rest, w @ points
    u, _, vt = np.linalg.svd((rest - a).T @ ((points - b) * w[:, None]))
    d = np.sign(np.linalg.det(vt.T @ u.T))
    r = vt.T @ np.diag([1.0, 1.0, d]) @ u.T
    return Pose(r, b - r @ a)


def spin(points, velocities, mass):
    """The mean velocity at the centre of mass and the angular velocity of a rigid body, in world axes."""
    w = np.asarray(mass, float)
    centre, mean = w @ points / w.sum(), w @ velocities / w.sum()
    r, v = points - centre, velocities - mean
    momentum = np.sum(w[:, None] * np.cross(r, v), axis=0)
    inertia = np.sum(w[:, None, None] * (np.sum(r * r, axis=1)[:, None, None] * np.eye(3)
                                         - r[:, :, None] * r[:, None, :]), axis=0)
    return centre, mean, np.linalg.solve(inertia, momentum)


def rotation_vector(r):
    axis = np.array([r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1]]) / 2
    s = np.linalg.norm(axis)
    angle = math.atan2(s, (np.trace(r) - 1) / 2)
    return axis if s < 1e-9 else axis * angle / s


def rotation_matrix(v):
    angle = np.linalg.norm(v)
    if angle < 1e-12:
        return np.eye(3)
    x, y, z = np.asarray(v) / angle
    k = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    return np.eye(3) + math.sin(angle) * k + (1 - math.cos(angle)) * k @ k


def yaw_of(r):
    return math.atan2(r[1, 0], r[0, 0])


@dataclass(frozen=True)
class Sample:
    t_ms: int
    body: Pose
    velocity: np.ndarray
    omega: np.ndarray
    wheels: tuple

    def point_velocity(self, point):
        return self.velocity + np.cross(self.omega, self.body.rotation @ np.asarray(point, float))

    def planar(self):
        """base_link as the stack sees it: x, y and yaw. It does not roll, pitch or heave."""
        yaw = yaw_of(self.body.rotation)
        c, s = math.cos(yaw), math.sin(yaw)
        flat = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
        pose = Pose(flat, np.array([self.body.position[0], self.body.position[1], 0.0]))
        return pose, flat.T @ self.velocity * [1.0, 1.0, 0.0], float(self.omega[2])


class Fitter:
    """Turns the game's chassis nodes into base_link poses in the map frame."""

    def __init__(self, rest, base_in_jbeam, map_from_level):
        rest = np.asarray(rest, float)
        self.rest, self.mass = rest[:, :3], rest[:, 3]
        self.base, self.map = base_in_jbeam, map_from_level

    def pose(self, points):
        return self.map @ fit(self.rest, self.mass, points) @ self.base

    def sample(self, t_ms, points, velocities, wheels):
        body = self.pose(points)
        centre, mean, omega = spin(self.map.apply(points), velocities @ self.map.rotation.T, self.mass)
        return Sample(t_ms, body, mean + np.cross(omega, body.position - centre), omega, tuple(wheels))


class Track:
    """Body poses at even times, and the pose at any time between two of them."""

    def __init__(self):
        self.samples = []

    def add(self, sample):
        if self.samples and sample.t_ms <= self.samples[-1].t_ms:
            raise ValueError(f"truth went back from {self.samples[-1].t_ms} ms to {sample.t_ms} ms")
        self.samples.append(sample)

    @property
    def end_ms(self):
        return self.samples[-1].t_ms if self.samples else -math.inf

    def drop_before(self, t_ms):
        while len(self.samples) > 1 and self.samples[1].t_ms < t_ms:
            self.samples.pop(0)

    def poses(self, times_ms):
        """The rotation and the position at each time, for the times inside the track."""
        times = np.asarray(times_ms, float)
        knots = np.array([s.t_ms for s in self.samples], float)
        if times.size and (times.min() < knots[0] - 1e-6 or times.max() > knots[-1] + 1e-6):
            raise ValueError(f"times {times.min():.2f} to {times.max():.2f} ms are not inside the truth, "
                             f"{knots[0]:.2f} to {knots[-1]:.2f} ms")
        i = np.clip(np.searchsorted(knots, times, side="right") - 1, 0, max(len(knots) - 2, 0))
        rotations, positions = np.empty((len(times), 3, 3)), np.empty((len(times), 3))
        for k in np.unique(i):
            m = i == k
            a, b = self.samples[k], self.samples[min(k + 1, len(self.samples) - 1)]
            span = b.t_ms - a.t_ms
            f = (times[m] - a.t_ms) / span if span else np.zeros(m.sum())
            turn = rotation_vector(a.body.rotation.T @ b.body.rotation)
            angle = np.linalg.norm(turn)
            axis = turn / angle if angle > 1e-12 else np.array([0.0, 0.0, 1.0])
            x, y, z = axis
            cross = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
            theta = f * angle
            step = (np.eye(3) + np.sin(theta)[:, None, None] * cross
                    + (1 - np.cos(theta))[:, None, None] * (cross @ cross))
            rotations[m] = a.body.rotation @ step
            positions[m] = a.body.position + f[:, None] * (b.body.position - a.body.position)
        return rotations, positions

    def at(self, t_ms):
        r, p = self.poses([t_ms])
        return Pose(r[0], p[0])


@dataclass(frozen=True)
class Inertial:
    acceleration: np.ndarray
    angular_rate: np.ndarray
    wheel_speed: tuple = ()


def inertial(before, after, mount):
    """What an ideal IMU at the mount reads as its mean over the time between two samples, in its own axes: the specific
    force in m/s2 (+g up at rest) and the angular rate in rad/s."""
    dt = (after.t_ms - before.t_ms) / 1000
    turn = rotation_vector(before.body.rotation.T @ after.body.rotation)
    middle = before.body.rotation @ rotation_matrix(turn / 2)
    change = (after.point_velocity(mount.position) - before.point_velocity(mount.position)) / dt
    force = middle.T @ (change + np.array([0.0, 0.0, GRAVITY]))
    return Inertial(mount.rotation.T @ force, mount.rotation.T @ (turn / dt))
