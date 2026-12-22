"""Decode Orion's logged steering column angle (`dynamics.steer_col_angle`).

The logged value is garbled in two ways, and the README explains both:

1. The VCU computes a firmware angle from a single-turn sensor and wraps it
   once per sensor turn (`wrap_above`).
2. The VCU writes that angle to a signed 16-bit CAN field with 0.004 deg per
   count and no clamp, so it wraps again at +/-131.072 deg.

When the sensor is outside 0.5-4.5 V, the firmware clamps the sensor fraction
to 0 and logs a fixed code (`CLAMP_LOGGED`). Every other logged value maps to
two or three possible angles. `unwrap` picks one per sample by continuity.
"""

from dataclasses import dataclass

import numpy as np

# VCU steering parameters (boards/VCU/App/config/params.hpp, SteeringParams).
# Orion's firmware used the same values. The +72.53 deg wrap edge that they
# give is within 0.05 deg of the edge in the logged data.
WRAP_ABOVE = 0.8
PCT_ZERO = 0.02
PCT_SPAN = 0.62
RANGE_DEG = 230.0
OFFSET_DEG = 7.0

LSB_DEG = 0.004                      # STEERING_COLUMN.steering_column_angle
SPAN16_DEG = 65536 * LSB_DEG         # 262.144 deg between int16 wraps
SENSOR_TURN_DEG = RANGE_DEG / PCT_SPAN   # firmware deg per sensor turn, 370.968


def firmware_angle(pct):
    """Firmware angle (deg) for a sensor fraction after the VCU's wrap."""
    return ((np.asarray(pct, float) - PCT_ZERO) / PCT_SPAN - 0.5) * RANGE_DEG + OFFSET_DEG


ANGLE_LO = float(firmware_angle(WRAP_ABOVE - 1.0))   # -189.613 deg
ANGLE_HI = float(firmware_angle(WRAP_ABOVE))         # +181.355 deg


def log_value(angle_deg):
    """The value the logger stores for a firmware angle.

    The cast to int16 truncates toward zero and wraps without a clamp.
    """
    counts = np.trunc(np.asarray(angle_deg, float) / LSB_DEG).astype(np.int64)
    counts = (counts + 32768) % 65536 - 32768
    return counts * LSB_DEG


CLAMP_LOGGED = float(log_value(firmware_angle(0.0)))   # -115.416 deg


def logged_from_theta(theta_deg):
    """Forward model: continuous angle `theta` (firmware deg) to the logged value.

    `theta` is the firmware angle without the sensor-turn wrap, so it moves
    continuously with the steering column.
    """
    a = (np.asarray(theta_deg, float) - ANGLE_LO) % SENSOR_TURN_DEG + ANGLE_LO
    return log_value(a)


def is_clamp(logged):
    return np.abs(np.asarray(logged, float) - CLAMP_LOGGED) < LSB_DEG / 2


def candidates(logged, lo, hi):
    """All continuous angles in [lo, hi) that log as `logged`."""
    out = []
    for k in (-1, 0, 1):
        a = logged + k * SPAN16_DEG
        if a < ANGLE_LO - LSB_DEG or a >= ANGLE_HI + LSB_DEG:
            continue
        for m in range(-2, 3):
            th = a + m * SENSOR_TURN_DEG
            if lo <= th < hi:
                out.append(th)
    return np.array(sorted(out))


# Orion on 12/08/2026: full lock sits at about theta 119 and 371 deg. One
# sensor turn above WINDOW_LO_DEG holds the whole lock-to-lock range.
WINDOW_LO_DEG = 70.0


@dataclass
class Unwrapped:
    theta: np.ndarray    # continuous firmware angle (deg); NaN if not on the path
    margin: np.ndarray   # extra path cost to choose another candidate; small = unsure
    status: np.ndarray   # "ok", "clamp", "glitch" or "missing"


def unwrap(t_s, logged, window_lo=WINDOW_LO_DEG, sigma_deg=12.0, skip_cost=8.0,
           max_skip=6, gap_s=1.0, sigma_gap_deg=90.0):
    """Pick one candidate angle per sample by continuity.

    The path costs d^2 / (2 s^2) per step, with s = sigma_deg * sqrt(dt / 50 ms).
    A sample may be left out as a glitch for `skip_cost`. Over a gap longer than
    `gap_s` the step uses `sigma_gap_deg` per sqrt(s), because the column may
    move freely there. Candidates come from one sensor turn above `window_lo`.
    """
    t_s = np.asarray(t_s, float)
    logged = np.asarray(logged, float)
    n_all = len(logged)
    valid = np.isfinite(logged) & ~is_clamp(logged)
    idx = np.flatnonzero(valid)
    hi = window_lo + SENSOR_TURN_DEG
    cand = [candidates(logged[i], window_lo, hi) for i in idx]
    n = len(idx)
    status = np.where(np.isfinite(logged), "clamp", "missing").astype(object)
    theta = np.full(n_all, np.nan)
    margin = np.full(n_all, np.nan)
    if n == 0:
        return Unwrapped(theta, margin, status.astype(str))

    def step(qa, qb):
        dt = t_s[idx[qb]] - t_s[idx[qa]]
        if dt > gap_s:
            s = sigma_gap_deg * np.sqrt(dt)
        else:
            s = sigma_deg * np.sqrt(max(dt / 0.05, 1.0))
        d = cand[qb][None, :] - cand[qa][:, None]
        return d * d / (2 * s * s) + skip_cost * (qb - qa - 1)

    inf = np.inf
    alpha = [np.full(len(c), inf) for c in cand]
    back = [np.full((len(c), 2), -1) for c in cand]
    for q in range(min(max_skip, n)):
        alpha[q] = np.minimum(alpha[q], skip_cost * q)
    for qb in range(1, n):
        for qa in range(max(0, qb - max_skip), qb):
            if not len(cand[qa]) or not len(cand[qb]):
                continue
            tot = alpha[qa][:, None] + step(qa, qb)
            k = np.argmin(tot, axis=0)
            v = tot[k, np.arange(len(cand[qb]))]
            better = v < alpha[qb]
            alpha[qb][better] = v[better]
            back[qb][better, 0] = qa
            back[qb][better, 1] = k[better]
    beta = [np.full(len(c), inf) for c in cand]
    for q in range(max(0, n - max_skip), n):
        beta[q] = np.minimum(beta[q], skip_cost * (n - 1 - q))
    for qa in range(n - 2, -1, -1):
        for qb in range(qa + 1, min(n, qa + max_skip + 1)):
            if not len(cand[qa]) or not len(cand[qb]):
                continue
            beta[qa] = np.minimum(beta[qa], (step(qa, qb) + beta[qb][None, :]).min(axis=1))
    best, q, k = inf, -1, -1
    for qq in range(max(0, n - max_skip), n):
        if len(cand[qq]):
            kk = int(np.argmin(alpha[qq]))
            v = alpha[qq][kk] + skip_cost * (n - 1 - qq)
            if v < best:
                best, q, k = v, qq, kk
    status[idx] = "glitch"
    while q >= 0:
        i = idx[q]
        theta[i] = cand[q][k]
        tot = alpha[q] + beta[q]
        others = np.delete(tot, k)
        margin[i] = others.min() - tot[k] if len(others) else np.inf
        status[i] = "ok"
        q, k = back[q][k]
    return Unwrapped(theta, margin, status.astype(str))


def column_angle(theta, theta0):
    """Zeroed column angle (deg, + = left), if one sensor turn is one column turn."""
    return (np.asarray(theta, float) - theta0) * 360.0 / SENSOR_TURN_DEG


# Orion's zero, fitted against a gyro yaw rate on 12/08/2026 (drive day 93).
# Valid while nobody moves the sensor on the column.
ORION_THETA0_DEG = 246.2
ORION_LOCK_DEG = (119.0, 371.0)       # theta at full lock, seen on 12/08/2026
ORION_WHEELBASE_M = 1.5494            # vehicle/vehicle.yml


@dataclass
class Fit:
    theta0: float          # theta when driving straight (firmware deg)
    ratio: float           # column deg per road-wheel deg
    understeer_deg_per_g: float
    lag_s: float           # yaw rate lags the steering by this much
    n: int                 # samples the fit kept after the trim
    # The two residual statistics cover all n_in_range samples, so that the
    # samples the trim dropped count against the fit.
    median_abs_residual_deg: float   # column deg
    within_20_deg: float   # fraction of residuals within +/-20 column deg
    n_in_range: int        # samples that qualified before the trim


def fit_reference(t_s, theta, yaw_rate_rad_s, speed_mps, wheelbase_m=ORION_WHEELBASE_M,
                  min_speed_mps=6.0, lock=ORION_LOCK_DEG, lags_s=None, use=None, trim_deg=40.0):
    """Fit zero, steering ratio and understeer against a yaw-rate reference.

    Model: theta = theta0 + b1 * atan(L r / v) + b2 * v r, with r taken
    `lag_s` later than theta. Samples below `min_speed_mps`, within 15 deg of
    lock, outside `use`, or with a residual over `trim_deg` are left out.
    Leave slides out with `use`: the model assumes the tyres grip.
    """
    t_s = np.asarray(t_s, float)
    theta = np.asarray(theta, float)
    r = np.asarray(yaw_rate_rad_s, float)
    v = np.asarray(speed_mps, float)
    if lags_s is None:
        lags_s = np.arange(0.0, 0.301, 0.025)
    base = (np.isfinite(theta) & np.isfinite(v) & (v > min_speed_mps)
            & (theta > lock[0] + 15) & (theta < lock[1] - 15))
    if use is not None:
        base &= np.asarray(use, bool)
    best = None
    for lag in lags_s:
        rl = np.interp(t_s + lag, t_s, r)
        x1 = np.degrees(np.arctan(wheelbase_m * rl / np.maximum(v, 0.5)))
        x2 = v * rl
        m = base & np.isfinite(rl)
        if m.sum() < 10:
            continue
        x = np.c_[np.ones(m.sum()), x1[m], x2[m]]
        y = theta[m]
        w = np.ones(len(y), bool)
        for _ in range(20):
            # Without spread in speed and yaw rate, lstsq returns an arbitrary
            # minimum-norm zero. Trimming can also leave too few samples.
            if w.sum() < 10 or np.linalg.matrix_rank(x[w]) < x.shape[1]:
                break
            b = np.linalg.lstsq(x[w], y[w], rcond=None)[0]
            res = y - x @ b
            w = np.abs(res) < trim_deg
        if w.sum() < 10 or np.linalg.matrix_rank(x[w]) < x.shape[1]:
            continue
        rms = float(np.sqrt(np.mean(res[w] ** 2)))
        if np.isfinite(rms) and (best is None or rms < best[0]):
            best = (rms, float(lag), b, res, int(w.sum()))
    if best is None:
        raise ValueError("no lag gives a fit: it needs 10 or more samples within the trim, "
                         "with enough spread in speed and yaw rate to fit the zero, ratio and understeer")
    _, lag, b, res, n_kept = best
    res_col = res * 360.0 / SENSOR_TURN_DEG
    scale = 360.0 / SENSOR_TURN_DEG
    return Fit(theta0=float(b[0]), ratio=float(b[1] * scale),
               understeer_deg_per_g=float(b[2] / b[1] * 9.81), lag_s=lag, n=n_kept,
               median_abs_residual_deg=float(np.median(np.abs(res_col))),
               within_20_deg=float(np.mean(np.abs(res_col) < 20)), n_in_range=len(res))
