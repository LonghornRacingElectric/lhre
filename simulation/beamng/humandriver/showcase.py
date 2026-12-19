import csv
import json
import math
from pathlib import Path

import numpy as np
import yaml

from beamng.course import areas as course_areas
from beamng.course import line as course_line

DATA = Path(__file__).resolve().parent / "data"
COURSE_FILE = DATA / "showcase.yaml"
LINE_FILE = DATA / "showcase_line.csv"
LOT_FILE = DATA / "showcase_lot.json"
GAINS_FILE = DATA / "showcase_gains.json"

LEVEL, MODEL, CONFIG, AREA_Z = "hirochi_raceway", "lhr_orion", "drive_day_1208", 52.0
SLIDE_SECTIONS = ("S1", "keyhole", "N1", "east")


def zone(section, lo, hi, mode, beta, vsc, cut, bias=0.0):
    return {"tag": section, "lo": lo, "hi": hi, "mode": mode, "beta": beta, "vsc": vsc, "cut": cut, "bias": bias}


SLIDE_SETS = {
    "showcase": [zone("keyhole", 0.6, 0.95, 1, 18, 1.1, 2.0, -0.25), zone("S1", 0.45, 0.68, 1, 18, 1.1, 2.0, 0.4),
                 zone("N1", 0.45, 0.68, 1, 9, 1.05, 1.5, 0.4)],
}


def load_lot(path=LOT_FILE):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def placement(lot=None):
    lot = lot or load_lot()
    ang, u0, v0 = lot["angle_rad"], lot["u0_m"], lot["v0_m"]
    c, s = math.cos(ang), math.sin(ang)
    return course_areas.Placement(c * u0 - s * v0, s * u0 + c * v0, ang, 3.0, True, 0)


def lot_axes(lot=None):
    a = (lot or load_lot())["angle_rad"]
    return np.array([math.cos(a), math.sin(a), 0.0]), np.array([-math.sin(a), math.cos(a), 0.0])


def lot_to_world(u, v, lot=None):
    lot = lot or load_lot()
    a, u0, v0 = lot["angle_rad"], lot["u0_m"], lot["v0_m"]
    c, s = math.cos(a), math.sin(a)
    return np.array([c * (u + u0) - s * (v + v0), s * (u + u0) + c * (v + v0)])


def world_to_lot(x, y, lot=None):
    lot = lot or load_lot()
    a, u0, v0 = lot["angle_rad"], lot["u0_m"], lot["v0_m"]
    c, s = math.cos(a), math.sin(a)
    return np.array([c * x + s * y - u0, -s * x + c * y - v0])


def lot_outline(lot=None):
    return np.array((lot or load_lot())["outline_uv_m"], float)


def cone_records(path=COURSE_FILE):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))["lhr_cones"]


def cones_lot(path=COURSE_FILE):
    return np.array([[r["x"], r["y"]] for r in cone_records(path)])


def load_line(path=LINE_FILE):
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    xy = np.array([[float(r["x_m"]), float(r["y_m"])] for r in rows])
    k = np.array([float(r["curvature_per_m"]) for r in rows])
    return xy, k, np.array([r["section"] for r in rows])


def mean_step(xy):
    return float(np.mean(np.hypot(*np.diff(np.vstack([xy, xy[:1]]), axis=0).T)))


def wrap_pad(a, w):
    return np.take(a, np.arange(-w, len(a) + w), mode="wrap")


def periodic_mean(a, w):
    return np.convolve(wrap_pad(a, w), np.ones(w) / w, mode="same")[w:w + len(a)]


def speed_profile(xy, ay, ax, brake, vmax, smooth_m):
    # A curvature smoothed over smooth_m keeps ripples in the line from making the target speed jitter.
    k = np.abs(course_line.curvature(xy))
    ds = mean_step(xy)
    w = max(1, int(round(smooth_m / ds)) | 1)
    k = periodic_mean(k, w)
    v = np.minimum(vmax, np.sqrt(ay / np.maximum(k, 1e-9)))
    n = len(v)
    seg = np.hypot(*(np.roll(xy, -1, axis=0) - xy).T)
    for _ in range(2):
        for i in range(1, 2 * n):
            v[i % n] = min(v[i % n], math.sqrt(v[(i - 1) % n] ** 2 + 2 * ax * seg[(i - 1) % n]))
        for i in range(2 * n - 2, -1, -1):
            v[i % n] = min(v[i % n], math.sqrt(v[(i + 1) % n] ** 2 + 2 * brake * seg[i % n]))
    return v


def side_room(xy, margin=1.3, cones=None):
    if cones is None:
        cones = cone_records()
    P = np.array([[r["x"], r["y"]] for r in cones if r.get("role") in ("boundary", "gate")], float).reshape(-1, 2)
    t = np.roll(xy, -1, 0) - np.roll(xy, 1, 0)
    t /= np.linalg.norm(t, axis=1)[:, None]
    nrm = np.c_[-t[:, 1], t[:, 0]]
    rl, rr = np.full(len(xy), 9.0), np.full(len(xy), 9.0)
    for i, (p, tt, nn) in enumerate(zip(xy, t, nrm, strict=True)):
        d = P - p
        along, lat = d @ tt, d @ nn
        near = np.abs(along) < 2.0
        if (near & (lat > 0)).any():
            rl[i] = lat[near & (lat > 0)].min()
        if (near & (lat < 0)).any():
            rr[i] = -lat[near & (lat < 0)].max()
    return rl - margin, rr - margin


def line_arrays(opts, pl, line=None, cones=None):
    xy, kcol, sections = line if line is not None else load_line()
    ds = mean_step(xy)
    v = speed_profile(xy, opts.ay, opts.ax, opts.brake, opts.vmax, opts.k_smooth_m)
    a = (np.roll(v, -1) ** 2 - v ** 2) / (2 * ds)
    n = len(xy)
    modes = np.zeros(n, int)
    bt, vsc, cut, eoff = np.zeros(n), np.zeros(n), np.zeros(n), np.zeros(n)
    if opts.slides:
        for z in SLIDE_SETS[opts.slide_set]:
            ix = np.where(sections == z["tag"])[0]
            sel = ix[int(z["lo"] * len(ix)):int(z["hi"] * len(ix))]
            modes[sel], bt[sel], vsc[sel], cut[sel] = z["mode"], z["beta"], z["vsc"], z["cut"]
            turn = np.sign(np.mean(kcol[sel]))
            # The aim holds a little past the zone, while the car still drifts out.
            tail = np.arange(sel[-1] + 1, sel[-1] + 1 + int(round(opts.bias_tail_m / ds))) % n
            eoff[np.r_[sel, tail]] = turn * z["bias"]
    # Ramp the aim in and out over about 12 m, so the target never steps.
    eoff = periodic_mean(eoff, int(round(12.0 / ds)) | 1)
    if opts.room_clip:
        room_l, room_r = side_room(xy, cones=cones)
        eoff = np.clip(eoff, -np.maximum(room_r, 0), np.maximum(room_l, 0))
    world = np.array([pl.apply(x, y) for x, y in xy])
    return {"x": [round(float(x), 3) for x in world[:, 0]], "y": [round(float(y), 3) for y in world[:, 1]],
            "k": [round(float(k), 5) for k in kcol], "v": [round(float(x), 3) for x in v],
            "a": [round(float(x), 3) for x in a], "m": [int(m) for m in modes], "bt": bt.tolist(),
            "vsc": vsc.tolist(), "cut": cut.tolist(), "eoff": [round(float(x), 3) for x in eoff], "ds": ds}, v


def gsmooth(a, sigma_pts):
    w = int(round(4 * sigma_pts))
    if w < 1:
        return np.array(a, float)
    k = np.exp(-0.5 * (np.arange(-w, w + 1) / sigma_pts) ** 2)
    k /= k.sum()
    return np.convolve(wrap_pad(a, w), k, mode="same")[w:w + len(a)]


def smooth_line(line, sigma_xy_m, sigma_k_m):
    ds = line["ds"]
    x, y = np.array(line["x"]), np.array(line["y"])
    k_raw = np.array(line["k"])
    xs, ys = gsmooth(x, sigma_xy_m / ds), gsmooth(y, sigma_xy_m / ds)
    dx, dy = (np.roll(xs, -1) - np.roll(xs, 1)) / 2, (np.roll(ys, -1) - np.roll(ys, 1)) / 2
    ddx, ddy = np.roll(xs, -1) - 2 * xs + np.roll(xs, 1), np.roll(ys, -1) - 2 * ys + np.roll(ys, 1)
    k = (dx * ddy - dy * ddx) / np.maximum((dx * dx + dy * dy) ** 1.5, 1e-9)
    # Keep the sign convention of the line file's curvature column.
    if np.corrcoef(k, k_raw)[0, 1] < 0:
        k = -k
    k = gsmooth(k, sigma_k_m / ds)
    line["x"] = [round(float(v), 3) for v in xs]
    line["y"] = [round(float(v), 3) for v in ys]
    line["k"] = [round(float(v), 5) for v in k]
    return float(np.corrcoef(k, k_raw)[0, 1]), float(np.max(np.hypot(xs - x, ys - y)))


def room_push(max_push_m, margin_m, ds_m, xy=None, cones=None):
    if xy is None:
        xy = load_line()[0]
    rl, rr = side_room(xy, margin_m, cones=cones)
    s = np.zeros(len(xy))
    both = (rl < 0) & (rr < 0)
    s[both] = (rl[both] - rr[both]) / 2
    left = (rl < 0) & ~both
    s[left] = -np.minimum(-rl[left], 0.5 * np.maximum(rr[left], 0))
    right = (rr < 0) & ~both
    s[right] = np.minimum(-rr[right], 0.5 * np.maximum(rl[right], 0))
    s = np.clip(s, -max_push_m, max_push_m)
    return periodic_mean(s, int(round(8.0 / ds_m)) | 1)


def profile_lap_s(line, v):
    n = len(v)
    return float(sum(math.hypot(line["x"][(k + 1) % n] - line["x"][k], line["y"][(k + 1) % n] - line["y"][k])
                     / max((v[k] + v[(k + 1) % n]) / 2, 0.5) for k in range(n)))
