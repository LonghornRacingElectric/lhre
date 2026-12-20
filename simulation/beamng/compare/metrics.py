import math
from dataclasses import dataclass

import numpy as np

# BobSim's steady-state and ramp-steer evaluations convert with g = 9.81 m/s^2.
STANDARD_GRAVITY = 9.81
DEG_PER_G = math.degrees(1.0) * STANDARD_GRAVITY


def _arr(x):
    return np.asarray(x, dtype=float)


def linear_slope(x, y, x_min, x_max):
    x, y = _arr(x), _arr(y)
    mask = np.isfinite(x) & np.isfinite(y) & (np.abs(x) >= x_min) & (np.abs(x) <= x_max)
    if np.count_nonzero(mask) < 2 or np.ptp(x[mask]) == 0:
        return math.nan
    return float(np.polyfit(x[mask], y[mask], 1)[0])


def steer_excess(roadwheel_rad, yaw_rate, speed, wheelbase):
    # Same definition as BobLib PartialElectricVehicle.steerExcess.
    return _arr(roadwheel_rad) - wheelbase * _arr(yaw_rate) / np.maximum(_arr(speed), 0.1)


@dataclass
class SteadyPoints:
    # Commanded speed of each point, so that both simulators group points the same way.
    speed: np.ndarray
    ay: np.ndarray
    handwheel: np.ndarray
    roadwheel: np.ndarray
    yaw_rate: np.ndarray
    sideslip: np.ndarray
    steer_excess: np.ndarray

    def at_speed(self, speed, tol=0.05):
        mask = np.abs(self.speed - speed) <= tol
        return SteadyPoints(*(getattr(self, name)[mask] for name in self.__dataclass_fields__))


def _first_finite(values, default=math.nan):
    values = _arr(values)
    finite = values[np.isfinite(values)]
    return float(finite[0]) if finite.size else default


def roadwheel_rad(table):
    fl, fr = table.get("roadwheel_fl_deg"), table.get("roadwheel_fr_deg")
    if fl is None or fr is None:
        return np.full(len(table["t_s"]), math.nan)
    return np.radians(0.5 * (_arr(fl) + _arr(fr)))


def beamng_points(table, rows, wheelbase=None):
    wheelbase = wheelbase if wheelbase is not None else _first_finite(table.get("wheelbase_m", [math.nan]))
    speed = _arr(table["speed_mps"])[rows]
    yaw = _arr(table["yaw_rate_radps"])[rows]
    road = roadwheel_rad(table)[rows]
    return SteadyPoints(
        speed=speed,
        ay=_arr(table["ay_mps2"])[rows],
        handwheel=np.radians(_arr(table["handwheel_deg"])[rows]),
        roadwheel=road,
        yaw_rate=yaw,
        sideslip=np.arctan2(_arr(table["vy_mps"])[rows], np.maximum(speed, 0.1)),
        steer_excess=steer_excess(road, yaw, speed, wheelbase),
    )


def beamng_steady_points(table, hold_speeds, include_unsettled=False, unsettled_s=1.0):
    t = _arr(table["t_s"])
    hold = _arr(table["hold"])
    settled = _arr(table["settled"])
    points = []
    for h, speed in enumerate(hold_speeds, start=1):
        rows = (hold == h) & (settled >= 0.5)
        if not rows.any() and include_unsettled and (hold == h).any():
            rows = (hold == h) & (t >= t[hold == h].max() - unsettled_s)
        if rows.any():
            p = beamng_points(table, rows)
            points.append([speed] + [float(np.nanmean(getattr(p, name))) for name in SteadyPoints.__dataclass_fields__][1:])
    if not points:
        return SteadyPoints(*(np.array([]) for _ in range(7)))
    return SteadyPoints(*np.array(points, dtype=float).T)


def bobsim_steady_points(runs):
    rows = []
    for case, table in runs:
        last = {name: float(values[-1]) for name, values in table.items() if isinstance(values, np.ndarray) and values.size}
        if last.get("steadyStateConditionsMet", 1.0) < 0.5:
            continue
        vx, vy = last.get("velX", math.nan), last.get("velY", math.nan)
        rows.append((
            math.hypot(vx, vy), last.get("accY", math.nan), last.get("handwheelAngle", math.nan),
            0.5 * (last.get("leftSteerAngle", math.nan) + last.get("rightSteerAngle", math.nan)),
            last.get("yawVel", math.nan), last.get("sideslip", math.nan), last.get("steerExcess", math.nan),
            float(case.get("_testVel", case.get("targetVel", math.nan))),
        ))
    if not rows:
        return SteadyPoints(*(np.array([]) for _ in range(7)))
    cols = np.array(rows, dtype=float).T
    return SteadyPoints(cols[7], cols[1], cols[2], cols[3], cols[4], cols[5], cols[6])


def steady_metrics(points, ay_min=1.0, ay_max=4.0):
    def gradient(values):
        return linear_slope(points.ay, values, ay_min, ay_max) * DEG_PER_G

    return {
        "understeer_gradient_deg_per_g": gradient(points.steer_excess),
        "handwheel_angle_gradient_deg_per_g": gradient(points.handwheel),
        "roadwheel_angle_gradient_deg_per_g": gradient(points.roadwheel),
        "sideslip_gradient_deg_per_g": gradient(points.sideslip),
        "ay_max_mps2": float(np.nanmax(np.abs(points.ay))) if points.ay.size else math.nan,
        "n_points": float(points.ay.size),
    }


def moving_average(y, window):
    y = _arr(y)
    window = int(window)
    if window <= 1 or y.size < window:
        return y
    pad = window // 2
    padded = np.pad(y, (pad, window - 1 - pad), mode="edge")
    return np.convolve(padded, np.ones(window) / window, mode="valid")


def smooth_by_time(t, y, smooth_s):
    t = _arr(t)
    if smooth_s <= 0 or t.size < 3:
        return _arr(y)
    dt = float(np.median(np.diff(t)))
    return moving_average(y, round(smooth_s / dt)) if dt > 0 else _arr(y)


def first_crossing(t, y, threshold):
    t, y = _arr(t), _arr(y)
    hit = y >= threshold if threshold >= 0 else y <= threshold
    idx = np.flatnonzero(hit)
    if idx.size == 0:
        return math.nan
    i = int(idx[0])
    if i == 0 or y[i] == y[i - 1]:
        return float(t[i])
    return float(t[i - 1] + (threshold - y[i - 1]) * (t[i] - t[i - 1]) / (y[i] - y[i - 1]))


def step_response(t, steer, response, step_time, baseline_s=0.5, tail_s=0.5):
    t, steer, response = _arr(t), _arr(steer), _arr(response)
    if not (t >= step_time).any():
        return dict.fromkeys(("steer_ss", "response_ss", "rise_time_s", "peak_response_time_s", "overshoot_pct", "gain_dc"), math.nan)
    pre = (t >= step_time - baseline_s) & (t < step_time)
    steer0 = float(np.mean(steer[pre])) if pre.any() else float(steer[0])
    resp0 = float(np.mean(response[pre])) if pre.any() else float(response[0])
    after = t >= step_time
    ta, s, y = t[after], steer[after] - steer0, response[after] - resp0
    tail = ta >= ta[-1] - tail_s
    steer_ss, resp_ss = float(np.mean(s[tail])), float(np.mean(y[tail]))
    t50 = first_crossing(ta, s, 0.5 * steer_ss)
    t90 = first_crossing(ta, y, 0.9 * resp_ss)
    peak = int(np.argmax(np.abs(y)))
    peak_abs = float(abs(y[peak]))
    overshoot = max(0.0, peak_abs - abs(resp_ss))
    return {
        "steer_ss": steer_ss,
        "response_ss": resp_ss,
        "rise_time_s": t90 - t50,
        "peak_response_time_s": float(ta[peak]) - t50,
        "overshoot_pct": overshoot / abs(resp_ss) * 100.0 if abs(resp_ss) > 1e-8 else math.nan,
        "gain_dc": resp_ss / steer_ss if abs(steer_ss) > 1e-8 else math.nan,
    }


def step_metrics(t, steer_rad, ay, yaw_rate, step_time):
    out = {}
    for prefix, response in (("ay", ay), ("yaw", yaw_rate)):
        m = step_response(t, steer_rad, response, step_time)
        out.update({
            f"{prefix}_rise_time_s": m["rise_time_s"],
            f"{prefix}_peak_response_time_s": m["peak_response_time_s"],
            f"{prefix}_overshoot_pct": m["overshoot_pct"],
            f"{prefix}_gain_dc": m["gain_dc"],
        })
    return out


def time_to_speed(t, speed, target, t0=0.0):
    t, v = _arr(t), _arr(speed)
    mask = t >= t0
    crossing = first_crossing(t[mask], v[mask], target)
    return crossing - t0


def distance(t, speed, t0, t1):
    t, v = _arr(t), _arr(speed)
    if not (np.isfinite(t0) and np.isfinite(t1)) or t1 <= t0:
        return math.nan
    grid = np.concatenate(([t0], t[(t > t0) & (t < t1)], [t1]))
    vg = np.interp(grid, t, v)
    return float(np.sum(0.5 * (vg[1:] + vg[:-1]) * np.diff(grid)))


def accel_metrics(t, speed, target):
    elapsed = time_to_speed(t, speed, target)
    return {"time_0_60_s": elapsed, "distance_0_60_m": distance(t, speed, 0.0, elapsed)}


def sine_fit(t, x, freq):
    """Amplitude and phase in deg of the sine at freq, with an offset, as BobSim's _continuous_metrics fits it."""
    w = 2.0 * np.pi * freq
    t = _arr(t)
    a, b, _ = np.linalg.lstsq(np.vstack([np.sin(w * t), np.cos(w * t), np.ones_like(t)]).T, _arr(x), rcond=None)[0]
    return float(np.hypot(a, b)), float(np.degrees(np.arctan2(b, a)))


def sine_metrics(t, steer, ay, yaw_rate, freq, start_s, skip_cycles=1, use_cycles=2):
    """Gain and phase of ay and yaw rate against the handwheel over use_cycles after skip_cycles.

    Phases are wrapped to [-180, 180) deg. A lag is negative.
    """
    t = _arr(t)
    begin = start_s + skip_cycles / freq
    mask = (t >= begin) & (t <= begin + use_cycles / freq)
    tt = t[mask] - t[mask][0]
    s_amp, s_phase = sine_fit(tt, _arr(steer)[mask], freq)
    out = {}
    for name, x in (("ay", ay), ("yaw", yaw_rate)):
        amp, phase = sine_fit(tt, _arr(x)[mask], freq)
        out[f"{name}_gain"] = amp / s_amp if s_amp > 1e-12 else math.nan
        out[f"{name}_phase_deg"] = (phase - s_phase + 180.0) % 360.0 - 180.0
    return out
