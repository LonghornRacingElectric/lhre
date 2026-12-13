"""Measure Orion's steering curve from drive-day exports and GoPro gyro data. See README.md, "Steering curve".

    python -m orion_steering.curve_cli --gyro d100=day100.csv,GX020169/gopro.npz,GX020169/sync.json \\
        --gps d92=day92.csv --out out/

--gyro takes an export (overlay_video.export), the GoPro metadata
(overlay_video.gopro) and the sync (overlay_video.sync) of one clip. The
curve comes from these. --gps takes an export only. Its path curvature is a
cross-check, not part of the curve.

--speed motor (the default) takes the rear axle speed from the motor rpm and
does not need the position of the point that the GPS reports. It also fits
that position. --speed gps uses the GPS speed and the position in curve.py
(ANTENNA_AHEAD_M, ANTENNA_LEFT_M).
"""

import argparse
import csv
import json
import os
import sys

import numpy as np

from orion_steering import curve, steering

KNOT_MPS = 0.514444
SPEED_MPS = (1.5, 6.0)
MAX_LATERAL_G = 0.3
MIN_RPM = 50.0                       # forward only: the motor turns backwards when the car reverses
MAX_TORQUE_NM = 40.0                 # motor speed route: above this the rear tyres slip
MAX_SPEED_MISMATCH = 0.15            # motor against GPS speed: wheelspin or lockup above this
ANTENNA_MAX_TORQUE_NM = 30.0         # fit_antenna samples
LAGS_S = np.arange(0.0, 0.41, 0.05)
EDGES = np.r_[-135, np.arange(-125, 126, 10), 135]


def read_export(path):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise SystemExit(f"{path}: no rows")
    d = {k: np.array([float(r[k]) if r[k] not in ("", None) else np.nan for r in rows]) for k in rows[0]}
    o = np.argsort(d["time_ms"], kind="stable")
    return {k: v[o] for k, v in d.items()}


def moving_mean(t, x, half_s):
    c = np.r_[0, np.cumsum(np.nan_to_num(x))]
    n = np.r_[0, np.cumsum(np.isfinite(x))]
    lo = np.searchsorted(t, t - half_s)
    hi = np.searchsorted(t, t + half_s, side="right")
    cnt = n[hi] - n[lo]
    return np.where(cnt > 0, (c[hi] - c[lo]) / np.maximum(cnt, 1), np.nan)


def handwheel(ex, theta0=steering.ORION_THETA0_DEG):
    """(t s, zeroed handwheel deg, ok flag). The zero is the median angle while driving straight above 6 m/s."""
    t = ex["time_ms"] / 1000.0
    u = steering.unwrap(t, ex["steer_col_angle"])
    return t, steering.column_angle(u.theta, theta0), u.status == "ok"


def sync_failures(sync_json):
    """The checks that failed in a sync JSON from overlay_video.sync. Empty when it passed."""
    with open(sync_json, encoding="utf-8") as f:
        res = json.load(f)
    if res.get("ok", False):
        return []
    return [k for k, v in res.get("checks", {}).items() if not v[1]] or ["no ok key"]


def clip_signals(export, gopro_npz, sync_json):
    """The signals of one GoPro clip on the telemetry clock: a dict with t, hand (zeroed), ok, v_gps, rpm,
    torque, and yaw(lag), the GoPro yaw rate (rad/s, + = left) at t + lag."""
    ex = read_export(export)
    gp = np.load(gopro_npz)
    with open(sync_json, encoding="utf-8") as f:
        sync = json.load(f)
    t, hand, ok = handwheel(ex)
    up = np.nanmean(gp["ACCL"], axis=0)
    rate = float(sync.get("yaw_sign", 1.0)) * (gp["GYRO"] @ (up / np.linalg.norm(up)))
    tg = gp["GYRO_t"] + float(sync["clip_t0_logger_s"])
    v_gps = moving_mean(t, ex["gps_speed_kn"] * KNOT_MPS, 0.15)
    parked = np.interp(tg, t, v_gps, left=np.nan, right=np.nan) < 0.05
    if parked.sum() > 200:
        rate = rate - np.median(rate[parked])            # gyro bias
    rate = moving_mean(tg, rate, 0.1)

    def yaw(lag=0.0):
        return np.interp(t + lag, tg, rate, left=np.nan, right=np.nan)

    straight = ok & (v_gps > 6) & (np.abs(yaw()) < 0.02)
    hand = hand - (np.nanmedian(hand[straight]) if straight.sum() > 30 else 0.0)
    nan = np.full(len(t), np.nan)
    # A blank cell stays unknown. As 0 it would pull a window's mean torque under the caps.
    rpm = moving_mean(t, ex.get("motor_speed_rpm", nan), 0.15)
    torque = moving_mean(t, ex.get("motor_torque_nm", nan), 0.15)
    return {"t": t, "hand": hand, "ok": ok, "v_gps": v_gps, "rpm": rpm, "torque": torque, "yaw": yaw}


def rear_axle_speed(sig, speed):
    """Rear axle speed (m/s) at each telemetry sample, its sample mask and the motor k (None for GPS speed).

    speed "motor": k * rpm, with k from straight driving in the clip. The mask drops samples with more than
    MAX_TORQUE_NM, where the tyres slip, and samples where the motor and GPS speeds differ by more than
    MAX_SPEED_MISMATCH (wheelspin or lockup). An antenna anywhere on the car changes the GPS speed by less.
    speed "gps": None. gyro_samples then uses rear_speed with the antenna position in curve.py.
    """
    if speed == "gps":
        return None, np.ones(len(sig["t"]), bool), None
    k = curve.motor_k(sig["v_gps"], sig["rpm"], sig["yaw"](), sig["torque"])
    v = k * sig["rpm"]
    with np.errstate(invalid="ignore", divide="ignore"):
        m = (np.abs(sig["torque"]) < MAX_TORQUE_NM) & (np.abs(v / sig["v_gps"] - 1) < MAX_SPEED_MISMATCH)
    return v, m, k


def gyro_samples(export, gopro_npz, sync_json, speed="motor"):
    """Samples of one GoPro clip for each lag in LAGS_S: (dict lag -> columns (hand, wheel, ay_g, v, t), k).

    k is the motor speed scale (m/s per rpm), or None for speed "gps"."""
    sig = clip_signals(export, gopro_npz, sync_json)
    t, hand, ok, rpm = sig["t"], sig["hand"], sig["ok"], sig["rpm"]
    need = {"motor_speed_rpm": rpm, **({"motor_torque_nm": sig["torque"]} if speed == "motor" else {})}
    missing = [name for name, x in need.items() if not np.isfinite(x).any()]
    if missing:
        raise SystemExit(f"{export}: no values in {', '.join(missing)}. Both speed routes need motor_speed_rpm "
                         "to keep forward driving only. --speed motor also needs motor_torque_nm")
    v_motor, speed_ok, k = rear_axle_speed(sig, speed)
    out = {}
    for lag in LAGS_S:
        r = sig["yaw"](lag)
        v = curve.rear_speed(sig["v_gps"], r) if v_motor is None else v_motor
        wheel = curve.wheel_from_yaw(r, v)
        m = (ok & speed_ok & (v > SPEED_MPS[0]) & (v < SPEED_MPS[1]) & np.isfinite(wheel)
             & (rpm > MIN_RPM) & (np.abs(curve.predicted_lateral_g(hand, v)) < MAX_LATERAL_G))
        out[float(lag)] = np.c_[hand[m], wheel[m], (v * r / curve.G)[m], v[m], t[m]]
    return out, k


def antenna_samples(export, gopro_npz, sync_json):
    """Columns (rho 1/m, v_gps / v_motor, t) for fit_antenna: low torque, low lateral acceleration, 1.5-6 m/s."""
    sig = clip_signals(export, gopro_npz, sync_json)
    v, speed_ok, _ = rear_axle_speed(sig, "motor")
    r = sig["yaw"]()
    with np.errstate(invalid="ignore", divide="ignore"):
        rho = r / v
        q = sig["v_gps"] / v
    m = (speed_ok & (np.abs(sig["torque"]) < ANTENNA_MAX_TORQUE_NM) & (v > SPEED_MPS[0]) & (v < SPEED_MPS[1])
         & (np.abs(v * r) < MAX_LATERAL_G * curve.G) & np.isfinite(rho) & np.isfinite(q))
    return np.c_[rho[m], q[m], sig["t"][m]]


def boot_antenna(x, n_boot, seed=2):
    """fit_antenna on stacked antenna_samples (columns rho, q, t, clip) and percentiles over 1 s blocks."""
    ahead, left, scales = curve.fit_antenna(x[:, 0], x[:, 1], x[:, 3])
    out = {"ahead_m": round(ahead, 3), "left_m": round(left, 3), "samples": int(len(x)),
           "scales": {str(int(k)): round(v, 4) for k, v in scales.items()}}
    if n_boot:
        blocks = x[:, 3] * 1e7 + np.floor(x[:, 2])
        ub, inv = np.unique(blocks, return_inverse=True)
        groups = [np.flatnonzero(inv == j) for j in range(len(ub))]
        rng = np.random.default_rng(seed)
        b = []
        for _ in range(n_boot):
            pick = np.concatenate([groups[j] for j in rng.integers(0, len(ub), len(ub))])
            b.append(curve.fit_antenna(x[pick, 0], x[pick, 1], x[pick, 3])[:2])
        b = np.array(b)
        out["ahead_m_95ci"] = np.percentile(b[:, 0], [2.5, 97.5]).round(3).tolist()
        out["left_m_95ci"] = np.percentile(b[:, 1], [2.5, 97.5]).round(3).tolist()
    return out


def best_lag(samples_by_lag):
    """The lag with the least robust scatter about a cubic in the handwheel angle."""
    best = None
    for lag, x in samples_by_lag.items():
        if len(x) < 50:
            continue
        a = np.c_[x[:, 0], x[:, 0] ** 3]
        res = x[:, 1] - a @ np.linalg.lstsq(a, x[:, 1], rcond=None)[0]
        sc = float(np.median(np.abs(res)))
        if best is None or sc < best[0]:
            best = (sc, lag)
    if best is None:
        raise SystemExit("fewer than 50 low-speed samples in a clip")
    return best[1]


def gps_samples(export, origin=(30.1391189, -97.6345131), half_s=0.4, max_sigma_m=0.5):
    """Samples from the GPS path curvature of one export: columns (hand, wheel, ay_g, v, t)."""
    ex = read_export(export)
    t, hand, ok = handwheel(ex)
    ft, lat, lon, sig = (ex[k] for k in ("gps_fix_time_s", "lat", "lon", "gps_sigma_h_m"))
    g = np.isfinite(ft) & np.isfinite(lat) & np.isfinite(lon)
    if not g.any():
        return np.empty((0, 5))
    ft, lat, lon, sig = ft[g], lat[g], lon[g], sig[g]
    o = np.argsort(ft, kind="stable")
    ft, lat, lon, sig = ft[o], lat[o], lon[o], sig[o]
    keep = np.r_[True, np.diff(ft) > 1e-3]
    ft, lat, lon, sig = ft[keep], lat[keep], lon[keep], sig[keep]
    r_earth = 6378137.0
    e = np.radians(lon - origin[1]) * r_earth * np.cos(np.radians(origin[0]))
    n = np.radians(lat - origin[0]) * r_earth
    v, k = curve.path_curvature(ft, e, n, t, half_s)
    straight = ok & (v > 6) & (np.abs(k) < 0.003)
    hand = hand - (np.nanmedian(hand[straight]) if straight.sum() > 30 else 0.0)
    wheel = curve.wheel_from_curvature(k)
    # Forward driving only. Reversing gives the opposite wheel angle for the same handwheel angle, and an
    # export without motor_speed_rpm cannot tell the two apart.
    rpm = ex.get("motor_speed_rpm", np.full(len(t), np.nan))
    m = (ok & (v > 2.0) & (v < SPEED_MPS[1]) & np.isfinite(wheel) & (rpm > MIN_RPM)
         & (np.interp(t, ft, sig) < max_sigma_m) & (np.abs(curve.predicted_lateral_g(hand, v)) < MAX_LATERAL_G))
    return np.c_[hand[m], wheel[m], (v * v * k / curve.G)[m], v[m], t[m]]


def fit_side(hand, wheel, weights):
    """curve.fit_model, or None when it cannot fit: too few bins (no right turns, a short clip set) or a NaN bin."""
    try:
        return curve.fit_model(hand, wheel, weights)
    except ValueError:
        return None


def boot_model(hand, wheel, blocks, weight_at, n_boot, seed=1):
    """Percentiles (2.5, 50, 97.5) of the model parameters over a bootstrap of whole blocks.

    A resample without enough bins on one side gives no fit for that side. A side with no fit in any
    resample gets None.
    """
    rng = np.random.default_rng(seed)
    ub, inv = np.unique(blocks, return_inverse=True)
    groups = [np.flatnonzero(inv == j) for j in range(len(ub))]
    out = {"both": [], "left": [], "right": []}
    for _ in range(n_boot):
        pick = np.concatenate([groups[p] for p in rng.integers(0, len(ub), len(ub))])
        b = curve.bins(hand[pick], wheel[pick], blocks[pick], EDGES, n_boot=1)
        w = weight_at(b[:, 0])
        out["both"].append(fit_side(b[:, 0], b[:, 1], w))
        for side, sel in (("left", b[:, 0] > 0), ("right", b[:, 0] < 0)):
            out[side].append(fit_side(np.abs(b[sel, 0]), np.abs(b[sel, 1]), w[sel]))
    names = ("lash_deg", "ratio", "lock_deg")
    res = {}
    for k, v in out.items():
        v = np.array([f for f in v if f is not None])
        res[k] = ({n: np.percentile(v[:, i], [2.5, 50, 97.5]).round(3).tolist() for i, n in enumerate(names)}
                  if len(v) else None)
    return res


def summarize(sessions, understeer=True, n_boot=0):
    """Zero each session, bin and fit. sessions: list of (name, columns). Returns a dict for JSON."""
    x = np.vstack([s for _, s in sessions])
    sid = np.concatenate([np.full(len(s), i) for i, (_, s) in enumerate(sessions)])
    ay = x[:, 2] if understeer else np.zeros(len(x))
    f = curve.fit_cubic(x[:, 0], x[:, 1], ay, sid)
    wheel = x[:, 1] - np.array([f["offsets"][float(i)] for i in sid]) + f["K"] * ay
    blocks = sid * 1e7 + np.floor(x[:, 4])
    b = curve.bins(x[:, 0], wheel, blocks, EDGES)
    ci = np.maximum((b[:, 3] - b[:, 2]) / 2, 0.1)
    fits = {"both": fit_side(b[:, 0], b[:, 1], 1 / ci ** 2)}
    for side, sel in (("left", b[:, 0] > 0), ("right", b[:, 0] < 0)):
        fits[side] = fit_side(np.abs(b[sel, 0]), np.abs(b[sel, 1]), 1 / ci[sel] ** 2)

    def ci_of(h):
        return 1 / np.interp(h, b[:, 0], ci) ** 2

    boot = None
    if n_boot:
        # No bins: no fits, and np.interp in ci_of needs at least one bin. A side with no fit gets no interval,
        # also when some resamples have enough bins for one.
        boot = boot_model(x[:, 0], wheel, blocks, ci_of, n_boot) if len(b) else {}
        boot = {side: boot.get(side) if fits[side] is not None else None for side in fits}
    return {"samples": int(len(x)), "understeer_deg_per_g": f["K"] if understeer else None, "model_95ci": boot,
            "session_offsets_deg": {sessions[int(i)][0]: o for i, o in f["offsets"].items()},
            "model": {k: dict(zip(("lash_deg", "ratio", "lock_deg"), v, strict=True)) if v else None
                      for k, v in fits.items()},
            "bins": [dict(zip(("hand_deg", "wheel_deg", "ci_low", "ci_high", "n", "blocks"), r.tolist(), strict=True))
                     for r in b]}


def _triple(s):
    name, _, rest = s.partition("=")
    parts = rest.split(",")
    if not name or len(parts) != 3:
        raise argparse.ArgumentTypeError(f"'{s}': use NAME=EXPORT_CSV,GOPRO_NPZ,SYNC_JSON")
    return (name, *parts)


def _single(s):
    name, _, path = s.partition("=")
    if not name or not path:
        raise argparse.ArgumentTypeError(f"'{s}': use NAME=EXPORT_CSV")
    return name, path


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--gyro", action="append", type=_triple, default=[], metavar="NAME=CSV,NPZ,SYNC")
    p.add_argument("--gps", action="append", type=_single, default=[], metavar="NAME=CSV")
    p.add_argument("--out", required=True)
    p.add_argument("--boot", type=int, default=0, help="bootstrap the model parameters this many times")
    p.add_argument("--speed", choices=("motor", "gps"), default="motor",
                   help="rear axle speed from the motor rpm (default) or from the GPS speed and the antenna position")
    p.add_argument("--allow-failed-sync", action="store_true",
                   help="use a clip whose sync failed a check, with a warning (see README.md)")
    a = p.parse_args(argv)
    if not a.gyro:
        p.error("give at least one --gyro clip")
    for name, _, _, sync in a.gyro:
        failed = sync_failures(sync)
        if failed and not a.allow_failed_sync:
            p.error(f"{name}: the checks in {sync} failed ({', '.join(failed)}). Run the sync again, "
                    "or give --allow-failed-sync")
        if failed:
            print(f"{name}: warning: the sync checks failed ({', '.join(failed)}). Used anyway.", file=sys.stderr)
    os.makedirs(a.out, exist_ok=True)
    gyro = []
    lags = {}
    motor_ks = {}
    ant = []
    for i, (name, ex, npz, sync) in enumerate(a.gyro):
        by_lag, k = gyro_samples(ex, npz, sync, a.speed)
        lags[name] = best_lag(by_lag)
        gyro.append((name, by_lag[lags[name]]))
        extra = ""
        if k is not None:
            motor_ks[name] = k
            extra = f", motor {k * 1000:.3f} mm/s per rpm"
            s = antenna_samples(ex, npz, sync)
            ant.append(np.c_[s, np.full(len(s), i)])
        print(f"{name}: lag {lags[name]:.2f} s, {len(gyro[-1][1])} samples{extra}")
    result = {"speed": a.speed, "gyro": summarize(gyro, n_boot=a.boot), "lags_s": lags}
    if motor_ks:
        result["motor_m_per_s_per_rpm"] = motor_ks
        x = np.vstack(ant)
        if len(x) >= 50:
            result["antenna_fit"] = boot_antenna(x, a.boot)
            af = result["antenna_fit"]
            ci = (f" (95 %: {af['ahead_m_95ci'][0]} to {af['ahead_m_95ci'][1]} m, {af['left_m_95ci'][0]} to "
                  f"{af['left_m_95ci'][1]} m)") if "ahead_m_95ci" in af else ""
            print(f"antenna: {af['ahead_m']} m ahead of the rear axle, {af['left_m']} m left{ci}")
    if a.gps:
        gps = [(name, gps_samples(path)) for name, path in a.gps]
        for n, s in gps:
            if len(s) < 20:
                print(f"{n}: {len(s)} GPS samples, fewer than 20. Not in the cross-check")
        gps = [(n, s) for n, s in gps if len(s) >= 20]
        if gps:
            result["gps_cross_check"] = summarize(gps, understeer=False)
    with open(os.path.join(a.out, "curve.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    m = result["gyro"]["model"]
    for side in ("both", "left", "right"):
        if m[side] is None:
            print(f"{side}: no fit (fewer than 3 bins, or a bin that is not finite)")
            continue
        ci = (result["gyro"]["model_95ci"] or {}).get(side)
        extra = (f" (95 %: lash {ci['lash_deg'][0]}-{ci['lash_deg'][2]}, ratio {ci['ratio'][0]}-"
                 f"{ci['ratio'][2]}, lock {ci['lock_deg'][0]}-{ci['lock_deg'][2]})") if ci else ""
        print(f"{side}: lash {m[side]['lash_deg']:.2f} deg, ratio {m[side]['ratio']:.2f}, "
              f"lock {m[side]['lock_deg']:.1f} deg at {curve.H_LOCK_DEG} deg{extra}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
