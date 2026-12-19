import json
from pathlib import Path

import numpy as np

from beamng.media.sound import cut, drive, dsp
from beamng.media.sound.dsp import SR, db

GAME_LUFS = -22.0
# A cut of the game's torque hiss (Hz, dB, Q), so the whine leads.
GAME_EQ = (3600.0, -4.0, 0.8)
EXCITE_DB = -24.0
SLIDE_HALF_S = 0.5
TOP_HALF_S = 0.6
BALANCE = {
    "on": {"tyres": -3.0, "air": -7.0},
    "ext": {"tyres": -1.0, "air": -20.0},
}


def game_on_take(path, offset_s, ratio, n):
    x, sr = dsp.read_wav(path)
    if sr != SR:
        raise ValueError(f"{path}: {sr} Hz, the stems are {SR} Hz")
    x = dsp.stereo(x)
    pos = (offset_s + ratio * np.arange(n) / SR) * SR
    i = np.floor(pos).astype(np.int64)
    f = (pos - i)[:, None]
    ok = (i >= 1) & (i < len(x) - 2)
    ic = np.clip(i, 1, len(x) - 3)
    y0, y1, y2, y3 = x[ic - 1], x[ic], x[ic + 1], x[ic + 2]
    y = y1 + 0.5 * f * (y2 - y0 + f * (2 * y0 - 5 * y1 + 4 * y2 - y3 + f * (3 * (y1 - y2) + y3 - y0)))
    return y * ok[:, None]


def excite(x, rel_db=EXCITE_DB):
    band = dsp.filt(x, "bp", (4000, 8000), order=2)
    h = dsp.filt(np.abs(band), "hp", 8500, order=4)
    ref = np.sqrt(np.mean(dsp.filt(x, "bp", (2000, 8000), order=2) ** 2))
    return x + h * db(rel_db) * ref / (np.sqrt(np.mean(h ** 2)) + 1e-12)


def window_lufs(x, t0, t1):
    a, b = max(int(t0 * SR), 0), min(int(t1 * SR), len(x))
    if b <= a:
        raise ValueError(f"the window {t0:g}-{t1:g} s has no audio: the take runs from 0 to {len(x) / SR:g} s")
    y = dsp.kweight(x[a:b]) ** 2
    return -0.691 + 10 * np.log10(y.sum(1).mean() + 1e-20)


def launch_time(d):
    names = d.dtype.names
    if "phase" in names and np.any(d["phase"] >= 1):
        return float(d["t_s"][int(np.argmax(d["phase"] >= 1))])
    return 0.0


def slide_window(d, t_launch):
    live = np.flatnonzero(d["t_s"] >= t_launch)
    i = live[int(np.argmax(np.abs(d["beta_deg"][live])))]
    t = float(d["t_s"][i])
    return t - SLIDE_HALF_S, t + SLIDE_HALF_S


def alignment(path, wav):
    if path is None:
        return 0.0, 1.0
    files = json.loads(Path(path).read_text(encoding="utf-8"))["files"]
    if Path(wav).name not in files:
        raise ValueError(f"{path} has no entry for {Path(wav).name}")
    a = files[Path(wav).name]
    return float(a["offset_s"]), float(a["ratio"])


def build(log, recordings, align=None, slide=None, out=None):
    d = drive.load(log)
    n = int((d["t_s"][-1] + 1.0) * SR)
    t_launch = launch_time(d)
    slide = slide or slide_window(d, t_launch)
    meta = {"csv": str(Path(log).resolve()), "time_base": "take time t_s, sample 0 = 0.0 s", "launch_s": t_launch,
            "game": {}, "balance_db": {}}
    stems = {}
    live = slice(int(t_launch * SR), None)
    for key, wav in recordings.items():
        offset_s, ratio = alignment(align, wav)
        x = game_on_take(wav, offset_s, ratio, n)
        x = excite(dsp.peaking(x, *GAME_EQ))
        lufs = dsp.loudness(x[live])[0]
        if not np.isfinite(lufs):
            raise ValueError(f"{wav}: no sound to measure from the launch at {t_launch:g} s on. Check the recording "
                             f"and its alignment")
        g = GAME_LUFS - lufs
        stems[key] = x * db(g)
        meta["game"][key] = {"file": str(wav), "offset_s": offset_s, "ratio": ratio, "gain_db": round(g, 2)}

    syn, ctrl = drive.synth(d, t_end=n / SR)
    meta["synth_control"] = ctrl
    i_top = int(np.argmax(d["speed_mps"]))
    t_top = float(d["t_s"][i_top])
    top = (t_top - TOP_HALF_S, t_top + TOP_HALF_S)
    for fam, game in (("on", "game_onboard"), ("ext", "game_ext")):
        for k, win in (("tyres", slide), ("air", top)):
            g = window_lufs(stems[game], *win) + BALANCE[fam][k] - window_lufs(syn[k], *win)
            stems[f"{k}_{fam}"] = syn[k] * db(g)
            meta["balance_db"][f"{k}_{fam}"] = {"window_s": [round(w, 2) for w in win], "gain_db": round(g, 2),
                                               "lu_vs_game": BALANCE[fam][k]}
    del syn
    meta["stems"] = []
    for k, x in stems.items():
        pk = np.abs(x).max()
        if pk > db(-1):
            raise ValueError(f"{k} peaks at {20 * np.log10(pk):.1f} dB FS")
        if out is not None:
            dsp.write_wav(Path(out) / f"{k}.wav", x)
        meta["stems"].append(dsp.report(k, x[live]))
    if out is not None:
        (Path(out) / "take.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return stems, meta


def write_views(stems, out, t_launch):
    rows = []
    for v in cut.GAME_VIEWS:
        x = cut.mix_view(stems, v)
        pk = np.abs(x).max()
        limited = bool(pk > db(-1))
        if limited:
            x *= db(-1) / pk
        dsp.write_wav(Path(out) / f"{v}.wav", x)
        rows.append({**dsp.report(v, x[int(t_launch * SR):]), "limited": limited})
    (Path(out) / "views.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return rows


def cmd_game(args, stdout):
    out = Path(args.out) / (args.name or Path(args.log).stem)
    stems, meta = build(args.log, {"game_onboard": args.onboard, "game_ext": args.ext}, args.align,
                        tuple(args.slide) if args.slide else None, out / "stems")
    for s in meta["stems"]:
        stdout.write(f"{s}\n")
    if args.views:
        for row in write_views(stems, out / "views", meta["launch_s"]):
            stdout.write(f"{row}\n")
    return 0
