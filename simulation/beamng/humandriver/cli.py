import argparse
import json
import sys
import time
from pathlib import Path

from beamng import paths
from beamng.drive.backend import TECH_PORT, BeamngpyBackend, DriveError
from beamng.humandriver import showcase, take

OUT = paths.SIMULATION / "out" / "beamng" / "humandriver"


def parse_args(argv):
    d = take.TakeOptions()
    p = argparse.ArgumentParser(
        prog="python -m beamng.humandriver",
        description="Drive the showcase course on BeamNG.tech with the human-like driver, stepped, and save its log. "
                    "The defaults give the final showcase take.",
    )
    p.add_argument("--port", type=int, default=TECH_PORT, help="the BeamNG.tech port")
    p.add_argument("--home", help="the BeamNG.tech install folder, for a game that this command starts")
    p.add_argument("--user", help="the BeamNG.tech user folder, for a game that this command starts")
    p.add_argument("--no-launch", action="store_true", help="connect to a running BeamNG.tech and never start one")
    p.add_argument("--quit", action="store_true", help="close BeamNG.tech at the end")
    p.add_argument("--tag", default="take", help="the name of the log files")
    p.add_argument("--out", type=Path, default=OUT, help="the folder for <tag>.csv and <tag>.json")
    p.add_argument("--config", default=d.config, help="the lhr_orion config")
    p.add_argument("--no-prepare", action="store_true", help="the level and the car are already loaded")
    p.add_argument("--laps", type=int, default=d.laps)
    p.add_argument("--ay", type=float, default=d.ay, help="speed profile: lateral limit, m/s2")
    p.add_argument("--ax", type=float, default=d.ax, help="speed profile: drive limit, m/s2")
    p.add_argument("--brake", type=float, default=d.brake,
                   help="speed profile: braking limit, m/s2. Keep it at what the brake ceiling gives")
    p.add_argument("--vmax", type=float, default=d.vmax, help="speed profile: top speed, m/s")
    p.add_argument("--k-smooth-m", type=float, default=d.k_smooth_m,
                   help="speed profile: curvature smoothing length, m")
    p.add_argument("--no-slides", action="store_true", help="drive with no slide zones")
    p.add_argument("--slide-set", default=d.slide_set, choices=sorted(showcase.SLIDE_SETS))
    p.add_argument("--bias-tail-m", type=float, default=d.bias_tail_m,
                   help="hold a slide zone's aim offset this far past the zone, m")
    p.add_argument("--no-room-clip", action="store_true", help="let the aim offset come closer to a cone")
    p.add_argument("--room-push", type=float, default=d.room_push,
                   help="largest aim shift away from a near boundary cone, m. 0 turns it off")
    p.add_argument("--room-margin", type=float, default=d.room_margin,
                   help="line-to-cone distance that the room push wants, m")
    p.add_argument("--smooth-xy-m", type=float, default=d.smooth_xy_m,
                   help="Gaussian smoothing of the line, m. 0 keeps the line as it is")
    p.add_argument("--smooth-k-m", type=float, default=d.smooth_k_m, help="Gaussian smoothing of the curvature, m")
    p.add_argument("--start-back-m", type=float, default=d.start_back_m,
                   help="start the car this far before the first line point, m")
    p.add_argument("--settle-s", type=float, default=d.settle_s,
                   help="time on the parking brake before the launch, s")
    p.add_argument("--gains-file", type=Path, default=showcase.GAINS_FILE, help="a JSON file of driver gains")
    p.add_argument("--gains", default="{}", help="a JSON object of gains, merged over --gains-file")
    p.add_argument("--cones", choices=("visual", "physics", "none"), default=d.cones,
                   help="visual: static cones that the car drives through. physics: cone vehicles. none: no cones")
    p.add_argument("--time-limit-s", type=float, default=take.TIME_LIMIT_S,
                   help="stop when the simulated time passes this, s")
    p.add_argument("--dry-run", action="store_true", help="print the line and the start pose and stop")
    return p.parse_args(argv)


def options(args):
    gains = take.load_gains(args.gains_file, json.loads(args.gains), args.settle_s)
    # The driver also ends its own run at a time limit (300 s if it gets none), so give it the runner's limit.
    gains["time_limit_s"] = args.time_limit_s
    return take.TakeOptions(
        ay=args.ay, ax=args.ax, brake=args.brake, vmax=args.vmax, k_smooth_m=args.k_smooth_m,
        slides=not args.no_slides, slide_set=args.slide_set, bias_tail_m=args.bias_tail_m,
        room_clip=not args.no_room_clip, room_push=args.room_push, room_margin=args.room_margin,
        smooth_xy_m=args.smooth_xy_m, smooth_k_m=args.smooth_k_m, start_back_m=args.start_back_m,
        settle_s=args.settle_s, laps=args.laps, cones=args.cones, config=args.config,
        gains=gains)


def dry_run(opts):
    line, vprof, smooth = take.driver_line(opts)
    x0, y0, yaw = take.start_pose(line, opts.start_back_m)
    return {"points": len(line["x"]), "step_m": round(line["ds"], 4),
            "profile_lap_s": round(showcase.profile_lap_s(line, vprof), 2),
            "slide_points": sum(1 for m in line["m"] if m > 0), "start": [x0, y0, round(yaw, 6)],
            "line_smooth_corr_maxshift": smooth, "gains": opts.gains}


def summary(args, opts, info, status, stats, csv_text, wall_s):
    return {"tag": args.tag, "config": opts.config, "limits": take.limits(opts), "k_smooth_m": opts.k_smooth_m,
            "profile_lap_s": info["profile_lap_s"], "slides": opts.slides, "slide_set": opts.slide_set,
            "cones": opts.cones, "gains": opts.gains, "status": status, "hits": stats.get("hits"),
            "cone_check": info["cone_check"], "placed": info["placed"],
            "line_smooth_corr_maxshift": info["line_smooth_corr_maxshift"], "csv_md5": take.csv_md5(csv_text),
            "argv": list(args.argv), "wall_s": round(wall_s, 1)}


def write_outputs(out, tag, csv_text, result):
    out.mkdir(parents=True, exist_ok=True)
    # The game's own bytes, so the file's md5 is the take's md5 on every OS.
    (out / f"{tag}.csv").write_bytes(csv_text.encode("utf-8"))
    (out / f"{tag}.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8", newline="\n")


def main(argv=None, open_backend=BeamngpyBackend.open, clock=time.monotonic):
    argv = sys.argv[1:] if argv is None else argv
    args = parse_args(argv)
    args.argv = argv
    opts = options(args)
    if args.dry_run:
        print(json.dumps(dry_run(opts)))
        return 0
    try:
        backend = open_backend(port=args.port, home=args.home, user=args.user, launch=not args.no_launch)
    except DriveError as err:
        print(err, file=sys.stderr)
        return 2
    t0 = clock()
    try:
        code, params, info = take.setup(backend, opts, args.tag, prepare=not args.no_prepare)
        take.start(backend, code)
        status = take.run_to_end(backend, params["status"], time_limit_s=args.time_limit_s)
        if take.running(status):
            status = take.stop(backend, params["status"]) or status
        stats, csv_text = take.finish(backend, params)
    finally:
        backend.close(quit=args.quit)
    result = summary(args, opts, info, status, stats, csv_text, clock() - t0)
    write_outputs(args.out, args.tag, csv_text, result)
    print(json.dumps({k: result[k] for k in ("tag", "profile_lap_s", "status", "hits", "cone_check", "csv_md5",
                                              "wall_s")}))
    if not csv_text:
        print(f"The driver wrote no log at {params['csv']}.", file=sys.stderr)
        return 1
    return 0 if status.get("state") == "done" else 1
