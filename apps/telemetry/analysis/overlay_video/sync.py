"""Find the clip clock offset between a GoPro video and the car's telemetry.

    py overlay_video.sync work/gopro.npz day93.csv --out work/sync.json

`py` runs Python with -I. See README.md, "Pipeline".

The result is `clip_t0_logger_s`: the packet-clock time (Unix s) of clip
time 0. A telemetry sample at packet time T is at clip time T - clip_t0_logger_s.

Method:

1. Coarse: GoPro GPSU (UTC per payload) gives clip time 0 in GPS time.
   On 12/08/2026 it was 1.26 s off the car's packet clock, so it is a start
   value only.
2. Speed: cross-correlate GoPro GPS5 speed with the car's GPS speed within
   +/- `search_s` of the coarse value.
3. Yaw: cross-correlate the GoPro yaw rate (gyro about the mean
   accelerometer direction, which is up) with the car's GPS course rate,
   within 0.5 s of the speed result. This is the final offset.

Checks: both correlation peaks, the speed-yaw agreement, and the GoPro GPS
track distance to the car's track after the shift. Each must pass.
"""

import argparse
import json
import sys

import numpy as np

from overlay_video.export import load_export
from overlay_video.gopro import gps5_locked

EARTH_R_M = 6378137.0


def clip_t0_from_gpsu(gpsu_t, gpsu_utc):
    """Median of (GPSU UTC - payload clip time), and its spread (s)."""
    d = np.asarray(gpsu_utc, float) - np.asarray(gpsu_t, float)
    if not len(d):
        raise ValueError("no GPSU time in the clip (no GPS lock?)")
    return float(np.median(d)), float(np.percentile(d, 95) - np.percentile(d, 5))


def smooth(x, n):
    """Centered moving average, applied twice (a triangle of 2n-1 samples).

    An even n would shift the output by half a sample per pass, so n is made odd.
    """
    n = int(n) | 1
    if n <= 1:
        return np.asarray(x, float)
    k = np.ones(n) / n
    pad = np.pad(np.asarray(x, float), (n, n), mode="edge")
    return np.convolve(np.convolve(pad, k, "same"), k, "same")[n:-n]


def enu(lat, lon, lat0, lon0):
    x = np.radians(np.asarray(lon) - lon0) * EARTH_R_M * np.cos(np.radians(lat0))
    y = np.radians(np.asarray(lat) - lat0) * EARTH_R_M
    return x, y


def course_rate(t, lat, lon, dt=0.05, smooth_s=0.4):
    """GPS path heading rate (rad/s, + = left) on a regular grid. Returns (grid, rate, speed)."""
    t, lat, lon = (np.asarray(a, float) for a in (t, lat, lon))
    m = np.isfinite(t) & np.isfinite(lat) & np.isfinite(lon)
    t, lat, lon = t[m], lat[m], lon[m]
    keep = np.r_[True, np.diff(t) > 0]
    t, lat, lon = t[keep], lat[keep], lon[keep]
    x, y = enu(lat, lon, np.median(lat), np.median(lon))
    g = np.arange(t[0], t[-1], dt)
    n = max(1, int(round(smooth_s / dt)))
    xs, ys = smooth(np.interp(g, t, x), n), smooth(np.interp(g, t, y), n)
    vx, vy = np.gradient(xs, g), np.gradient(ys, g)
    heading = np.unwrap(np.arctan2(vy, vx))
    return g, np.gradient(heading, g), np.hypot(vx, vy)


def vertical_rate(gyro, accel):
    """Rotation rate about the mean accelerometer direction (up when the record is long)."""
    up = np.nanmean(np.asarray(accel, float), axis=0)
    up = up / np.linalg.norm(up)
    return np.asarray(gyro, float) @ up


def xcorr_lag(ta, a, tb, b, lags, window=None):
    """Lag L that best matches a(t) with b(t + L). Returns (L, peak corr, corrs).

    `window` limits t to (t0, t1) on a's clock.
    """
    ta, a, tb, b = (np.asarray(v, float) for v in (ta, a, tb, b))
    m = np.isfinite(a)
    if window is not None:
        m &= (ta > window[0]) & (ta < window[1])
    t, x = ta[m], a[m]
    fb = np.isfinite(b)
    corrs = []
    for lag in lags:
        y = np.interp(t + lag, tb[fb], b[fb], left=np.nan, right=np.nan)
        ok = np.isfinite(y)
        corrs.append(np.corrcoef(x[ok], y[ok])[0, 1] if ok.sum() > 10 else np.nan)
    corrs = np.array(corrs)
    if not np.isfinite(corrs).any():
        # Nothing overlaps (a window outside the data, or no GPS lock). The NaN
        # peak fails the check, so the sync reports a failure, not a crash.
        return float(lags[len(lags) // 2]), float("nan"), corrs
    k = int(np.nanargmax(corrs))
    return float(lags[k]), float(corrs[k]), corrs


def track_rms(t_g, x_g, y_g, t_c, x_c, y_c):
    """RMS distance (m) between two tracks after removing their mean offset."""
    xi = np.interp(t_g, t_c, x_c, left=np.nan, right=np.nan)
    yi = np.interp(t_g, t_c, y_c, left=np.nan, right=np.nan)
    dx, dy = x_g - xi, y_g - yi
    ok = np.isfinite(dx) & np.isfinite(dy)
    if not ok.any():
        return np.nan, np.nan
    return float(np.sqrt(np.var(dx[ok]) + np.var(dy[ok]))), float(np.hypot(dx[ok].mean(), dy[ok].mean()))


def sync(gp, tel, search_s=3.0, min_speed_mps=3.0, window=None,
         min_corr_speed=0.9, min_corr_yaw=0.85, max_disagree_s=0.3, max_track_rms_m=3.0):
    """Return a dict with clip_t0_logger_s, the steps and the checks."""
    t0_gpsu, spread = clip_t0_from_gpsu(gp["GPSU_t"], gp["GPSU_utc"])
    # A position belongs to its fix time. On 12/08/2026 that was 0.03 s after
    # the packet time, and using packet times moved the result by that much.
    tt = tel["gps_fix_time_s"] if "gps_fix_time_s" in tel else tel["t_logger_s"]
    g, rate_c, _ = course_rate(tt, tel["lat"], tel["lon"])
    v_tel = np.interp(g, tel["t_logger_s"], tel["speed_mps"])
    # 1-2: speed, GoPro clip clock vs packet clock. Samples before GPS lock
    # hold an old position with zero speed, so they are left out.
    locked = gps5_locked(gp)
    v_gp = np.where(locked, gp["GPS5"][:, 3], np.nan)
    lags = np.arange(-search_s, search_s + 1e-9, 0.02)
    moving_window = window
    l_speed, c_speed, _ = xcorr_lag(gp["GPS5_t"] + t0_gpsu, v_gp, g, v_tel, lags,
                                    None if moving_window is None else np.array(moving_window) + t0_gpsu)
    t0_speed = t0_gpsu + l_speed
    # 3: yaw rate, fine
    r_gp = vertical_rate(gp["GYRO"], gp["ACCL"])
    step = max(1, len(r_gp) // max(1, int((gp["GYRO_t"][-1] - gp["GYRO_t"][0]) / 0.05)))
    tg, rg = gp["GYRO_t"][::step], smooth(r_gp, step * 8)[::step]
    moving = v_tel > min_speed_mps
    rc = np.where(moving, rate_c, np.nan)
    lags_f = np.arange(-0.5, 0.5 + 1e-9, 0.005)
    win = None if window is None else np.array(window) + t0_speed
    # Try both gyro signs (a camera upside down, or axes opposite to ours) and keep the
    # higher peak. With the wrong sign the peak can still be above 0, at a wrong lag.
    # Steady weaving faster than 0.5 Hz does this in a search of +/-0.5 s.
    tries = [(sg, *xcorr_lag(tg + t0_speed, sg * rg, g, rc, lags_f, win)[:2]) for sg in (1.0, -1.0)]
    sign, l_yaw, c_yaw = max(tries, key=lambda y: y[2] if np.isfinite(y[2]) else -np.inf)
    t0 = t0_speed + l_yaw
    # GPS5 track against the car's track, at the GoPro's own best position lag
    lat0, lon0 = np.nanmedian(tel["lat"]), np.nanmedian(tel["lon"])
    xc, yc = enu(tel["lat"], tel["lon"], lat0, lon0)
    xg, yg = enu(gp["GPS5"][locked, 0], gp["GPS5"][locked, 1], lat0, lon0)
    fix = np.isfinite(tt)
    best = (np.inf, 0.0, np.nan)
    for lag in np.arange(-1.0, 1.0 + 1e-9, 0.05):
        rms, off = track_rms(gp["GPS5_t"][locked] + t0 + lag, xg, yg, tt[fix], xc[fix], yc[fix])
        if rms < best[0]:
            best = (rms, float(lag), off)
    checks = {
        "speed_corr": [round(c_speed, 3), c_speed >= min_corr_speed],
        "yaw_corr": [round(c_yaw, 3), c_yaw >= min_corr_yaw],
        "speed_vs_yaw_s": [round(l_yaw, 3), abs(l_yaw) <= max_disagree_s],
        "gps_track_rms_m": [round(best[0], 2), best[0] <= max_track_rms_m],
    }
    return {
        "clip_t0_logger_s": round(t0, 4),
        "clip_t0_gpsu_utc_s": round(t0_gpsu, 4),
        "gpsu_minus_logger_s": round(t0_gpsu - t0, 4),
        "gpsu_spread_s": round(spread, 4),
        "speed_lag_s": round(l_speed, 3),
        "yaw_lag_s": round(l_yaw, 3),
        "yaw_sign": sign,
        "gps5_position_lag_s": round(best[1], 3),
        "gps5_mean_offset_m": round(best[2], 2),
        "checks": checks,
        "ok": all(v[1] for v in checks.values()),
    }


class SyncFailed(ValueError):
    """A sync JSON whose checks failed."""


def load_sync(path):
    """(clip_t0_logger_s, yaw_sign) from a sync JSON. Refuse one whose checks failed.

    main() writes the JSON even when a check fails, so that the user can read
    the checks. A failed sync can shift every channel against the video.
    """
    with open(path) as f:
        res = json.load(f)
    if not res.get("ok", False):
        failed = [k for k, v in res.get("checks", {}).items() if not v[1]] or [res.get("error", "no ok key")]
        raise SyncFailed(f"{path}: the sync checks failed ({', '.join(failed)}). Run the sync "
                         "again with a better --window, or give the clip time by hand")
    return float(res["clip_t0_logger_s"]), float(res.get("yaw_sign", 1.0))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("gopro_npz", help="gopro.npz from overlay_video.gopro")
    p.add_argument("telemetry_csv", help="export CSV from overlay_video.export")
    p.add_argument("--out", required=True, help="sync JSON to write")
    p.add_argument("--window", type=float, nargs=2, metavar=("T0", "T1"),
                   help="clip times (s) of the driving to correlate on")
    p.add_argument("--search", type=float, default=3.0, help="coarse search +/- s (default: %(default)s)")
    a = p.parse_args(argv)
    # Mark --out as failed first, so that an older sync.json cannot pass for
    # this run, whatever goes wrong below.
    with open(a.out, "w") as f:
        json.dump({"ok": False, "error": "the sync did not finish", "checks": {}}, f, indent=1)
    try:
        res = sync(dict(np.load(a.gopro_npz)), load_export(a.telemetry_csv), a.search, window=a.window)
    except (ValueError, KeyError, IndexError) as e:
        # Bad inputs: no GPS time, no overlap, a missing column or stream.
        res = {"ok": False, "error": f"{type(e).__name__}: {e}", "checks": {}}
    with open(a.out, "w") as f:
        json.dump(res, f, indent=1)
    print(json.dumps(res, indent=1))
    if not res["ok"]:
        why = res.get("error", "see 'checks'")
        print(f"sync FAILED: {why}. Narrow --window to the driving, or widen --search.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
