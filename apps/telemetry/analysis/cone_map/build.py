"""Join the sightings of all clips into one cone map: fit, align, cluster, classify and write the course YAML.

    py cone_map.build --session d93=work/GX010162.det.npz --session d99=work/GX010169.det.npz:gopro \\
        --old-course cota_lot_e_2026_12_08.yaml --out out/

The command writes cones.json (every cone with its statistics), the course
YAML, sessions.json (the fitted camera numbers and alignments) and
sightings.npz (every sighting on the ground, for plots and the review page).
See README.md. `py` runs Python with -I (overlay_video/README.md,
"Pipeline").
"""

import argparse
import hashlib
import json
import math
import os
import sys

import numpy as np
import yaml

from cone_map import calibrate, classify, cluster, course, detect, refine
from cone_map import camera as cam

NEAR_M = (2.5, 9.0)          # ranges used to place cones
SHAPE_M = (2.5, 7.0)         # ranges used to measure a cone's height and width
MIN_HEIGHT_M = 0.12          # lower sightings are noise or a cone's edge
PEAK_MIN = 3.0               # weighted sightings under a cone, at least
PEAK_SIGMA_M = 0.2
PEAK_SEP_M = 0.8             # closer peaks are one cone: real cones stood farther apart, pointers aside
ASSIGN_M = 0.8
MIN_MATCHED = 1 / 3            # of a moved session's cones. On 12/08/2026 the GoPro-GPS session matched 153 of 348


def strong_sessions(n_sessions):
    """How many sessions must see a cone for high confidence: 3, or all of them in a build of fewer than 3.

    With 1 or 2 sessions no cone could reach 3, so no cone would be high and the copy check (low) would never
    run. The 12/08/2026 build has 5 sessions, so it uses 3.
    """
    return min(3, n_sessions)


def load_session(path, gps="car"):
    """Sightings, track, camera and raw arrays of one .det.npz. gps names the GPS that gave its track."""
    d = np.load(path)
    # process.py records its --gps. An older file has none, and the :gopro suffix alone says it.
    made = str(d["gps"]) if "gps" in d.files else None
    if made is not None and made != gps:
        raise ValueError(f"{path} was made with --gps {made}, but the session says {gps}. "
                         f"Give it as NAME={path}{':gopro' if made == 'gopro' else ''}")
    sight = {k: d[k] for k in ("u", "v", "top_u", "top_v", "left_u", "left_v", "right_u", "right_v", "low_u", "low_v",
                               "t", "px_w", "px_h")}
    if "hue" in d:
        # Leave out the red ground paint.
        keep = ~detect.paint_like(d["hue"], d["val"])
        sight = {k: v[keep] for k, v in sight.items()}
    track = (d["track_t"], d["track_e"], d["track_n"], d["heading_t"], d["heading"])
    camera = cam.Camera(up_cam=tuple(d["up_cam"]), size=(1352, 760), focal_px=float(d["focal_px"]),
                        antenna_xy=cam.antenna_xy(gps), yaw_deg=float(d["yaw_deg"]))
    sight["ax"], sight["ay"] = calibrate.motion(*track, sight["t"])
    return sight, track, camera, d


def measure(camera, sight, track, params):
    """Ground position, range, height, base width and the base offset of each sighting, with params."""
    car_pose = calibrate.poses(sight, track, params)
    lh = calibrate.height(camera, params)
    e, n, rng = calibrate.ground(camera, calibrate.rays(camera, sight, params), car_pose, lh)
    top = calibrate.rays(camera, sight, params, "top_u", "top_v")
    base = calibrate.rays(camera, sight, params)
    hb, ht = np.hypot(base[:, 0], base[:, 1]), np.hypot(top[:, 0], top[:, 1])
    height = lh + rng / np.maximum(ht, 1e-9) * top[:, 2]
    le, ln, _ = calibrate.ground(camera, calibrate.rays(camera, sight, params, "left_u", "left_v"), car_pose, lh)
    re_, rn, _ = calibrate.ground(camera, calibrate.rays(camera, sight, params, "right_u", "right_v"), car_pose, lh)
    we, wn, _ = calibrate.ground(camera, calibrate.rays(camera, sight, params, "low_u", "low_v"), car_pose, lh)
    # The foot of the top: the top's direction at the base's range. A tipped cone beside a standing one moves the
    # low centroid away from it.
    ph = car_pose[2]
    fx, fy = top[:, 0] / np.maximum(ht, 1e-9) * rng, top[:, 1] / np.maximum(ht, 1e-9) * rng
    le0, ln0 = camera.lens_world(car_pose)
    foot_e = le0 + np.cos(ph) * fx - np.sin(ph) * fy
    foot_n = ln0 + np.sin(ph) * fx + np.cos(ph) * fy
    del hb
    return {"e": e, "n": n, "range_m": rng, "height_m": height, "width_m": np.hypot(re_ - le, rn - ln),
            "low_de": we - foot_e, "low_dn": wn - foot_n, "ant_e": car_pose[0], "ant_n": car_pose[1]}


def coarse_shifts(ref_e, ref_n, e, n, reach_m=8.0, cell_m=0.25, count=5):
    """Up to `count` translations within +/- reach_m that put the most cones of (e, n) on reference cones.

    Each pair of a cone and a reference cone votes for the difference between them. The 0.5 m squares with the
    most votes win, best first. Returns [] when no pair is within reach_m.
    """
    de = (ref_e[None] - e[:, None]).ravel()
    dn = (ref_n[None] - n[:, None]).ravel()
    ok = (np.abs(de) < reach_m) & (np.abs(dn) < reach_m)
    if not ok.any():
        return []
    edges = np.arange(-reach_m, reach_m + cell_m / 2, cell_m)
    h, _, _ = np.histogram2d(de[ok], dn[ok], bins=(edges, edges))
    h2 = h[:-1, :-1] + h[1:, :-1] + h[:-1, 1:] + h[1:, 1:]        # 2 x 2 cells: a peak on an edge is not split
    top = np.argsort(h2, axis=None)[::-1][:count]
    return [(float(edges[i + 1]), float(edges[j + 1])) for i, j in zip(*np.unravel_index(top, h2.shape), strict=True)]


def shift_to(ref_e, ref_n, e, n, radius=(3.0, 2.0, 1.0, 0.7, 0.5)):
    """The translation that moves cone set (e, n) onto the reference cones, and the number of cones that match.

    Nearest-neighbour medians, repeated with a smaller radius. The cones are 1 m to 2 m apart, so from a start
    more than about 1 m off the nearest neighbours are the wrong cones. The steps start from no shift and from
    each of coarse_shifts, and the result with the most matched cones wins.
    """
    if len(e) == 0 or len(ref_e) == 0:
        return 0.0, 0.0, 0
    best = None
    for de, dn in [(0.0, 0.0), *coarse_shifts(ref_e, ref_n, e, n)]:
        ok = np.zeros(len(e), bool)
        for r in radius:
            d = np.hypot((e + de)[:, None] - ref_e[None], (n + dn)[:, None] - ref_n[None])
            k = np.argmin(d, axis=1)
            ok = d[np.arange(len(e)), k] < r
            if ok.sum() < 5:
                break
            de += float(np.median(ref_e[k[ok]] - (e + de)[ok]))
            dn += float(np.median(ref_n[k[ok]] - (n + dn)[ok]))
        if best is None or ok.sum() > best[2]:
            best = (de, dn, int(ok.sum()))
    return best


def align_sessions(per, log=print):
    """Move the sessions without car GPS onto the cones of the sessions with it. Changes `per` in place.

    Refuses a session that would move but matches fewer than MIN_MATCHED of its cones: a weak match gives a
    wrong shift, and then each cone of that session is in the map twice.
    """
    good = [k for k, s in per.items() if s["gps"] == "car"]
    if not good:
        return
    ref = {k: np.concatenate([per[g]["m"][k] for g in good]) for k in ("e", "n", "height_m")}
    re_, rn_ = session_cones(ref, np.concatenate([per[g]["w"] for g in good]))
    if len(re_) == 0:
        raise ValueError(f"the car-GPS sessions ({', '.join(good)}) give no cones, so no session can be aligned. "
                         "Check their sightings: each needs weight above 0 and a height above MIN_HEIGHT_M")
    for name, s in per.items():
        pe, pn = session_cones(s["m"], s["w"])
        de, dn, matched = shift_to(re_, rn_, pe, pn)
        s["offset_to_reference"] = (de, dn, matched)
        if s["gps"] == "car":
            log(f"{name}: {de:+.2f} m east, {dn:+.2f} m north from the joint car-GPS cones ({matched} cones)")
            continue
        need = max(5, math.ceil(MIN_MATCHED * len(pe)))
        if matched < need:
            raise ValueError(f"{name}: only {matched} of its {len(pe)} cones match the car-GPS cones (need {need}), "
                             "so it cannot be moved onto them. Check its sync and the --gopro-lag-s of cone_map.process")
        s["shift"] = (de, dn)
        for k, v in (("e", de), ("n", dn), ("ant_e", de), ("ant_n", dn)):
            s["m"][k] = s["m"][k] + v
        log(f"{name}: moved by {de:+.2f} m east, {dn:+.2f} m north onto the car-GPS sessions "
            f"({matched} of {len(pe)} cones)")


def session_cones(m, w):
    keep = (w > 0) & (m["height_m"] > MIN_HEIGHT_M)
    pe, pn, _ = cluster.peaks(m["e"][keep], m["n"][keep], w[keep], sigma=PEAK_SIGMA_M, min_weight=PEAK_MIN,
                              min_sep=PEAK_SEP_M)
    return pe, pn


def set_base_offset_dir(c):
    """Give a wide-base pointer the direction of its blob's low centroid, or no direction when the offset is small."""
    c.pop("pointer_dir", None)
    c.pop("pointer_source", None)
    de, dn = c.get("low_offset", (0.0, 0.0))
    if math.hypot(de, dn) > 0.05:
        # The low centroid leans toward the tipped cone. The tip points from there to the standing cone.
        c["pointer_dir"] = math.atan2(-dn, -de)
        c["pointer_source"] = "base offset of the merged blob"


def fit_cache_key(path, camera):
    """The fit cache key. It holds everything that the fitted values depend on, the lens and the focal length too."""
    return (f"{os.path.abspath(path)}|{os.path.getmtime(path):.0f}|{','.join(calibrate.PARAMS)}|"
            f"fixed {','.join(calibrate.FIXED_IN_BUILD)}|antenna {camera.antenna_xy}|lens {camera.lens_xyz}|"
            f"focal {camera.focal_px}")


def reference_lap(tracks, georef_bearing, gate_x=6.0, half_width=3.0):
    """The path of one full lap, from the first two forward crossings of the start line x = gate_x (course frame).

    Raises ValueError when no track has a full lap. The whole track is no lap, and the cones would get a wrong
    order along the course.
    """
    for _, te, tn in tracks:
        x, y = course.enu_to_course(te, tn, georef_bearing)
        cross = np.flatnonzero((x[:-1] < gate_x) & (x[1:] >= gate_x) & (np.abs(y[1:]) < half_width))
        if len(cross) >= 2:
            a, b = cross[0], cross[1]
            return te[a:b + 1], tn[a:b + 1]
    raise ValueError(f"no track crosses the start line x = {gate_x} m (|y| < {half_width} m) twice going forward, "
                     "so no session gives a full lap. Add a session with a full lap")


def check_origin(raw, geo, path):
    """Raise ValueError when a .det.npz used another --origin than the course georeference.

    enu_to_course takes east and north from the georeference origin. Another origin would shift every cone of
    the session by the difference. An older file has no origin, and it is not checked.
    """
    if "origin" not in raw.files:
        return
    lat, lon = (float(x) for x in raw["origin"])
    want = (float(geo["origin_lat_deg"]), float(geo["origin_lon_deg"]))
    if abs(lat - want[0]) > 1e-7 or abs(lon - want[1]) > 1e-7:
        raise ValueError(f"{path} used --origin {lat} {lon}, but the course origin is {want[0]} {want[1]}. "
                         f"Run process again with --origin {want[0]} {want[1]}")


def build(sessions, old_course, out, fit=True, do_refine=True, log=print):
    names = [s[0] for s in sessions]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        raise ValueError(f"session names {dup} appear more than once. Give each --session its own NAME")
    with open(old_course, encoding="utf-8") as f:
        old = yaml.safe_load(f)
    geo = old["lhr_georeference"]
    bearing = geo["x_axis_bearing_deg"]
    os.makedirs(out, exist_ok=True)
    cache_path = os.path.join(out, "fit_cache.json")
    cache = json.load(open(cache_path, encoding="utf-8")) if os.path.exists(cache_path) else {}
    per = {}
    for name, path, gps in sessions:
        sight, track, camera, raw = load_session(path, gps)
        check_origin(raw, geo, path)
        params = calibrate.Params()
        key = fit_cache_key(path, camera)
        if fit and key in cache:
            params = calibrate.Params(**cache[key])
            log(f"{name}: fitted values from the cache: {params}")
        elif fit:
            params, _ = calibrate.fit(camera, sight, track, fixed=calibrate.FIXED_IN_BUILD,
                                      log=lambda s, n=name: log(f"{n}: {s}"))
            cache[key] = vars(params)
        m = measure(camera, sight, track, params)
        w = calibrate.weights_for(m["range_m"], NEAR_M)
        per[name] = {"sight": sight, "track": track, "camera": camera, "params": params, "m": m, "w": w, "gps": gps,
                     "shift": (0.0, 0.0)}
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=1)
    align_sessions(per, log)
    names = list(per)
    allm = {k: np.concatenate([per[s]["m"][k] for s in names]) for k in per[names[0]]["m"]}
    w = np.concatenate([per[s]["w"] for s in names])
    t = np.concatenate([per[s]["sight"]["t"] + 1e5 * i for i, s in enumerate(names)])   # keeps passes apart
    sess = np.concatenate([np.full(len(per[s]["w"]), i) for i, s in enumerate(names)])
    keep = (w > 0) & (allm["height_m"] > MIN_HEIGHT_M)

    def joint_peaks(e, n, weights):
        pe_, pn_, _ = cluster.peaks(e, n, weights, sigma=PEAK_SIGMA_M, min_weight=PEAK_MIN, min_sep=PEAK_SEP_M)
        return pe_, pn_

    raw_e, raw_n = allm["e"].copy(), allm["n"].copy()
    corr = np.zeros((len(w), 3))
    if do_refine:
        allm["e"], allm["n"], corr = refine.refine(raw_e, raw_n, allm["ant_e"], allm["ant_n"], t,
                                                   np.where(keep, w, 0.0), min_weight=PEAK_MIN)
        for i, s in enumerate(names):
            x = corr[(sess == i) & keep]
            if len(x):
                per[s]["correction"] = {"shift_rms_m": float(np.sqrt(np.mean(x[:, 1] ** 2 + x[:, 2] ** 2))),
                                        "turn_rms_deg": float(np.degrees(np.sqrt(np.mean(x[:, 0] ** 2))))}
                log(f"{s}: pose corrections, RMS {per[s]['correction']['shift_rms_m']:.2f} m and "
                    f"{per[s]['correction']['turn_rms_deg']:.2f} deg")
    pe, pn = joint_peaks(allm["e"][keep], allm["n"][keep], w[keep])
    lab = np.full(len(w), -1)
    lab[keep] = cluster.assign(allm["e"][keep], allm["n"][keep], pe, pn, ASSIGN_M)
    stats = cluster.summarize(allm["e"], allm["n"], t, lab, len(pe), np.where(keep, w, 0) + 1e-9)
    # The same cones from the sightings before the pose correction: their spread does not depend on the correction.
    stats_raw = cluster.summarize(raw_e, raw_n, t, lab, len(pe), np.where(keep, w, 0) + 1e-9)
    shape_sel = (allm["range_m"] >= SHAPE_M[0]) & (allm["range_m"] <= SHAPE_M[1])
    tracks = []
    for s in names:
        tt, te, tn, _, _ = per[s]["track"]
        de, dn = per[s]["shift"]
        tracks.append((tt + 1e5 * names.index(s), te + de, tn + dn))
    path_t = np.concatenate([x[0] for x in tracks])
    path_e = np.concatenate([x[1] for x in tracks])
    path_n = np.concatenate([x[2] for x in tracks])
    if do_refine and keep.any():
        de_path, dn_path = refine.window_shift(t[keep], corr[keep], path_t)
        path_e, path_n = path_e + de_path, path_n + dn_path
    car_tracks = [tr for s, tr in zip(names, tracks, strict=True) if per[s]["gps"] == "car"]
    lap_e, lap_n = reference_lap(car_tracks or tracks, bearing)
    lap_s = classify.arc_length(lap_e, lap_n)
    cones = []
    for k, st in enumerate(stats):
        if st is None:
            continue
        sel = (lab == k) & shape_sel
        h = float(np.median(allm["height_m"][sel])) if sel.sum() >= 3 else float("nan")
        wd = float(np.median(allm["width_m"][sel])) if sel.sum() >= 3 else float("nan")
        lat = classify.path_sides(st["e"], st["n"], path_t, path_e, path_n)
        side = int(np.sign(np.median(lat))) if len(lat) else 0
        j = int(np.argmin(np.hypot(lap_e - st["e"], lap_n - st["n"])))
        seen = sorted({names[i] for i in np.unique(sess[lab == k])})
        low = (float(np.median(allm["low_de"][sel])), float(np.median(allm["low_dn"][sel]))) if sel.sum() >= 3 else (0, 0)
        cones.append({"src": k, "e": st["e"], "n": st["n"], "sightings": st["sightings"], "passes": st["passes"],
                      "spread_m": st["spread_m"], "spread_raw_m": stats_raw[k]["spread_m"] if stats_raw[k] else None,
                      "height_m": h, "width_m": wd, "shape": classify.shape(h, wd),
                      "size": classify.size(h) if np.isfinite(h) else None,
                      "lateral_m": float(np.median(lat)) if len(lat) else float("nan"), "side": side,
                      "s_m": float(lap_s[j]), "sessions": seen, "low_offset": low,
                      "pass_medians": st["pass_medians"].tolist()})
    for c, conf in zip(cones, classify.confidence([c["e"] for c in cones], [c["n"] for c in cones],
                                                  [c["sessions"] for c in cones],
                                                  strong_sessions=strong_sessions(len(names))), strict=True):
        c["confidence"] = conf
    classify.pair_tipped(cones)
    for c in cones:
        if c["shape"] == "pointer" and "pointer_dir" not in c:
            set_base_offset_dir(c)
    stand = [i for i, c in enumerate(cones) if c["shape"] != "tipped"]
    roles = classify.roles([cones[i]["s_m"] for i in stand], [cones[i]["side"] for i in stand],
                           [cones[i]["lateral_m"] for i in stand])
    for i, r in zip(stand, roles, strict=True):
        cones[i]["role"] = r
    order = sorted(range(len(cones)), key=lambda i: cones[i]["s_m"])
    cones = [cones[i] for i in order]
    for i, c in enumerate(cones):
        c["id"] = i
        c["x"], c["y"] = (float(v) for v in course.enu_to_course(c["e"], c["n"], bearing))
    remap = {old_i: new_i for new_i, old_i in enumerate(order)}
    for c in cones:
        if "pointer_of" in c:
            c["pointer_of"] = remap[c["pointer_of"]]
    u = np.concatenate([per[s]["sight"]["u"] for s in names])
    np.savez(os.path.join(out, "sightings.npz"), **allm, raw_e=raw_e, raw_n=raw_n, correction=corr, u=u, weight=w,
             label=lab, session=sess, t=t,
             names=np.array(names), lap_e=lap_e, lap_n=lap_n, path_t=path_t, path_e=path_e, path_n=path_n)
    sessions_info = {s: {"params": vars(per[s]["params"]), "gps": per[s]["gps"], "shift_m": per[s]["shift"],
                         "offset_to_reference_m": per[s].get("offset_to_reference"),
                         "pose_correction": per[s].get("correction"),
                         "sightings": int(len(per[s]["w"])), "up_cam": list(per[s]["camera"].up_cam)}
                     for s in names}
    with open(os.path.join(out, "sessions.json"), "w", encoding="utf-8") as f:
        json.dump(sessions_info, f, indent=1)
    with open(os.path.join(out, "cones.json"), "w", encoding="utf-8") as f:
        json.dump({"georeference": geo, "build_id": build_id(cones), "cones": cones}, f, indent=1, default=float)
    return cones, sessions_info, old


def write_course(cones, old, path, sessions_info):
    bearing = old["lhr_georeference"]["x_axis_bearing_deg"]
    recs = []
    for c in cones:
        # Only a measured height shows a tipped cone and only a measured width shows a pointer. A cone with too
        # few sightings to measure (shape "unknown") is written as standing, the one type the course tool drives.
        kind = c["shape"] if c["shape"] in ("pointer", "tipped") else "standing"
        r = {"id": c["id"], "x": c["x"], "y": c["y"], "type": kind, "size": c.get("size"),
             "side": {1: "left", -1: "right"}.get(c["side"]),
             "role": c.get("role"), "sigma_m": None if not np.isfinite(c["spread_m"]) else c["spread_m"],
             "passes": c["passes"], "sessions": c["sessions"], "confidence": c.get("confidence"),
             "review": c.get("review", "unreviewed")}
        if c.get("pointer_dir") is not None:
            yaw = course.course_yaw(c["pointer_dir"], bearing)
            r["yaw_rad"] = yaw
        if c.get("pointer_of") is not None:
            r["points_at"] = c["pointer_of"]
        recs.append(r)
    header = [
        "The 12/08/2026 COTA Lot E autocross course, rebuilt from the roll hoop GoPro video. NOT surveyed.",
        "Made by apps/telemetry/analysis/cone_map (python -m cone_map.build). Sessions: "
        + ", ".join(f"{k} ({v['gps']} GPS)" for k, v in sessions_info.items()) + ".",
        "Each cone is the weighted median of its ground sightings. sigma_m is the RMS spread of its per-pass medians",
        "after the pose correction. It shows how well the passes agree, not the error against a survey.",
        "cones_left and cones_right hold the standing cones by the side on which the car passed them. The course",
        "tool reads only those keys. lhr_cones holds every cone with its type: standing, pointer (a standing cone with",
        "a tipped cone at its base) or tipped. A pointer record stands for both cones: the tipped cone lies on its",
        "side with its tip at the standing cone's base. yaw_deg is the direction of that tip, counterclockwise from",
        "the course x axis. review: unreviewed until someone checks it on the review page.",
        "confidence: high (3 or more sessions saw it, or all of them in a build of fewer than 3 sessions), low",
        "(fewer did, and a high cone is within 2 m: likely a copy of it from a bad pose) or medium. The fssim keys",
        "leave out the low cones. A reviewed cone is always in them.",
        "Same frame and georeference as the inferred file, so the two overlay.",
    ]
    text = course.to_yaml(recs, old["lhr_georeference"], old.get("starting_pose_front_wing", [0.0, 0.0, 0.0]),
                          header, "Rebuilt from GoPro video of 12/08/2026, not surveyed. See the comments at the top.")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def build_id(cones):
    """A short id of one build: its cone ids and positions. A rebuild renumbers the cones, so its id changes."""
    key = json.dumps([[c["id"], round(float(c["e"]), 3), round(float(c["n"]), 3)] for c in cones])
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def check_review_build(cones, review):
    """Raise ValueError when review.json came from the page of another build. Returns a warning or None."""
    want, got = build_id(cones), review.get("build_id")
    if got is None:
        return "review.json has no build_id (an older review page). Check that it belongs to this build."
    if got != want:
        raise ValueError(f"review.json is for build {got}, but cones.json is build {want}. The cone ids changed: "
                         "make the review page of this build and review it again")
    return None


def apply_review(cones, review):
    """Apply the answers of the review page (review.json 'cones') to the cones. Returns the cones that stay."""
    paired = {c["pointer_of"] for c in cones if c["shape"] == "tipped" and c.get("pointer_of") is not None}
    out = []
    for c in cones:
        r = review.get(str(c["id"]))
        if not r:
            out.append(c)
            continue
        if r.get("type") == "not a cone":
            continue
        c = dict(c)
        changed = False
        if r.get("type") and r["type"] != c["shape"]:
            c["shape"], changed = r["type"], True
        side = {"left": 1, "right": -1, "none": 0}.get(r.get("side"), c["side"])
        changed |= side != c["side"]
        c["side"] = side
        # A tipped cone has no role. The page still sends its default role for one, which is not an answer.
        if c["shape"] == "tipped":
            changed |= c.pop("role", None) is not None
        elif r.get("role") and r["role"] != c.get("role"):
            c["role"], changed = r["role"], True
        # Only a pointer takes a direction from the page. A tipped cone keeps the direction to its standing
        # cone. A standing cone has no direction, and only a tipped cone points at another cone.
        rel = r.get("pointer_rel")
        if c["shape"] == "pointer":
            # The page shows the side nearest to the measured direction. Only a changed side is an answer:
            # the four sides are 90 deg apart, so taking an unchanged one would round the direction.
            f = c.get("review_frame")
            shown = classify.nearest_rel(c, f) if f and c.get("pointer_dir") is not None else "none"
            if rel and rel != "none" and f and rel != shown:
                c["pointer_dir"] = classify.relative_to_world(rel, c["e"], c["n"], f["lens_e"], f["lens_n"])
                c["pointer_source"], changed = "review", True
        elif c["shape"] != "tipped" or c.get("pointer_of") is None:
            c.pop("pointer_dir", None)
            c.pop("pointer_source", None)
        if c["shape"] != "tipped":
            c.pop("pointer_of", None)
        c["review"] = ("fixed" if changed else "confirmed") if r.get("checked") else "unreviewed"
        if r.get("note"):
            c["review_note"] = r["note"]
        out.append(c)
    # A tipped cone whose standing cone was "not a cone", or is no longer a pointer, points at nothing.
    kept = {c["id"]: c for c in out}
    for i, c in enumerate(out):
        j = c.get("pointer_of")
        if j is not None and (j not in kept or kept[j]["shape"] != "pointer"):
            out[i] = {k: v for k, v in c.items() if k not in ("pointer_of", "pointer_dir", "pointer_source")}
    # A pointer that only the tipped cone beside it made a pointer is a standing cone again when the reviewer
    # rejected that tipped cone or made it standing. A direction from the review keeps it a pointer.
    still = {c["pointer_of"] for c in out if c["shape"] == "tipped" and c.get("pointer_of") is not None}
    for i, c in enumerate(out):
        if (c["shape"] == "pointer" and c.get("pointer_source") == "separate tipped cone"
                and c["id"] in paired and c["id"] not in still):
            c = {k: v for k, v in c.items() if k not in ("pointer_dir", "pointer_source")}
            c["shape"] = "standing"
            out[i] = c
        elif (c["shape"] == "pointer" and c.get("pointer_source") == "wide base, direction from a separate tipped cone"
                and c["id"] in paired and c["id"] not in still):
            # A wide base keeps the pointer, but the rejected tipped cone no longer gives its direction.
            c = dict(c)
            set_base_offset_dir(c)
            out[i] = c
    return out


def _session(s):
    name, _, rest = s.partition("=")
    path, _, gps = rest.rpartition(":") if rest.endswith((":gopro", ":car")) else (rest, "", "car")
    if not name or not path:
        raise argparse.ArgumentTypeError(f"'{s}': use NAME=PATH or NAME=PATH:gopro")
    return name, path, gps or "car"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--session", action="append", type=_session, default=[], metavar="NAME=PATH[:gopro]",
                   help="a .det.npz of cone_map.process. Add :gopro when it used the GoPro GPS")
    p.add_argument("--review", help="review.json from the review page: apply it to <out>/cones.json and write the "
                                    "YAML, with no new fit")
    p.add_argument("--old-course", required=True, help="the course YAML whose frame and georeference to use")
    p.add_argument("--out", required=True)
    p.add_argument("--yaml", help="the course YAML to write (default: <out>/cota_lot_e_2026_12_08_video.yaml)")
    p.add_argument("--no-fit", action="store_true", help="keep the parked mount, with no pitch, roll or time fit")
    p.add_argument("--no-refine", action="store_true", help="keep the GPS pose, with no correction from the cones")
    a = p.parse_args(argv)
    if a.review:
        with open(os.path.join(a.out, "cones.json"), encoding="utf-8") as f:
            cones = json.load(f)["cones"]
        with open(os.path.join(a.out, "sessions.json"), encoding="utf-8") as f:
            info = json.load(f)
        with open(a.review, encoding="utf-8") as f:
            review = json.load(f)
        try:
            warning = check_review_build(cones, review)
        except ValueError as e:
            p.error(str(e))
        if warning:
            print(f"warning: {warning}", file=sys.stderr)
        cones = apply_review(cones, review["cones"])
        with open(a.old_course, encoding="utf-8") as f:
            old = yaml.safe_load(f)
    elif a.session:
        cones, info, old = build(a.session, a.old_course, a.out, fit=not a.no_fit, do_refine=not a.no_refine)
    else:
        p.error("give --session, or --review")
    write_course(cones, old, a.yaml or os.path.join(a.out, "cota_lot_e_2026_12_08_video.yaml"), info)
    kinds = {}
    for c in cones:
        kinds[c["shape"]] = kinds.get(c["shape"], 0) + 1
    print(f"{len(cones)} cones: " + ", ".join(f"{v} {k}" for k, v in sorted(kinds.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
