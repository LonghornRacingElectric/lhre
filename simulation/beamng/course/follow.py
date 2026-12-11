"""Our own path follower for a course line, the `--driver pp` option of python -m beamng.course. Pure pursuit gives
the curvature that steers the rear axle at a point on the line ahead of it. A curvature loop turns that into the
steering input: a feedforward from the curvature, and PI feedback on the curvature that the car drives, from its yaw
rate. The feedback covers the car's understeer, which a kinematic model does not have. A speed loop with
feedforward from the speed profile and PI feedback sets the throttle or the brake. The follower drives the car's inputs from Python through BeamNGpy, one
control step per graphics step, so it needs the stepped BeamNG.tech backend.

Everything here works on plain numbers, so the tests drive it with a kinematic car and need no game. control_code()
is the only game part: it sends the inputs and reads the car's pose in one game engine Lua call."""
import math
from dataclasses import dataclass, field

import numpy as np

from beamng.course.geometry import car_geometry
from beamng.drive.mcp import lua_string

# BeamNG steers right for a positive steering input. The follower works with angles that turn left for positive.
STEER_SIGN = -1.0
# Lookahead of pure pursuit in m: LOOKAHEAD_S of travel at the present speed, within these limits.
LOOKAHEAD_S = 0.25
LOOKAHEAD_MIN_M = 2.5
LOOKAHEAD_MAX_M = 8.0
# The follower asks for no more lateral acceleration than this, in m/s^2, so it does not steer a fast car into a
# spin. The car held 16 m/s^2 to 19 m/s^2 in steady state (README, "AI line following").
LATERAL_MAX = 18.0
# Feedforward: extra road-wheel angle in rad for each m/s^2 of lateral acceleration. On BeamNG.tech the car needed
# about 0.01 rad more for each m/s^2 than a kinematic car, at 14 m/s to 22 m/s.
UNDERSTEER = 0.01
# The curvature loop: steering input for each 1/m of curvature error, and for each 1/m s of it. The yaw rate gets a
# first-order filter. Below CURVATURE_FROM_MPS the yaw rate says little, and only the feedforward steers. On
# BeamNG.tech an integral gain of 10 lost the line, and a 0.03 s filter on the steering output did too.
CURVATURE_KP = 0.6
CURVATURE_KI = 5.0
CURVATURE_FILTER_S = 0.06
CURVATURE_FROM_MPS = 3.0
# A speed above this in the first pose after a teleport is not real.
SPEED_MAX = 80.0
# The speed loop takes the profile's speed this far ahead in time, to cover the delay of the throttle and the brakes.
SPEED_PREVIEW_S = 0.3
# Measured on BeamNG.tech, base config of lhre 0946254c, on ASPHALT (README, "AI line following"): full throttle
# gives about 12 m/s^2 up to 15 m/s, and the brake pedal gives about 27.7 m/s^2 for each unit up to 0.7. From 0.85
# the wheels lock and the braking falls, so the follower never asks for more than BRAKE_MAX.
ACCEL_PER_THROTTLE = 12.0
DECEL_PER_BRAKE = 27.7
BRAKE_MAX = 0.7
SPEED_KP = 1.5
SPEED_KI = 0.5
SPEED_I_LIMIT = 3.0
# In arcade mode the game reverses the car when it brakes at a standstill, so the follower does not brake below this.
NO_BRAKE_BELOW_MPS = 1.0
# The speed loop coasts between this deceleration in m/s^2 and zero, so it does not hop between throttle and brake.
COAST_DECEL = 1.5
# The span in m over which the path takes the profile's acceleration.
ACCEL_SPAN_M = 4.0
# How far along the line the follower looks for the car's place, around the last one, in m.
SEARCH_BACK_M = 5.0
SEARCH_AHEAD_M = 25.0


class Path:
    """A closed line in level coordinates with a speed at each point. s is the distance along it from point 0."""

    def __init__(self, points):
        pts = np.asarray(points, dtype=float)
        self.xy = pts[:, :2]
        self.speed = pts[:, 2]
        seg = np.hypot(*(np.roll(self.xy, -1, axis=0) - self.xy).T)
        self.s = np.concatenate([[0.0], np.cumsum(seg)[:-1]])
        self.length = float(seg.sum())
        self.seg = seg
        # The profile's acceleration at each point, from v^2 = v0^2 + 2 a ds across ACCEL_SPAN_M. A short span picks
        # up the steps of a profile made on 1 m points, and the speed loop then hops between throttle and brake.
        k = max(1, int(round(ACCEL_SPAN_M / 2 / max(float(np.median(seg)), 1e-3))))
        ahead, back = np.roll(self.speed, -k), np.roll(self.speed, k)
        span = np.array([seg[(np.arange(i - k, i + k)) % len(seg)].sum() for i in range(len(seg))])
        self.accel = (ahead ** 2 - back ** 2) / np.maximum(2 * span, 1e-9)

    def wrap(self, s):
        return s % self.length

    def _segment(self, s):
        s = self.wrap(s)
        i = int(np.searchsorted(self.s, s, side="right") - 1)
        return i, (s - self.s[i]) / max(self.seg[i], 1e-9)

    def point_at(self, s):
        i, f = self._segment(s)
        a, b = self.xy[i], self.xy[(i + 1) % len(self.xy)]
        return a + f * (b - a)

    def speed_at(self, s):
        i, f = self._segment(s)
        return float(self.speed[i] + f * (self.speed[(i + 1) % len(self.speed)] - self.speed[i]))

    def accel_at(self, s):
        return float(self.accel[self._segment(s)[0]])

    def locate(self, x, y, hint=None):
        """The distance along the line of the point nearest to (x, y), and the signed distance to it in m (left of
        the line is positive). With hint, the search covers only the line near that distance."""
        n = len(self.xy)
        if hint is None:
            idx = np.arange(n)
        else:
            i0, _ = self._segment(hint - SEARCH_BACK_M)
            count = int((SEARCH_BACK_M + SEARCH_AHEAD_M) / max(float(np.median(self.seg)), 1e-3)) + 2
            idx = (i0 + np.arange(min(count, n))) % n
        a = self.xy[idx]
        d = self.xy[(idx + 1) % n] - a
        length2 = np.maximum((d ** 2).sum(axis=1), 1e-12)
        f = np.clip(((np.array([x, y]) - a) * d).sum(axis=1) / length2, 0.0, 1.0)
        foot = a + f[:, None] * d
        dist = np.hypot(foot[:, 0] - x, foot[:, 1] - y)
        k = int(np.argmin(dist))
        i = int(idx[k])
        side = d[k, 0] * (y - a[k, 1]) - d[k, 1] * (x - a[k, 0])
        return float(self.wrap(self.s[i] + f[k] * self.seg[i])), float(math.copysign(dist[k], side))

    def errors(self, xy):
        """Unsigned distance in m from each point to the line, with no hint."""
        return np.array([abs(self.locate(x, y)[1]) for x, y in xy])


def lookahead(v):
    return min(LOOKAHEAD_MAX_M, max(LOOKAHEAD_MIN_M, LOOKAHEAD_S * v))


def pursuit_curvature(rear_x, rear_y, yaw, target):
    """The curvature in 1/m (left is positive) of the circle from the rear axle, along its heading, to the target."""
    dx, dy = target[0] - rear_x, target[1] - rear_y
    return 2.0 * math.sin(math.atan2(dy, dx) - yaw) / max(math.hypot(dx, dy), 1e-6)


def pure_pursuit(rear_x, rear_y, yaw, target, wheelbase):
    """The mean road-wheel angle in rad (left is positive) that puts the rear axle on a circle through the target."""
    return math.atan(wheelbase * pursuit_curvature(rear_x, rear_y, yaw, target))


def wheel_angle(curvature, v, geometry):
    """The feedforward road-wheel angle in rad for a path curvature at speed v: the kinematic angle and the
    understeer term."""
    return math.atan(geometry.wheelbase * curvature) + UNDERSTEER * v * v * curvature


def steer_input(angle, steer_max_rad):
    """The game's steering input for a road-wheel angle: full lock is 1, and positive steers right."""
    return max(-1.0, min(1.0, STEER_SIGN * angle / steer_max_rad))


@dataclass
class SpeedLoop:
    """Feedforward from the profile's acceleration and PI feedback on the speed error, in m/s^2, made into a
    throttle or a brake pedal."""
    kp: float = SPEED_KP
    ki: float = SPEED_KI
    integral: float = 0.0

    def step(self, target, accel_ff, v, dt):
        error = target - v
        self.integral = max(-SPEED_I_LIMIT, min(SPEED_I_LIMIT, self.integral + self.ki * error * dt))
        want = accel_ff + self.kp * error + self.integral
        if want >= 0.0:
            return min(1.0, want / ACCEL_PER_THROTTLE), 0.0
        if want > -COAST_DECEL or v < NO_BRAKE_BELOW_MPS:
            return 0.0, 0.0
        return 0.0, min(BRAKE_MAX, -want / DECEL_PER_BRAKE)


@dataclass
class Follower:
    """Pure pursuit and the speed loop on one path. step() takes the car's ref node position, heading and speed and
    gives the inputs. speed_scale multiplies the profile."""
    path: Path
    speed_scale: float = 1.0
    geometry: object = None
    speed: SpeedLoop = field(default_factory=SpeedLoop)
    s: float = None
    yaw_rate: float = 0.0
    steer_i: float = 0.0
    last_yaw: float = None

    def __post_init__(self):
        self.geometry = self.geometry or car_geometry()

    def steer(self, curvature, yaw, v, dt):
        """The steering input (positive right) for the wanted curvature (positive left)."""
        g = self.geometry
        limit = min(math.tan(g.steer_max_rad) / g.wheelbase, LATERAL_MAX / max(v, 1.0) ** 2)
        k = max(-limit, min(limit, curvature))
        if self.last_yaw is not None:
            rate = math.remainder(yaw - self.last_yaw, 2 * math.pi) / dt
            self.yaw_rate += min(dt / CURVATURE_FILTER_S, 1.0) * (rate - self.yaw_rate)
        self.last_yaw = yaw
        u = wheel_angle(k, v, g) / g.steer_max_rad
        if v < CURVATURE_FROM_MPS:
            self.steer_i = 0.0
            return max(-1.0, min(1.0, STEER_SIGN * u))
        error = k - self.yaw_rate / v
        out = u + CURVATURE_KP * error + self.steer_i
        if abs(out) < 1.0 or out * error < 0:
            self.steer_i = max(-1.0, min(1.0, self.steer_i + CURVATURE_KI * error * dt))
        return max(-1.0, min(1.0, STEER_SIGN * (u + CURVATURE_KP * error + self.steer_i)))

    def step(self, x, y, yaw, v, dt):
        g = self.geometry
        v = v if v < SPEED_MAX else 0.0
        rear_x, rear_y = x - g.ref_ahead * math.cos(yaw), y - g.ref_ahead * math.sin(yaw)
        self.s, offset = self.path.locate(rear_x, rear_y, self.s)
        target = self.path.point_at(self.s + lookahead(v))
        curvature = pursuit_curvature(rear_x, rear_y, yaw, target)
        steering = self.steer(curvature, yaw, v, dt)
        ahead = self.s + v * SPEED_PREVIEW_S
        # When the car needs more curvature than LATERAL_MAX allows at its speed, for example off the line at the
        # limit, the speed target drops to the speed that allows it.
        target_v = min(self.speed_scale * self.path.speed_at(ahead),
                       math.sqrt(LATERAL_MAX / max(abs(curvature), 1e-6)))
        throttle, brake = self.speed.step(target_v, self.speed_scale ** 2 * self.path.accel_at(ahead), v, dt)
        return {"throttle": throttle, "brake": brake, "steering": steering, "s": self.s, "offset": offset}


def control_code(throttle, brake, steering):
    """Game engine Lua that sends the inputs to the player vehicle and returns its pose as 'x|y|vx|vy|dx|dy'."""
    inputs = (f"input.event('throttle', {throttle:.4f}, FILTER_DIRECT) "
              f"input.event('brake', {brake:.4f}, FILTER_DIRECT) "
              f"input.event('steering', {steering:.4f}, FILTER_DIRECT)")
    return ("local v = be:getPlayerVehicle(0) if not v then return 'no vehicle' end "
            f"v:queueLuaCommand({lua_string(inputs)}) "
            "local p = v:getPosition() local u = v:getVelocity() local d = v:getDirectionVector() "
            "return string.format('%.4f|%.4f|%.4f|%.4f|%.5f|%.5f', p.x, p.y, u.x, u.y, d.x, d.y)")


def pose_code():
    """Game engine Lua that returns the player vehicle's pose as control_code() does, with no inputs."""
    return ("local v = be:getPlayerVehicle(0) if not v then return 'no vehicle' end "
            "local p = v:getPosition() local u = v:getVelocity() local d = v:getDirectionVector() "
            "return string.format('%.4f|%.4f|%.4f|%.4f|%.5f|%.5f', p.x, p.y, u.x, u.y, d.x, d.y)")


def start_code():
    """Vehicle Lua that readies the car for direct inputs, as a maneuver run does: arcade gearbox, no parking brake,
    and the RTD sequence skipped."""
    return ("if controller.mainController and controller.mainController.setGearboxMode then "
            "controller.mainController.setGearboxMode('arcade') end input.event('parkingbrake', 0, FILTER_DIRECT) "
            "local r = controller.getController('lhr_orion_rtd') if r and r.skip then r.skip() end")


def parse_pose(text):
    """x, y, heading in rad and speed in m/s from control_code's answer."""
    x, y, vx, vy, dx, dy = (float(t) for t in text.split("|"))
    return x, y, math.atan2(dy, dx), math.hypot(vx, vy)
