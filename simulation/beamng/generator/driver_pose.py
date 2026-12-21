import math
from dataclasses import dataclass

import numpy as np

# Reference model of lua/vehicle/controller/lhr_orion_cockpit/driver.lua: keep the two in step.


def unit(v):
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v)


def axis_rotation(axis, angle):
    a = unit(axis)
    k = np.array([[0.0, -a[2], a[1]], [a[2], 0.0, -a[0]], [-a[1], a[0], 0.0]])
    return np.eye(3) + math.sin(angle) * k + (1.0 - math.cos(angle)) * k @ k


def frame(primary, secondary):
    p = unit(primary)
    s = unit(np.asarray(secondary, dtype=float) - (np.asarray(secondary, dtype=float) @ p) * p)
    return np.stack([p, s, np.cross(p, s)], axis=1)


def euler_matrix(x, y, z):
    # BeamNG 0.40.6 turns a prop by Ry Rz Rx in its mesh axes, measured in the game (README, Driver).
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    rx = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]])
    ry = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]])
    rz = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]])
    return ry @ rz @ rx


def prop_euler(m):
    z = math.asin(max(-1.0, min(1.0, m[1][0])))
    x = math.atan2(-m[1][2], m[1][1])
    y = math.atan2(-m[2][0], m[0][0])
    return x, y, z


def quat_from_matrix(m):
    w = math.sqrt(max(0.0, 1.0 + m[0][0] + m[1][1] + m[2][2])) / 2.0
    x = math.copysign(math.sqrt(max(0.0, 1.0 + m[0][0] - m[1][1] - m[2][2])) / 2.0, m[2][1] - m[1][2])
    y = math.copysign(math.sqrt(max(0.0, 1.0 - m[0][0] + m[1][1] - m[2][2])) / 2.0, m[0][2] - m[2][0])
    z = math.copysign(math.sqrt(max(0.0, 1.0 - m[0][0] - m[1][1] + m[2][2])) / 2.0, m[1][0] - m[0][1])
    return unit([w, x, y, z])


def matrix_from_quat(q):
    w, x, y, z = unit(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def local_rotation(basis, rotation):
    return basis @ rotation @ basis.T


def prop_translation(basis, move, span):
    # BeamNG moves a prop by x (idX - idRef), y (idY - idRef) and z times their unit normal (README, Driver).
    move = np.asarray(move, dtype=float)
    return np.array([move @ basis[0] / span, move @ basis[2] / span, move @ basis[1]])


def wheel_rotation(column, theta_deg):
    return axis_rotation(column["axis"], math.radians(theta_deg))


def min_rotation(a, b):
    a, b = unit(a), unit(b)
    v = np.cross(a, b)
    s = float(np.linalg.norm(v))
    if s < 1e-12:
        return np.eye(3)
    return axis_rotation(v / s, math.atan2(s, float(a @ b)))


def rotation_angle(r, axis):
    v = 0.5 * np.array([r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1]])
    return math.atan2(float(v @ unit(axis)), (float(np.trace(r)) - 1.0) / 2.0)


def column_up(column):
    a = unit(column["axis"])
    z = np.array([0.0, 0.0, 1.0])
    return unit(z - (z @ a) * a)


@dataclass
class ArmPose:
    shoulder: np.ndarray
    elbow: np.ndarray
    wrist: np.ndarray
    upper: np.ndarray
    fore: np.ndarray
    hand: np.ndarray
    upper_move: np.ndarray
    fore_move: np.ndarray
    hand_move: np.ndarray
    flex_deg: float
    dev_deg: float
    swing_deg: float
    twist_deg: float
    twist_left_deg: float
    miss: float
    protract: float


class Arm:
    def __init__(self, arm, column):
        self.column = column
        self.s0, self.e0, self.w0 = (np.asarray(arm[k], dtype=float) for k in ("shoulder", "elbow", "wrist"))
        self.l1 = float(np.linalg.norm(self.e0 - self.s0))
        self.l2 = float(np.linalg.norm(self.w0 - self.e0))
        self.c = np.asarray(column["point_m"], dtype=float)
        self.axis = unit(column["axis"])
        self.up = column_up(column)
        wheel = np.stack([np.cross(self.axis, self.up), self.up, self.axis], axis=1)
        g = arm["grip"]
        self.bar = self.c + wheel @ np.asarray(g["bar"], dtype=float)
        self.bar_axis = unit(wheel @ np.asarray(g["bar_axis"], dtype=float))
        self.fist = np.asarray(g["fist"], dtype=float)
        along = min_rotation(g["fist_axis"], self.bar_axis)
        self.rest = (axis_rotation(self.axis, math.radians(g["turn_deg"]))
                     @ axis_rotation(self.bar_axis, math.radians(g["roll_deg"])) @ along)
        self.u0, self.f0 = unit(self.e0 - self.s0), unit(self.w0 - self.e0)
        d0 = unit(self.w0 - self.s0)
        self.rest_pole = (self.e0 - self.s0) - ((self.e0 - self.s0) @ d0) * d0
        self.n0 = unit(np.cross(self.rest_pole, d0))
        # Hand x: wrist to middle knuckle. y: little to index finger, along the bar (deviation). z: to the palm.
        self.hand0 = frame(g["fist_point"], g["fist_axis"])
        self.upper0 = frame(self.u0, self.n0)
        self.fore0 = frame(self.f0, self.n0)

    def hand_motion(self, theta_deg, turn_deg, roll_deg):
        q = axis_rotation(self.axis, math.radians(theta_deg))
        g = axis_rotation(self.axis, math.radians(turn_deg)) @ axis_rotation(self.bar_axis, math.radians(roll_deg))
        return q @ g @ self.rest, q @ (self.bar - self.c + g @ self.rest @ (self.c - self.fist))

    def pose(self, theta_deg, elbow_deg, turn_deg, roll_deg, limits):
        m, t = self.hand_motion(theta_deg, turn_deg, roll_deg)
        w = self.c + m @ (self.w0 - self.c) + t
        span0 = float(np.linalg.norm(w - self.s0))
        prot = float(np.clip(span0 - limits["reach"] * (self.l1 + self.l2), 0.0, limits["protract_m"]))
        s = self.s0 + prot * (w - self.s0) / span0
        d = w - s
        span = float(np.linalg.norm(d))
        dn = d / span
        reach = min(span, (self.l1 + self.l2) * (1.0 - 1e-9))
        x = (self.l1 * self.l1 - self.l2 * self.l2 + reach * reach) / (2.0 * reach)
        h = math.sqrt(max(self.l1 * self.l1 - x * x, 0.0))
        pole = unit(self.rest_pole - (self.rest_pole @ dn) * dn)
        pole = axis_rotation(dn, math.radians(elbow_deg)) @ pole
        e = s + x * dn + h * pole
        f = unit(w - e)
        n = unit(np.cross(pole, dn))
        upper = frame(e - s, n) @ self.upper0.T
        natural = frame(f, n) @ self.fore0.T
        # Pronation goes to the forearm up to twist_deg. The wrist takes only flexion and deviation.
        follow = min_rotation(m @ self.f0, f) @ m
        twist = rotation_angle(follow @ natural.T, f)
        lim = math.radians(limits["twist_deg"])
        kept = max(-lim, min(lim, twist))
        fore = axis_rotation(f, kept) @ natural
        fh = (m @ self.hand0).T @ f
        return ArmPose(s, e, w, upper, fore, m, s - self.s0, e - self.e0, t,
                       math.degrees(math.atan2(fh[2], fh[0])), math.degrees(math.atan2(fh[1], fh[0])),
                       math.degrees(math.acos(max(-1.0, min(1.0, float(fh[0]))))), math.degrees(twist),
                       math.degrees(twist - kept), span - reach, prot)


def capsule_depth(points, radius, capsules):
    best = 0.0
    for cap in capsules:
        a, b = np.asarray(cap["a"], dtype=float), np.asarray(cap["b"], dtype=float)
        ab = b - a
        for p in points:
            t = float(np.clip((p - a) @ ab / (ab @ ab), 0.0, 1.0))
            best = max(best, cap["r"] + radius - float(np.linalg.norm(p - a - t * ab)))
    return best


def sphere_depth(points, radius, spheres):
    if not spheres:
        return 0.0
    s = np.asarray(spheres, dtype=float)
    p = np.asarray(points, dtype=float)
    d = s[None, :, 3] + radius - np.linalg.norm(p[:, None, :] - s[None, :, :3], axis=2)
    return max(0.0, float(d.max()))


def _wall_grid(wall, key, x, z):
    g = np.asarray(wall[key], dtype=float) / 1000.0
    u = np.clip((x - wall["x0_m"]) / wall["dx_m"], 0.0, g.shape[0] - 1.0001)
    v = np.clip((z - wall["z0_m"]) / wall["dz_m"], 0.0, g.shape[1] - 1.0001)
    i, k = np.floor(u).astype(int), np.floor(v).astype(int)
    fu, fv = u - i, v - k
    return ((1 - fu) * (1 - fv) * g[i, k] + fu * (1 - fv) * g[i + 1, k]
            + (1 - fu) * fv * g[i, k + 1] + fu * fv * g[i + 1, k + 1])


def wall_depth(points, radius, wall):
    # The outer half of the arm's cross-section against the cockpit wall, less the overlap the car hides.
    if not wall:
        return 0.0
    p = np.asarray(points, dtype=float)
    a = np.radians([-60.0, -30.0, 0.0, 30.0, 60.0])
    y = np.abs(p[:, 1])[:, None] + radius * np.cos(a)[None, :]
    z = p[:, 2][:, None] + radius * np.sin(a)[None, :]
    x = np.repeat(p[:, :1], len(a), axis=1)
    reach = _wall_grid(wall, "y_mm", x, z) + _wall_grid(wall, "allow_mm", x, z)
    return max(0.0, float((y - reach).max()))


def body_depth(pose, body):
    # The upper arm's root lies in the shoulder, so its samples start part way down.
    up = [pose.shoulder + k * (pose.elbow - pose.shoulder) for k in body["upper_samples"]]
    fo = [pose.elbow + k * (pose.wrist - pose.elbow) for k in body["fore_samples"]]
    ru, rf = body["upper_radius_m"], body["fore_radius_m"]
    return max(capsule_depth(up, ru, body["capsules"]), capsule_depth(fo, rf, body["capsules"]),
               sphere_depth(up, ru, body.get("spheres", [])), sphere_depth(fo, rf, body.get("spheres", [])),
               wall_depth(up, ru, body.get("wall")), wall_depth(fo, rf, body.get("wall")))


def wrist_excess(pose, limits):
    e = (pose.flex_deg / limits["flex_deg"]) ** 2 + (pose.dev_deg / limits["dev_deg"]) ** 2
    return max(0.0, math.sqrt(e) - 1.0)


def pose_cost(pose, body, limits, turn_deg, roll_deg):
    depth = body_depth(pose, body)
    cost = pose.swing_deg ** 2 + limits["limit_weight"] * (100.0 * wrist_excess(pose, limits)) ** 2
    cost += limits["body_weight"] * (1000.0 * depth) ** 2 + limits["miss_weight"] * (1000.0 * pose.miss) ** 2
    cost += limits["twist_weight"] * pose.twist_left_deg ** 2
    cost += limits["turn_weight"] * turn_deg ** 2 + limits["roll_weight"] * roll_deg ** 2
    high = max(0.0, float(pose.elbow[2] - pose.shoulder[2]) + limits["elbow_drop_m"])
    cost += limits["elbow_height_weight"] * (1000.0 * high) ** 2
    return cost, depth


def _refine(cost, x, steps, bounds, scales=(8.0, 4.0, 2.0, 1.0), near=None, window=None):
    best = cost(x)
    for scale in scales:
        moved = True
        while moved:
            moved = False
            for k in range(len(x)):
                for sign in (1.0, -1.0):
                    y = list(x)
                    y[k] += sign * scale * steps[k]
                    if bounds[k] is not None and abs(y[k]) > bounds[k] + 1e-9:
                        continue
                    if near is not None and abs(y[k] - near[k]) > window + 1e-9:
                        continue
                    c = cost(y)
                    if c < best - 1e-9:
                        x, best, moved = y, c, True
    return x, best


def arm_solution(arm, column, body, thetas, limits):
    a = Arm(arm, column)
    steps = [limits["elbow_step_deg"], limits["turn_step_deg"], limits["roll_step_deg"]]
    bounds = [None, limits["turn_max_deg"], limits["roll_max_deg"]]
    grid = [(e, t, r) for e in range(-150, 151, 30) for t in (-bounds[1], 0.0, bounds[1])
            for r in (-bounds[2], 0.0, bounds[2])]

    def plain(theta, x):
        p = a.pose(theta, x[0], x[1], x[2], limits)
        c, _ = pose_cost(p, body, limits, x[1], x[2])
        return c + limits["elbow_weight"] * x[0] ** 2

    rest = min(grid, key=lambda x: plain(0.0, x))
    rest, _ = _refine(lambda x: plain(0.0, x), list(rest), steps, bounds)
    out = {}
    for direction in (1, -1):
        prev = tuple(rest)
        for theta in sorted((t for t in thetas if direction * t >= 0), key=abs):

            def cost(x, theta=theta, prev=prev):
                return plain(theta, x) + limits["smooth_weight"] * sum((u - v) ** 2 for u, v in zip(x, prev, strict=True))

            # Each step moves each angle by step_window_deg at most, so the arm never flicks between two rows.
            x, _ = _refine(cost, list(prev), steps, bounds, near=prev, window=limits["step_window_deg"])
            out[theta] = prev = tuple(x)
    return out


def table_thetas(lock_deg, step_deg):
    count = int(math.ceil(lock_deg / step_deg))
    return [float(t) for t in np.arange(-count, count + 1) * step_deg]


def mirror_solution(solution):
    # The right arm at -theta is the left arm at theta with every angle negated.
    return {-theta + 0.0: tuple(-v + 0.0 for v in x) for theta, x in solution.items()}


def arm_rows(arm, column, basis, span, thetas, solution, limits):
    a = Arm(arm, column)
    rows, prev = [], None
    for theta in thetas:
        p = a.pose(theta, *solution[theta], limits)
        qs = [quat_from_matrix(local_rotation(basis, r)) for r in (p.upper, p.fore, p.hand)]
        # q and -q are the same turn: keep the sign of the row before, so that the rows interpolate.
        if prev is not None:
            qs = [q if q @ q0 >= 0 else -q for q, q0 in zip(qs, prev, strict=True)]
        prev = qs
        row = [theta]
        for q, move in zip(qs, (p.upper_move, p.fore_move, p.hand_move), strict=True):
            row += [*q, *prop_translation(basis, move, span)]
        rows.append(row)
    return rows


def interpolate(rows, theta):
    first, step = rows[0][0], rows[1][0] - rows[0][0]
    t = (theta - first) / step
    i = int(max(0, min(len(rows) - 2, math.floor(t))))
    a = max(0.0, min(1.0, t - i))
    return [(1.0 - a) * u + a * v for u, v in zip(rows[i], rows[i + 1], strict=True)]


def pose_from_row(basis, span, row, part):
    k = 1 + 7 * part
    rotation = basis.T @ matrix_from_quat(row[k:k + 4]) @ basis
    t = row[k + 4:k + 7]
    move = t[0] * span * basis[0] + t[1] * span * basis[2] + t[2] * basis[1]
    return rotation, move


def head_rotation(neck_axis, roll, yaw):
    return axis_rotation([1.0, 0.0, 0.0], roll) @ axis_rotation(neck_axis, yaw)


def soft_limit(x, limit):
    return limit * math.tanh(x / limit)


class HeadLean:
    def __init__(self, params):
        self.p = params
        self.yaw_rate = 0.0
        self.lateral = 0.0

    def step(self, dt, yaw_rate, speed):
        p = self.p
        a = 1.0 - math.exp(-dt / p["tau_s"]) if dt > 0 else 0.0
        self.yaw_rate += a * (yaw_rate - self.yaw_rate)
        # Yaw rate times speed: the steady-turn lateral acceleration, without the ref node accelerometer noise.
        self.lateral += a * (yaw_rate * speed - self.lateral)
        roll = soft_limit(math.radians(p["roll_deg_per_mps2"]) * self.lateral, math.radians(p["roll_max_deg"]))
        yaw = soft_limit(math.radians(p["yaw_deg_per_radps"]) * self.yaw_rate, math.radians(p["yaw_max_deg"]))
        return roll, yaw
