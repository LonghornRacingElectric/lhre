import argparse
import json
import math
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from beamng import paths
from beamng.media.overlay import columns
from beamng.media.overlay.columns import LogError
from beamng.media.overlay.telemetry import Telemetry, fmt_clock, load_cones, load_line, to_map

OUT = paths.SIMULATION / "out" / "beamng" / "media" / "overlay"
PREVIEW_FPS = 25
PROG = "python -m beamng.media.overlay"


def windows_arg(text):
    ws = []
    for part in text.split(","):
        try:
            a, b = (float(x) for x in part.split(":"))
        except ValueError as err:
            raise argparse.ArgumentTypeError(f"bad window {part}: write it as START:END in s") from err
        if b <= a:
            raise argparse.ArgumentTypeError(f"bad window {part}: the end must be after the start")
        ws.append((a, b))
    return sorted(ws)


def floats_arg(n):
    def parse(text):
        try:
            values = [float(x) for x in text.split(",")]
        except ValueError as err:
            raise argparse.ArgumentTypeError(f"{text} is not a comma list of numbers") from err
        if n and len(values) != n:
            raise argparse.ArgumentTypeError(f"{text} must have {n} numbers")
        return values
    return parse


def parse_args(argv):
    p = argparse.ArgumentParser(prog=PROG, description="Draw a telemetry HUD from a run log, as transparent frames "
                                                       "for a video edit.")
    p.add_argument("--log", type=Path, required=True,
                   help="the run log, a CSV with a header row. Default columns: the BeamNG driver log")
    p.add_argument("--columns", type=Path,
                   help="a YAML or JSON column map for a log with other column names or units, such as a real car log")
    p.add_argument("--frame", type=floats_arg(3), default=[0.0, 0.0, 0.0], metavar="ANG,U0,V0",
                   help="the map frame: world = R(ANG) ([u, v] + [U0, V0]), ANG in rad, U0 and V0 in m. "
                        "Default: the frame of the log")
    p.add_argument("--cones", type=Path,
                   help="the cones for the mini map in the map frame: a YAML with lhr_cones, or fssim cone lists")
    p.add_argument("--line", type=Path,
                   help="the course line for the mini map in the map frame: .npy (station, x, y, ...) or a CSV with "
                        "x_m and y_m. Default: the path in the log")
    p.add_argument("--frames", type=Path,
                   help="preview and still: background frames f_NNNNN.jpg, where frame f shows (f + 1) / 25 s")
    p.add_argument("--font-head", type=Path, help="a TTF or OTF for numbers and labels. Default: Pillow's own font")
    p.add_argument("--font-body", type=Path, help="a TTF or OTF for units and small text. Default: Pillow's own font")
    p.add_argument("--anim", type=float, default=0.3, help="the in and out animation, in s. 0 shows the panels with no animation")
    p.add_argument("--caption", default="", help="text under the mini map. Default: none")
    p.add_argument("--lap-times", type=floats_arg(0),
                   help="the game's own lap times for the LAST readout, in s, as a comma list")
    p.add_argument("--scale", type=float, default=1.0, help="the output size as a multiple of 1920x1080")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="an RGBA PNG sequence for each window, and manifest.json")
    r.add_argument("--windows", type=windows_arg, required=True, help="log time windows in s: 3:11,21:25")
    r.add_argument("--fps", type=int, default=60, choices=(25, 30, 50, 60))
    r.add_argument("--out", type=Path, help=f"default: {OUT / 'seq'}")
    v = sub.add_parser("preview", help="an H.264 MP4 of the HUD over --frames at 25 fps. Needs ffmpeg")
    v.add_argument("--start", type=float, default=2.0)
    v.add_argument("--end", type=float, default=12.0)
    v.add_argument("--windows", type=windows_arg, help="default: from --start + 1 s to --end - 1 s")
    v.add_argument("--out", type=Path, help=f"default: {OUT / 'preview_overlay.mp4'}")
    s = sub.add_parser("still", help="the HUD at one time as a PNG, and over the --frames frame if given")
    s.add_argument("--t", type=float, required=True)
    s.add_argument("--tag")
    s.add_argument("--out", type=Path, help=f"default: {OUT}")
    sub.add_parser("laps", help="print the lap starts, the line crossings and the LAST readouts")
    args = p.parse_args(argv)
    for name in ("log", "columns", "cones", "line", "font_head", "font_body"):
        f = getattr(args, name)
        if f is not None and not f.is_file():
            p.error(f"{f} does not exist")
    if args.cmd == "preview":
        if args.frames is None:
            p.error("preview needs --frames")
        if args.end <= args.start:
            p.error("--end must be after --start")
    if args.frames is not None and not args.frames.is_dir():
        p.error(f"{args.frames} is not a folder")
    if args.scale <= 0:
        p.error("--scale must be more than 0")
    return args


def load(args):
    data = columns.read_log(args.log, columns.load_map(args.columns))
    return data, Telemetry(data, tuple(args.frame), args.lap_times)


def build_hud(args, data, tel):
    from beamng.media.overlay.hud import Hud
    cones = load_cones(args.cones) if args.cones else []
    if args.line:
        line = load_line(args.line)
    else:
        line = np.column_stack(to_map(data["x_m"], data["y_m"], args.frame))
    return Hud(tel, np.asarray(cones, float).reshape(-1, 2), np.asarray(line, float), font_head=args.font_head,
               font_body=args.font_body, caption=args.caption, scale=args.scale)


def preview_frame(frames_dir, t, fps=PREVIEW_FPS):
    # The capture polls the camera after each advance(1 / fps), so frame f shows (f + 1) / fps.
    n = len(list(Path(frames_dir).glob("f_*.jpg")))
    if n == 0:
        raise LogError(f"{frames_dir} has no f_*.jpg frames")
    f = int(min(max(round(t * fps) - 1, 0), n - 1))
    return Path(frames_dir) / f"f_{f:05d}.jpg", f


def background(frames_dir, t, size):
    from PIL import Image
    p, _ = preview_frame(frames_dir, t)
    return Image.open(p).convert("RGB").resize(size, Image.Resampling.LANCZOS).convert("RGBA")


def cmd_laps(tel, stdout):
    for k, (t0, t1) in enumerate(zip(tel.lap_start, tel.lap_end, strict=True)):
        stdout.write(f"lap {k + 1}: start {t0:8.3f}  crossing {t1:8.3f}  measured {t1 - t0:7.3f}  "
                     f"shown LAST {fmt_clock(tel.lap_time[k])}\n")
    for t in (0.0, 2.0, tel.lap_start[0], tel.lap_start[0] + 1.0):
        s = tel.at(t)
        stdout.write(f"t {t:6.2f}: LAP {s['lap']}/{tel.n_laps} {fmt_clock(s['lap_t'])}\n")
    return 0


def cmd_render(args, hud, stdout):
    out = args.out or OUT / "seq"
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"fps": args.fps, "size": list(hud.size()), "anim_s": args.anim, "windows": []}
    for i, (t0, t1) in enumerate(args.windows):
        d = out / f"w{i:02d}_{t0:.2f}-{t1:.2f}_{args.fps}fps"
        d.mkdir(exist_ok=True)
        n = int(math.floor((t1 - t0) * args.fps + 1e-6)) + 1
        t_start = time.monotonic()
        for k in range(n):
            hud.frame(t0 + k / args.fps, [(t0, t1)], args.anim).save(d / f"f_{k:05d}.png", compress_level=1)
        manifest["windows"].append({"dir": d.name, "t0": t0, "t1": t1, "frames": n,
                                    "frame_k_take_time_s": f"{t0} + k / {args.fps}"})
        stdout.write(f"{d}: {n} frames in {time.monotonic() - t_start:.1f} s\n")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return 0


def cmd_preview(args, hud, stdout):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise LogError("preview needs ffmpeg 7 or later on the PATH")
    windows = args.windows or [(args.start + 1.0, args.end - 1.0)]
    out = args.out or OUT / "preview_overlay.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    fps = PREVIEW_FPS
    w, h = hud.size()
    n = int(round((args.end - args.start) * fps))
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r",
           str(fps), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", str(out)]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    t_start = time.monotonic()
    try:
        for k in range(n):
            t = args.start + k / fps
            im = background(args.frames, t, (w, h))
            im.alpha_composite(hud.frame(t, windows, args.anim))
            ff.stdin.write(im.convert("RGB").tobytes())
    finally:
        ff.stdin.close()
        ff.wait()
    if ff.returncode != 0:
        raise LogError(f"ffmpeg stopped with exit code {ff.returncode}")
    stdout.write(f"{out}: {n} frames, log time {args.start}-{args.end} s, HUD {windows}, "
                 f"{time.monotonic() - t_start:.1f} s\n")
    return 0


def cmd_still(args, hud, stdout):
    out = args.out or OUT
    out.mkdir(parents=True, exist_ok=True)
    tag = args.tag or f"t{args.t:.2f}"
    ov = hud.frame(args.t, [(args.t - 5, args.t + 5)], args.anim)
    ov.save(out / f"still_{tag}_overlay.png")
    if args.frames is None:
        stdout.write(f"{tag}: t {args.t} s, {out / f'still_{tag}_overlay.png'}\n")
        return 0
    im = background(args.frames, args.t, hud.size())
    im.alpha_composite(ov)
    im.convert("RGB").save(out / f"still_{tag}_composite.png")
    _, f = preview_frame(args.frames, args.t)
    stdout.write(f"{tag}: t {args.t} s, background frame {f}\n")
    return 0


def main(argv=None, stdout=None):
    stdout = stdout or sys.stdout
    args = parse_args(argv)
    try:
        data, tel = load(args)
        if args.cmd == "laps":
            return cmd_laps(tel, stdout)
        hud = build_hud(args, data, tel)
        return {"render": cmd_render, "preview": cmd_preview, "still": cmd_still}[args.cmd](args, hud, stdout)
    except LogError as err:
        sys.stderr.write(f"{PROG}: {err}\n")
        return 2
