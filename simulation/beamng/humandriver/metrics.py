import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

from beamng.humandriver import showcase, take

HZ = 100.0
REVERSAL_DEG_S = 25.0
THROTTLE_REVERSAL_PER_S = 0.3
# A rectangle from the ref node: 1.5 m ahead, 1.1 m back, 0.71 m to each side. A cone's base radius is 0.15 m.
FRONT_M, REAR_M, HALF_WIDTH_M, CONE_M = 1.5, 1.1, 0.71, 0.15
HARD_BRAKE_MPS2 = 5.0
ZONE_MERGE_M = 15.0
ZONE_AHEAD_POINTS = 50
PUMP_GAP_S = 1.0
LAUNCH_WINDOW_S = 6.0
TARGETS = {"hw_rev_per_s": 4.0, "hw_hf_frac": 0.10, "hw_rate_p95": 400.0, "lap_s": 39.4, "spin_deg": 40.0,
           "slide_deg": (15.0, 25.0), "cone_gap_m": 0.10}


def welch(x, fs=HZ, nseg=1024):
    x = np.asarray(x, float) - np.mean(x)
    nseg = min(nseg, len(x))
    w = np.hanning(nseg)
    step = nseg // 2
    acc, k = None, 0
    for s in range(0, len(x) - nseg + 1, step):
        seg = x[s:s + nseg]
        seg = (seg - np.polyval(np.polyfit(np.arange(nseg), seg, 1), np.arange(nseg))) * w
        P = np.abs(np.fft.rfft(seg)) ** 2
        acc = P if acc is None else acc + P
        k += 1
    return np.fft.rfftfreq(nseg, 1 / fs), acc / max(k, 1)


def hf_fraction(x, f_hi=3.0, f_lo=0.3, fs=HZ):
    f, P = welch(x, fs)
    return float(P[f > f_hi].sum() / max(P[f > f_lo].sum(), 1e-12))


def reversals(x, thresh, fs=HZ):
    rate = np.diff(x) * fs
    keep = np.where(np.abs(rate) > thresh)[0]
    s = np.sign(rate[keep])
    flips = keep[1:][s[1:] != s[:-1]]
    return flips / fs, rate


def cone_gaps(d, lot=None, cones=None):
    lot = lot or showcase.load_lot()
    ang, u0, v0 = lot["angle_rad"], lot["u0_m"], lot["v0_m"]
    c, s = math.cos(ang), math.sin(ang)
    P = showcase.cones_lot() if cones is None else np.asarray(cones, float)
    x, y = d["x_m"], d["y_m"]
    u, v = c * x + s * y - u0, -s * x + c * y - v0
    h = d["heading_rad"] - ang
    best = np.full(len(P), 1e9)
    for k in range(0, len(u), 2):
        fx, fy = math.cos(h[k]), math.sin(h[k])
        dx, dy = P[:, 0] - u[k], P[:, 1] - v[k]
        along, across = dx * fx + dy * fy, -dx * fy + dy * fx
        out_along = np.maximum(np.maximum(-REAR_M - along, along - FRONT_M), 0.0)
        out_across = np.maximum(np.abs(across) - HALF_WIDTH_M, 0.0)
        best = np.minimum(best, np.hypot(out_along, out_across) - CONE_M)
    return best


def braking_zones(limits, xy, smooth_m=take.TakeOptions.k_smooth_m):
    # A lift gives about 3 m/s2, so only a profile that brakes harder needs the pedal. Stretches closer than
    # ZONE_MERGE_M merge, as a driver keeps one foot on the brake across a ripple in the profile.
    ay, ax, brake, vmax = limits
    v = showcase.speed_profile(xy, ay, ax, brake, vmax, smooth_m)
    dsm = showcase.mean_step(xy)
    a = (np.roll(v, -1) ** 2 - v ** 2) / (2 * dsm)
    n = len(a)
    m = a < -HARD_BRAKE_MPS2
    start = int(np.argmin(m))
    runs, k = [], 0
    while k < n:
        if m[(start + k) % n]:
            lo = k
            while k < n and m[(start + k) % n]:
                k += 1
            runs.append([lo, k - 1])
        k += 1
    merged = []
    for lo, hi in runs:
        if merged and lo - merged[-1][1] <= int(ZONE_MERGE_M / dsm):
            merged[-1][1] = hi
        else:
            merged.append([lo, hi])
    return [((start + lo) % n, (start + hi) % n) for lo, hi in merged], n


def handwheel_stats(hw):
    flips, rate = reversals(hw, REVERSAL_DEG_S)
    ar = np.abs(rate)
    return {"rev_per_s": round(len(flips) / (len(hw) / HZ), 2), "hf_frac": round(hf_fraction(hw), 3),
            "rate_p50": round(float(np.percentile(ar, 50)), 1), "rate_p95": round(float(np.percentile(ar, 95)), 1),
            "rate_p99": round(float(np.percentile(ar, 99)), 1), "rate_max": round(float(ar.max()), 1),
            "frac_over_400": round(float(np.mean(ar > 400)), 4), "abs_max_deg": round(float(np.abs(hw).max()), 1)}


def brake_stats(D, laps, zones, nline):
    th, br = D["throttle"], D["brake"]
    on = (br > 0.01).astype(int)
    starts = np.where(np.diff(on) == 1)[0] + 1
    if on[0]:
        starts = np.r_[0, starts]
    idx = D["index"].astype(int) - 1
    # The line index unwrapped over the laps, so a zone pass has one key wherever the lap count steps.
    progress = idx[0] + np.r_[0, np.cumsum((np.diff(idx) + nline // 2) % nline - nline // 2)]
    per_zone = {}
    for s in starts:
        i0 = idx[s]
        best = None
        for zi, (lo, hi) in enumerate(zones):
            inside = ((i0 - lo) % nline) <= ((hi - lo) % nline)
            if inside or (lo - i0) % nline <= ZONE_AHEAD_POINTS:
                best = zi
                break
        if best is None:
            continue
        key = (best, int(progress[s] - (i0 - zones[best][0] + ZONE_AHEAD_POINTS) % nline))
        per_zone[key] = per_zone.get(key, 0) + 1
    # A brake application within PUMP_GAP_S of the last release, with no throttle between, pumps the pedal.
    ends = np.where(np.diff(on) == -1)[0] + 1
    pumps = 0
    for s0 in starts:
        prev = ends[ends < s0]
        if len(prev) and (s0 - prev[-1]) < HZ * PUMP_GAP_S and th[prev[-1]:s0].max() < 0.1:
            pumps += 1
    return {"applications": int(len(starts)), "per_lap": round(len(starts) / max(len(laps), 1), 1),
            "profile_zones_per_lap": len(zones), "pumps": pumps,
            "max_per_zone_pass_nearest": int(max(per_zone.values()) if per_zone else 0),
            "max": round(float(br.max()), 3)}


def score(path, summary=None):
    d = np.genfromtxt(path, delimiter=",", names=True)
    if summary is None:
        sj = Path(path).with_suffix(".json")
        summary = json.loads(sj.read_text(encoding="utf-8")) if sj.exists() else {}
    names = d.dtype.names
    drive = d["phase"] == 1 if "phase" in names else np.ones(len(d), bool)
    st = summary.get("status", {})
    laps = [round(x, 2) for x in (st.get("laps") or [])]
    if not drive.any():
        return {"tag": Path(path).stem, "state": st.get("state"), "laps_s": laps,
                "error": "the log has no drive-phase rows, so the driver stopped before the launch"}
    t = d["t_s"]
    t_launch = float(t[drive][0])
    D = d[drive]
    out = {"tag": Path(path).stem, "state": st.get("state"), "laps_s": laps, "hits_game": summary.get("hits"),
           "md5": summary.get("csv_md5"), "cone_check": summary.get("cone_check"),
           "settle_s": round(t_launch - float(t[0]), 2)}
    for col, key in (("hw_cmd_deg", "hw"), ("handwheel_deg", "hw_electrics")):
        if col in names:
            out[key] = handwheel_stats(D[col])
    xy, _, sections = showcase.load_line()
    zones, nline = braking_zones(summary.get("limits") or take.limits(take.TakeOptions()), xy,
                                 summary.get("k_smooth_m", take.TakeOptions.k_smooth_m))
    out["brake"] = brake_stats(D, laps, zones, nline)
    th, br = D["throttle"], D["brake"]
    tflips, _ = reversals(th, THROTTLE_REVERSAL_PER_S)
    gaps = np.diff(tflips)
    out["throttle"] = {"rev_total": int(len(tflips)), "rev_per_s": round(len(tflips) / (len(th) / HZ), 2),
                       "fast_rev_pairs_lt_167ms": int(np.sum(gaps < 1 / 6)),
                       "min_rev_gap_s": round(float(gaps.min()), 3) if len(gaps) else None,
                       "hf_frac": round(hf_fraction(th), 4)}
    out["pedal_overlap_frac"] = round(float(np.mean((th > 0.02) & (br > 0.02))), 4)
    w = (D["t_s"] - t_launch) < LAUNCH_WINDOW_S
    bw = (br[w] > 0.01).astype(int)
    tf6, _ = reversals(th[w], THROTTLE_REVERSAL_PER_S)
    launch = {"brake_on_events": int(np.sum(np.diff(bw) == 1) + bw[0]), "throttle_reversals": int(len(tf6))}
    if "pitch_deg" in names:
        pw = D["pitch_deg"][w]
        pflips, _ = reversals(pw, 0.5)
        launch.update({"pitch_p2p_deg": round(float(pw.max() - pw.min()), 2), "pitch_rate_reversals": int(len(pflips)),
                       "pitch_hf_frac": round(hf_fraction(d["pitch_deg"][drive]), 3)})
    out["launch_6s"] = launch
    gaps_c = cone_gaps(D)
    out["cone_min_gap_m"] = round(float(gaps_c.min()), 3)
    out["cones_under_0p10"] = int(np.sum(gaps_c < TARGETS["cone_gap_m"]))
    beta = np.abs(D["beta_deg"])
    out["beta_max"] = round(float(beta.max()), 1)
    lapcol = D["lap"].astype(int)
    slides = {}
    for tag in showcase.SLIDE_SECTIONS:
        ix = set(np.where(sections == tag)[0].tolist())
        m_in = np.array([int(i) - 1 in ix for i in D["index"]])
        slides[tag] = [round(float(beta[m_in & (lapcol == lp)].max()), 1) if (m_in & (lapcol == lp)).any() else None
                       for lp in sorted(set(lapcol.tolist())) if lp < len(laps) or not laps]
    out["slide_peaks"] = slides
    sp = D["speed_mps"]
    out["speed_kmh"] = {"avg": round(float(sp.mean() * 3.6), 1), "max": round(float(sp.max() * 3.6), 1)}
    out["yaw_x_speed_p95"] = round(float(np.percentile(np.abs(D["yaw_rate_radps"] * sp), 95)), 2)
    out["max_e_m"] = round(float(np.abs(D["e_m"]).max()), 2)
    return out


def verdict(m):
    hw = m.get("hw", {})
    lo, hi = TARGETS["slide_deg"]
    ok = {
        "hw_rev<=4": hw.get("rev_per_s", 99) <= TARGETS["hw_rev_per_s"],
        "hw_hf<=0.10": hw.get("hf_frac", 1) <= TARGETS["hw_hf_frac"],
        "hw_p95<=400": hw.get("rate_p95", 999) <= TARGETS["hw_rate_p95"],
        "brake<=1/zone": m["brake"]["pumps"] == 0 and m["brake"]["max_per_zone_pass_nearest"] <= 1,
        "thr_no_fast_rev": m["throttle"]["fast_rev_pairs_lt_167ms"] == 0,
        "0_hits": (m["hits_game"] or 0) == 0 and m["cones_under_0p10"] == 0,
        "3_laps": len(m["laps_s"]) >= 3,
        "laps<=39.4": bool(m["laps_s"]) and max(m["laps_s"]) <= TARGETS["lap_s"],
        "no_spin": m["state"] == "done" and m["beta_max"] < TARGETS["spin_deg"],
    }
    sl = [x for tag in ("S1", "keyhole", "N1") for x in (m["slide_peaks"].get(tag) or []) if x is not None]
    ok["slides_15_25"] = bool(sl) and min(sl) >= lo and max(sl) <= hi
    return ok


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m beamng.humandriver.metrics",
                                description="Score driver logs against the showcase driver targets.")
    p.add_argument("logs", nargs="+", type=Path, help="driver CSVs, each with its summary JSON next to it")
    p.add_argument("--json", type=Path, help="also write all results to this file")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)
    results = []
    for path in args.logs:
        m = score(path)
        m["pass"] = {"drove": False} if "error" in m else verdict(m)
        results.append(m)
        print(json.dumps(m))
    if args.json:
        args.json.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
