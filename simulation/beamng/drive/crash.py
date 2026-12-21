import json
import math
from pathlib import Path

import numpy as np

G = 9.80665
# Close to the SAE J211 channel class 60 for vehicle accelerations.
DECEL_CUTOFF_HZ = 100.0
CONTACT_G = 2.0
CONTACT_WINDOW_S = 0.3
# A car slower than this is at rest: before the contact something hit it, and after it the car has stopped.
MOVING_MPS = 1.0
DETACHED_M = 0.3
CRASH_LOG_SUFFIX = ".crashlog.json"
# props are the reference nodes of the moving meshes. Tire nodes have no name.
PARTS = {"frame": ("f",), "shell": ("sh_",), "ia": ("ia",), "core": ("pay",), "camera": ("cam",), "props": ("lhr_",)}
CORNER_NODES = ("uo", "lo", "to", "ub", "ax1", "ax2")


def _list(value):
    # The game's JSON encoder writes an empty Lua table as {}.
    return value if isinstance(value, list) else []


def read_rows(path):
    import csv
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return {k: np.array([_float(r[k]) for r in rows]) for k in (rows[0] if rows else {})
            if k not in ("phase",)}


def _float(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return math.nan


def lowpass(t, x, cutoff=DECEL_CUTOFF_HZ):
    from scipy.signal import butter, filtfilt
    if len(x) < 16:
        return np.asarray(x, dtype=float)
    fs = (len(t) - 1) / (t[-1] - t[0])
    b, a = butter(2, min(cutoff / (fs / 2), 0.99))
    return filtfilt(b, a, x)


def impact(t, speed, side=None, heading=None):
    side = np.zeros_like(speed) if side is None else side
    heading = np.zeros_like(speed) if heading is None else heading
    ok = np.isfinite(speed) & np.isfinite(side) & np.isfinite(heading)
    t, speed, side, heading = t[ok], speed[ok], side[ok], heading[ok]
    if len(t) < 16:
        return None
    # The log gives the velocity in the car's axes. In those axes, a car that turns gets a false acceleration.
    c, s = np.cos(heading), np.sin(heading)
    vx, vy = speed * c - side * s, speed * s + side * c
    ax, ay = lowpass(t, np.gradient(vx, t)), lowpass(t, np.gradient(vy, t))
    a = np.hypot(ax, ay)
    hit = np.flatnonzero(a > CONTACT_G * G)
    if not len(hit):
        return None
    i0 = int(hit[0])
    j = max(i0 - 1, 0)
    end = int(np.searchsorted(t, t[i0] + CONTACT_WINDOW_S))
    if end - i0 < 2:
        return {"t_start_s": float(t[i0]),
                "error": f"The log has 1 sample in the {CONTACT_WINDOW_S:g} s after the contact. The pulse needs 2."}
    v0 = float(np.hypot(vx[j], vy[j]))
    moving = v0 > MOVING_MPS
    # The direction into the contact. A car that was hit at rest has none, so its heading stands in.
    ux, uy = (vx[j] / v0, vy[j] / v0) if moving else (c[j], s[j])
    along = vx * ux + vy * uy
    dv = np.hypot(vx[i0:end] - vx[j], vy[i0:end] - vy[j])
    # A car that stops ends its pulse there, as the sled of the FSAE IA test does. A car that still moves across
    # that direction has not stopped.
    across = np.abs(vy[i0:end] * ux - vx[i0:end] * uy)
    stopped = (along[i0:end] <= 0) & (across <= MOVING_MPS)
    i1 = i0 + int(np.argmax(stopped)) if moving and stopped.any() else i0 + int(np.argmax(dv))
    i1 = max(i1, i0 + 1)
    span = t[i1] - t[i0]
    dv = float(dv[i1 - i0])
    after = along[i0:np.searchsorted(t, t[i0] + 1.0)]
    travel = float(np.trapezoid(np.clip(along[i0:i1 + 1], 0, None), t[i0:i1 + 1]))
    return {"t_start_s": float(t[i0]), "t_end_s": float(t[i1]), "speed_in_mps": v0,
            "peak_g": float(a[i0:i1 + 1].max() / G), "mean_g": float(dv / span / G),
            "rebound": float(max(-after.min(), 0.0) / v0) if moving else 0.0, "crush_m": travel}


def rigid_fit(p, q):
    pc, qc = p.mean(axis=0), q.mean(axis=0)
    u, _, vt = np.linalg.svd((p - pc).T @ (q - qc))
    d = np.sign(np.linalg.det(vt.T @ u.T))
    r = vt.T @ np.diag([1.0, 1.0, d]) @ u.T
    return r, qc - r @ pc


def displacements(pos0, pos1, chassis):
    names = [n for n in chassis if n in pos0 and n in pos1]
    if len(names) < 3:
        return {}
    r, c = rigid_fit(np.array([pos1[n] for n in names]), np.array([pos0[n] for n in names]))
    out = {}
    for n, p in pos0.items():
        if n in pos1 and all(math.isfinite(x) and abs(x) < 1e20 for x in pos1[n]):
            out[n] = float(np.linalg.norm(r @ np.array(pos1[n]) + c - np.array(p)))
    return out


def part_of(name):
    for part, prefixes in PARTS.items():
        if name.startswith(prefixes):
            return part
    if name.startswith("#"):
        return "tire"
    corner = name.rpartition("_")[2]
    if corner in ("fl", "fr", "rl", "rr"):
        return f"corner_{corner}"
    return "other"


def evaluate(rows, record, log):
    status = record.get("status", {})
    res = {"id": record.get("id"), "state": status.get("state"), "message": status.get("message"),
           "instability_events": record.get("instability_events"), "crash_log_error": status.get("crash_log_error")}
    end = (record.get("crash") or {}).get("end") or {}
    res["instability_by_vehicle"] = [e.get("model") for e in _list(end.get("instability"))]
    t, speed = rows.get("t_s"), rows.get("speed_mps")
    hit = None if t is None or speed is None else impact(t, speed, rows.get("vy_mps"), rows.get("heading_rad"))
    res["impact"] = hit
    roll = rows.get("roll_rad")
    if roll is not None and np.isfinite(roll).any():
        res["roll_max_deg"] = float(np.degrees(np.nanmax(np.abs(roll))))
    if log:
        nodes = _list(log.get("nodes"))
        top = max(nodes, key=lambda n: n[2], default=None)
        res["node_speed_max_mps"] = top[2] if top else None
        res["node_speed_max_name"] = top[0] if top else None
        res["diverged_first"] = [d[0] for d in _list(log.get("diverged"))[:5]]
        res["nan"] = log.get("nan_s") is not None
        # The log freezes its ring when a node turns NaN or passes the runaway speed (1000 m/s by default).
        res["frozen_by"] = log.get("frozen_by")
        broken = _list(log.get("broken"))
        res["beams_broken"] = len(broken)
        chassis = [n[0] for n in nodes if n[0].startswith("pay")]
        moved = displacements(log.get("pos0") or {}, log.get("pos1") or {}, chassis)
        parts = {}
        for name, d in moved.items():
            part = part_of(name)
            parts[part] = max(parts.get(part, 0.0), d)
        res["moved_m"] = parts
        # Tire nodes turn with their wheel, so the corner's axle nodes show a wheel that came off.
        res["detached"] = sorted(p for p, d in parts.items() if d > DETACHED_M and p not in ("core", "other", "tire"))
        res["camera_moved_m"] = parts.get("camera")
    res["explodes"] = bool((res.get("instability_events") or 0) > 0 or res.get("nan") or res.get("frozen_by"))
    res["finished"] = res["state"] == "done"
    return res


def summarize(folder):
    folder = Path(folder)
    results = []
    for js in sorted(folder.glob("crash-*.json")):
        if js.name.endswith(CRASH_LOG_SUFFIX):
            continue
        record = json.loads(js.read_text(encoding="utf-8"))
        csv_path = js.with_suffix(".csv")
        rows = read_rows(csv_path) if csv_path.is_file() else {}
        log_path = js.with_name(js.stem + CRASH_LOG_SUFFIX)
        log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.is_file() else None
        results.append(evaluate(rows, record, log))
    return results


def _cell(value, fmt):
    return "-" if value is None else format(value, fmt)


def write_summary(results, out):
    lines = ["# Crash runs", "",
             f"Deceleration: the chassis velocity in the ground frame, low-passed at {DECEL_CUTOFF_HZ:g} Hz. The "
             f"contact is where it passes {CONTACT_G:g} g. A part has come off when a node of it moved more than "
             f"{DETACHED_M:g} m against the chassis.", "",
             "| Run | Instability | Speed in (m/s) | Peak (g) | Mean (g) | Rebound | Crush (m) | Roll max (deg) "
             "| Node speed max (m/s) | Beams broken | Detached |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    for r in results:
        hit = r.get("impact") or {}
        lines.append(
            f"| {r['id']} | {r.get('instability_events')} | {_cell(hit.get('speed_in_mps'), '.1f')} | "
            f"{_cell(hit.get('peak_g'), '.0f')} | {_cell(hit.get('mean_g'), '.0f')} | {_cell(hit.get('rebound'), '.2f')} | "
            f"{_cell(hit.get('crush_m'), '.2f')} | {_cell(r.get('roll_max_deg'), '.0f')} | "
            f"{_cell(r.get('node_speed_max_mps'), '.0f')} | {r.get('beams_broken', '-')} | "
            f"{', '.join(r.get('detached') or []) or '-'} |")
    notes = [f"- {r['id']}: the run did not finish. State {r.get('state')}: {r.get('message')}" for r in results
             if not r.get("finished", True)]
    notes += [f"- {r['id']}: {r['impact']['error']}" for r in results if (r.get("impact") or {}).get("error")]
    notes += [f"- {r['id']}: the crash log can be incomplete. {r['crash_log_error']}" for r in results
              if r.get("crash_log_error")]
    if notes:
        lines += ["", *notes]
    Path(out).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="python -m beamng.drive.crash", description="Summarize the crash runs in a folder.")
    p.add_argument("folder", type=Path)
    args = p.parse_args(argv)
    if not args.folder.is_dir():
        p.error(f"{args.folder} is not a folder")
    results = summarize(args.folder)
    write_summary(results, args.folder / "crash_summary.md")
    (args.folder / "crash_summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8",
                                                    newline="\n")
    print((args.folder / "crash_summary.md").read_text(encoding="utf-8"))
    return 2 if any(r["explodes"] or not r["finished"] for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
