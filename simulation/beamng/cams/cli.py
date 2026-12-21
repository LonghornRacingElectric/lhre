import argparse
import json
from pathlib import Path

from beamng import paths
from beamng.cams import encode, flicker, render, shots, sunprobe, supersample
from beamng.cams.modes import MODES
from beamng.cams.render import CLOUD_SEED
from beamng.drive.backend import TECH_PORT, BeamngpyBackend
from beamng.humandriver import showcase

OUT = paths.SIMULATION / "out" / "beamng" / "cams"
TAKE_LOG = paths.SIMULATION / "out" / "beamng" / "humandriver" / "take.csv"


def say(*parts):
    print(*parts, flush=True)


def game_parser():
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--port", type=int, default=TECH_PORT, help="the BeamNG.tech port")
    p.add_argument("--userfolder", type=Path, required=True,
                   help="the user folder of that game. The render views write their PNGs into it")
    p.add_argument("--gains-file", type=Path, default=showcase.GAINS_FILE, help="the driver gains of the take")
    p.add_argument("--settle-s", type=float, default=2.5, help="the driver's settle time before the launch, in s")
    return p


def scene_parser():
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--tod", type=float, default=0.235,
                   help="time of day. The game sets it, but it does not move the sun in a headless game")
    p.add_argument("--sun-az", type=float, default=300.0, help="sun compass bearing (clockwise from north), deg")
    p.add_argument("--sun-el", type=float, default=8.0, help="sun elevation, deg")
    p.add_argument("--cloud-seed", type=int, default=CLOUD_SEED,
                   help="cloud weather map seed, or -1 for the random map of the game (default: %(default)s)")
    p.add_argument("--cloud-vrt", type=int, default=1,
                   help="volumetric cloud downsample factor. 1 renders whole clouds in each frame. 0 keeps the "
                        "setting of the game")
    p.add_argument("--no-freeze", action="store_true", help="leave the clouds and the forest wind moving")
    p.add_argument("--gfx", help="game settings to set first, e.g. GraphicShadowsQuality=Ultra. The game saves them")
    return p


def parse_args(argv):
    p = argparse.ArgumentParser(prog="python -m beamng.cams",
                                description="Film a take of the human-like driver from many cameras in BeamNG.tech.")
    sub = p.add_subparsers(dest="cmd", required=True)
    game, scene = game_parser(), scene_parser()

    h = sub.add_parser("shots", parents=[game, scene], help="film a shot list")
    h.add_argument("--list", type=Path, required=True, help="the shot list JSON")
    h.add_argument("--ids", help="comma-separated shot ids. Default: all")
    h.add_argument("--out", type=Path, default=OUT / "shots")
    h.add_argument("--tag", default="cams_shots")
    h.add_argument("--take-log", type=Path, default=TAKE_LOG,
                   help="the take CSV that python -m beamng.humandriver wrote on this machine")
    h.add_argument("--take-md5", help="the md5 that the take CSV of this run must have. Default: the md5 of --take-log")
    h.add_argument("--res", default="1920x1080")
    h.add_argument("--quality", type=int, default=95)
    h.add_argument("--orbit-deg", type=float, default=120.0, help="orbit start angle from the car heading, deg")
    h.add_argument("--capture", choices=("view", "sensor", "both"), default="view",
                   help="view: render views (lights, post effects). sensor: the BeamNGpy camera. both: view into "
                        "<id>/ and sensor into <id>_sensor/")
    h.add_argument("--no-finish", action="store_true", help="stop after the last shot. No md5 check")
    h.add_argument("--handle", type=float, help="film take_in - handle to take_out + handle, in s")
    h.add_argument("--edl", type=Path, help="an EDL YAML. Its take windows replace take_in and take_out of the list")
    h.add_argument("--ss", type=int, default=1, choices=(1, 2),
                   help="supersample: render at ss times the size and downscale each frame in linear light. 2 gives "
                        "4K for 1080p. The downscale halves, so only 1 and 2 work")
    h.add_argument("--ss-format", choices=("png8", "png16", "jpg"), default="png8", help="frame format with --ss")
    h.add_argument("--resume", action="store_true",
                   help="skip the shots that are complete on disk and in the md5 logs, with the settings of this run. "
                        "Film any other shot again from its start")
    h.add_argument("--min-free-gb", type=float, default=4.0, help="stop when a drive has less free space, in GB")
    h.add_argument("--max-dev", type=float, default=0.05,
                   help="stop when the car is further than this from the take log, in m. 0 disables the check")
    h.add_argument("--take-in", help="in-point overrides, e.g. V01=1.8")
    h.add_argument("--fps", type=int, help="film every shot at this frame rate (preview)")
    h.add_argument("--res-all", help="film every shot at this size (preview), e.g. 640x360")

    t = sub.add_parser("still", parents=[game, scene], help="one frame of each mode, the car parked at the start")
    t.add_argument("--out", type=Path, default=OUT / "still")
    t.add_argument("--take-log", type=Path, default=TAKE_LOG)
    t.add_argument("--modes", default=",".join(MODES))
    t.add_argument("--res", default="1280x720")
    t.add_argument("--quality", type=int, default=95)
    t.add_argument("--capture", choices=("view", "sensor"), default="view")
    t.add_argument("--orbit-deg", type=float, default=120.0)
    t.add_argument("--tripod", help="u,v,height of the trackside and pass-by lens in the lot frame, in m")

    f = sub.add_parser("fovtest", parents=[game], help="measure the real FOV of both capture backends")
    f.add_argument("--out", type=Path, default=OUT / "fovtest")

    s = sub.add_parser("sunprobe", parents=[game], help="find a cloud seed that keeps the low sun clear")
    s.add_argument("--out", type=Path, default=OUT / "sunprobe")
    s.add_argument("--take-log", type=Path, default=TAKE_LOG)
    s.add_argument("--seeds", default="1-12", help="a seed range, e.g. 1-12")
    s.add_argument("--sun-az", type=float, default=300.0)
    s.add_argument("--sun-el", type=float, default=8.0)

    k = sub.add_parser("flicker", help="measure the sky flicker of a film folder")
    k.add_argument("root", type=Path, help="the folder with one subfolder of frames for each shot")
    k.add_argument("--ids", help="comma-separated shot folders. Default: every folder with frames")
    k.add_argument("--out", type=Path, default=OUT / "flicker.json")

    x = sub.add_parser("flicker-test", parents=[game], help="render one camera pose of a shot again and again")
    x.add_argument("--film", type=Path, required=True, help="the shots --out folder with <shot>.frames.jsonl")
    x.add_argument("--shot", required=True)
    x.add_argument("--frame", type=int, default=20)
    x.add_argument("--out", type=Path, default=OUT / "flicker_test")
    x.add_argument("--n", type=int, default=8)
    x.add_argument("--res", default="1920x1080")
    x.add_argument("--variants", default="still,step,twice",
                   help="still: no step between renders. step: 10 ms between renders. twice: keep the second of two")
    x.add_argument("--lua", action="append", default=[], help="name=lua code: a variant that runs this Lua first")
    x.add_argument("--fields", action="store_true", help="print the fields of the cloud layer")
    x.add_argument("--seq", action="store_true", help="use the camera of frames frame to frame + n - 1")
    x.add_argument("--sun-az", type=float, default=300.0)
    x.add_argument("--sun-el", type=float, default=8.0)
    x.add_argument("--cloud-seed", type=int, default=CLOUD_SEED)
    x.add_argument("--gfx", default="GraphicShadowsQuality=Ultra,GraphicLightingQuality=High")

    e = sub.add_parser("encode", help="one MP4 for each camera folder, with the post look, and a contact sheet")
    e.add_argument("frames", type=Path)
    e.add_argument("out", type=Path)
    e.add_argument("--fps", type=int, default=25)
    e.add_argument("--prefix", default="")
    e.add_argument("--no-look", action="store_true")
    e.add_argument("--cols", type=int, default=5)

    d = sub.add_parser("downscale", help="downscale f_*.jpg frames in linear light")
    d.add_argument("src", type=Path)
    d.add_argument("dst", type=Path)
    d.add_argument("--size", default="1920x1080")
    d.add_argument("--quality", type=int, default=95)
    return p.parse_args(argv)


def open_backend(args):
    return BeamngpyBackend.open(port=args.port, launch=False)


def measure_flicker(args):
    ids = args.ids.split(",") if args.ids else flicker.shot_folders(args.root)
    res = {}
    for sid in ids:
        r = flicker.measure(Path(args.root) / sid)
        if r:
            res[sid] = r
            say(sid, {k: v for k, v in r.items() if k != "series"})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res), encoding="utf-8")
    return res


def take_replayed(summary):
    """True when the pass drove the take again: the driver ended done and the run's take CSV has the take log's md5."""
    return bool(summary["identical"]) and summary["status"].get("state") == "done"


def main(argv=None, backend_factory=open_backend):
    args = parse_args(argv)
    if args.cmd == "shots":
        summary = shots.run_shots(args, backend_factory, say)
        # A run that --resume skips completely has no summary. --no-finish has no md5 to check.
        if summary is not None and not args.no_finish and not take_replayed(summary):
            say(f"the take did not end done (state {summary['status'].get('state')}), or its md5 is not the take "
                f"log's md5. The frames may not match the edit.")
            return 1
    elif args.cmd == "still":
        shots.run_still(args, backend_factory, say)
    elif args.cmd == "fovtest":
        render.run_fovtest(args, backend_factory, say)
    elif args.cmd == "sunprobe":
        sunprobe.probe_seeds(backend_factory(args), args, say)
    elif args.cmd == "flicker":
        measure_flicker(args)
    elif args.cmd == "flicker-test":
        flicker.flicker_test(backend_factory(args), args, say)
    elif args.cmd == "encode":
        encode.encode(args.frames, args.out, args.fps, args.prefix, args.no_look, args.cols, say=say)
    elif args.cmd == "downscale":
        n = supersample.downscale_folder(args.src, args.dst, tuple(int(v) for v in args.size.split("x")), args.quality)
        say("downscaled", n, "frames to", args.dst)
    return 0

