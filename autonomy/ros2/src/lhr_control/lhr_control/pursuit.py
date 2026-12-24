"""
Pure pursuit steering and curvature-based speed planning, with no ROS.

The node feeds this core its messages and timer ticks. The C++ core and its
binding, ``lhr_control_core``, have the same names and arguments, so the
tests, the node and the parity adapter use either one the same way.

Units are SI: metres, radians, seconds and m/s. Angles follow REP-103: yaw
and steering are positive counterclockwise, so positive curvature and a
positive steering angle turn left.

A NaN or an infinity in the pose, the path or the speed state gives no
command (#554). The min() and max() clamps turn a NaN steering angle into
full left lock, so the tick must stop before the geometry.
"""

from dataclasses import dataclass
from itertools import chain, pairwise
import math
from typing import NamedTuple, Optional, Sequence, Tuple

Point = Tuple[float, float]


@dataclass(frozen=True, slots=True)
class PursuitConfig:
    """The node's parameters, with its defaults."""

    lookahead_dist: float = 4.0
    lookahead_min: float = 2.0
    lookahead_curvature_gain: float = 9.0
    # The node fills these two from lhr_vehicle.load_vehicle().
    max_steer: float = math.nan
    wheelbase: float = math.nan
    control_hz: float = 20.0
    closed_path: bool = True
    path_timeout_sec: float = 1.0
    # Set when a mission manager runs, so the car waits for DRIVING.
    wait_for_mission: bool = False
    a_lat_max: float = 6.0
    v_min: float = 2.0
    v_max: float = 12.0
    kappa_eps: float = 1e-3
    curvature_window: int = 5
    max_accel: float = 2.0
    max_decel: float = 3.0


class Lookahead(NamedTuple):
    """The goal point and its index in the path."""

    index: int
    x: float
    y: float


@dataclass(frozen=True, slots=True)
class PursuitTarget:
    """The goal point and the path curvature there, for the debug topics."""

    x: float
    y: float
    curvature: float


@dataclass(frozen=True, slots=True)
class PursuitCommand:
    """One drive command. A stop has no target and holds the last steering angle."""

    speed: float
    steering_angle: float
    target: Optional[PursuitTarget] = None


# A division, a square root or a speed limit uses each of these.
_POSITIVE = ('wheelbase', 'max_steer', 'control_hz', 'a_lat_max', 'kappa_eps', 'max_accel',
             'max_decel')
_FINITE = ('lookahead_dist', 'lookahead_min', 'lookahead_curvature_gain', 'path_timeout_sec',
           'v_min', 'v_max')


def _all_finite(values) -> bool:
    return all(math.isfinite(value) for value in values)


def _check_config(config: PursuitConfig) -> None:
    """
    Raise ValueError for a parameter that no tick can use safely (#562).

    The min() and max() clamps hide a NaN: with a NaN a_lat_max, the
    target speed was always v_max.
    """
    for name in _POSITIVE:
        value = getattr(config, name)
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError(f'Set {name} to a finite positive value.')
    for name in _FINITE:
        if not math.isfinite(getattr(config, name)):
            raise ValueError(f'Set {name} to a finite value.')
    if not 0.0 <= config.v_min <= config.v_max:
        raise ValueError('Require 0 <= v_min <= v_max.')


def yaw_from_quaternion(x: float, y: float, z: float, w: float) -> float:
    """Return the yaw of a quaternion, in radians."""
    siny = 2.0 * (w * z + x * y)
    cosy = 1.0 - 2.0 * (y * y + z * z)
    return math.atan2(siny, cosy)


def closest_index(path: Sequence[Point], x: float, y: float) -> int:
    """Return the index of the path point closest to (x, y), or 0 for no path."""
    best_idx = 0
    best_d2 = float('inf')
    for i, (px, py) in enumerate(path):
        d2 = (px - x) ** 2 + (py - y) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_idx = i
    return best_idx


def estimate_curvature(path: Sequence[Point], idx: int, window: int, closed: bool) -> float:
    """
    Estimate the signed curvature at path[idx] from the circumcircle of 3 points.

    The points are ``window`` apart. An open path clamps them at its ends
    instead of wrapping.
    """
    n = len(path)
    w = window

    if n < 3:
        return 0.0
    if closed:
        a, b, c = (idx - w) % n, idx, (idx + w) % n
    else:
        a = max(0, min(idx - w, n - 3))
        c = min(n - 1, max(idx + w, a + 2))
        b = max(a + 1, min(idx, c - 1))
    ax, ay = path[a]
    bx, by = path[b]
    cx, cy = path[c]

    ab = math.hypot(bx - ax, by - ay)
    bc = math.hypot(cx - bx, cy - by)
    ca = math.hypot(ax - cx, ay - cy)

    # Twice the signed area of the triangle.
    cross = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)

    denom = ab * bc * ca
    if denom < 1e-12:
        return 0.0
    return 2.0 * cross / denom


def find_lookahead(path: Sequence[Point], x: float, y: float, yaw: float,
                   lookahead: float, closed: bool) -> Optional[Lookahead]:
    """
    Return the first path point at least ``lookahead`` from the car, or None.

    The search starts at the closest point. A closed path wraps. An open
    path skips points that are not ahead of the car and ends at its last
    forward point.
    """
    if not path:
        return None
    return _lookahead_from(path, closest_index(path, x, y), x, y, yaw, lookahead, closed)


def _lookahead_from(path: Sequence[Point], best_idx: int, x: float, y: float, yaw: float,
                    lookahead: float, closed: bool) -> Optional[Lookahead]:
    n = len(path)
    ld_sq = lookahead * lookahead
    cos_yaw = math.cos(yaw)
    sin_yaw = math.sin(yaw)
    # A partial perception path ends. It cannot wrap to its start.
    indices = chain(range(best_idx, n), range(best_idx)) if closed else range(best_idx, n)
    last_forward = None
    for idx in indices:
        px, py = path[idx]
        dx, dy = px - x, py - y
        if not closed and dx * cos_yaw + dy * sin_yaw <= 0.1:
            continue
        last_forward = Lookahead(idx, px, py)
        if dx * dx + dy * dy >= ld_sq:
            return last_forward
    if not closed:
        return last_forward
    idx = (best_idx + n // 2) % n
    return Lookahead(idx, path[idx][0], path[idx][1])


def remaining_distance(path: Sequence[Point], closest: int, x: float, y: float) -> float:
    """
    Return the distance along an open path from the car at (x, y) to its end.

    ``closest`` is the index from closest_index(). The distance starts at the
    place on the path nearest to the car, on the step to that point or on the
    step from it. So a point behind the car makes the distance shorter, and a
    car beside the path does not change it. The first and the last step
    continue in a straight line past the ends of the path. The result is
    never negative.
    """
    here = path[closest]
    dx, dy = here[0] - x, here[1] - y
    # A repeated point gives no direction, so look for one that is different.
    before = next((p for p in reversed(path[:closest]) if _differ(p, here)), None)
    after = next((p for p in path[closest + 1:] if _differ(p, here)), None)
    if before is None and after is None:
        return math.hypot(dx, dy)
    # How far the car is before the point on the step to it, and past the
    # point on the step from it. The larger one is on the nearer step. Outside
    # a corner, neither is positive.
    step_to = (before, here) if before else (here, after)
    step_from = (here, after) if after else (before, here)
    to_go = _along(*step_to, dx, dy)
    past = -_along(*step_from, dx, dy)
    gap = max(0.0, to_go) if to_go > past else -max(0.0, past)
    return max(0.0, gap + sum(math.dist(a, b) for a, b in pairwise(path[closest:])))


def _differ(a: Point, b: Point) -> bool:
    return a[0] != b[0] or a[1] != b[1]


def _along(a: Point, b: Point, dx: float, dy: float) -> float:
    """Return the part of (dx, dy) in the direction from a to b."""
    step_x, step_y = b[0] - a[0], b[1] - a[1]
    length = math.hypot(step_x, step_y)
    return dx * (step_x / length) + dy * (step_y / length)


class PursuitCore:
    """Pure pursuit steering and speed planning on the node's inputs."""

    def __init__(self, config: PursuitConfig) -> None:
        _check_config(config)
        self._config = config
        self._dt = 1.0 / config.control_hz
        self._path = []
        self._path_stamp_ns = 0
        self._path_finite = True
        self._x = 0.0
        self._y = 0.0
        self._yaw = 0.0
        self._pose_finite = True
        self._have_odom = False
        self._ld = config.lookahead_dist
        self._v_prev = 0.0
        self._last_steer = 0.0
        self._mission_status = ''  # empty means no manager: run freely
        self._mission_complete = False
        self._non_finite_input = ''

    @property
    def config(self) -> PursuitConfig:
        """Return the configuration."""
        return self._config

    @property
    def lookahead(self) -> float:
        """Return the adaptive lookahead distance of the last tick, in metres."""
        return self._ld

    @property
    def previous_speed(self) -> float:
        """Return the last commanded speed, which the rate limits start from."""
        return self._v_prev

    @previous_speed.setter
    def previous_speed(self, speed: float) -> None:
        self._v_prev = speed

    @property
    def non_finite_input(self) -> str:
        """
        Return the input that stopped the last tick, or '' if there was none.

        The value is 'odom', 'centerline' or 'previous_speed': that input
        had a NaN or an infinity, so the tick returned None.
        """
        return self._non_finite_input

    def centerline(self, points: Sequence[Point], stamp_ns: int) -> None:
        """Replace the path with (x, y) points received at ``stamp_ns``."""
        self._path = list(points)
        self._path_finite = all(_all_finite(point) for point in self._path)
        self._path_stamp_ns = stamp_ns

    def odom(self, x: float, y: float, qx: float, qy: float, qz: float, qw: float) -> None:
        """Take the car's position and orientation."""
        self._x = x
        self._y = y
        self._yaw = yaw_from_quaternion(qx, qy, qz, qw)
        # Check the quaternion too: an infinite component can give a finite yaw.
        self._pose_finite = _all_finite((x, y, qx, qy, qz, qw, self._yaw))
        self._have_odom = True

    def mission_status(self, status: str) -> None:
        """Take the mission manager's state name."""
        self._mission_status = status

    def mission_complete(self, complete: bool) -> None:
        """Take whether the mission is past its finish."""
        self._mission_complete = complete

    def tick(self, stamp_ns: int) -> Optional[PursuitCommand]:
        """Return the command for one control period, or None to publish nothing."""
        c = self._config
        self._non_finite_input = ''
        # Drive only while DRIVING, or freely with no manager.
        gated = self._mission_status or c.wait_for_mission
        if gated and self._mission_status != 'DRIVING':
            return self._stop()
        # The mission stays DRIVING past the finish, so completion is what brakes.
        braking = self._mission_complete

        if not self._path or not self._have_odom:
            if braking or not c.closed_path:
                return self._stop()
            return None
        if not c.closed_path:
            age = (stamp_ns - self._path_stamp_ns) * 1e-9
            if age > c.path_timeout_sec:
                return self._stop()
        # The stops above do not read the pose, the path points or the speed.
        # From here every step does. With a bad value, send nothing, not a
        # stop, so that the command timeout in safety_node stops the car.
        self._non_finite_input = self._first_non_finite_input()
        if self._non_finite_input:
            return None

        # Shorten the lookahead on tight turns, to cut corners less.
        closest_idx = closest_index(self._path, self._x, self._y)
        kappa_near = abs(estimate_curvature(
            self._path, closest_idx, c.curvature_window, c.closed_path))
        self._ld = max(c.lookahead_min, min(c.lookahead_dist,
                       c.lookahead_dist - c.lookahead_curvature_gain * kappa_near))

        la = _lookahead_from(self._path, closest_idx, self._x, self._y, self._yaw, self._ld,
                             c.closed_path)
        if la is None:
            if braking or not c.closed_path:
                return self._stop()
            return None

        la_idx, gx, gy = la

        dx = gx - self._x
        dy = gy - self._y
        cos_yaw = math.cos(-self._yaw)
        sin_yaw = math.sin(-self._yaw)
        local_x = cos_yaw * dx - sin_yaw * dy
        local_y = sin_yaw * dx + cos_yaw * dy

        ld_sq = local_x * local_x + local_y * local_y
        if ld_sq < 1e-6:
            if braking:
                return self._stop()
            return None
        curvature_pp = 2.0 * local_y / ld_sq

        steer = math.atan(curvature_pp * c.wheelbase)
        steer = max(-c.max_steer, min(c.max_steer, steer))

        kappa = estimate_curvature(self._path, la_idx, c.curvature_window, c.closed_path)
        if braking:
            v_cmd = 0.0
        else:
            v_des = math.sqrt(c.a_lat_max / max(abs(kappa), c.kappa_eps))
            v_des = max(c.v_min, min(c.v_max, v_des))
            if not c.closed_path:
                remaining = remaining_distance(self._path, closest_idx, self._x, self._y)
                v_des = min(v_des, math.sqrt(2.0 * c.max_decel * remaining))

            dv = v_des - self._v_prev
            dv = max(-c.max_decel * self._dt, min(c.max_accel * self._dt, dv))
            floor = c.v_min if c.closed_path else 0.0
            v_cmd = max(floor, min(c.v_max, self._v_prev + dv))
        self._v_prev = v_cmd
        self._last_steer = steer
        return PursuitCommand(v_cmd, steer, PursuitTarget(gx, gy, kappa))

    def _first_non_finite_input(self) -> str:
        if not self._pose_finite:
            return 'odom'
        if not self._path_finite:
            return 'centerline'
        if not math.isfinite(self._v_prev):
            return 'previous_speed'
        return ''

    def _stop(self) -> PursuitCommand:
        self._v_prev = 0.0
        # The car still rolls after a stop. In a corner, straight wheels would
        # take it over the outside cones (#606).
        return PursuitCommand(0.0, self._last_steer)
