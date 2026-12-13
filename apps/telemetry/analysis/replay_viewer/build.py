"""Build the data of the side-by-side replay viewer: one JSON file for each replay window.

    py replay_viewer.build --windows <replay prepare folder> --export day93.csv --sync work/sync.json \\
        --run t77=<run folder> --run t75=<run folder> --out <viewer folder>

`py` runs Python with -I. See overlay_video/README.md, "Pipeline".

The command writes index.html (the viewer), data/<window>.json and
data/replay_data.js (the same data as a script, so the page works from
file:// with no server). Put the videos in <viewer folder>/video/ as
<window>.real.mp4 and <window>.game.mp4. See README.md.
"""

import argparse
import csv
import json
import os
import shutil
import sys

import numpy as np
import yaml

from overlay_video.export import load_export
from overlay_video.sync import SyncFailed, load_sync
from replay_viewer import paths

SCHEMA = 1
HZ = 25.0                    # samples per second in the JSON
GAP_TIMES_S = (1.0, 2.0, 3.0)
CONTEXT_S = 15.0             # the real path this far before and after a window, for the map
VIEWER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "viewer.html")


def read_columns(path):
    """A CSV as {column: float array}. Empty cells and 'nan' become NaN. Text columns are left out."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f"{path} has no rows")
    out = {}
    for k in rows[0]:
        try:
            out[k] = np.array([float(r[k]) if r[k] not in ("", None) else np.nan for r in rows])
        except ValueError:
            continue
    return out


def clip_t0(sync_json=None, value=None):
    """clip_t0_logger_s: the value given, or the one in a sync JSON whose checks passed."""
    if value is not None:
        return float(value)
    return load_sync(sync_json)[0]


def real_gps(export, t0):
    """The car's GPS fixes on the clip clock: (t, lat, lon)."""
    fix = export.get("gps_fix_time_s")
    if fix is None or not np.isfinite(fix).any():
        fix = export["t_logger_s"]
    t, lat, lon = paths.unique_fixes(fix, export["lat"], export["lon"])
    return t - t0, lat, lon


def read_cones(path, lat0, lon0):
    """Cones of an fssim course YAML with an lhr_georeference block, in m east and north of (lat0, lon0)."""
    with open(path, encoding="utf-8") as f:
        course = yaml.safe_load(f)
    geo = course.get("lhr_georeference")
    if not geo:
        raise ValueError(f"{path} has no lhr_georeference block")
    ox, oy = paths.enu(geo["origin_lat_deg"], geo["origin_lon_deg"], lat0, lon0)
    out = {}
    for key, name in (("cones_left", "left"), ("cones_right", "right"), ("cones_orange_big", "orange"),
                      ("cones_orange", "orange")):
        pts = np.asarray(course.get(key) or [], float).reshape(-1, 2)
        if len(pts):
            e, n = paths.course_frame_to_enu(pts[:, 0], pts[:, 1], geo["x_axis_bearing_deg"])
            out.setdefault(name, []).extend(_round(np.c_[e + ox, n + oy], 2))
    return out


def read_level_map(folder, name):
    """The map from the GPS to the game level that a game capture kept in the run's JSON, or None."""
    p = os.path.join(folder, f"playback-{name}.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f).get("lhr_level_map")


def read_run(folder, name):
    """A playback run of one window: {column: array} from its playback-<name>.csv, from the window start on."""
    p = os.path.join(folder, f"playback-{name}.csv")
    if not os.path.exists(p):
        return None
    d = read_columns(p)
    k = d["t_s"] >= 0
    return {c: v[k] for c, v in d.items()} if k.sum() > 10 else None


def _round(a, nd):
    """A JSON list with NaN as null."""
    a = np.asarray(a, float)
    if a.ndim > 1:
        return [_round(r, nd) for r in a]
    return [None if not np.isfinite(v) else round(float(v), nd) for v in a]


def real_record(win, ref, table, export, t0, lead_s, origin):
    """The car's channels on the window clock (s from the window start), and its path."""
    start, end = win["start"], win["end"]
    tw = np.arange(-lead_s, end - start + 1e-9, 1 / HZ)
    tc = start + tw
    g_t, g_lat, g_lon = real_gps(export, t0)
    gx, gy = paths.enu(g_lat, g_lon, *origin)
    near = (g_t > start - CONTEXT_S - 1) & (g_t < end + CONTEXT_S + 1)
    gt, gx, gy = g_t[near], gx[near], gy[near]
    crs = paths.course(gt, gx, gy)
    # The measured sideslip belongs to the GPS point, as the course does. An older prepare folder has only
    # sideslip_deg, which is then the measured one.
    beta = paths.resample_known(ref["t_s"], ref.get("sideslip_gps_deg", ref["sideslip_deg"]), gt)
    heading = paths.gyro_heading(ref["t_s"], ref["yaw_rate_radps"], gt, crs, beta)
    ctx = np.arange(start - CONTEXT_S, end + CONTEXT_S, 0.2)
    tel_t = export["t_logger_s"] - t0
    rec = {
        "t": _round(tw, 3),
        "x": _round(paths.resample(gt, gx, tc), 2),
        "y": _round(paths.resample(gt, gy, tc), 2),
        "heading_deg": _round(np.degrees(paths.resample(gt, heading, tc)), 1),
        "speed_mps": _round(paths.resample(ref["t_s"], ref["speed_mps"], tc), 2),
        "steer_deg": _round(paths.resample(table["t_s"], table["handwheel_deg"], tc), 1),
        "torque_nm": _round(paths.resample(table["t_s"], table["motor_torque_nm"], tc), 1),
        "brake_psi": _round(paths.resample(table["t_s"], table["brake_pressure_psi"], tc), 0),
        "yaw_rate_radps": _round(paths.resample(ref["t_s"], ref["yaw_rate_radps"], tc), 3),
        "sideslip_deg": _round(paths.resample_known(ref["t_s"], ref["sideslip_deg"], tc), 1),
        "rear_slip": _round(paths.resample(ref["t_s"], ref["rear_slip"], tc), 3),
    }
    if "throttle_pct" in export:
        rec["throttle_pct"] = _round(paths.resample(tel_t, export["throttle_pct"], tc), 0)
    context = {"x": _round(paths.resample(gt, gx, ctx), 1), "y": _round(paths.resample(gt, gy, ctx), 1)}
    pose = {"x": float(paths.resample(gt, gx, [start])[0]), "y": float(paths.resample(gt, gy, [start])[0]),
            "heading": float(paths.resample(gt, heading, [start])[0]),
            "sideslip_deg": float(paths.resample_known(ref["t_s"], ref["sideslip_deg"], [start])[0])}
    return rec, context, pose, (gt - start, gx, gy)


def model_record(run, pose, const, decel_per_psi, label, real_path, level_map=None, origin=None,
                 antenna=(0.0, 0.0)):
    """A model run on the window clock, its path on the car's path, and its gap to the car.

    The real path is the path of the point that the GPS reports (the GPS point), so the model's path is its GPS
    point: antenna (forward, left) from the ref node, in m. A run from a game capture has the map that put the
    course and the real path in the game (level_map). Its path goes through that map, so it agrees with the game
    video. Other runs move and turn so that the GPS point starts on the car's start pose.
    """
    t = run["t_s"]
    if level_map and {"x_m", "y_m", "heading_rad"} <= run.keys():
        x, y, h = paths.level_to_enu(run["x_m"], run["y_m"], np.unwrap(run["heading_rad"]), level_map, *origin)
        x, y = paths.offset_point(x, y, h, *antenna)
        source = "game position, through the game capture's map"
    else:
        if {"x_m", "y_m", "heading_rad"} <= run.keys():
            x, y, h = paths.rigid(run["x_m"], run["y_m"], np.unwrap(run["heading_rad"]), pose["x"], pose["y"],
                                  pose["heading"])
            source = "game position"
        else:
            x, y, h = paths.dead_reckon(t, run["speed_mps"], run["vy_mps"], run["yaw_rate_radps"], pose["x"],
                                        pose["y"], pose["heading"])
            source = "dead reckoning"
        x, y = paths.offset_point(x, y, h, *antenna)
        x, y = x - (x[0] - pose["x"]), y - (y[0] - pose["y"])
    if any(antenna):
        source += f", at the GPS point {antenna[0]:g} m forward and {antenna[1]:g} m left of the ref node"
    tw = np.arange(0.0, t[-1] + 1e-9, 1 / HZ)
    # The run's first sample comes up to one game step after the window start. It stands for time 0, as the
    # start pose does.
    t = np.where(np.arange(len(t)) == 0, min(t[0], 0.0), t)
    speed = run["speed_mps"]
    # speed_mps in a playback CSV is the forward speed. The car's speed is the size of its velocity.
    size = np.copysign(np.hypot(speed, run["vy_mps"]), speed) if "vy_mps" in run else speed
    wheel = run["motor_rpm"] * 2 * np.pi / 60 / const["final_drive"] * const["wheel_radius_m"]
    slip = np.where(np.abs(speed) > 0.5, wheel / np.maximum(np.abs(speed), 0.5) - 1.0, np.nan)
    rt, rx, ry = real_path
    g = paths.gap(rt, rx, ry, t, x, y, tw)
    rec = {
        "label": label, "path_source": source,
        "t": _round(tw, 3),
        "x": _round(paths.resample(t, x, tw), 2),
        "y": _round(paths.resample(t, y, tw), 2),
        "heading_deg": _round(np.degrees(paths.resample(t, h, tw)), 1),
        "speed_mps": _round(paths.resample(t, size, tw), 2),
        "steer_deg": _round(paths.resample(t, run["handwheel_deg"], tw), 1),
        "torque_nm": _round(paths.resample(t, run["motor_torque_nm"], tw), 1),
        "brake_psi": _round(paths.resample(t, run["brake"] * const["full_pedal_decel"] / decel_per_psi, tw), 0),
        "throttle_pct": _round(paths.resample(t, 100 * run["throttle"], tw), 0),
        "yaw_rate_radps": _round(paths.resample(t, run["yaw_rate_radps"], tw), 3),
        "sideslip_deg": _round(paths.resample(t, paths.model_sideslip_deg(speed, run["vy_mps"]), tw), 1),
        "rear_slip": _round(paths.resample(t, slip, tw), 3),
        "gap_m": _round(g, 2),
        "gap_at_s": {f"{s:g}": _round([paths.gap(rt, rx, ry, t, x, y, [s])[0]], 2)[0] for s in GAP_TIMES_S},
        "leaves_1m_s": _round([paths.first_above(tw, g, 1.0)], 2)[0],
        "leaves_2m_s": _round([paths.first_above(tw, g, 2.0)], 2)[0],
    }
    return rec


def build(windows_dir, export_csv, t0, runs, out, table_csv=None, course_yaml=None, lead_s=1.0, labels=None,
          video_t0_s=None, game_tag=None, antenna=None):
    """Write the viewer folder. runs: [(name, folder)]. game_tag: the game video is video/<window>.game.<tag>.mp4.
    With one run, the game pane's title shows that run's label. antenna: the GPS point (forward, left) from the
    ref node, in m, in place of the one in windows.json. Returns {window: {run: gap_at_s}}."""
    with open(os.path.join(windows_dir, "windows.json"), encoding="utf-8") as f:
        meta = json.load(f)
    ref = read_columns(os.path.join(windows_dir, "reference.csv"))
    table = read_columns(table_csv or meta["table"])
    export = load_export(export_csv)
    const, decel = meta["constants"], meta["decel_per_psi"]
    # The GPS point from the ref node, from python -m beamng.replay prepare. An older folder has none.
    antenna = tuple(antenna or meta.get("sensors_from_ref_node_m", {}).get("gps", (0.0, 0.0)))
    os.makedirs(os.path.join(out, "data"), exist_ok=True)
    os.makedirs(os.path.join(out, "video"), exist_ok=True)
    shutil.copyfile(VIEWER, os.path.join(out, "index.html"))
    g_t, g_lat, g_lon = real_gps(export, t0)
    summary, bundle = {}, {}
    for win in meta["windows"]:
        name = win["name"]
        lat0 = float(paths.resample(g_t, g_lat, [win["start"]])[0])
        lon0 = float(paths.resample(g_t, g_lon, [win["start"]])[0])
        if not (np.isfinite(lat0) and np.isfinite(lon0)):
            print(f"{name}: no GPS at the window start, skipped", file=sys.stderr)
            continue
        real, context, pose, real_path = real_record(win, ref, table, export, t0, lead_s, (lat0, lon0))
        models = []
        for run_name, folder in runs:
            run = read_run(folder, name)
            if run is None:
                print(f"{name}: no run in {folder}", file=sys.stderr)
                continue
            m = model_record(run, pose, const, decel, (labels or {}).get(run_name, run_name), real_path,
                             read_level_map(folder, name), (lat0, lon0), antenna)
            models.append({"name": run_name, **m})
        videos = {}
        for kind, t0_s in (("real", -lead_s if video_t0_s is None else video_t0_s), ("game", 0.0)):
            rel = f"video/{name}.game.{game_tag}.mp4" if kind == "game" and game_tag else f"video/{name}.{kind}.mp4"
            videos[kind] = {"path": rel, "t0_s": t0_s, "exists": os.path.exists(os.path.join(out, rel))}
        if len(runs) == 1:
            videos["game"]["variant"] = (labels or {}).get(runs[0][0], runs[0][0])
        rec = {
            "schema": SCHEMA, "name": name, "start_clip_s": win["start"], "end_clip_s": win["end"],
            "lead_s": lead_s, "events_s": [round(e - win["start"], 2) for e in win.get("events", [])],
            "origin": {"lat": lat0, "lon": lon0}, "start_pose": {k: _round([v], 4)[0] for k, v in pose.items()},
            "real": real, "context": context, "models": models, "videos": videos,
        }
        if course_yaml:
            rec["cones"] = read_cones(course_yaml, lat0, lon0)
        with open(os.path.join(out, "data", f"{name}.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(rec, f, separators=(",", ":"))
        bundle[name] = rec
        summary[name] = {m["name"]: m["gap_at_s"] for m in models}
    with open(os.path.join(out, "data", "replay_data.js"), "w", encoding="utf-8", newline="\n") as f:
        f.write("window.REPLAY_DATA = ")
        json.dump(bundle, f, separators=(",", ":"))
        f.write(";\n")
    return summary


def _pair(s):
    name, sep, value = s.partition("=")
    if not sep or not name or not value:
        raise argparse.ArgumentTypeError(f"'{s}': use NAME=VALUE")
    return name, value


def _point(s):
    parts = s.split(",")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"'{s}': use forward,left")
    return tuple(float(x) for x in parts)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--windows", required=True, help="the folder of python -m beamng.replay prepare")
    p.add_argument("--export", required=True, help="the overlay_video telemetry export CSV of the drive day")
    p.add_argument("--sync", help="overlay_video sync.json (clip_t0_logger_s)")
    p.add_argument("--clip-t0", type=float, help="clip_t0_logger_s instead of --sync")
    p.add_argument("--table", help="the aligned table, if not at the path in windows.json")
    p.add_argument("--run", action="append", type=_pair, default=[], metavar="NAME=FOLDER",
                   help="a playback run folder of python -m beamng.drive replay. Give one or more. The first is shown first")
    p.add_argument("--label", action="append", type=_pair, default=[], metavar="NAME=TEXT", help="a run's legend text")
    p.add_argument("--course", help="an fssim course YAML with lhr_georeference, to draw its cones")
    p.add_argument("--lead-s", type=float, default=1.0, help="real data shown before the window start, in s")
    p.add_argument("--game-tag", help="the game videos are video/<window>.game.<tag>.mp4, as the game capture names "
                                      "them with --tag. Default: video/<window>.game.mp4")
    p.add_argument("--antenna", type=_point, help="the point that the GPS reports, as forward,left from the ref "
                                                  "node, in m. Default: from windows.json")
    p.add_argument("--out", required=True, help="the viewer folder")
    a = p.parse_args(argv)
    if a.sync is None and a.clip_t0 is None:
        p.error("give --sync or --clip-t0")
    try:
        t0 = clip_t0(a.sync, a.clip_t0)
    except SyncFailed as e:
        p.error(f"{e} (--clip-t0)")
    summary = build(a.windows, a.export, t0, a.run, a.out, a.table, a.course, a.lead_s,
                    dict(a.label), game_tag=a.game_tag, antenna=a.antenna)
    names = [n for n, _ in a.run]
    print("gap to the car's path in m at " + ", ".join(f"{s:g} s" for s in GAP_TIMES_S))
    for w, by_run in summary.items():
        print(f"{w:10s} " + "  ".join(f"{n}: " + "/".join("-" if by_run.get(n, {}).get(f"{s:g}") is None
                                                           else f"{by_run[n][f'{s:g}']:.1f}" for s in GAP_TIMES_S)
                                      for n in names if n in by_run))
    print(f"wrote {os.path.join(a.out, 'index.html')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
