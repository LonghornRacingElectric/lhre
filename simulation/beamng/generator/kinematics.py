import math

import numpy as np

STEP = 1e-4
UPRIGHT_KEYS = ("uo", "lo", "to", "wc")


def unit(v):
    return v / np.linalg.norm(v)


def rot(axis, angle):
    k = unit(np.asarray(axis, float))
    kx = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(angle) * kx + (1 - math.cos(angle)) * kx @ kx


def align(a, b):
    a, b = unit(a), unit(b)
    axis = np.cross(a, b)
    s = np.linalg.norm(axis)
    if s < 1e-15:
        return np.eye(3)
    return rot(axis, math.atan2(s, float(a @ b)))


def newton(f, x0=0.0, tol=1e-13, h=1e-7):
    x = x0
    for _ in range(60):
        fx = f(x)
        if abs(fx) < tol:
            return x
        d = (f(x + h) - f(x - h)) / (2 * h)
        if d == 0:
            break
        x -= fx / d
    if abs(f(x)) > 1e-9:
        raise ValueError("Kinematic solve did not converge. Check the hardpoints.")
    return x


def dihedral(p1, p2, p3, p4):
    axis = unit(p3 - p2)
    a = p1 - p2
    b = p4 - p3
    a -= axis * (a @ axis)
    b -= axis * (b @ axis)
    return math.atan2(float(np.cross(a, b) @ axis), float(a @ b))


class Corner:
    """Double wishbone with a bellcrank and stabar, left side, vehicle.yml frame."""

    def __init__(self, axle):
        p = axle.points
        self.p = p
        self.rod_to = axle.rod_to
        self.axis_l = unit(p["lai"] - p["lfi"])
        self.axis_u = unit(p["uai"] - p["ufi"])
        self.len_ul = np.linalg.norm(p["uo"] - p["lo"])
        self.len_tie = np.linalg.norm(p["to"] - p["tri"])
        self.rod_mount_arm = "lower" if axle.rod_to == "lower" else "upper"
        self.len_rod = np.linalg.norm(p["bc_rod"] - p["rod_mount"])
        self.len_drop = np.linalg.norm(p["bc_stabar"] - p["arb_arm"])
        self.bc_axis = unit(p["bc_axis"])

    def _upper_angle(self, lo):
        p = self.p

        def gap(t):
            uo = p["ufi"] + rot(self.axis_u, t) @ (p["uo"] - p["ufi"])
            return np.linalg.norm(uo - lo) - self.len_ul
        return newton(gap)

    def pose_at_angle(self, th_l, tie_delta=0.0):
        p = self.p
        lo = p["lfi"] + rot(self.axis_l, th_l) @ (p["lo"] - p["lfi"])
        th_u = self._upper_angle(lo)
        uo = p["ufi"] + rot(self.axis_u, th_u) @ (p["uo"] - p["ufi"])
        k = unit(uo - lo)
        base = align(p["uo"] - p["lo"], k)

        def frame(g):
            return rot(k, g) @ base

        def tie_gap(g):
            to = lo + frame(g) @ (p["to"] - p["lo"])
            return np.linalg.norm(to - p["tri"]) - (self.len_tie + tie_delta)
        r = frame(newton(tie_gap))
        pts = {key: lo + r @ (p[key] - p["lo"]) for key in UPRIGHT_KEYS}
        arm = (p["lfi"], self.axis_l, th_l) if self.rod_mount_arm == "lower" else (p["ufi"], self.axis_u, th_u)
        pts["rod_mount"] = arm[0] + rot(arm[1], arm[2]) @ (p["rod_mount"] - arm[0])
        return {"th_l": th_l, "th_u": th_u, "r": r, **pts}

    def pose(self, dz, tie_delta=0.0):
        z0 = self.p["wc"][2]
        th = newton(lambda t: self.pose_at_angle(t, tie_delta)["wc"][2] - z0 - dz)
        return self.pose_at_angle(th, tie_delta)

    def rocker(self, pose):
        p = self.p

        def turn(key, phi):
            return p["bc_pivot"] + rot(self.bc_axis, phi) @ (p[key] - p["bc_pivot"])
        phi = newton(lambda f: np.linalg.norm(turn("bc_rod", f) - pose["rod_mount"]) - self.len_rod)
        shock = np.linalg.norm(turn("bc_shock", phi) - p["shock_mount"])
        stab = turn("bc_stabar", phi)
        yaxis = np.array([0.0, 1.0, 0.0])

        def arm(psi):
            return p["arb_bar"] + rot(yaxis, psi) @ (p["arb_arm"] - p["arb_bar"])
        psi = newton(lambda s: np.linalg.norm(arm(s) - stab) - self.len_drop)
        return {"phi": phi, "shock_length": shock, "bar_angle": psi}

    def derivative(self, fn, step=STEP):
        return (fn(self.pose(step)) - fn(self.pose(-step))) / (2 * step)

    def shock_motion_ratio(self):
        return self.derivative(lambda q: self.rocker(q)["shock_length"])

    def bar_gain(self):
        return self.derivative(lambda q: self.rocker(q)["bar_angle"])

    def length_ratio(self, key, fixed):
        return self.derivative(lambda q: np.linalg.norm(q[key] - fixed))

    def steer_angle(self, tie_delta):
        fwd = self.pose(0.0, tie_delta)["r"] @ np.array([1.0, 0.0, 0.0])
        return math.atan2(fwd[1], fwd[0])
