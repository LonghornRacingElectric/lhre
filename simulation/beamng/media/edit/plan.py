import copy
import json

import numpy as np

from beamng.media.edit.edl import EdlError, deep_merge
from beamng.media.edit.grid import Grid

XFADE = {"fade": "fade", "crossfade": "fade", "dip": "fadeblack", "white": "fadewhite"}
DEFAULT_TDUR = {"fade": 0.5, "crossfade": 0.5, "dip": 0.5, "white": 0.4, "whip": 0.3}
MIN_SHOT_S = 0.25
# Ordered by their priority in build_segment. A slate takes its background from color, so both are cards.
SOURCE_KINDS = {"slate": "card", "color": "card", "film": "film", "pattern": "pattern", "video": "video"}


def parse_speed(spec):
    if isinstance(spec, (int, float)):
        if spec <= 0:
            raise EdlError("speed must be > 0")
        return [(0.0, float(spec))]
    try:
        kf = sorted((float(t), float(s)) for t, s in spec)
    except (TypeError, ValueError) as err:
        raise EdlError(f"speed {spec!r}: give a number or a list of [t, speed] keyframes") from err
    if not kf or any(s <= 0 for _, s in kf):
        raise EdlError("speed must be > 0")
    return kf


def speed_at(v, kf):
    ts = [t for t, _ in kf]
    ss = [s for _, s in kf]
    return np.interp(v, ts, ss)


def remap_grid(kf, v0, v1, sub=8):
    pts = {v0, v1, 0.0}
    for (ta, sa), (tb, sb) in zip(kf, kf[1:], strict=False):
        for t in (ta, tb):
            if v0 < t < v1:
                pts.add(t)
        if sa != sb:
            for t in np.linspace(ta, tb, sub + 1)[1:-1]:
                if v0 < t < v1:
                    pts.add(float(t))
    v = np.array(sorted(pts))
    s = speed_at(v, kf)
    cum = np.concatenate([[0.0], np.cumsum(np.diff(v) * (s[1:] + s[:-1]) / 2)])
    cum -= np.interp(0.0, v, cum)
    return v, cum


def dur_for_out(kf, src_len):
    lo, hi = 0.0, 1.0
    while remap_grid(kf, 0.0, hi)[1][-1] < src_len:
        hi *= 2
    for _ in range(60):
        mid = (lo + hi) / 2
        if remap_grid(kf, 0.0, mid)[1][-1] < src_len:
            lo = mid
        else:
            hi = mid
    return hi


def parse_transition(t):
    if t is None or t == "cut":
        return {"type": "cut", "dur": 0.0}
    if isinstance(t, str):
        t = {"type": t}
    if not isinstance(t, dict):
        raise EdlError(f"transition {t!r}: give a type name or a mapping")
    t = dict(t)
    t.setdefault("type", "xfade" if "xfade" in t else "cut")
    typ = t["type"]
    if typ != "cut" and typ not in XFADE and typ != "whip" and "xfade" not in t:
        raise EdlError(f"unknown transition {typ!r}: use cut, fade, dip, whip, white or {{xfade: <name>}}")
    t.setdefault("dur", DEFAULT_TDUR.get(typ, 0.5))
    return t


def source_kind(src):
    return next((SOURCE_KINDS[k] for k in SOURCE_KINDS if k in src), None)


def merge_defaults(defaults, shot):
    s = deep_merge(defaults, shot)
    base, own = defaults.get("source"), shot.get("source")
    if isinstance(base, dict) and isinstance(own, dict) and source_kind(own) not in (None, source_kind(base)):
        s["source"] = copy.deepcopy(own)
    return s


def build(edl, edl_dir, fps):
    music = edl.get("music") or {}
    music_start = float(music.get("start", 0.0))
    bcfg = edl.get("beats") or {}
    grid = Grid.from_edl(bcfg, music_start, edl_dir)
    default_snap = bcfg.get("snap", "beat") if grid else "none"
    snap_end = bcfg.get("snap_end", default_snap) if grid else "none"

    defaults = edl.get("defaults") or {}
    shots = [merge_defaults(defaults, s) for s in edl["shots"]]
    n = len(shots)
    for i, s in enumerate(shots):
        s.setdefault("id", f"s{i:02d}")
        try:
            s["_kf"] = parse_speed(s.get("speed", 1.0))
            s["_tr"] = parse_transition(s.get("transition")) if i > 0 else {"type": "cut", "dur": 0.0}
        except EdlError as err:
            raise EdlError(f"shot {s['id']}: {err}") from err
        snap = s.get("snap", default_snap)
        s["_snap"] = "none" if snap in (False, None) else snap

    # A dip needs no overlap: each shot fades to or from black in its own clip, so the black frame is on the cut.
    for s in shots:
        d = s["_tr"]["dur"]
        f = 0 if s["_tr"]["type"] == "cut" else max(2, int(round(d * fps / 2)) * 2)
        s["_tr"]["frames"] = f
        s["_tr"]["overlap"] = 0 if s["_tr"]["type"] in ("cut", "dip") else f

    cuts = [0]
    for i, s in enumerate(shots):
        e0 = cuts[-1] / fps
        if ("beats" in s or "bars" in s) and grid is None:
            raise EdlError(f"shot {s['id']}: beats and bars need a beat grid (a 'beats' section with grid or bpm)")
        if "beats" in s:
            want = float(s["beats"]) * grid.period
        elif "bars" in s:
            want = float(s["bars"]) * grid.period * grid.bpb
        elif "dur" in s:
            want = float(s["dur"])
        elif "out" in s:
            src_in, src_out = float(s.get("in", 0.0)), float(s["out"])
            if src_out <= src_in:
                raise EdlError(f"shot {s['id']}: out {src_out:g} s must be after in {src_in:g} s")
            want = dur_for_out(s["_kf"], src_out - src_in)
        else:
            raise EdlError(f"shot {s['id']}: give dur, beats, bars or out")
        if want <= 0:
            raise EdlError(f"shot {s['id']}: the length must be positive, not {want:g} s")
        mode = shots[i + 1]["_snap"] if i + 1 < n else snap_end
        end = grid.snap(e0 + want, mode, e0 + MIN_SHOT_S) if grid else e0 + want
        s["_want"] = want
        s["_snapped_from"] = e0 + want
        cuts.append(max(cuts[-1] + 1, int(round(end * fps))))

    for i, s in enumerate(shots):
        s["_e0"], s["_e1"] = cuts[i], cuts[i + 1]
        s["_hin"] = s["_tr"]["overlap"] // 2
        s["_hout"] = shots[i + 1]["_tr"]["overlap"] // 2 if i + 1 < n else 0
        s["_dip_in"] = s["_tr"]["frames"] // 2 if s["_tr"]["type"] == "dip" else 0
        nxt = shots[i + 1]["_tr"] if i + 1 < n else {}
        s["_dip_out"] = nxt["frames"] // 2 if nxt.get("type") == "dip" else 0
        length = s["_e1"] - s["_e0"]
        if s["_hin"] + s["_hout"] + s["_dip_in"] + s["_dip_out"] > length:
            raise EdlError(f"shot {s['id']}: transitions ({s['_hin'] + s['_hout']} f) "
                           f"longer than the shot ({length} f)")
    return {"shots": shots, "cuts": cuts, "grid": grid, "fps": fps,
            "music_start": music_start, "total_frames": cuts[-1]}


def table(plan):
    fps, grid = plan["fps"], plan["grid"]
    lines = [f"\n{'#':>2} {'id':<12} {'cut s':>7} {'len s':>6} {'into':<9} {'snap':<5} "
             f"{'beat':>5} {'bar.bt':>6} {'d ms':>6} {'src in':>7} {'src out':>7} {'speed':<5} note"]
    for i, s in enumerate(plan["shots"]):
        t = s["_e0"] / fps
        ln = (s["_e1"] - s["_e0"]) / fps
        nb, dms, bb = ("", "", "")
        if grid:
            k, d = grid.nearest(t)
            nb, dms, bb = str(k), f"{d * 1000:+.0f}", grid.bar_beat(t)
        _, cum = remap_grid(s["_kf"], 0.0, ln)
        src_in = float(s.get("in", 0.0))
        tr = s["_tr"]["type"] + (f"{s['_tr']['dur']:.2f}" if s["_tr"]["type"] != "cut" else "")
        sp = s.get("speed", 1.0)
        sp = f"{sp}" if isinstance(sp, (int, float)) else "ramp"
        lines.append(f"{i:>2} {s['id']:<12} {t:7.3f} {ln:6.3f} {tr:<9} {s['_snap']:<5} {nb:>5} {bb:>6} "
                     f"{dms:>6} {src_in:7.3f} {src_in + cum[-1]:7.3f} {sp:<5} {s.get('note', '')}")
    end = plan["total_frames"] / fps
    extra = ""
    if grid:
        k, d = grid.nearest(end)
        extra = f"  (beat {k}, bar {grid.bar_beat(end)}, {d * 1000:+.0f} ms)"
    lines.append(f"   end {end:.3f} s, {plan['total_frames']} frames{extra}\n")
    return "\n".join(lines)


def to_json(plan):
    fps, nf = plan["fps"], plan["total_frames"]
    return {"fps": fps, "frames": nf, "duration": nf / fps, "music_start": plan["music_start"],
            "shots": [{"id": s["id"], "start": s["_e0"] / fps, "end": s["_e1"] / fps,
                       "start_frame": s["_e0"], "end_frame": s["_e1"],
                       "transition": dict(s["_tr"].items()),
                       "in": float(s.get("in", 0.0)), "speed": s.get("speed", 1.0),
                       "freeze": s.get("freeze"),
                       "note": s.get("note", ""),
                       "song_bar": plan["grid"].bar_beat(s["_e0"] / fps) if plan["grid"] else ""}
                      for s in plan["shots"]]}


def write_json(plan, out_path):
    path = out_path.with_suffix(".plan.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(to_json(plan), indent=1), encoding="utf-8")
    return path
