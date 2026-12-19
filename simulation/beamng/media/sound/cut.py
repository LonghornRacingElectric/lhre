import json
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

import numpy as np

from beamng.media.sound import dsp, garage
from beamng.media.sound.dsp import SR, db

# The game's exterior recording is from an orbit camera at 5 m.
REF_M = 5.0
DOPPLER_MODES = ("trackside", "track", "passby")
# The sound centre of the car over the ground, in m.
CAR_H = 0.5
# The distance gain is this fraction of the inverse-distance law in dB, so a far car stays in the mix.
GAIN_LAW = 0.6
NEAR_M = 2.0


class CutError(ValueError):
    pass


def _on(g, t, a, lp=None):
    return {"family": "on", "lp": lp, "game_onboard": g, "tyres_on": t, "air_on": a,
            "game_ext": None, "tyres_ext": None, "air_ext": None}


def _ext(r, t=0.0, a=0.0):
    return {"family": "ext", "lp": None, "r": r, "game_ext": 0.0, "tyres_ext": t, "air_ext": a,
            "game_onboard": None, "tyres_on": None, "air_on": None}


GAME_VIEWS = {
    "gopro": _on(0, 0, 0),
    "driver": _on(0, -2, -6, lp=13000),
    "wheel": _on(-3, 4, -1),
    "chase": _ext(7),
    "orbit": _ext(15),
    "overhead": _ext(22, t=-1),
    "trackside": _ext(20),
    "track": _ext(12),
    "passby": _ext(8),
}
SYNTH_ON = {"whine": 0, "hiss": 0, "pumps": 0, "tyres": 0, "air": -3}
SYNTH_EXT = {"whine": -4, "hiss": -12, "pumps": None, "tyres": -2, "air": None}
VIEWS = {k: {**v, "other": 0, **(SYNTH_ON if v["family"] == "on" else SYNTH_EXT)} for k, v in GAME_VIEWS.items()}
VIEWS["onboard"] = VIEWS["gopro"]


def load_stems(stems_dir):
    d = Path(stems_dir)
    stems = {}
    for f in sorted(d.glob("*.wav")):
        x, sr = dsp.read_wav(f)
        if sr != SR:
            raise CutError(f"{f}: {sr} Hz, the stems are {SR} Hz")
        stems[f.stem] = dsp.stereo(x)
    if not stems:
        raise CutError(f"no stems in {d}")
    return stems


def car_track(stems_dir, log=None):
    if log is None:
        for name in ("take.json", "meta.json"):
            meta = Path(stems_dir) / name
            if meta.exists():
                log = json.loads(meta.read_text(encoding="utf-8")).get("csv")
                if log:
                    break
    if not log:
        return None
    if not Path(log).is_file():
        raise CutError(f"the take log {log} does not exist. Give it with --log")
    d = np.genfromtxt(log, delimiter=",", names=True)
    return d["t_s"], d["x_m"], d["y_m"]


def distance_gain_db(r):
    return -GAIN_LAW * 20 * np.log10(np.maximum(r, NEAR_M) / REF_M)


def distance_fx(x, r):
    r = np.maximum(np.broadcast_to(np.asarray(r, float), (len(x),)), NEAR_M)
    g = db(distance_gain_db(r))[:, None]
    lr = np.log(r)
    w_mid = dsp.smoothstep(lr, np.log(7), np.log(20))[:, None]
    w_far = dsp.smoothstep(lr, np.log(20), np.log(60))[:, None]
    y = (1 - w_mid) * x + w_mid * ((1 - w_far) * dsp.filt(x, "lp", 9000) + w_far * dsp.filt(x, "lp", 3800))
    wet = dsp.reverb(y.mean(1), garage.exterior_ir()) * (db(-16) + (db(-9) - db(-16)) * w_mid)
    return g * (y + wet)


def mix_view(stems, view, i0=0, i1=None, r=None, distance=True):
    v = VIEWS[view]
    n = max(len(x) for x in stems.values())
    i1 = n if i1 is None else i1
    out = np.zeros((i1 - i0, 2))
    for k, x in stems.items():
        g = v.get(k, v["other"])
        if g is None:
            continue
        a, b = max(i0, 0), min(i1, len(x))
        if b > a:
            out[a - i0: b - i0] += db(g) * x[a:b]
    if v.get("lp"):
        out = dsp.filt(out, "lp", v["lp"], order=2)
    if v["family"] == "ext" and distance:
        out = distance_fx(out, v["r"] if r is None else r)
    return out


def take_times(t_in, dur, speed):
    tau = np.arange(int(round(dur * SR))) / SR
    if isinstance(speed, (int, float)):
        return t_in + tau * float(speed)
    from beamng.media.edit.plan import parse_speed
    kt, ks = np.array(parse_speed(speed), float).T
    sp = np.interp(tau, kt, ks)
    return t_in + np.concatenate([[0], np.cumsum(0.5 * (sp[1:] + sp[:-1]) / SR)])


def read_at(seg, pos):
    d = np.diff(pos)
    if len(pos) > 1 and np.allclose(d, 1.0) and abs(pos[0] - round(pos[0])) < 1e-6:
        i = int(round(pos[0]))
        return seg[i: i + len(pos)]
    if len(d) and d.max() > 1.0:
        seg = dsp.filt(seg, "lp", 0.45 * SR / d.max(), order=4)
    k = np.arange(len(seg))
    return np.stack([np.interp(pos, k, seg[:, c]) for c in range(2)], 1)


def doppler_times(tt, r):
    # The picture and the sound are in sync at the closest point.
    return tt - (r - r.min()) / dsp.C_AIR


def log_range(cam, track):
    def rng(tt):
        c = cam(tt)
        dx = np.interp(tt, track[0], track[1]) - c[:, 0]
        dy = np.interp(tt, track[0], track[2]) - c[:, 1]
        return np.sqrt(dx ** 2 + dy ** 2 + c[:, 2] ** 2)
    return rng


def read_poses(path):
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) < 2:
        raise CutError(f"{path}: a frames file needs two frames or more")
    rows.sort(key=lambda r: r["t"])
    i = np.array([r["i"] for r in rows], float)
    t = np.array([r["t"] for r in rows], float)
    cam = np.array([r["cam"][0] for r in rows], float)
    car = np.array([r["car"][0] for r in rows], float)
    step = np.median(np.diff(t) / np.maximum(np.diff(i), 1e-9))
    return {"i": i, "t": t, "r": np.linalg.norm(cam - car, axis=1), "fps": 1.0 / step}


def pose_range(poses):
    def rng(tt):
        return np.interp(tt, poses["t"], poses["r"])
    return rng


def pose_time(poses, index):
    i, t = poses["i"], poses["t"]
    if i[0] <= index <= i[-1]:
        return float(np.interp(index, i, t))
    return float(t[0] + (index - i[0]) / poses["fps"])


def render(stems, view, t_in, dur, speed=1.0, rng=None, pad_s=0.4):
    tt = take_times(t_in, dur, speed)
    v = VIEWS[view]
    r = None
    if rng is not None and v["family"] == "ext":
        r = rng(tt)
        if view in DOPPLER_MODES:
            tt = doppler_times(tt, r)
    a = int(np.floor((tt.min() - pad_s) * SR))
    b = int(np.ceil((tt.max() + pad_s) * SR))
    seg = mix_view(stems, view, a, b, distance=r is None)
    y = read_at(seg, tt * SR - a)
    if r is not None:
        y = distance_fx(y, r)
    return y, r


def shot_camera(s):
    cam = s.get("camera") if isinstance(s.get("camera"), dict) else {}
    h = float(s.get("cam_h", cam.get("h", cam.get("height", 1.5)))) - CAR_H
    for src in (s, cam):
        for k in ("cam_xyz", "camera_xyz", "cam_pos", "camera_pos", "tripod", "xyz", "pos", "position"):
            p = src.get(k)
            if isinstance(p, (list, tuple)) and len(p) >= 2 and not isinstance(p[0], (list, dict)):
                x, y = float(p[0]), float(p[1])
                return lambda t, x=x, y=y: np.tile([x, y, h], (len(t), 1))
    path = s.get("cam_path") or s.get("poses") or cam.get("path") or cam.get("poses")
    if path:
        rows = [[p["t"], *(p.get("pos") or p.get("xyz"))[:2]] if isinstance(p, dict) else list(p)[:3] for p in path]
        a = np.array(rows, float)
        return lambda t: np.stack([np.interp(t, a[:, 0], a[:, 1]), np.interp(t, a[:, 0], a[:, 2]),
                                   np.full(len(t), h)], 1)
    return None


def load_plan(path):
    if not path:
        return {}
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    return {s["id"]: s for s in (d.get("shots", []) if isinstance(d, dict) else d)}


def view_of(mode):
    return mode if mode in VIEWS else "chase"


def note_view(note):
    return next((w for w in re.findall(r"[A-Za-z]+", note) if w in VIEWS), "chase")


def file_id(sid):
    s = str(sid)
    if s in ("", ".", "..") or PurePosixPath(s).name != s or PureWindowsPath(s).name != s:
        raise CutError(f"shot id {s!r} is not a plain file name. The id names the shot's WAV file")
    return s


def _resolve(text, base):
    p = PureWindowsPath(text) if "\\" in text else Path(text)
    return p if p.is_absolute() else Path(base, *p.parts)


def source_folder(src, edl_dir):
    if src.get("film"):
        return _resolve(str(src["film"]), edl_dir)
    pat = str(src.get("pattern") or "")
    return _resolve(pat, edl_dir).parent if pat else None


def find_poses(shot_id, folder, poses_dir):
    candidates = []
    if poses_dir:
        if folder is not None:
            candidates.append(Path(poses_dir) / f"{folder.name}.frames.jsonl")
        candidates.append(Path(poses_dir) / f"{shot_id}.frames.jsonl")
    if folder is not None:
        candidates.append(Path(str(folder.parent)) / f"{folder.name}.frames.jsonl")
    return next((c for c in candidates if c.is_file()), None)


def shot_range(ps, poses, track):
    if poses is not None:
        return pose_range(poses)
    cam = shot_camera(ps) if ps else None
    if cam is not None and track is not None:
        return log_range(cam, track)
    return None


def finish(x, tail_s):
    k = int(tail_s * SR)
    x = dsp.fade(x, 0.005, 0.0)
    if k:
        x[-k:] *= (np.cos(0.5 * np.pi * np.arange(k) / k) ** 2)[:, None]
    pk = np.abs(x).max()
    if pk > db(-1):
        x *= db(-1) / pk
    return x, bool(pk > db(-1))


def cmd_edl(args, stdout):
    import yaml

    from beamng.media.edit.plan import merge_defaults
    edl = yaml.safe_load(Path(args.edl).read_text(encoding="utf-8"))
    edl_dir = Path(args.edl).parent
    shots = [merge_defaults(edl.get("defaults") or {}, s) for s in edl["shots"]]
    for i, s in enumerate(shots):
        file_id(s.setdefault("id", f"s{i:02d}"))
    plan_shots = load_plan(args.shots)
    if not plan_shots:
        stdout.write("no shot plan: views come from the notes, cameras only from frames.jsonl files\n")
    edit = json.loads(Path(args.plan).read_text(encoding="utf-8")) if args.plan else None
    timing = {s["id"]: s for s in edit["shots"]} if edit else {}
    stems, track = None, None
    od = Path(args.out)
    rows, placed = [], []
    for s in shots:
        sid, src, note = s["id"], s.get("source") or {}, s.get("note") or ""
        tm = timing.get(sid, {})
        speed = tm.get("speed", s.get("speed", 1.0))
        dur = (tm["end"] - tm["start"]) if tm else s.get("dur")
        if dur is None:
            stdout.write(f"skip {sid}: length in beats or bars; give --plan\n")
            continue
        if tm.get("freeze", s.get("freeze")) is not None:
            # The editor holds one frame for the whole shot, so no stretch of the take matches the picture.
            stdout.write(f"skip {sid}: a freeze shot has no moving take, so it has no sound bed\n")
            continue
        s_in = float(tm.get("in", s.get("in")) or 0.0)
        folder = source_folder(src, edl_dir)
        ps = (plan_shots.get(folder.name) if folder is not None else None) or plan_shots.get(sid)
        poses_path = find_poses(sid, folder, args.poses)
        poses = read_poses(poses_path) if poses_path else None
        mt = re.search(r"take (\d+(?:\.\d+)?)", note)
        if poses is not None:
            fps = float(src.get("fps") or poses["fps"])
            t_in = pose_time(poses, float(src.get("start_number", 0)) + s_in * fps)
        elif folder is not None and ps:
            # Frame i of a film folder shows take_t0 + i / fps.
            t_in = float(ps["take_t0"]) + s_in
        elif mt:
            t_in = float(mt.group(1))
        else:
            stdout.write(f"skip {sid}: no take time (card or slate)\n")
            continue
        if stems is None:
            stems, track = load_stems(args.stems), car_track(args.stems, args.log)
        mode = (ps or {}).get("mode") or note_view(note)
        view = view_of(mode)
        rng = shot_range(ps, poses, track)
        x, r = render(stems, view, t_in, dur + args.tail, speed, rng)
        row = {"id": sid, "dur": round(float(dur), 4), "speed": speed, "kind": "drive", "take_t_in": round(t_in, 3),
               "view": view, "camera": rng is not None, "poses": str(poses_path) if poses_path else None,
               "doppler": bool(rng is not None and view in DOPPLER_MODES),
               "r_min_m": None if r is None else round(float(r.min()), 1)}
        x, limited = finish(x, args.tail)
        f = od / f"{sid}.wav"
        dsp.write_wav(f, x)
        rep = dsp.report(sid, x[: len(x) - int(args.tail * SR)])
        row.update(file=str(f), limited=limited, **{k: v for k, v in rep.items() if k != "stem"})
        rows.append(row)
        if tm:
            placed.append((tm["start"], x))
        stdout.write(f"{row}\n")
    od.mkdir(parents=True, exist_ok=True)
    (od / "cuts.json").write_text(json.dumps({"edl": str(args.edl), "shots": str(args.shots) if args.shots else None,
                                              "plan": str(args.plan) if args.plan else None, "tail_s": args.tail,
                                              "cuts": rows}, indent=1), encoding="utf-8")
    if edit:
        total = edit["frames"] / edit["fps"]
        bed = np.zeros((int(round((total + args.tail) * SR)), 2))
        for t0, x in placed:
            dsp.place(bed, x, t0)
        bed, _ = finish(bed[: int(round(total * SR))], 0.0)
        dsp.write_wav(od / "bed.wav", bed)
        stdout.write(f"{dsp.report('bed', bed)}\n")
    return 0


def cmd_shots(args, stdout):
    d = json.loads(Path(args.shots).read_text(encoding="utf-8"))
    shots = [s for s in (d["shots"] if isinstance(d, dict) else d) if not args.ids or s["id"] in args.ids]
    for s in shots:
        file_id(s["id"])
    stems, track = load_stems(args.stems), car_track(args.stems, args.log)
    od = Path(args.out)
    rows = []
    for s in shots:
        view = view_of(s["mode"])
        poses_path = find_poses(s["id"], None, args.poses)
        rng = shot_range(s, read_poses(poses_path) if poses_path else None, track)
        x, _ = render(stems, view, s["take_t0"], s["take_t1"] - s["take_t0"], 1.0, rng)
        x, _ = finish(dsp.fade(x, 0.01, 0.01), 0.0)
        f = od / f"{s['id']}_{view}.wav"
        dsp.write_wav(f, x)
        rows.append({"id": s["id"], "file": str(f), "view": view, "take_t0": s["take_t0"],
                     "doppler": bool(rng is not None and view in DOPPLER_MODES), **dsp.report(s["id"], x)})
        stdout.write(f"{rows[-1]}\n")
    od.mkdir(parents=True, exist_ok=True)
    (od / "shots.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return 0


def cmd_window(args, stdout):
    stems = load_stems(args.stems)
    rng = None
    if args.poses:
        rng = pose_range(read_poses(args.poses))
    elif args.cam:
        track = car_track(args.stems, args.log)
        if track is None:
            raise CutError("--cam needs the take log: give --log, or stems with a take.json or meta.json")
        x_, y_, h_ = args.cam
        rng = log_range(shot_camera({"cam_xyz": [x_, y_], "cam_h": h_}), track)
    x, r = render(stems, args.view, args.t0, args.t1 - args.t0, args.speed, rng)
    x, _ = finish(dsp.fade(x, 0.01, 0.05), 0.0)
    dsp.write_wav(args.o, x)
    stdout.write(f"{dsp.report(Path(args.o).stem, x)} {'' if r is None else f'r {r.min():.1f}-{r.max():.1f} m'}\n")
    return 0


def cmd_level(args, stdout):
    x, sr = dsp.read_wav(args.wav)
    if sr != SR:
        raise CutError(f"resample to {SR} Hz first: ffmpeg -i in.wav -ar {SR} -c:a pcm_s24le out.wav")
    x = dsp.stereo(x)
    lufs = dsp.loudness(x)[0]
    if not np.isfinite(lufs):
        raise CutError(f"{args.wav}: the recording is silent or under the -70 LUFS gate, so it has no loudness to set")
    y = x * db(args.lufs - lufs)
    if np.abs(y).max() > db(-1):
        y *= db(-1) / np.abs(y).max()
        stdout.write("limited by the peak: the stem is quieter than the target\n")
    dsp.write_wav(args.o, y)
    stdout.write(f"{dsp.report(Path(args.o).stem, y)}\n")
    return 0
