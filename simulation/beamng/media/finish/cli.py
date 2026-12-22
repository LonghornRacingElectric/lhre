import argparse
import re
import subprocess
import sys
from pathlib import Path

from beamng.media.finish import chains, luts

STILLS = (".jpg", ".jpeg", ".png")


def parse_args(argv):
    p = argparse.ArgumentParser(prog="python -m beamng.media.finish",
                                description="Build the grade LUTs, or apply a finishing preset to a still or a clip.")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("luts", help="build the 3D LUTs and print a check of the greys and the brand colours")
    b.add_argument("names", nargs="*", help=f"LUTs to build. Default: all ({', '.join(luts.LUTS)})")
    b.add_argument("--out", type=Path, default=luts.OUT, help=f"LUT folder. Default: {luts.OUT}")
    b.add_argument("--size", type=int, default=luts.SIZE, help="points on each axis")
    a = sub.add_parser("apply", help="apply a preset to a still or a clip with ffmpeg")
    a.add_argument("preset", choices=list(chains.PRESETS))
    a.add_argument("src", type=Path)
    a.add_argument("dst", type=Path, help="a .jpg or .png gives one still. Any other suffix gives an x264 clip")
    a.add_argument("--lut-dir", type=Path, default=luts.OUT,
                   help=f"LUT folder. A missing or stale LUT is built there first. Default: {luts.OUT}")
    a.add_argument("--no-texture", action="store_true", help="the LUT only")
    a.add_argument("--prep", action="store_true", help="add motion blur first. The clip comes in at --src-fps")
    a.add_argument("--src-fps", type=int, default=100)
    a.add_argument("--fps", type=int, default=50)
    a.add_argument("--shutter", type=float, default=180.0, help="shutter angle in deg")
    a.add_argument("--mult", type=int, default=4, help="in-between frames per source frame")
    a.add_argument("--size", default="1920x1080", help="output size, WxH")
    a.add_argument("--src-size", help="with --prep: the source clip size, WxH. A larger source is downscaled in "
                                      "linear light before the motion blur. Default: --size")
    a.add_argument("--dry-run", action="store_true", help="print the ffmpeg command and do not run it")
    args = p.parse_args(argv)
    if args.cmd == "luts":
        bad = [n for n in args.names if n not in luts.LUTS]
        if bad:
            p.error(f"unknown LUT {', '.join(bad)}: use {', '.join(luts.LUTS)}")
        args.names = args.names or list(luts.LUTS)
        if args.size < 2:
            p.error("--size must be 2 or more")
    else:
        m = re.fullmatch(r"(\d+)x(\d+)", args.size)
        if not m:
            p.error(f"--size {args.size!r}: give WxH, for example 1920x1080")
        args.w, args.h = int(m.group(1)), int(m.group(2))
        ms = re.fullmatch(r"(\d+)x(\d+)", args.src_size or args.size)
        if not ms:
            p.error(f"--src-size {args.src_size!r}: give WxH, for example 3840x2160")
        args.sw, args.sh = int(ms.group(1)), int(ms.group(2))
    return args


def apply_command(args):
    # prep_chain downscales first: motion estimation at 4K costs 4 times as much as at 1080p.
    pre = (chains.prep_chain(args.src_fps, args.fps, args.sw, args.sh, args.w, args.h, args.shutter, args.mult)
           + ",") if args.prep else ""
    g = (f"[0:v]{pre}scale={args.w}:{args.h}:flags=lanczos,"
         + chains.chain(args.preset, args.w, args.h, lut_dir=args.lut_dir, texture=not args.no_texture) + "[out]")
    cmd = ["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", str(args.src), "-filter_complex", g, "-map", "[out]"]
    if args.dst.suffix.lower() in STILLS:
        cmd += ["-frames:v", "1", "-q:v", "2"]
    else:
        cmd += ["-c:v", "libx264", "-crf", "14", "-preset", "medium", "-tune", "grain",
                "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-colorspace", "bt709"]
    cmd.append(str(args.dst))
    return cmd


def main(argv=None, stdout=None):
    out = stdout or sys.stdout
    args = parse_args(argv)
    if args.cmd == "luts":
        for name in args.names:
            cube = luts.write_cube(args.out / f"{name}.cube", name, args.size, luts.LUTS[name])
            luts.report(name, luts.LUTS[name], cube, out)
        out.write(f"wrote {len(args.names)} LUTs to {args.out}\n")
        return 0
    cmd = apply_command(args)
    if args.dry_run:
        out.write(" ".join(cmd) + "\n")
        return 0
    lut = chains.PRESETS[args.preset]["lut"]
    if lut:
        luts.ensure(args.lut_dir, [lut])
    return subprocess.run(cmd, check=False).returncode
