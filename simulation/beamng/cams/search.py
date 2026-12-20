import math

import numpy as np

from beamng.cams.geometry import Z, fov_y_from_x, pinhole, smooth_damp, unit
from beamng.humandriver import showcase

CAR_LEN = 2.9  # m, bumper to wing, for the fill fraction
FRAME_FILL = 0.85


def point_in_poly(pt, poly):
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def nearest(points, c):
    return float(np.min(np.hypot(*(points - c).T))) if len(points) else math.inf


def path_dist(path, c):
    if len(path) < 2:
        return nearest(path, c)
    a, ab = path[:-1], np.diff(path, axis=0)
    s = np.clip(np.einsum("ij,ij->i", c - a, ab) / np.maximum(np.einsum("ij,ij->i", ab, ab), 1e-12), 0.0, 1.0)
    return float(np.min(np.hypot(*(a + s[:, None] * ab - c).T)))


def lot_inputs(lot, outline, cones):
    lot = lot or showcase.load_lot()
    outline = showcase.lot_outline(lot) if outline is None else np.asarray(outline, float)
    cones = showcase.cones_lot() if cones is None else cones
    cones_w = np.array([showcase.lot_to_world(u, v, lot) for u, v in cones]).reshape(-1, 2)
    return lot, outline, cones_w


def operator_aim(log, ts, z_car, omega=4.0):
    aim, aimv = None, np.zeros(3)
    out = []
    for i, t in enumerate(ts):
        p = np.r_[log.xy(t), z_car]
        v = np.array([log.at("vx", t), log.at("vy", t), 0.0])
        tgt = p + 0.25 * v + Z * 0.3
        if aim is None:
            aim = tgt
        else:
            aim, aimv = smooth_damp(aim, tgt, aimv, omega, ts[i] - ts[i - 1])
        out.append(aim)
    return np.array(out)


def auto_tripod(log, t0, t1, dist=24.0):
    i = np.where((log.t >= t0) & (log.t <= t1))[0]
    k = i[np.argmax(np.abs(log.beta[i]))]
    tc = log.t[k]
    p = log.xy(tc)
    tv = unit(log.xy(tc + 0.1) - log.xy(tc - 0.1))
    left = np.array([-tv[1], tv[0]])
    out = -left if log.r[k] > 0 else left
    return p + dist * unit(0.75 * out + 0.65 * tv), tc


def find_tripod(log, t0, t1, spec, W, H, z_ground, outline=None, cones=None, lot=None):
    lot, outline, cones = lot_inputs(lot, outline, cones)
    te = min(t1, float(log.t[-1]))
    # The pan spring warms up over the 1.5 s before the window, as the shot does.
    tw = max(0.0, t0 - 1.5)
    cf = spec.get("check_from", t0)
    if cf > te + 1e-9:
        raise ValueError(f"check_from {cf} s is after the end of the window at {te} s")
    tall = np.arange(tw, te + 1e-9, 0.04)
    if not len(tall) or tall[-1] < cf - 1e-9:
        tall = np.r_[tall, max(cf, tw)]
    ts = tall[tall >= cf - 1e-9]
    zc = z_ground + 0.35
    car = np.c_[[log.xy(t) for t in ts], np.full(len(ts), zc)]
    hd = np.array([np.interp(t, log.t, log.h) for t in ts])
    fwd = np.c_[np.cos(hd), np.sin(hd), np.zeros(len(ts))]
    aim = operator_aim(log, tall, zc, spec.get("omega", 4.0))[-len(ts):]
    path = np.c_[log.x[::10], log.y[::10]]
    pa = log.xy(spec["anchor_t"])
    ha = float(np.interp(spec["anchor_t"], log.t, log.h))
    best = None
    for r in np.arange(spec["r"][0], spec["r"][1] + 1e-9, 1.0):
        for b in np.arange(spec["bearing"][0], spec["bearing"][1] + 1e-9, 5.0):
            a = ha + math.radians(b)
            c2 = pa + r * np.array([math.cos(a), math.sin(a)])
            if not point_in_poly(showcase.world_to_lot(*c2, lot), outline):
                continue
            if path_dist(path, c2) < spec.get("clear", 2.5) or nearest(cones, c2) < 1.5:
                continue
            C = np.r_[c2, z_ground + spec["h"]]
            dist = np.linalg.norm(car[:, :2] - c2, axis=1)
            dref = float(np.hypot(*(c2 - pa))) if spec.get("fill_at") == "anchor" else float(np.median(dist))
            fov_x = math.degrees(2 * math.atan(CAR_LEN / (2 * spec["fill"] * dref)))
            fov_x = min(max(fov_x, 6.0), 75.0)
            tx = math.tan(math.radians(fov_x) / 2) * FRAME_FILL
            ty = math.tan(math.radians(fov_y_from_x(fov_x, W, H)) / 2) * FRAME_FILL
            if not all(in_frame(C, aim[k], (car[k] + 1.5 * fwd[k], car[k] - 1.4 * fwd[k], car[k] + Z * 0.75), tx, ty)
                       for k in range(len(ts))):
                continue
            ld = np.log(dist)
            cost = abs(math.log(dref / spec["d_pref"])) + 0.7 * float(np.std(ld))
            if best is None or cost < best["cost"]:
                best = {"cost": round(cost, 3), "tripod": C.tolist(), "fov_x": round(fov_x, 2),
                        "omega": spec.get("omega", 4.0),
                        "lot_uv": showcase.world_to_lot(*c2, lot).round(2).tolist(), "r": float(r),
                        "bearing_deg": float(b),
                        "dist_m": [round(float(dist.min()), 1), round(float(dref), 1), round(float(dist.max()), 1)]}
    return best


def in_frame(pos, aim, points, tx, ty):
    return all(z >= 0.5 and abs(x) <= tx and abs(y) <= ty for z, x, y in pinhole(pos, unit(aim - pos), points))


def find_passby(log, t0, t1, spec, z_ground, outline=None, cones=None, lot=None):
    lot, outline, cones = lot_inputs(lot, outline, cones)
    i = np.where((log.t >= t0 + 0.3 * (t1 - t0)) & (log.t <= t1 - 0.3 * (t1 - t0)))[0]
    if not len(i):
        i = np.array([int(np.argmin(np.abs(log.t - (t0 + t1) / 2)))])
    if spec.get("anchor_t") is not None:
        k = int(np.argmin(np.abs(log.t - spec["anchor_t"])))
    else:
        k = int(i[np.argmax(log.speed[i])])
    tc = float(log.t[k])
    P = log.xy(tc)
    h = unit(log.xy(tc + 0.1) - log.xy(tc - 0.1))
    n = np.array([-h[1], h[0]])
    path = np.c_[log.x[::5], log.y[::5]]
    best = None
    for side in (1, -1):
        for lat in np.arange(2.0, 4.01, 0.25):
            for al in np.arange(-4.0, 4.01, 0.5):
                c2 = P + side * lat * n + al * h
                if not point_in_poly(showcase.world_to_lot(*c2, lot), outline):
                    continue
                if path_dist(path, c2) < 1.6 or nearest(cones, c2) < 0.5:
                    continue
                # A foreground cone sits between the lens and the line, 0.5 to 2 m from the lens.
                rel = cones - c2
                toward = rel @ (-side * n)
                fg = (np.hypot(*rel.T) < 2.0) & (np.hypot(*rel.T) > 0.5) & (toward > 0.3)
                cost = lat + 0.3 * abs(al) - (2.0 if fg.any() else 0.0)
                if best is None or cost < best["cost"]:
                    best = {"cost": round(float(cost), 2), "tripod": [float(c2[0]), float(c2[1]),
                                                                       z_ground + spec.get("h", 0.3)],
                            "pass_t": round(tc, 2), "pass_speed_mps": round(float(log.speed[k]), 1),
                            "lot_uv": showcase.world_to_lot(*c2, lot).round(2).tolist(), "lateral_m": float(lat),
                            "foreground_cone": bool(fg.any())}
    return best
