import hashlib
import json
import math
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import yaml

from beamng.cams.modes import CAM_FIELDS, MODES, cam_params, near_plane
from beamng.cams.render import MOTION_BLUR_STATE, SensorCapture, ViewCapture, set_scene
from beamng.cams.rig import STEPS_PER_S, Log, State, poll_settled, setup_take
from beamng.cams.search import auto_tripod, find_passby, find_tripod
from beamng.cams.supersample import ss_frame
from beamng.humandriver import showcase, take

WARM_S = 1.5
AUTO_TRIPOD_H_M = 1.5
TRIPOD_SEARCH_KEYS = ("anchor_t", "r", "bearing", "h", "fill", "d_pref")
PLAN_ONLY_KEYS = ("find_tripod_equiv", "fallback")
MAX_ADVANCE_STEPS = 50
SHOT_ID = re.compile(r"[A-Za-z0-9_-]+")
TRIPOD_MODES = ("trackside", "passby")
RUN_KEYS = ("quality", "tod", "sun_az", "sun_el", "cloud_seed", "cloud_vrt", "no_freeze", "gfx")


def edl_windows(path):
    doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    clips = [x for v in doc.values() if isinstance(v, list) for x in v if isinstance(x, dict) and "id" in x]
    out = {}
    for c in clips:
        sid = str(c["id"])
        m = re.search(r"take (\d+(?:\.\d+)?)", str(c.get("note", "")))
        if not sid.startswith("V") or m is None:
            continue
        t_in = float(m.group(1))
        out[sid] = (t_in, round(t_in + float(c["dur"]) * float(c.get("speed", 1.0)), 4))
    return out


def apply_window(sh, handle=None, take_in=None, fps=None, res=None, edl=None):
    # Warm up from 1.5 s before the plan's own take_t0, whatever the handles, so the springs match the plan at the cut.
    sh["_warm_from"] = max(0.0, float(sh["take_t0"]) - WARM_S)
    if edl is not None:
        sh["take_in"], sh["take_out"] = edl
    if take_in is not None:
        sh["take_in"] = take_in
    if handle is not None and "take_in" in sh:
        sh["take_t0"] = round(max(0.0, sh["take_in"] - handle), 3)
        sh["take_t1"] = round(sh["take_out"] + handle, 3)
    if fps:
        sh["fps"] = fps
    if res:
        sh["res"] = res
    if sh["_warm_from"] > sh["take_t0"]:
        sh["_warm_from"] = max(0.0, sh["take_t0"] - WARM_S)
    return sh


def plan_shots(shot_list, ids):
    events = {}
    for sh in shot_list:
        if sh["id"] not in ids:
            continue
        fps = int(sh["fps"])
        n = int(round((sh["take_t1"] - sh["take_t0"]) * fps))
        warm = sh["take_t0"] - sh["_warm_from"] if "_warm_from" in sh else min(WARM_S, sh["take_t0"])
        pre = int(round(warm * fps))
        for i in range(-pre, n):
            k = int(round((sh["take_t0"] + i / fps) * STEPS_PER_S))
            events.setdefault(k, []).append((sh, i if i >= 0 else None, 1.0 / fps))
        sh["_n"] = n
        sh["_first"] = int(round((sh["take_t0"] - pre / fps) * STEPS_PER_S))
        sh["_last"] = int(round((sh["take_t0"] + (n - 1) / fps) * STEPS_PER_S))
    return dict(sorted(events.items()))


def add_checks(events, every=STEPS_PER_S):
    if not events:
        return events
    for k in range(every, max(events), every):
        events.setdefault(k, [])
    return dict(sorted(events.items()))


def deviation(st, log):
    return float(np.linalg.norm(st.p[:2] - log.xy(st.t)))


def check_take(st, log, max_dev, say=print):
    dev = deviation(st, log)
    if dev > max_dev:
        say(json.dumps({"state": "stopped: take diverged", "t": round(st.t, 3), "dev_m": round(dev, 4)}))
        raise SystemExit(f"stopped: the car is {dev:.3f} m from the take log at take {st.t:.2f} s. The take diverged, "
                         "so the frames of this run do not match the edit")
    return dev


def ground_z(backend, xy):
    g = backend._ge(f"local h = be:getSurfaceHeightBelow(vec3({xy[0]:.4f}, {xy[1]:.4f}, {showcase.AREA_Z + 6.0})) "
                    "return tostring(h)")
    return float(g) if g and float(g) > -1e6 else showcase.AREA_Z


def tripod_world(backend, uvh, lot=None):
    # The height is above the game's ground under the lens, not above the car's ground.
    xy = showcase.lot_to_world(uvh[0], uvh[1], lot)
    zg = ground_z(backend, xy)
    return np.r_[xy, zg + uvh[2]], zg


def build_camera(sh, st, log, W, H, orbit_deg, up_world, tripod_at, search_kw=None):
    sid, mode = sh["id"], sh["mode"]
    cp = dict(sh.get("camera", {}))
    sp = dict(sh.get("search", {})) if not cp else {}
    z_ground = st.p[2] - 0.15
    info, extra = {}, {}
    if cp:
        for k in PLAN_ONLY_KEYS:
            cp.pop(k, None)
        if "tripod_uv_h" in cp:
            extra["tripod"], info["ground_z"] = tripod_at(cp.pop("tripod_uv_h"))
        if "aim_uv_h" in cp:
            extra["aim_fixed"], _ = tripod_at(cp.pop("aim_uv_h"))
        if "orbit_deg" in cp:
            extra["phase0"] = st.yaw() + math.radians(cp.pop("orbit_deg"))
        if mode == "overhead":
            extra["up_world"] = up_world
        if mode == "orbit" and "phase0" not in extra:
            extra["phase0"] = st.yaw() + math.radians(orbit_deg)
        extra.update({k: v for k, v in cp.items() if k in CAM_FIELDS})
        info["unused"] = [k for k in cp if k not in CAM_FIELDS]
    elif mode == "trackside" and any(k in sp for k in TRIPOD_SEARCH_KEYS):
        missing = [k for k in TRIPOD_SEARCH_KEYS if k not in sp]
        if missing:
            raise SystemExit(f"{sid}: the search block needs {', '.join(missing)}")
        found = find_tripod(log, sh["take_t0"], sh["take_t1"], sp, W, H, z_ground, **(search_kw or {}))
        if found is None:
            raise SystemExit(f"{sid}: no tripod keeps the car in frame. Widen the r or bearing range of its "
                             "search block")
        extra = {"tripod": np.array(found["tripod"]), "fov_x": found["fov_x"], "omega": found["omega"]}
        info["search"] = found
    elif mode == "trackside":
        xy, tc = auto_tripod(log, sh["take_t0"], sh["take_t1"])
        extra = {"tripod": np.r_[xy, z_ground + AUTO_TRIPOD_H_M]}
        info["search"] = {"auto_tripod_t": round(float(tc), 2), "tripod": extra["tripod"].tolist()}
    elif mode == "passby":
        found = find_passby(log, sh["take_t0"], sh["take_t1"], sp, z_ground, **(search_kw or {}))
        if found is None:
            raise SystemExit(f"{sid}: no pass-by spot found")
        extra = {"tripod": np.array(found["tripod"])}
        info["search"] = found
    elif mode == "overhead":
        extra = {"up_world": up_world}
    elif mode == "orbit":
        extra = {"phase0": st.yaw() + math.radians(orbit_deg)}
    kw = {k: v for k, v in sp.items() if k in CAM_FIELDS and k not in extra}
    cam = MODES[mode](**kw, **extra)
    if mode in TRIPOD_MODES and getattr(cam, "tripod", None) is None:
        raise SystemExit(f"{sid}: a {mode} camera block needs tripod_uv_h")
    return cam, info


def check_plan(shots, ids):
    by_id = {sh["id"]: sh for sh in shots}
    for sid in ids:
        if not (isinstance(sid, str) and SHOT_ID.fullmatch(sid)):
            raise SystemExit(f"{sid!r}: a shot id must be a string of letters, digits, '_' and '-'")
        sh = by_id.get(sid)
        if sh is None:
            raise SystemExit(f"{sid}: the shot list has no shot with this id")
        if sh.get("mode") not in MODES:
            raise SystemExit(f"{sid}: the mode {sh.get('mode')!r} is not one of {', '.join(MODES)}")
        cp = sh.get("camera") or {}
        if cp and sh["mode"] in TRIPOD_MODES and "tripod_uv_h" not in cp and "tripod" not in cp:
            raise SystemExit(f"{sid}: a {sh['mode']} camera block needs tripod_uv_h")


def capture_folders(sh, kinds):
    shot_kinds = (["view", "sensor"] if sh.get("capture") == "both" else [sh["capture"]]) \
        if sh.get("capture") else kinds
    return [(kind, sh["id"] if kind == shot_kinds[0] else f"{sh['id']}_{kind}") for kind in shot_kinds]


def logged_frames(out, folder):
    lf = out / f"{folder}.md5.jsonl"
    got = {}
    if lf.exists():
        for line in lf.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if (out / folder / r["file"]).exists():
                got[r["i"]] = r
    return got


def film_matches(path, want):
    if want is None or not path.exists():
        return True
    saved = json.loads(path.read_text(encoding="utf-8"))
    return all(saved[k] == v for k, v in json.loads(json.dumps(want)).items() if k in saved)


def resume_scan(shots, ids, out, say=print, want=None):
    plan_shots(shots, ids)
    done = {}
    for sh in shots:
        sid = sh["id"]
        if sid not in ids:
            continue
        films = want(sh) if want else {sid: None}
        got = {f: logged_frames(out, f) for f in films}
        for f in films:
            for part in (out / f).glob("*.part.*"):
                part.unlink()
        same = all(film_matches(out / f / "film.json", rec) for f, rec in films.items())
        if same and all(len(g) >= sh["_n"] for g in got.values()):
            done[sid] = set(got[sid])
            say(sid, "complete, skipped")
        elif any(got.values()):
            # A new game has its own frozen sky and exposure, so a shot joined from two runs could show a jump.
            say(sid, f"{min(map(len, got.values()))} of {sh['_n']} frames," if same else "filmed with other settings,",
                "filmed again")
            for f in films:
                (out / f"{f}.md5.jsonl").unlink(missing_ok=True)
            (out / f"{sid}.frames.jsonl").unlink(missing_ok=True)
    frames = {}
    for sh in shots:
        frames.setdefault(sh["id"], sh.get("_n", 0))
    return done, [x for x in ids if len(done.get(x, ())) < frames[x]]


def shot_config(sh, args, take_md5):
    run = {k: getattr(args, k) for k in RUN_KEYS}
    if sh["mode"] == "orbit":
        run["orbit_deg"] = args.orbit_deg
    return {"plan": {k: v for k, v in sh.items() if not k.startswith("_") and k != "notes"}, "take_md5": take_md5,
            **run}


def film_record(sh, W, H, ss, ext, ss_format, config=None):
    in_frame = None if sh.get("take_in") is None else int(round((sh["take_in"] - sh["take_t0"]) * int(sh["fps"])))
    rec = {"id": sh["id"], "mode": sh["mode"], "fps": sh["fps"], "res": f"{W // ss}x{H // ss}", "supersample": ss,
           "format": ext if ss == 1 else ss_format, "take_t0": round(sh["take_t0"], 4),
           "take_t1": round(sh["take_t1"], 4), "frames": sh["_n"], "take_in": sh.get("take_in"),
           "take_out": sh.get("take_out"), "in_frame": in_frame,
           "note": "frame i is take time take_t0 + i / fps (f_%05d)"}
    if config is not None:
        rec["config"] = config
    return rec


def frame_record(i, st, pos, d, up, fov_x):
    return {"i": i, "t": round(st.t, 4), "fov_x": round(float(fov_x), 4),
            "cam": [np.round(pos, 4).tolist(), np.round(d, 6).tolist(), np.round(up, 6).tolist()],
            "car": [np.round(st.p, 4).tolist(), np.round(st.f, 6).tolist(), np.round(st.u, 6).tolist()]}


def free_gb(path, usage=shutil.disk_usage):
    p = Path(path).expanduser().resolve()
    while not p.exists() and p != p.parent:
        p = p.parent
    return usage(p).free / 1e9


def clear_frames(folder):
    for pattern in ("f_*.jpg", "f_*.png"):
        for f in Path(folder).glob(pattern):
            f.unlink()


def jpg_frame(src, path, quality):
    from PIL import Image
    path = Path(path)
    tmp = path.with_name(path.stem + ".part" + path.suffix)
    if isinstance(src, Image.Image):
        src.convert("RGB").save(tmp, quality=quality)
    else:
        with Image.open(src) as im:
            im.convert("RGB").save(tmp, quality=quality)
        Path(src).unlink()
    tmp.replace(path)
    return hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()


def reap(pending, wait=False):
    keep = []
    for fut, folder, i in pending:
        if not (wait or fut.done()):
            keep.append((fut, folder, i))
        elif fut.exception() is not None:
            raise SystemExit(f"stopped: frame {i} of {folder} failed: {fut.exception()!r}. Fix the cause and run "
                             "again with --resume") from fut.exception()
    pending[:] = keep


def load_plan(args):
    shots = json.loads(Path(args.list).read_text(encoding="utf-8"))["shots"]
    ids = [x.strip() for x in args.ids.split(",")] if args.ids else [s["id"] for s in shots]
    ins = dict(x.split("=") for x in args.take_in.split(",")) if args.take_in else {}
    edl = edl_windows(args.edl) if args.edl else {}
    for sh in shots:
        apply_window(sh, args.handle, float(ins[sh["id"]]) if sh["id"] in ins else None, args.fps, args.res_all,
                     edl.get(sh["id"]))
    return shots, ids


def open_captures(sh, kinds, out, backend, userfolder, W, H, fov_x, near, sleep=time.sleep, camera_cls=None):
    caps = []
    for kind, folder in capture_folders(sh, kinds):
        (out / folder).mkdir(exist_ok=True)
        cap = (ViewCapture(backend, userfolder, sh["id"], W, H, fov_x, near, sh.get("motion_blur"), sleep=sleep)
               if kind == "view" else SensorCapture(backend, backend.bng, sh["id"], W, H, fov_x, near,
                                                    camera_cls=camera_cls, sleep=sleep))
        caps.append((cap, folder))
    return caps


def merged_shots(path, shots):
    old = json.loads(path.read_text(encoding="utf-8")).get("shots", {}) if path.exists() else {}
    return {**old, **shots}


def run_shots(args, open_backend, say=print, setup=setup_take, clock=time.monotonic, sleep=time.sleep,  # noqa: C901 pre-existing when the slop gate went on
              camera_cls=None):
    shots, ids = load_plan(args)
    check_plan(shots, ids)
    kinds = ["view", "sensor"] if args.capture == "both" else [args.capture]
    log = Log(args.take_log)
    ref_md5 = args.take_md5 or take.file_md5(args.take_log)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ss = int(args.ss or 1)
    ext = "jpg" if ss == 1 or args.ss_format == "jpg" else "png"

    def size(sh):
        return tuple(int(x) * ss for x in sh.get("res", args.res).split("x"))

    def film_of(sh):
        return film_record(sh, *size(sh), ss, ext, args.ss_format, shot_config(sh, args, ref_md5))

    def want(sh):
        rec = film_of(sh)
        return {folder: rec for _, folder in capture_folders(sh, kinds)}

    done = {}
    if args.resume:
        done, ids = resume_scan(shots, ids, out, say, want)
        if not ids:
            say(json.dumps({"tag": args.tag, "state": "all shots complete, nothing to film"}))
            return None
    events = plan_shots(shots, ids)
    if args.max_dev > 0:
        # Poll the car every second of take time too, so a take that leaves the log stops early.
        events = add_checks(events)
    log_end = float(log.t[-1])
    md5_lock = threading.Lock()

    def frame_post(png, path, folder, i, t):
        # Every frame goes in the md5 log, because --resume counts a frame as filmed only from there.
        md5 = ss_frame(png, path, args.ss_format, args.quality) if ss > 1 else jpg_frame(png, path, args.quality)
        with md5_lock, open(out / f"{folder}.md5.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"i": i, "t": round(t, 4), "file": Path(path).name, "md5": md5}) + "\n")

    backend = open_backend(args)
    pool = ThreadPoolExecutor(8)
    live, manifest, per_shot, settle = {}, {}, {}, {}
    pending = []
    _, ev = showcase.lot_axes()
    t_start = clock()
    try:
        code, params, _ = setup(backend, args.tag, args.gains_file, args.settle_s)
        set_scene(backend, args.tod, args.sun_az, args.sun_el, args.cloud_seed, not args.no_freeze, args.gfx,
                  args.cloud_vrt, say)
        take.start(backend, code)
        s0 = backend.steps
        for k, evs in events.items():
            while (backend.steps - s0) < k:
                backend.advance(min(MAX_ADVANCE_STEPS, k - (backend.steps - s0)) / STEPS_PER_S)
            st = State((backend.steps - s0) / STEPS_PER_S, poll_settled(backend, settle, sleep=sleep), log)
            if args.max_dev > 0 and st.t <= log_end:
                check_take(st, log, args.max_dev, say)
            for sh, i, dt in evs:
                sid = sh["id"]
                if sid not in live:
                    W, H = size(sh)
                    c, info = build_camera(sh, st, log, W, H, args.orbit_deg, ev,
                                           lambda uvh: tripod_world(backend, uvh))
                    if info.get("unused"):
                        say(sid, "camera keys not used:", info["unused"])
                    if info.get("search"):
                        say(sid, "tripod", info["search"])
                    caps = open_captures(sh, kinds, out, backend, args.userfolder, W, H, c.fov_x,
                                         near_plane(sh["mode"]), sleep, camera_cls)
                    live[sid] = (c, caps)
                    # Every shot that this run films starts at its frame 0, so the old frames and logs go.
                    (out / f"{sid}.frames.jsonl").unlink(missing_ok=True)
                    for cap, folder in caps:
                        clear_frames(out / folder)
                        (out / f"{folder}.md5.jsonl").unlink(missing_ok=True)
                        if ss > 1 and getattr(cap, "disk", None) is not None:
                            # 4K renders that a stopped pass left behind.
                            for f in cap.disk.glob(f"{sid.lower()}_f_*.png"):
                                f.unlink()
                        cap.post = None
                    film = film_of(sh)
                    for _, folder in caps:
                        (out / folder / "film.json").write_text(json.dumps(film, indent=1), encoding="utf-8")
                    mb_fx = backend._ge(MOTION_BLUR_STATE) if sh.get("motion_blur") is not None else None
                    manifest[sid] = {"mode": sh["mode"], "fps": sh["fps"], "res": f"{W}x{H}",
                                     "motion_blur": sh.get("motion_blur"), "motion_blur_fx": mb_fx,
                                     "take_t_frame0": round(sh["take_t0"], 4), "frames": sh["_n"],
                                     "notes": sh.get("notes", ""), "search": info.get("search"),
                                     "camera": cam_params(c)}
                c, caps = live[sid]
                pos, d, up = c.update(st, dt)
                if i is None:
                    continue
                fov_now = getattr(c, "fov_now", None)
                with open(out / f"{sid}.frames.jsonl", "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(frame_record(i, st, pos, d, up, fov_now or c.fov_x)) + "\n")
                caps_now = [] if i in done.get(sid, ()) else caps
                # The game writes a frame to its capture folder, which can be a junction to a third drive.
                disks = [out, args.userfolder] + [k.disk for k, _ in caps_now if getattr(k, "disk", None)]
                low = min(free_gb(d) for d in disks)
                if caps_now and ss > 1 and low < args.min_free_gb:
                    say(json.dumps({"state": "stopped: disk", "free_gb": round(low, 2), "sid": sid, "i": i}))
                    raise SystemExit(f"stopped: under {args.min_free_gb} GB free on the output, game or capture "
                                     "drive. Free space and run again with --resume")
                for cap, folder in caps_now:
                    t_shot = clock()
                    path = out / folder / f"f_{i:05d}.{ext}"
                    cap.post = (lambda png, p2, _f=folder, _i=i, _t=st.t: frame_post(png, p2, _f, _i, _t))
                    pending.append((cap.shoot(pos, d, up, path, pool, args.quality, fov_now), folder, i))
                    per_shot[folder] = per_shot.get(folder, 0.0) + clock() - t_shot
                reap(pending)
                if i == 0:
                    manifest[sid]["take_t_frame0"] = round(st.t, 4)
                if i == sh["_n"] - 1:
                    for cap, _ in caps:
                        cap.close()
                    manifest[sid]["camera"] = cam_params(c)
                    manifest[sid]["capture"] = {f: {"backend": cap.name,
                                                    "s_per_frame": round(per_shot.get(f, 0.0) / sh["_n"], 3)}
                                                for cap, f in caps}
                    say(f"{sid} done, " + ", ".join(f"{f} {per_shot.get(f, 0.0) / sh['_n']:.2f} s/frame"
                                                     for _, f in caps) + f", wall {clock() - t_start:.0f} s")
                    del live[sid]
        reap(pending, wait=True)
        status = {} if args.no_finish else take.run_to_end(backend, params["status"])
        stats, csv_text = take.finish(backend, params)
        if args.no_finish:
            csv_text = ""
    finally:
        pool.shutdown(wait=True)
        backend.close()
    (out / f"{args.tag}.csv").write_bytes(csv_text.encode("utf-8"))
    md5 = take.csv_md5(csv_text) if csv_text else None
    summary = {"tag": args.tag, "take_log": str(args.take_log), "ids": ids, "sun_az_el": [args.sun_az, args.sun_el],
               "cloud_seed": args.cloud_seed, "cloud_vrt": args.cloud_vrt, "status": status,
               "hits": stats.get("hits"), "csv_md5": md5, "ref_md5": ref_md5, "identical": md5 == ref_md5,
               "pose_settle": settle, "wall_s": round(clock() - t_start, 1)}
    # Two runs into one folder, or a resumed run, keep the shot records of the earlier runs.
    text = json.dumps({"summary": summary, "shots": merged_shots(out / "manifest.json", manifest)}, indent=1)
    (out / "manifest.json").write_text(text, encoding="utf-8")
    (out / f"{args.tag}.manifest.json").write_text(json.dumps({"summary": summary, "shots": manifest}, indent=1),
                                                    encoding="utf-8")
    say(json.dumps(summary, indent=1))
    return summary


def run_still(args, open_backend, say=print, setup=setup_take, sleep=time.sleep):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    log = Log(args.take_log)
    W, H = (int(x) for x in args.res.split("x"))
    names = [n.strip() for n in args.modes.split(",") if n.strip()]
    backend = open_backend(args)
    pool = ThreadPoolExecutor(2)
    _, ev = showcase.lot_axes()
    written = []
    try:
        setup(backend, "still", args.gains_file, args.settle_s)
        set_scene(backend, args.tod, args.sun_az, args.sun_el, args.cloud_seed, not args.no_freeze, args.gfx,
                  args.cloud_vrt, say)
        backend.advance(0.5)
        st = State(0.0, poll_settled(backend, {}, sleep=sleep), log)
        for n in names:
            sh = {"id": f"still_{n}", "mode": n, "take_t0": 0.0, "take_t1": float(log.t[-1])}
            if args.tripod and n in ("trackside", "passby"):
                sh["camera"] = {"tripod_uv_h": [float(x) for x in args.tripod.split(",")]}
            c, _ = build_camera(sh, st, log, W, H, args.orbit_deg, ev, lambda uvh: tripod_world(backend, uvh))
            pos, d, up = c.update(st, 0.04)
            cap = (ViewCapture(backend, args.userfolder, sh["id"], W, H, c.fov_x, near_plane(n))
                   if args.capture == "view" else SensorCapture(backend, backend.bng, sh["id"], W, H, c.fov_x,
                                                                near_plane(n)))
            path = out / f"still_{n}.jpg"
            # The first render after a camera change can lag, so the last of three is the frame.
            for _ in range(3):
                cap.shoot(pos, d, up, path, pool, args.quality, getattr(c, "fov_now", None)).result()
            cap.close()
            written.append(path)
            say("wrote", path)
    finally:
        pool.shutdown(wait=True)
        backend.close()
    return written
