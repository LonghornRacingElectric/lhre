import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

from beamng.media.edit import beats as beats_mod
from beamng.media.edit import check as check_mod
from beamng.media.edit import edl as edl_mod
from beamng.media.edit import graph, placeholders, plan, render, splice, wav
from beamng.media.edit.edl import EdlError
from beamng.media.finish import luts

PROG = "python -m beamng.media.edit"


def _ids(v):
    return [s for s in v.split(",") if s]


def _num(v, spec):
    return "unavailable" if v is None else format(v, spec)


def parse_args(argv):
    p = argparse.ArgumentParser(prog=PROG, description="Edit a video from an edit decision list (EDL), and make "
                                                       "and check the beat grid and the audio that it uses.")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="render an EDL to an MP4, or print its timeline")
    r.add_argument("edl", type=Path)
    r.add_argument("--plan", action="store_true", help="print the timeline, write <out>.plan.json and stop")
    r.add_argument("--check", action="store_true", help="after the render, check the cuts against the beats")
    r.add_argument("--check-only", action="store_true", help="check an existing render and stop")
    r.add_argument("--draft", action="store_true", help="half size, fast presets, no motion blur")
    r.add_argument("--jobs", type=int, default=6, help="shot clips rendered at the same time")
    r.add_argument("--no-cache", action="store_true", help="render every shot clip again")
    r.add_argument("--nomusic", action="store_true", help="also write <out>_nomusic.mp4, with the effects only")
    r.add_argument("--review", action="store_true", help="also write <out>_review720.mp4, below 30 MB")
    r.add_argument("--prune", action="store_true", help="delete cached shot clips that this EDL does not use")
    r.add_argument("--ram-floor", type=float, default=render.RAM_FLOOR_GB,
                   help=f"GB of RAM to keep free before a clip starts (default {render.RAM_FLOOR_GB})")
    r.add_argument("--nice", action="store_true", help="run ffmpeg below normal priority (Windows only)")
    r.add_argument("-o", "--output", type=Path, help="override output.file")
    r.add_argument("--lut-dir", type=Path,
                   help="the LUT folder of the finish presets. Missing or stale LUTs are built there. "
                        "Default: <work_dir>/luts")
    r.add_argument("--font", type=Path, help="the default font for titles and slates. Default: the EDL's font, "
                                             "else Pillow's built-in font")
    b = sub.add_parser("beats", help="estimate the tempo and the beat grid of a music file")
    b.add_argument("audio", type=Path, help="any audio file that ffmpeg decodes")
    b.add_argument("-o", "--out", type=Path, help="the grid JSON. Default: AUDIO with the suffix .beats.json")
    b.add_argument("--bpm", type=float, help="fix the tempo, in bpm")
    b.add_argument("--offset", type=float, help="with --bpm: the time in s of any one beat. Skips the estimate")
    b.add_argument("--beats-per-bar", type=int, default=4)
    b.add_argument("--downbeat", type=int, help="the index in beats of the first downbeat. Overrides the guess")
    b.add_argument("--min-bpm", type=float, default=70.0)
    b.add_argument("--max-bpm", type=float, default=180.0)
    b.add_argument("--plot", type=Path, help="write a PNG of the envelope with the grid")
    ph = sub.add_parser("placeholders", help="make the placeholder music (120 bpm), buzzer and garage door sound")
    ph.add_argument("--out", type=Path, default=placeholders.OUT, help=f"default: {placeholders.OUT}")
    s = sub.add_parser("splice", help="cut bars out of a song at two downbeats, with its beat grid")
    s.add_argument("song", type=Path)
    s.add_argument("grid", type=Path, help="the song's beat grid JSON, with beats and downbeats")
    s.add_argument("--out-bar", type=int, required=True, help="leave the song at this bar's downbeat")
    s.add_argument("--in-bar", type=int, required=True, help="come back in at this bar's downbeat")
    s.add_argument("--xfade-ms", type=float, default=40.0)
    s.add_argument("--sr", type=int, default=48000)
    s.add_argument("--outdir", type=Path, default=edl_mod.OUT / "music", help=f"default: {edl_mod.OUT / 'music'}")
    s.add_argument("--name", help="output base name. Default: <song>_edit")
    k = sub.add_parser("sky", help="measure the odd/even sky flicker of shots in a render")
    k.add_argument("video", type=Path)
    k.add_argument("--shots", type=_ids, required=True, help="shot ids as a comma list, for example V05,V06")
    k.add_argument("--plan", type=Path, help="the render's plan JSON. Default: <video>.plan.json")
    k.add_argument("--width", type=int, default=1920)
    k.add_argument("--height", type=int, default=1080)
    k.add_argument("--out", type=Path, help="the result JSON. Default: check/<video>_sky.json next to the video")
    args = p.parse_args(argv)
    if args.cmd == "render" and args.jobs < 1:
        p.error("--jobs must be 1 or more")
    if args.cmd == "beats":
        if args.offset is not None and args.bpm is None:
            p.error("--offset needs --bpm")
        if args.bpm is not None and args.bpm <= 0:
            p.error("--bpm must be positive")
        if args.min_bpm >= args.max_bpm:
            p.error("--min-bpm must be below --max-bpm")
    return args


def _render(args, out):
    edl, edl_path = edl_mod.load(args.edl)
    fps = int((edl.get("output") or {}).get("fps", 30))
    out_path = edl_mod.output_path(edl, edl_path, args.output, args.draft)
    pl = plan.build(edl, edl_path.parent, fps)
    out.write(plan.table(pl) + "\n")
    if args.plan:
        out.write(f"plan: {plan.write_json(pl, out_path)}\n")
        return 0
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ctx = graph.Ctx(edl, edl_path.parent, args.draft, fps, edl_mod.work_dir(edl, edl_path), args.lut_dir,
                    str(args.font.resolve()) if args.font else None)
    check_dir = out_path.parent / "check"
    if args.check_only:
        check_mod.check(pl, out_path, check_dir, out)
        return 0

    segs = [graph.build_segment(s, i, ctx) for i, s in enumerate(pl["shots"])]
    assembly = graph.build_assembly(edl, pl, segs, ctx, out_path)
    for sg in segs:
        for w in sg["warn"]:
            out.write(f"  warning: shot {sg['id']}: {w}\n")
    built = luts.ensure(ctx.lut_dir, sorted(ctx.luts))
    for path in built:
        out.write(f"  built {path}\n")
    t_all = time.time()
    out.write(f"pass 1: {len(segs)} shots, {args.jobs} at a time, {ctx.W}x{ctx.H} @ {fps}\n")
    interp = {s["id"]: s.get("_interp", "-") for s in pl["shots"]}
    done = render.render_segments(segs, ctx, args.jobs, args.no_cache, args.ram_floor, args.nice)
    for (sid, dt, cached), sg in zip(done, segs, strict=True):
        out.write(f"  {sid:<12} {'cached' if cached else f'{dt:6.1f} s'}  {sg['frames']} f  interp={interp[sid]}\n")
    t1 = time.time() - t_all

    out.write("pass 2: transitions, fades, audio\n")
    t2 = render.run_ffmpeg(assembly, ctx.work, "assembly", args.ram_floor, args.nice)
    total = time.time() - t_all
    nf = pl["total_frames"]
    out.write(f"done: {out_path}  {nf} frames ({nf / fps:.2f} s)  pass1 {t1:.1f} s, pass2 {t2:.1f} s, "
              f"total {total:.1f} s = {nf / total:.1f} output fps\n")
    plan.write_json(pl, out_path)
    if args.nomusic:
        nm = out_path.with_name(out_path.stem + "_nomusic" + out_path.suffix)
        dt = render.remux_nomusic(edl, pl, ctx, out_path, nm, args.ram_floor, args.nice)
        out.write(f"no-music copy: {nm} ({dt:.1f} s)\n")
    if args.review:
        rv = out_path.with_name(out_path.stem + "_review720" + out_path.suffix)
        dt = render.review_copy(out_path, rv, ctx, ram_floor=args.ram_floor, nice=args.nice)
        out.write(f"review copy: {rv} ({rv.stat().st_size / 2**20:.1f} MB, {dt:.1f} s)\n")
    if args.prune:
        keep = {sg["out"].name for sg in segs} | {sg["gfile"].name for sg in segs}
        # A .part clip or a graph file belongs to a render that may still run in another process.
        gone = [f for f in (ctx.work / "seg").iterdir()
                if f.name not in keep and not f.name.endswith((".part.mp4", ".graph.txt"))]
        for f in gone:
            try:
                f.unlink()
            except PermissionError:
                out.write(f"  prune: {f.name} is in use: kept\n")
        out.write(f"pruned {len(gone)} stale cache files\n")
    if args.check:
        check_mod.check(pl, out_path, check_dir, out)
    return 0


def _beats(args, out):
    d, plot_data = beats_mod.analyze_file(args.audio, bpm=args.bpm, offset=args.offset,
                                          beats_per_bar=args.beats_per_bar, downbeat=args.downbeat,
                                          min_bpm=args.min_bpm, max_bpm=args.max_bpm)
    dest = args.out or args.audio.with_suffix(".beats.json")
    dest.write_text(json.dumps(d, indent=1), encoding="utf-8")
    if args.plot:
        beats_mod.plot(d, plot_data, args.plot)
    out.write(f"{d['method']}: {d['bpm']:.3f} bpm, first beat {d['first_beat']:.4f} s, "
              f"{len(d['beats'])} beats, downbeat index {d['downbeat_index']}, "
              f"confidence {d['confidence']:.2f} -> {dest}\n")
    return 0


def _splice(args, out):
    g = json.loads(args.grid.read_text(encoding="utf-8"))
    x = splice.decode(args.song, args.sr)
    y, info, peak = splice.splice(x, args.sr, g, args.out_bar, args.in_bar, args.xfade_ms, args.grid.name)
    name = args.name or args.song.stem + "_edit"
    args.outdir.mkdir(parents=True, exist_ok=True)
    out_wav = wav.write(args.outdir / f"{name}.wav", y, args.sr, bits=24)
    gj = args.outdir / f"{name}.grid.json"
    gj.write_text(json.dumps({"audio": str(out_wav).replace("\\", "/"), **info}, indent=1), encoding="utf-8")
    sp = info["splice"]
    out.write(f"{out_wav}: {info['duration']:.3f} s, source peak {20 * math.log10(peak + 1e-12):.2f} "
              f"dBFS, gain {info['gain_db']:.2f} dB\n")
    out.write(f"splice at {sp['at_s']:.4f} s (song {sp['song_out_s']:.4f} -> {sp['song_in_s']:.4f}), "
              f"shift {sp['shift_s']:.4f} s, xfade {sp['xfade_ms']:.1f} ms\n")
    out.write(f"{gj}: {len(info['beats'])} beats, {len(info['downbeats'])} downbeats\n")
    png = args.outdir / f"{name}_splice.png"
    splice.plot(x, y, args.sr, info, np.asarray(g["beats"], float), png)
    out.write(f"plot: {png}\n")
    return 0


def _sky(args, out):
    plan_json = args.plan or args.video.with_suffix(".plan.json")
    res = check_mod.sky_flicker(args.video, plan_json, args.shots, args.width, args.height)
    dest = args.out or args.video.parent / "check" / f"{args.video.stem}_sky.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(res, indent=1), encoding="utf-8")
    for sid, v in res.items():
        out.write(f"{sid}: sky Y {_num(v['sky_y'], '6.1f')} ({_num(v['sky_px'], '.0%')} of the band)  "
                  f"odd/even {_num(v['odd_even'], '.2f')}  median |e| {_num(v['median_abs_e'], '.2f')}  "
                  f"({v['frames']} frames)\n")
    out.write(f"wrote {dest}\n")
    return 0


def main(argv=None, stdout=None):
    out = stdout or sys.stdout
    args = parse_args(argv)
    try:
        if args.cmd == "render":
            return _render(args, out)
        if args.cmd == "beats":
            return _beats(args, out)
        if args.cmd == "placeholders":
            placeholders.write_all(args.out, out)
            return 0
        if args.cmd == "splice":
            return _splice(args, out)
        return _sky(args, out)
    except (EdlError, beats_mod.BeatsError, splice.SpliceError) as err:
        sys.stderr.write(f"{PROG} {args.cmd}: {err}\n")
        return 2
