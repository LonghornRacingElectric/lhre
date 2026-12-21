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


@dataclass
class ArmPose:
    shoulder: np.ndarray
    elbow: np.ndarray
    wrist: np.ndarray
    upper: np.ndarray
    fore: np.ndarray
    upper_move: np.ndarray
    fore_move: np.ndarray
    opening: np.ndarray
    depth: float
    protract: float
    gap: float
    bend_deg: float


def arm_rest(arm):
    s, e, w = (np.asarray(arm[k], dtype=float) for k in ("shoulder", "elbow", "wrist"))
    upper, fore = e - s, w - e
    return s, e, w, float(np.linalg.norm(upper)), float(np.linalg.norm(fore)), unit(np.cross(upper, fore))


def _two_bone(shoulder, target, l1, l2, rest_pole, swing):
    d = target - shoulder
    span = float(np.linalg.norm(d))
    dn = d / span
    reach = min(span, (l1 + l2) * (1.0 - 1e-9))
    x = (l1 * l1 - l2 * l2 + reach * reach) / (2.0 * reach)
    h = math.sqrt(max(l1 * l1 - x * x, 0.0))
    pole = unit(rest_pole - (rest_pole @ dn) * dn)
    pole = axis_rotation(dn, swing) @ pole
    return shoulder + x * dn + h * pole, unit(np.cross(pole, dn)), span - reach


def arm_pose(arm, column, theta_deg, swing, limits):
    s0, e0, w0, l1, l2, n0 = arm_rest(arm)
    f0 = unit(w0 - e0)
    c = np.asarray(column["point_m"], dtype=float)
    q = wheel_rotation(column, theta_deg)
    wrist, g = c + q @ (w0 - c), q @ f0
    opening = wrist - limits["open_m"] * g
    sleeve = l2 - limits["sleeve_end_m"]
    rest_depth = limits["open_m"] - limits["sleeve_end_m"]
    rest_pole = (e0 - s0) - ((e0 - s0) @ unit(w0 - s0)) * unit(w0 - s0)
    depth, shoulder, prot = rest_depth, s0, 0.0
    for _ in range(6):
        span = float(np.linalg.norm(opening - s0))
        short = span - limits["reach"] * (l1 + sleeve - limits["min_depth_m"])
        prot = float(np.clip(short, 0.0, limits["protract_m"]))
        shoulder = s0 + prot * (opening - s0) / span
        elbow, normal, miss = _two_bone(shoulder, opening, l1, sleeve - depth, rest_pole, swing)
        f = unit(opening - elbow)
        sine = float(np.linalg.norm(np.cross(f, g)))
        # The sleeve end swings off the gauntlet axis by depth times the sine of the bend.
        want = rest_depth if sine < 1e-9 else limits["clearance_m"] / sine
        reach_depth = sleeve - (np.linalg.norm(opening - shoulder) / limits["reach"] - l1)
        depth = float(np.clip(min(want, max(reach_depth, limits["min_depth_m"])), limits["min_depth_m"], rest_depth))
    u, u0 = unit(elbow - shoulder), unit(e0 - s0)
    upper = frame(u, normal) @ frame(u0, n0).T
    twist = (1.0 - limits["twist_share"]) * normal + limits["twist_share"] * (q @ n0)
    fore = frame(f, twist) @ frame(f0, n0).T
    bend = math.degrees(math.atan2(sine, float(f @ g)))
    gap = max(0.0, miss - depth)
    return ArmPose(shoulder, elbow, wrist, upper, fore, shoulder - s0, elbow - e0, opening, depth, prot, gap, bend)


def body_depth(point, body):
    hip, neck = np.asarray(body["hip"], dtype=float), np.asarray(body["neck"], dtype=float)
    d = unit(neck - hip)
    t = float(np.clip((point - hip) @ d, 0.0, np.linalg.norm(neck - hip)))
    perp = point - hip - t * d
    front = unit(np.cross([0.0, 1.0, 0.0], d))
    a, b = body["torso_half_width_m"] + body["arm_radius_m"], body["torso_front_m"] + body["arm_radius_m"]
    rho = math.hypot(perp[1] / a, max(0.0, perp @ front) / b)
    torso = max(0.0, 1.0 - rho) * min(a, b)
    x0, x1 = body["lap_x_m"]
    lap = 0.0
    if x0 < point[0] < x1 and abs(point[1]) < body["lap_half_width_m"]:
        lap = max(0.0, body["lap_top_m"] + body["arm_radius_m"] - point[2])
    return max(torso, lap)


def swing_cost(pose, body, limits):
    # The upper arm's inner half lies against the torso at rest, so only its outer half counts.
    points = [pose.shoulder + k * (pose.elbow - pose.shoulder) for k in (0.6, 0.8)]
    points += [pose.elbow + k * (pose.opening - pose.elbow) for k in (0.0, 0.33)]
    depth = max(body_depth(p, body) for p in points)
    return pose.bend_deg ** 2 + limits["body_weight"] * (100.0 * depth) ** 2


def arm_swings(arm, column, body, thetas, limits):
    step = math.radians(limits["swing_step_deg"])
    window = math.radians(limits["swing_window_deg"])
    out = {}
    for direction in (1, -1):
        prev = 0.0
        for theta in sorted((t for t in thetas if direction * t >= 0), key=abs):
            if theta == 0:
                out[theta] = prev = 0.0
                continue
            best = None
            for swing in prev + np.arange(-window, window + step / 2, step):
                cost = swing_cost(arm_pose(arm, column, theta, float(swing), limits), body, limits)
                cost += limits["swing_weight"] * math.degrees(swing - prev) ** 2
                if best is None or cost < best[0]:
                    best = (cost, float(swing))
            out[theta] = prev = best[1]
    return out


def arm_rows(arm, column, body, basis, span, lock_deg, step_deg, limits):
    count = int(math.ceil(lock_deg / step_deg))
    thetas = [float(t) for t in np.arange(-count, count + 1) * step_deg]
    swings = arm_swings(arm, column, body, thetas, limits)
    rows, prev = [], None
    for theta in thetas:
        p = arm_pose(arm, column, theta, swings[theta], limits)
        qs = [quat_from_matrix(local_rotation(basis, r)) for r in (p.upper, p.fore)]
        # q and -q are the same turn: keep the sign of the row before, so that the rows interpolate.
        if prev is not None:
            qs = [q if q @ q0 >= 0 else -q for q, q0 in zip(qs, prev, strict=True)]
        prev = qs
        rows.append([theta, *qs[0], *prop_translation(basis, p.upper_move, span),
                     *qs[1], *prop_translation(basis, p.fore_move, span)])
    return rows


def interpolate(rows, theta):
    first, step = rows[0][0], rows[1][0] - rows[0][0]
    t = (theta - first) / step
    i = int(max(0, min(len(rows) - 2, math.floor(t))))
    a = max(0.0, min(1.0, t - i))
    return [u + a * (v - u) for u, v in zip(rows[i], rows[i + 1], strict=True)]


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
