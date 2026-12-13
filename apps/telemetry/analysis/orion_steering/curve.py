"""Orion's steering curve: the mean front road-wheel angle against the handwheel angle, from low-speed driving.

At low speed and low lateral acceleration the tyres barely slip. The car then
turns about a point on the rear axle line, and the mean front road-wheel
angle (the angle of one equivalent front wheel) is atan(L / R). L is the
wheelbase and R the turn radius of the rear axle centre. Two references give R:

- the yaw rate r and the rear axle speed v: R = v / r. The GoPro gyro gives r.
- the GPS antenna's path curvature. It needs no speed, but it is noisy, and
  its smoothing reads short, large steering inputs low.

The handwheel angle is the zeroed column angle from steering.py. See README.md.
"""

import numpy as np

from orion_steering.steering import ORION_WHEELBASE_M

G = 9.81
# The GPS antenna on Orion, from the rear axle centre: 0.35 m forward and 0.1 m left. An estimate from the
# telemetry viewer's GG config (-1.2 m, 0.1 m from the front axle), not a measurement.
ANTENNA_AHEAD_M = ORION_WHEELBASE_M - 1.2
ANTENNA_LEFT_M = 0.1
H_LOCK_DEG = 120.8                 # handwheel angle at the rack stop in vehicle/vehicle.yml

# The curve measured on 12/08/2026 at COTA (README.md): (lash deg, mid ratio, wheel angle at H_LOCK_DEG).
ORION_CURVE = {"both": (4.0, 4.31, 23.7), "left": (4.5, 4.28, 24.1), "right": (3.75, 4.24, 22.9)}


def rear_speed(v_antenna, yaw_rate, ahead_m=ANTENNA_AHEAD_M, left_m=ANTENNA_LEFT_M):
    """Speed of the rear axle centre (m/s) from the antenna speed and the yaw rate (rad/s, + = left).

    The antenna moves at (v - r * left_m, r * ahead_m) in the car frame. Left of the centre line, it is on the
    inside of a left turn, so it moves slower than the axle centre. Without left_m, left turns read about 3 %
    too much wheel angle near lock. Right turns read about 3 % too little.
    """
    v, r = np.asarray(v_antenna, float), np.asarray(yaw_rate, float)
    return left_m * r + np.sqrt(np.maximum(v * v - (ahead_m * r) ** 2, 1e-12))


def wheel_from_yaw(yaw_rate, v_rear, wheelbase_m=ORION_WHEELBASE_M):
    """Mean front road-wheel angle (deg, + = left) with no tyre slip: atan(L r / v)."""
    return np.degrees(np.arctan(wheelbase_m * np.asarray(yaw_rate, float) / np.maximum(np.asarray(v_rear, float), 0.3)))


def wheel_from_curvature(kappa_antenna, wheelbase_m=ORION_WHEELBASE_M, ahead_m=ANTENNA_AHEAD_M, left_m=ANTENNA_LEFT_M):
    """Mean front road-wheel angle (deg, + = left) from the antenna's path curvature (1/m, + = left).

    The turn centre is on the rear axle line, R from the centre line (+ = left). The antenna is at radius
    sqrt((R - left_m)^2 + ahead_m^2) from it.
    """
    k = np.asarray(kappa_antenna, float)
    with np.errstate(divide="ignore", invalid="ignore"):
        ra = 1.0 / k
        along_axle = np.sign(ra) * np.sqrt(np.maximum(ra * ra - ahead_m ** 2, 1e-12))
        d = np.degrees(np.arctan(wheelbase_m / (along_axle + left_m)))
    return np.where(np.abs(k) < 1e-9, 0.0, d)


def path_curvature(t, e, n, t_query, half_s=0.4):
    """Speed (m/s) and signed curvature (1/m, + = left) at t_query, from a quadratic fit of the track over +/- half_s."""
    t, e, n, tq = (np.asarray(a, float) for a in (t, e, n, t_query))
    lo = np.searchsorted(t, tq - half_s)
    hi = np.searchsorted(t, tq + half_s, side="right")
    v = np.full(len(tq), np.nan)
    k = np.full(len(tq), np.nan)
    for i, (a, b) in enumerate(zip(lo, hi, strict=True)):
        if b - a < 5:
            continue
        dt = t[a:b] - tq[i]
        x = np.c_[np.ones(b - a), dt, dt * dt]
        ce = np.linalg.lstsq(x, e[a:b], rcond=None)[0]
        cn = np.linalg.lstsq(x, n[a:b], rcond=None)[0]
        vx, vy, ax, ay = ce[1], cn[1], 2 * ce[2], 2 * cn[2]
        v[i] = np.hypot(vx, vy)
        k[i] = (vx * ay - vy * ax) / max(v[i], 0.3) ** 3
    return v, k


def predicted_lateral_g(hand_deg, v, ratio=4.9, wheelbase_m=ORION_WHEELBASE_M):
    """The lateral acceleration (g) that a handwheel angle gives at speed v with no slip and a constant ratio.

    Select samples on this, not on the measured lateral acceleration. A cut on a noisy measurement keeps the
    samples whose noise lowers it, and so biases large angles low.
    """
    v = np.asarray(v, float)
    return v * v * np.tan(np.radians(np.asarray(hand_deg, float) / ratio)) / wheelbase_m / G


def steer_range(t, hand_deg, half_s=0.4):
    """max - min of the handwheel angle within +/- half_s of each sample (deg). 0 for a steady hold."""
    t, h = np.asarray(t, float), np.asarray(hand_deg, float)
    lo = np.searchsorted(t, t - half_s)
    hi = np.searchsorted(t, t + half_s, side="right")
    out = np.full(len(t), np.nan)
    for i, (a, b) in enumerate(zip(lo, hi, strict=True)):
        seg = h[a:b][np.isfinite(h[a:b])]
        if len(seg) >= 3:
            out[i] = seg.max() - seg.min()
    return out


def bins(hand, wheel, blocks, edges, n_boot=300, seed=0, min_n=8):
    """Median wheel angle in each handwheel bin, with a 95 % interval from a bootstrap over blocks.

    blocks: an id for each sample (for example its session and its whole second). Neighbouring samples are not
    independent, so the bootstrap draws whole blocks. Returns rows of (median hand, median wheel, low, high,
    samples, blocks).
    """
    rng = np.random.default_rng(seed)
    hand, wheel, blocks = (np.asarray(a) for a in (hand, wheel, blocks))
    out = []
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        m = (hand >= a) & (hand < b)
        if m.sum() < min_n:
            continue
        w, bl = wheel[m], blocks[m]
        ub, inv = np.unique(bl, return_inverse=True)
        groups = [np.flatnonzero(inv == j) for j in range(len(ub))]
        meds = []
        for _ in range(n_boot):
            pick = rng.integers(0, len(ub), len(ub))
            meds.append(np.median(w[np.concatenate([groups[p] for p in pick])]))
        lo, hi = np.percentile(meds, [2.5, 97.5])
        out.append((float(np.median(hand[m])), float(np.median(w)), float(lo), float(hi), int(m.sum()), len(ub)))
    return np.array(out).reshape(-1, 6)


def fit_cubic(hand, wheel, ay_g, session, trim=3.0):
    """wheel = offset[session] + a1 h + a3 h^3 - K ay, least squares with a robust trim.

    The offset of each session takes out its handwheel zero error. K is an understeer gradient (deg/g).
    Returns a dict with a1, a3, K, offsets (by session) and sigma (deg).
    """
    hand, wheel, ay_g, session = (np.asarray(a, float) for a in (hand, wheel, ay_g, session))
    sess = np.unique(session)
    x = np.c_[(hand, hand ** 3, -ay_g) + tuple((session == s).astype(float) for s in sess)]
    w = np.ones(len(wheel), bool)
    for _ in range(5):
        b = np.linalg.lstsq(x[w], wheel[w], rcond=None)[0]
        res = wheel - x @ b
        sigma = 1.4826 * np.median(np.abs(res[w]))
        w = np.abs(res) < trim * max(sigma, 1e-6)
    return {"a1": float(b[0]), "a3": float(b[1]), "K": float(b[2]),
            "offsets": dict(zip(sess.tolist(), b[3:].tolist(), strict=True)),
            "sigma": float(sigma)}


def model(hand, lash, ratio, lock, h_lock=H_LOCK_DEG):
    """Mean front road-wheel angle (deg) for a handwheel angle (deg): lash, a mid ratio and the angle at h_lock.

    wheel = sign(h) max(|h| - lash, 0) / ratio / (1 + c (h / h_lock)^2), with c set so that h_lock gives lock.
    """
    h = np.asarray(hand, float)
    c = (h_lock - lash) / (ratio * lock) - 1.0
    return np.sign(h) * np.maximum(np.abs(h) - lash, 0.0) / ratio / (1.0 + c * (h / h_lock) ** 2)


LASH_GRID = np.arange(0.0, 8.01, 0.25)
RATIO_GRID = np.arange(3.8, 5.6, 0.01)
LOCK_GRID = np.arange(18.0, 34.0, 0.1)


def fit_model(hand, wheel, weights, lash=LASH_GRID, ratio=RATIO_GRID, lock=LOCK_GRID, h_lock=H_LOCK_DEG):
    """The (lash, ratio, lock) on the grid with the least weighted squared error."""
    h = np.asarray(hand, float)
    y = np.asarray(wheel, float)
    w = np.asarray(weights, float)
    best = (np.inf, None)
    for la in lash:
        r = ratio[:, None, None]
        lk = lock[None, :, None]
        c = (h_lock - la) / (r * lk) - 1.0
        pred = np.sign(h) * np.maximum(np.abs(h) - la, 0.0) / r / (1.0 + c * (h / h_lock) ** 2)
        err = np.sum(w * (pred - y) ** 2, axis=-1)
        i, j = np.unravel_index(np.argmin(err), err.shape)
        if err[i, j] < best[0]:
            best = (float(err[i, j]), (float(la), float(ratio[i]), float(lock[j])))
    return best[1]


def orion_wheel_angle(hand_deg, by_side=True):
    """Orion's mean front road-wheel angle (deg) for a handwheel angle (deg, + = left), from ORION_CURVE."""
    h = np.asarray(hand_deg, float)
    if not by_side:
        return model(h, *ORION_CURVE["both"])
    return np.where(h >= 0, model(h, *ORION_CURVE["left"]), model(h, *ORION_CURVE["right"]))
