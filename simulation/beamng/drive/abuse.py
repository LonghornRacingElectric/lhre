"""Pass criteria for the abuse runs, from their CSV and JSON.

A run passes when no front wheel turns past its lock by more than the steer stop margin plus 1 deg, no rear wheel
turns more than 3 deg, no wheel shakes about its kingpin by
more than 2 deg while the steering input moves smoothly, no upright turns inside out, the game logs no instability, no
wheel lifts more than 15 mm, and the yaw rate after a power step settles in about one cycle. In the cone run the
bodywork must touch the cone before the cone is 0.1 m inside the nose.
"""
import csv
import json
import math
from pathlib import Path

# A front wheel may turn past the lock as far as the steer stop lets it: the stop margin plus the 1 deg of give that
# the generator tests allow under the peak kingpin moment. The rear wheels have no lock.
STOP_GIVE_DEG = 1.0
REAR_LIMIT_DEG = 3.0
HOP_LIMIT_M = 0.015
# Shake: the road wheel angle about its trend, checked only while the handwheel follows its own trend within 2 deg.
# A hold and a smooth ramp both count. A fast step does not, because the wheel follows it.
WOBBLE_LIMIT_DEG = 2.0
WOBBLE_TREND_S = 0.25
HANDWHEEL_STILL_DEG = 2.0
# The bodywork may let the cone 0.1 m inside its outline before the first contact.
CONE_INSIDE_LIMIT_M = 0.1
# After a power step the yaw-rate swing one full cycle later must be at most this share of the first swing.
YAW_DECAY_LIMIT = 0.3
YAW_SWING_MIN_RADPS = 0.03
YAW_WINDOW_S = 3.0
YAW_TREND_S = 0.5
WHEELS = ("FL", "FR", "RL", "RR")
CRASH_LOG_SUFFIX = ".crashlog.json"


def nose_reach_m():
    """How far the bodywork shell reaches ahead of the vehicle position, which is the sprung CG in x."""
    from beamng.generator import build as b
    from beamng.generator.model import load_car
    car = load_car()
    front = max(box["max"][0] for box in b.shell_boxes().values())
    return front - float(car.sprung.cg[0])


def front_margin_deg():
    from beamng.generator import build as b
    return b.STEER_STOP_MARGIN_DEG + STOP_GIVE_DEG


def road_wheel_lock_deg():
    from beamng.generator import build as b
    from beamng.generator.model import load_car
    car = load_car()
    steer = b._steering(car, b._suspension(car))
    return math.degrees(max(steer["inner_angle"], steer["outer_angle"]))


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    out = []
    for r in rows:
        row = {}
        for k, v in r.items():
            try:
                row[k] = float(v)
            except (TypeError, ValueError):
                row[k] = v
        out.append(row)
    return out


def _num(row, key):
    v = row.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return None if math.isnan(v) else float(v)


def yaw_decay(t, r, t_on):
    """First swing and the swing one cycle later of the yaw rate after t_on, with the slow trend removed."""
    idx = [i for i, ti in enumerate(t) if t_on <= ti <= t_on + YAW_WINDOW_S]
    if len(idx) < 5:
        return None, None
    dt = (t[idx[-1]] - t[idx[0]]) / max(len(idx) - 1, 1)
    half = max(int(round(0.5 * YAW_TREND_S / max(dt, 1e-9))), 1)
    hp = []
    for i in idx:
        window = r[max(i - half, 0):i + half + 1]
        hp.append(r[i] - sum(window) / len(window))
    ext = []
    for k in range(1, len(hp) - 1):
        if (hp[k] - hp[k - 1]) * (hp[k + 1] - hp[k]) <= 0 and abs(hp[k]) >= YAW_SWING_MIN_RADPS:
            if ext and (ext[-1] > 0) == (hp[k] > 0):
                if abs(hp[k]) > abs(ext[-1]):
                    ext[-1] = hp[k]
            else:
                ext.append(hp[k])
    if not ext:
        return 0.0, 0.0
    return abs(ext[0]), abs(ext[2]) if len(ext) > 2 else 0.0


def yaw_ripple(t, r, t_on):
    """RMS of the yaw rate about its 0.5 s moving mean, from 1 s after t_on to the end of the yaw window.

    A player feels a steady ripple under power even when the first swing dies. The check reports it but does not
    fail on it.
    """
    idx = [i for i, ti in enumerate(t) if t_on + 1.0 <= ti <= t_on + YAW_WINDOW_S]
    if len(idx) < 5:
        return None
    dt = (t[idx[-1]] - t[idx[0]]) / max(len(idx) - 1, 1)
    half = max(int(round(0.5 * YAW_TREND_S / max(dt, 1e-9))), 1)
    trend = _moving_mean(r, half)
    return math.sqrt(sum((r[i] - trend[i]) ** 2 for i in idx) / len(idx))


def _moving_mean(values, half):
    out = []
    for i in range(len(values)):
        window = values[max(i - half, 0):i + half + 1]
        out.append(sum(window) / len(window))
    return out


def wobble(t, steer, absmax, handwheel, t0):
    """Largest road wheel angle about its trend after t0, where the handwheel stays within 2 deg of its own trend."""
    if len(t) < 3:
        return 0.0
    dt = (t[-1] - t[0]) / (len(t) - 1)
    half = max(int(round(0.5 * WOBBLE_TREND_S / max(dt, 1e-9))), 1)
    trend = _moving_mean(steer, half)
    hw_off = [abs(h - m) for h, m in zip(handwheel, _moving_mean(handwheel, half), strict=True)]
    worst = 0.0
    for i, ti in enumerate(t):
        if ti < t0:
            continue
        if max(hw_off[max(i - half, 0):i + half + 1]) > HANDWHEEL_STILL_DEG:
            continue
        worst = max(worst, abs(steer[i] - trend[i]), absmax[i] - abs(trend[i]))
    return worst


def evaluate(rows, record, lock_deg, margin_deg=None):
    margin_deg = front_margin_deg() if margin_deg is None else margin_deg
    params = record.get("params", {})
    t0 = params.get("event_s", 0.5)
    rows = [r for r in rows if r.get("phase") == "maneuver"]
    t = [r["t_s"] for r in rows]
    res = {"id": record.get("id"), "state": record.get("status", {}).get("state"),
           "instability_events": record.get("instability_events"), "failures": []}
    if not rows:
        res["failures"].append("no maneuver rows")
        res["pass"] = False
        return res
    for w in WHEELS:
        limit = lock_deg + margin_deg if w.startswith("F") else REAR_LIMIT_DEG
        steer = [_num(r, f"steer_{w}_absmax_deg") for r in rows]
        road = [abs((_num(r, f"steer_{w}_deg") or 0.0) + (_num(r, f"hubtoe_{w}_deg") or 0.0)) for r in rows]
        peak = max([abs(x) for x in steer if x is not None] + road + [0.0])
        res[f"steer_{w}_max_deg"] = peak
        if peak > limit:
            res["failures"].append(f"{w} turned {peak:.1f} deg, beyond {limit:.1f} deg")
        mean = [_num(r, f"steer_{w}_deg") or 0.0 for r in rows]
        shake = wobble(t, mean, [abs(x) if x is not None else 0.0 for x in steer],
                       [_num(r, "handwheel_deg") or 0.0 for r in rows], t0)
        res[f"wobble_{w}_deg"] = shake
        if shake > WOBBLE_LIMIT_DEG:
            res["failures"].append(f"{w} shook {shake:.1f} deg")
        if any((_num(r, f"inv_{w}") or 0.0) > 0 for r in rows):
            res["failures"].append(f"{w} upright turned inside out")
        z = [_num(r, f"wcz_{w}_m") for r in rows]
        ref = sorted(zi for ti, zi in zip(t, z, strict=True) if zi is not None and ti < t0)
        if ref:
            zref = ref[len(ref) // 2]
            hop = max(zi - zref for zi in z if zi is not None)
            res[f"hop_{w}_m"] = hop
            if hop > HOP_LIMIT_M:
                res["failures"].append(f"{w} lifted {hop * 1000:.0f} mm")
    if (record.get("instability_events") or 0) > 0:
        res["failures"].append(f"{record['instability_events']} instability events")
    if res["state"] not in (None, "done"):
        res["failures"].append(f"run {res['state']}")
    heading = [r["heading_rad"] for r in rows if isinstance(r.get("heading_rad"), float)]
    if heading:
        turn = 0.0
        for a, b in zip(heading, heading[1:], strict=False):
            turn += (b - a + math.pi) % (2 * math.pi) - math.pi
        res["heading_change_deg"] = math.degrees(turn)
    res["yaw_rate_max_radps"] = max(abs(r["yaw_rate_radps"]) for r in rows)
    res["ay_max_mps2"] = max(abs(_num(r, "ay_mps2") or 0.0) for r in rows)
    if params.get("cone"):
        cone = record.get("cone") or {}
        # The game engine side logs the gap from the car to the cone in the first frame that the cone moved.
        gap = (cone.get("first_motion") or {}).get("gap_m")
        res["cone_gap_m"] = gap
        if cone.get("start") and cone.get("end"):
            res["cone_moved_m"] = math.dist(cone["start"][:2], cone["end"][:2])
        reach = record.get("nose_reach_m", nose_reach_m())
        res["nose_reach_m"] = reach
        if gap is None:
            res["failures"].append("the car never touched the cone")
        elif gap < reach - CONE_INSIDE_LIMIT_M:
            res["failures"].append(f"the cone was {reach - gap:.2f} m inside the nose at the first contact")
    if params.get("yaw_check"):
        t_on = min(p["t_s"] for p in params["pedals"])
        yaw = [r["yaw_rate_radps"] for r in rows]
        a1, a3 = yaw_decay(t, yaw, t_on)
        res["yaw_swing_first_radps"], res["yaw_swing_next_radps"] = a1, a3
        res["yaw_ripple_radps"] = yaw_ripple(t, yaw, t_on)
        if a1 and a3 > YAW_DECAY_LIMIT * a1:
            res["failures"].append(f"yaw swing {a3:.2f} rad/s one cycle after {a1:.2f} rad/s")
    res["pass"] = not res["failures"]
    return res


def summarize(folder, lock_deg=None, margin_deg=None):
    folder = Path(folder)
    lock_deg = road_wheel_lock_deg() if lock_deg is None else lock_deg
    margin_deg = front_margin_deg() if margin_deg is None else margin_deg
    results = []
    for js in sorted(folder.glob("abuse-*.json")):
        if js.name.endswith(CRASH_LOG_SUFFIX):
            continue
        record = json.loads(js.read_text(encoding="utf-8"))
        csv_path = js.with_suffix(".csv")
        rows = read_rows(csv_path) if csv_path.is_file() else []
        results.append(evaluate(rows, record, lock_deg, margin_deg))
    return results


def write_summary(results, out, lock_deg, margin_deg=None):
    margin_deg = front_margin_deg() if margin_deg is None else margin_deg
    lines = ["# Abuse runs", "",
             f"Front limit {lock_deg + margin_deg:.1f} deg (lock {lock_deg:.1f} deg plus {margin_deg:g} deg). "
             f"Rear limit {REAR_LIMIT_DEG:g} deg. Shake limit {WOBBLE_LIMIT_DEG:g} deg. "
             f"Wheel lift limit {HOP_LIMIT_M * 1000:g} mm.", "",
             "| Run | Pass | Front steer max (deg) | Rear steer max (deg) | Shake max (deg) | Lift max (mm) | Instability "
             "| Heading change (deg) | Failures |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    for r in results:
        front = max(r.get("steer_FL_max_deg", 0), r.get("steer_FR_max_deg", 0))
        rear = max(r.get("steer_RL_max_deg", 0), r.get("steer_RR_max_deg", 0))
        hop = max([r.get(f"hop_{w}_m", 0) for w in WHEELS]) * 1000
        shake = max([r.get(f"wobble_{w}_deg", 0) for w in WHEELS])
        lines.append(f"| {r['id']} | {'yes' if r.get('pass') else 'no'} | {front:.1f} | {rear:.1f} | {shake:.1f} | {hop:.0f} | "
                     f"{r.get('instability_events')} | {r.get('heading_change_deg', 0):.0f} | {'; '.join(r['failures'])} |")
    Path(out).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="python -m beamng.drive.abuse", description="Check the abuse runs in a folder.")
    p.add_argument("folder", type=Path)
    args = p.parse_args(argv)
    if not args.folder.is_dir():
        p.error(f"{args.folder} is not a folder")
    lock = road_wheel_lock_deg()
    results = summarize(args.folder, lock)
    write_summary(results, args.folder / "abuse_summary.md", lock)
    (args.folder / "abuse_summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8", newline="\n")
    print((args.folder / "abuse_summary.md").read_text(encoding="utf-8"))
    return 0 if all(r.get("pass") for r in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
