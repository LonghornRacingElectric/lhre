import math

import numpy as np

from beamng.cams.geometry import Z, dir_from, lowpass, rolled_up, shake, smooth_damp, unit, wrap

CLOSE_MODES = ("gopro", "driver", "wheel")


class Cam:
    fov_x = 60.0

    def __init__(self, **kw):
        self.__dict__.update({k: np.asarray(v, float) if isinstance(v, (list, tuple)) else v for k, v in kw.items()})
        self.ready = False

    def update(self, st, dt):
        raise NotImplementedError


class Chase(Cam):
    fov_x = 70.0
    dist, height, ahead, half_s = 6.0, 2.0, 3.0, 0.4
    fov_per_mps = 0.6

    def update(self, st, dt):
        log = st.log
        # The chord of the logged path has no lag, so the camera stays behind the path through a loop.
        ch = np.r_[log.xy(st.t + self.half_s) - log.xy(st.t - self.half_s), 0.0]
        fxy = unit(np.r_[st.f[:2], 0])
        n = float(np.linalg.norm(ch))
        w = min(1.0, n / (2 * self.half_s * 2.0))
        h = unit(w * unit(ch) + (1 - w) * fxy) if n > 1e-6 else fxy
        d = self.dist + 0.1 * st.speed
        if not self.ready:
            self.z, self.d, self.sp, self.ready = st.p[2], d, st.speed, True
        self.z = lowpass(self.z, st.p[2], 0.3, dt)
        self.d = lowpass(self.d, d, 0.5, dt)
        self.sp = lowpass(self.sp, st.speed, 0.6, dt)
        self.fov_now = self.fov_x + self.fov_per_mps * self.sp
        base = np.r_[st.p[:2], self.z]
        pos = base - self.d * h + Z * (self.height + 0.02 * st.speed)
        aim = base + self.ahead * h + Z * 0.45
        return pos, unit(aim - pos), Z


class GoPro(Cam):
    fov_x = 118.0
    lens = (0.018, 0.972, 1.205)  # in front of the GoPro mesh face (y 0.989) on the hoop top (z 1.096)
    tilt_deg, tau_yaw, tau_pitch = -9.0, 0.06, 0.35

    def update(self, st, dt):
        yaw, pitch = st.yaw(), st.pitch()
        if not self.ready:
            self.yw, self.pt, self.ready = yaw, pitch, True
        self.yw = self.yw + (1 - math.exp(-dt / self.tau_yaw)) * wrap(yaw - self.yw)
        self.pt = lowpass(self.pt, pitch, self.tau_pitch, dt)
        d = dir_from(self.yw, self.pt + math.radians(self.tilt_deg))
        return st.mount(self.lens), d, rolled_up(d, 0.0)


class Driver(Cam):
    fov_x = 95.0
    eye = (0.0, 0.695, 0.84)  # in front of the visor: the helmet mesh (y 0.715 to 1.038) hides a true eye point
    look_ahead_s, yaw_gain, yaw_max_deg = 0.7, 0.6, 40.0
    lean_deg_per_mps2, lean_max_deg, nod_deg_per_mps2 = 0.5, 6.0, 0.35

    def update(self, st, dt):
        log = st.log
        ahead = log.xy(st.t + self.look_ahead_s)
        rel = np.r_[ahead - st.p[:2], 0.0]
        bearing = math.atan2(rel @ st.l, rel @ st.f) if np.linalg.norm(rel) > 1.0 else 0.0
        ymax = math.radians(self.yaw_max_deg)
        hy_t = max(-1, min(1, self.yaw_gain * bearing / ymax)) * ymax
        ay, ax = log.at("ay", st.t), log.at("ax", st.t)
        # Positive roll is clockwise as the driver sees it, so a left turn (ay > 0) leans the head left.
        lean_t = -max(-self.lean_max_deg, min(self.lean_max_deg, self.lean_deg_per_mps2 * ay))
        if not self.ready:
            self.hy, self.hyv, self.lean, self.leanv, self.ready = hy_t, 0.0, lean_t, 0.0, True
        self.hy, self.hyv = smooth_damp(self.hy, hy_t, self.hyv, 5.0, dt)
        self.lean, self.leanv = smooth_damp(self.lean, lean_t, self.leanv, 6.0, dt)
        vib = 1.0 + st.speed / 15.0
        bob_p = shake(st.t, 11, 0.35, (1.6, 2.3, 3.7)) + 0.05 * vib * shake(st.t, 13, 1.0, (9.0, 13.0, 17.0))
        bob_r = shake(st.t, 12, 0.25, (1.1, 1.9, 3.1)) + 0.04 * vib * shake(st.t, 14, 1.0, (8.0, 12.0, 15.0))
        yaw = st.yaw() + self.hy
        pitch = st.pitch() + math.radians(-4.0 + bob_p + self.nod_deg_per_mps2 * min(0.0, ax))
        roll = 0.5 * st.roll_cw() + math.radians(self.lean + bob_r)
        d = dir_from(yaw, pitch)
        pos = st.mount(self.eye) - st.l * 0.01 * self.lean
        return pos, d, rolled_up(d, roll)


class Trackside(Cam):
    fov_x = 22.0
    omega = 4.0
    pass_shake = 0.0
    tripod = None
    aim_fixed = None

    def update(self, st, dt):
        g = 1.0 + self.pass_shake * st.speed / max(2.0, float(np.linalg.norm(st.p - self.tripod))) / 0.08
        hi = (5.0, 7.3, 11.0, 13.7)
        if self.aim_fixed is not None:
            d = unit(self.aim_fixed - self.tripod)
            yaw = math.atan2(d[1], d[0]) + math.radians((g - 1) * 0.08 * shake(st.t, 24, 1.0, hi))
            pitch = math.asin(d[2]) + math.radians((g - 1) * 0.08 * shake(st.t, 25, 1.0, hi))
            d = dir_from(yaw, pitch)
            return self.tripod, d, rolled_up(d, 0.0)
        aim_t = st.p + 0.25 * st.v + Z * 0.3
        if not self.ready:
            self.aim, self.aimv, self.ready = aim_t, np.zeros(3), True
        self.aim, self.aimv = smooth_damp(self.aim, aim_t, self.aimv, self.omega, dt)
        d = unit(self.aim - self.tripod)
        yaw = math.atan2(d[1], d[0]) + math.radians(shake(st.t, 21, 0.08) + (g - 1) * 0.08 * shake(st.t, 24, 1.0, hi))
        pitch = math.asin(d[2]) + math.radians(shake(st.t, 22, 0.06) + (g - 1) * 0.08 * shake(st.t, 25, 1.0, hi))
        d = dir_from(yaw, pitch)
        return self.tripod, d, rolled_up(d, math.radians(shake(st.t, 23, 0.05)))


class Track(Cam):
    fov_x = 60.0
    side_m, ahead_m, height, half_s = 4.5, 0.8, 0.6, 0.4
    fov_per_mps = 0.5

    def update(self, st, dt):
        log = st.log
        ch = np.r_[log.xy(st.t + self.half_s) - log.xy(st.t - self.half_s), 0.0]
        fxy = unit(np.r_[st.f[:2], 0])
        h = unit(ch) if np.linalg.norm(ch) > 0.5 else fxy
        n = np.array([-h[1], h[0], 0.0])
        off_t = self.side_m * n + self.ahead_m * h + Z * self.height
        if not self.ready:
            self.off, self.offv, self.z, self.sp, self.ready = off_t, np.zeros(3), st.p[2] - 0.15, st.speed, True
        self.off, self.offv = smooth_damp(self.off, off_t, self.offv, 5.0, dt)
        self.z = lowpass(self.z, st.p[2] - 0.15, 0.3, dt)
        self.sp = lowpass(self.sp, st.speed, 0.6, dt)
        self.fov_now = self.fov_x + self.fov_per_mps * self.sp
        pos = np.r_[st.p[:2], self.z] + self.off
        d = unit(np.r_[st.p[:2], self.z + 0.4] - pos)
        vib = 0.03 + 0.006 * st.speed
        yaw = math.atan2(d[1], d[0]) + math.radians(vib * shake(st.t, 31, 1.0, (6.0, 9.5, 14.0)))
        pitch = math.asin(d[2]) + math.radians(vib * shake(st.t, 32, 1.0, (7.0, 11.0, 15.0)))
        d = dir_from(yaw, pitch)
        return pos, d, rolled_up(d, math.radians(0.5 * vib * shake(st.t, 33, 1.0, (5.0, 8.0))))


class Overhead(Cam):
    fov_x = 60.0
    height = 22.0
    up_world = None

    def update(self, st, dt):
        if not self.ready:
            self.c, self.cv, self.ready = st.p.copy(), np.zeros(3), True
        self.c, self.cv = smooth_damp(self.c, st.p + st.v * (2 / 2.0), self.cv, 2.0, dt)
        pos = self.c + Z * self.height
        d = unit(-Z + 0.01 * self.up_world)
        return pos, d, self.up_world


class Orbit(Cam):
    fov_x = 50.0
    radius, height, rate = 15.0, 9.0, 0.10
    phase0 = None

    def update(self, st, dt):
        if not self.ready:
            self.c, self.cv, self.phi, self.ready = st.p.copy(), np.zeros(3), self.phase0, True
            self.a, self.av = st.p.copy(), np.zeros(3)
        self.phi += self.rate * dt
        self.c, self.cv = smooth_damp(self.c, st.p + st.v * (2 / 1.5), self.cv, 1.5, dt)
        self.a, self.av = smooth_damp(self.a, st.p + st.v * (2 / 5.0), self.av, 5.0, dt)
        pos = self.c + np.array([math.cos(self.phi), math.sin(self.phi), 0]) * self.radius + Z * self.height
        return pos, unit(self.a + Z * 0.3 - pos), Z


class Wheel(Cam):
    fov_x = 80.0
    mount_pt, look_pt = (0.50, 0.60, 0.30), (0.62, -0.05, 0.16)

    def update(self, st, dt):
        pos = st.mount(self.mount_pt)
        d = unit(st.mount(self.look_pt) - pos)
        return pos, d, st.u


class PassBy(Trackside):
    fov_x = 80.0
    omega = 7.0
    pass_shake = 0.06


MODES = {"chase": Chase, "gopro": GoPro, "driver": Driver, "trackside": Trackside, "overhead": Overhead,
         "orbit": Orbit, "wheel": Wheel, "track": Track, "passby": PassBy}
CAM_FIELDS = ("fov_x", "dist", "height", "ahead", "half_s", "lens", "tilt_deg", "tau_yaw", "tau_pitch", "eye",
              "look_ahead_s", "yaw_gain", "yaw_max_deg", "lean_deg_per_mps2", "lean_max_deg", "nod_deg_per_mps2",
              "tripod", "aim_fixed", "omega", "pass_shake", "fov_per_mps", "side_m", "ahead_m", "radius", "rate",
              "phase0", "mount_pt", "look_pt", "up_world")


def near_plane(mode):
    return 0.03 if mode in CLOSE_MODES else 0.1


def cam_params(c):
    out = {}
    for k in CAM_FIELDS:
        if hasattr(c, k):
            v = getattr(c, k)
            out[k] = np.asarray(v).round(4).tolist() if isinstance(v, (np.ndarray, tuple, list)) else v
    return out
