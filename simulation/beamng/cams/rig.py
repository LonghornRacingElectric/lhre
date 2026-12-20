import math
import time

import numpy as np

from beamng.cams.geometry import rot_z, unit
from beamng.drive.backend import STEPS_PER_SECOND
from beamng.humandriver import showcase, take

STEPS_PER_S = STEPS_PER_SECOND
POSE = ("local v = be:getPlayerVehicle(0) local p, d, u, w = v:getPosition(), v:getDirectionVector(), "
        "v:getDirectionVectorUp(), v:getVelocity() return string.format("
        "'%.5f,%.5f,%.5f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.5f,%.5f,%.5f', "
        "p.x, p.y, p.z, d.x, d.y, d.z, u.x, u.y, u.z, w.x, w.y, w.z)")
# jbeam frame of lhr_orion: +x left, +y back, +z up. The game reports the ref node as the car position.
REF_NODE = np.array([0.0, 0.92, 0.15])
POSE_LEAD_S = 0.0


class Log:
    def __init__(self, path):
        d = np.genfromtxt(path, delimiter=",", names=True)
        self.t, self.x, self.y = d["t_s"], d["x_m"], d["y_m"]
        self.speed, self.ay, self.r, self.beta = d["speed_mps"], d["ay_mps2"], d["yaw_rate_radps"], d["beta_deg"]
        self.ax = np.gradient(self.speed, self.t)
        self.h = np.unwrap(d["heading_rad"])
        self.vx, self.vy = np.gradient(self.x, self.t), np.gradient(self.y, self.t)

    def at(self, name, t):
        return float(np.interp(t, self.t, getattr(self, name)))

    def xy(self, t):
        return np.array([np.interp(t, self.t, self.x), np.interp(t, self.t, self.y)])


class State:
    def __init__(self, t, q, log, lead=POSE_LEAD_S):
        self.t, self.log = t + lead, log
        self.v = np.array(q[9:12])
        self.p = np.array(q[:3]) + lead * self.v
        r = (log.at("r", t) if log is not None else 0.0) * lead
        self.f = rot_z(unit(q[3:6]), r)
        u = rot_z(np.array(q[6:9]), r)
        self.u = unit(u - (u @ self.f) * self.f)
        self.l = np.cross(self.u, self.f)
        self.speed = float(np.linalg.norm(self.v[:2]))

    def mount(self, xyz):
        d = np.asarray(xyz, float) - REF_NODE
        return self.p + d[0] * self.l - d[1] * self.f + d[2] * self.u

    def mount_dir(self, xyz):
        d = np.asarray(xyz, float)
        return unit(d[0] * self.l - d[1] * self.f + d[2] * self.u)

    def yaw(self):
        return math.atan2(self.f[1], self.f[0])

    def pitch(self):
        return math.asin(max(-1.0, min(1.0, self.f[2])))

    def roll_cw(self):
        return math.asin(max(-1.0, min(1.0, self.l[2])))


def setup_take(backend, tag, gains_file=showcase.GAINS_FILE, settle_s=2.5):
    gains = take.load_gains(gains_file, None, settle_s)
    return take.setup(backend, take.TakeOptions(settle_s=settle_s, gains=gains), tag)


def poll(backend):
    return [float(x) for x in backend._ge(POSE).split(",")]


def poll_settled(backend, stats, wait_s=0.02, tries=10, sleep=time.sleep):
    # Right after a step the game can report the pose of the step before the one it renders.
    sleep(wait_s)
    q = poll(backend)
    for _ in range(tries):
        sleep(wait_s)
        q2 = poll(backend)
        if q2 == q:
            break
        stats["changed"] = stats.get("changed", 0) + 1
        q = q2
    stats["polls"] = stats.get("polls", 0) + 1
    return q
