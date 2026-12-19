import json
import shutil
import subprocess

import numpy as np

from beamng.media.edit import beats

SKY_Y = 110
SKY_BAND = 0.15


def detect_cuts(video):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf",
                          "scale=160:90,format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    fr = np.frombuffer(raw, np.uint8).reshape(-1, 90, 160).astype(np.float32)
    diff = np.concatenate([[0.0], np.abs(np.diff(fr, axis=0)).mean(axis=(1, 2))])
    return diff, fr.mean(axis=(1, 2))


def cut_rows(plan, diff, luma, out_grid=None):
    fps, grid = plan["fps"], plan["grid"]
    rows = []
    for i, s in enumerate(plan["shots"][1:], 1):
        e = s["_e0"] / fps
        typ = s["_tr"]["type"]
        _, d = grid.nearest(e) if grid else (0, float("nan"))
        det, ddf = "", ""
        e0 = s["_e0"]
        if typ in ("cut", "dip") and e0 >= len(diff):
            det = "unavailable"
        elif typ == "cut":
            # The largest frame difference within 3 frames of the plan, against the local motion (+-10 frames).
            lo = max(1, e0 - 3)
            k = lo + int(np.argmax(diff[lo:e0 + 4]))
            win = np.delete(diff[max(1, e0 - 10):e0 + 11], k - max(1, e0 - 10))
            ratio = diff[k] / (np.median(win) + 1e-3)
            det = f"{k / fps:.3f}" if ratio > 2.5 else f"weak {k / fps:.3f}"
            ddf = f"{k - e0:+d} x{ratio:.0f}"
        elif typ == "dip":
            w = s["_tr"]["frames"]
            seg = luma[max(0, e0 - w):e0 + w + 1]
            dark = np.where(seg <= seg.min() + 2.0)[0] + max(0, e0 - w)
            m = (dark[0] + dark[-1]) / 2
            det, ddf = f"{m / fps:.3f}", f"{m - e0 + 0.5:+.1f} L{seg.min():.0f}"
        else:
            det = "(blend)"
        ab, adm = "", ""
        if out_grid is not None and len(out_grid):
            j = int(np.argmin(np.abs(out_grid - e)))
            ab, adm = f"{out_grid[j]:.3f}", f"{(e - out_grid[j]) * 1000:+.0f}"
        rows.append({"n": i, "type": typ, "id": s["id"], "bar_beat": grid.bar_beat(e) if grid else "",
                     "planned": e, "grid_beat": e - d, "d_ms": d * 1000, "detected": det, "d_frames": ddf,
                     "audio_beat": ab, "audio_d_ms": adm})
    return rows


def check(plan, out_path, check_dir, stdout):
    from PIL import Image, ImageDraw, ImageFont

    fps, grid, shots = plan["fps"], plan["grid"], plan["shots"]
    check_dir.mkdir(parents=True, exist_ok=True)
    diff, luma = detect_cuts(out_path)

    out_grid = None
    try:
        d, _ = beats.analyze_file(out_path)
    except beats.BeatsError as err:
        stdout.write(f"beat estimation on the output failed: {err}\n")
    else:
        (check_dir / (out_path.stem + ".audio.beats.json")).write_text(json.dumps(d, indent=1), encoding="utf-8")
        # A drifting or spliced song needs the tracked beats, not the fixed grid.
        out_grid = np.asarray(d.get("tracked_beats") or d["beats"], float)
        if grid:
            stdout.write(f"output audio grid: {d['bpm']:.2f} bpm, first beat {d['first_beat']:.3f} s "
                         f"(EDL grid {grid.bpm:.2f} bpm)\n")

    stdout.write(f"\nCut check (times in video seconds, frame = 1/{fps} s)\n")
    stdout.write(f"{'#':>2} {'into':<10} {'id':<8} {'bar.bt':>6} {'planned':>8} {'grid beat':>9} {'d ms':>6} "
                 f"{'detected':>11} {'d frames':>10} {'audio beat':>10} {'d ms':>6}\n")
    for r in cut_rows(plan, diff, luma, out_grid):
        stdout.write(f"{r['n']:>2} {r['type']:<10} {r['id']:<8} {r['bar_beat']:>6} {r['planned']:8.3f} "
                     f"{r['grid_beat']:9.3f} {r['d_ms']:+6.0f} {r['detected']:>11} {r['d_frames']:>10} "
                     f"{r['audio_beat']:>10} {r['audio_d_ms']:>6}\n")

    pairs = [(max(0, s["_e0"] - 1), s["_e0"]) for s in shots[1:]]
    if not pairs:
        return
    want = sorted({n for p in pairs for n in p})
    sel = "+".join(f"eq(n\\,{n})" for n in want)
    tmp = check_dir / "_frames"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(out_path), "-vf",
                    f"select='{sel}',scale=480:270", "-fps_mode", "passthrough",
                    str(tmp / "c_%03d.jpg")], check=True)
    files = dict(zip(want, sorted(tmp.glob("c_*.jpg"), key=lambda p: int(p.stem[2:])), strict=False))
    tw, th, pad = 384, 216, 22
    rows_n = (len(pairs) + 1) // 2
    sheet = Image.new("RGB", (4 * tw, rows_n * (th + pad)), (20, 20, 20))
    dr = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(13)
    for cut, (s, pair) in enumerate(zip(shots[1:], pairs, strict=True)):
        r, c = divmod(cut, 2)
        for side, n in enumerate(pair):
            x0, y0 = (2 * c + side) * tw, r * (th + pad)
            if n in files:
                with Image.open(files[n]) as im:
                    sheet.paste(im.resize((tw, th)), (x0, y0 + pad))
            lab = (f"{'before' if side == 0 else 'after'} {cut + 1} {s['_tr']['type']}->{s['id']} "
                   f"f{n} {n / fps:.2f}s" + ("" if n in files else " not in the render"))
            dr.text((x0 + 4, y0 + 3), lab, fill=(255, 200, 120), font=font)
    sheet_path = check_dir / f"{out_path.stem}_cuts.jpg"
    sheet.save(sheet_path, quality=88)
    shutil.rmtree(tmp)
    stdout.write(f"contact sheet: {sheet_path}\n")


def flicker_stats(frames, sky_y=SKY_Y, min_sky=0.05):
    # One frame at a time, in the frames' own type: a float64 copy of a long shot can take GBs.
    f = np.asarray(frames)[2:-2]
    sky = np.array([float((fr > sky_y).mean()) for fr in f])
    y = np.array([fr[fr > sky_y].mean(dtype=np.float64) if k > min_sky else np.nan
                  for fr, k in zip(f, sky, strict=True)])
    e = y[1:-1] - 0.5 * (y[:-2] + y[2:])
    sign = (-1.0) ** np.arange(len(e))
    ok = np.isfinite(e)
    e, sign = e[ok], sign[ok]
    lit = np.isfinite(y).any()
    return {"frames": int(len(y)), "sky_px": round(float(sky.mean()), 2) if sky.size else None,
            "sky_y": round(float(np.nanmean(y)), 1) if lit else None,
            "odd_even": round(float(abs((sign * e).mean())), 2) if len(e) else None,
            "median_abs_e": round(float(np.median(np.abs(e))), 2) if len(e) else None}


def sky_flicker(mp4, plan_json, ids, width=1920, height=1080):
    shots = {s["id"]: s for s in json.loads(plan_json.read_text(encoding="utf-8"))["shots"]}
    missing = [sid for sid in ids if sid not in shots]
    if missing:
        raise ValueError(f"{plan_json} has no shot {', '.join(missing)}")
    h = int(round(height * SKY_BAND))
    res = {}
    for sid in ids:
        s = shots[sid]
        a, n = s["start_frame"], s["end_frame"] - s["start_frame"]
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(mp4), "-vf",
                              f"select='between(n,{a},{a + n - 1})',crop={width}:{h}:0:0,format=gray",
                              "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                             capture_output=True, check=True).stdout
        res[sid] = flicker_stats(np.frombuffer(raw, np.uint8).reshape(-1, h, width))
    return res
