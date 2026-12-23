import argparse
import json
import sys
from pathlib import Path

from beamng import paths
from beamng.drive import maneuvers
from beamng.drive.backend import STEPS_PER_SECOND, TECH_PORT, BeamngpyBackend, DriveError, McpBackend, run_maneuver
from beamng.drive.mcp import DEFAULT_URL, HttpTransport, McpClient, McpError

MANEUVERS = ("steady-state", "step-steer", "sine-steer", "ramp-steer", "accel-0-60", "top-speed", "abuse", "crash",
             "playback", "replay")
NO_BOBSIM = ("accel-0-60", "top-speed", "abuse", "crash", "playback", "replay")
# Failed runs of these maneuvers are results, so the runner keeps going.
KEEP_GOING = ("abuse", "crash", "replay")


def parse_args(argv):
    p = argparse.ArgumentParser(
        prog="python -m beamng.drive",
        description="Run a scripted maneuver on lhr_orion in BeamNG.drive and save its CSV.",
    )
    p.add_argument("maneuver", choices=MANEUVERS)
    p.add_argument("--out", type=Path, default=paths.SIMULATION / "out" / "beamng" / "drive",
                   help="folder for the CSV and JSON of each run")
    p.add_argument("--speed", type=float, action="append", default=[],
                   help="speed in m/s from the BobSim list. Repeat it to pick more. Default: all BobSim speeds")
    p.add_argument("--radius", type=float, help="steady-state only: hold this radius in m at each BobSim speed")
    p.add_argument("--url", default=DEFAULT_URL, help="BeamNG MCP endpoint")
    p.add_argument("--backend", choices=("mcp", "beamngpy"), default="mcp",
                   help="mcp: BeamNG.drive in real time. beamngpy: BeamNG.tech, paused and stepped from Python")
    p.add_argument("--port", type=int, default=TECH_PORT, help="beamngpy only: the BeamNG.tech port")
    p.add_argument("--home", help="beamngpy only: the BeamNG.tech install folder. Default: BeamNGpy's BNG_HOME")
    p.add_argument("--user", help="beamngpy only: the BeamNG.tech user folder, for a game that this command starts")
    p.add_argument("--no-gpu", action="store_true",
                   help="beamngpy only: start BeamNG.tech with -headless -gfx null. No camera works then")
    p.add_argument("--no-launch", action="store_true",
                   help="beamngpy only: connect to a running BeamNG.tech and never start one")
    p.add_argument("--quit", action="store_true", help="beamngpy only: close BeamNG.tech at the end")
    p.add_argument("--steps-per-second", type=int, default=STEPS_PER_SECOND,
                   help="beamngpy only: graphics steps per simulated second. It must divide the 2000 Hz physics")
    p.add_argument("--level", default="smallgrid")
    p.add_argument("--model", default=paths.VEHICLE)
    p.add_argument("--config", default="base")
    p.add_argument("--log-hz", type=float, help="log rate in Hz. Default: 1000 for crash, 100 for the others")
    p.add_argument("--settle-s", type=float, help="time at speed before the maneuver starts")
    p.add_argument("--timeout-s", type=float, default=600.0, help="wall-clock limit for one run")
    p.add_argument("--steer-kp", type=float, help="steady-state curvature loop gain in deg m")
    p.add_argument("--steer-ki", type=float, help="steady-state curvature loop gain in deg m/s")
    p.add_argument("--bobsim-root", type=Path, default=paths.SIMULATION / "bobsim")
    p.add_argument("--dry-run", action="store_true", help="print the maneuver parameters and stop")
    p.add_argument("--crash-log", action="store_true",
                   help="log each beam's peak force and each node's peak speed in every run (crash runs always do)")
    p.add_argument("--only", action="append", default=[],
                   help="abuse and crash only: run this run id. Repeat it to pick more")
    p.add_argument("--log", type=Path, help="playback only: a drive log CSV from the logger (Ctrl+F5)")
    p.add_argument("--from", dest="t_from", type=float, help="playback only: start time in the log, in s")
    p.add_argument("--to", dest="t_to", type=float, help="playback only: end time in the log, in s")
    p.add_argument("--windows", type=Path,
                   help="replay only: a `python -m beamng.replay prepare` folder. Each window becomes a playback run")
    args = p.parse_args(argv)
    if args.maneuver == "playback" and (args.log is None or args.t_from is None or args.t_to is None):
        p.error("playback needs --log, --from and --to")
    if args.maneuver == "playback" and args.t_to <= args.t_from:
        p.error("--to must be after --from")
    if args.maneuver == "replay" and args.windows is None:
        p.error("replay needs --windows")
    if args.radius is not None and args.maneuver != "steady-state":
        p.error("--radius works only with steady-state")
    if args.radius is not None and args.radius <= 0:
        p.error("--radius must be positive")
    return args


def replay_windows(args):
    return json.loads((args.windows / "windows.json").read_text(encoding="utf-8"))["windows"]


def replay_inputs(args, window):
    """The window's inputs and the speed at its start, from its drive-log CSV in the replay folder."""
    log = (args.windows / f"{window['name']}.log.csv").read_text(encoding="utf-8")
    return maneuvers.playback_inputs(log, window["start"], window["end"])


def build_runs(args, configs):
    if args.maneuver == "crash":
        return maneuvers.crash(only=args.only, **({"log_hz": args.log_hz} if args.log_hz else {}),
                               **({"settle_s": args.settle_s} if args.settle_s is not None else {}))
    common = {"log_hz": args.log_hz or 100.0}
    if args.settle_s is not None:
        common["settle_s"] = args.settle_s
    if args.maneuver == "accel-0-60":
        return maneuvers.accel_0_60(**common)
    if args.maneuver == "top-speed":
        return maneuvers.top_speed(**common)
    if args.maneuver == "abuse":
        return maneuvers.abuse(only=args.only, **common)
    if args.maneuver == "replay":
        return [maneuvers.playback(w["name"], w["start"], w["end"], replay_inputs(args, w)[1], **common)
                for w in replay_windows(args)]
    if args.maneuver == "playback":
        _, speed = maneuvers.playback_inputs(args.log.read_text(encoding="utf-8"), args.t_from, args.t_to)
        # The logger's files end in .log.csv, so the name is the part before the first dot.
        return [maneuvers.playback(args.log.name.split(".")[0], args.t_from, args.t_to, speed, **common)]
    if args.maneuver == "steady-state":
        gains = {key: value for key, value in (("kp_deg_m", args.steer_kp), ("ki_deg_m_s", args.steer_ki)) if value is not None}
        return maneuvers.steady_state(configs["steady-state"], args.speed, args.radius, steer_gains=gains, **common)
    if args.maneuver == "step-steer":
        return maneuvers.step_steer(configs["step-steer"], args.speed, **common)
    if args.maneuver == "sine-steer":
        return maneuvers.sine_steer(configs["step-steer"], args.speed, **common)
    return maneuvers.ramp_steer(configs["ramp-steer"], args.speed, **common)


def make_backend(args):
    if args.backend == "beamngpy":
        return BeamngpyBackend.open(port=args.port, home=args.home, user=args.user, launch=not args.no_launch,
                                    steps_per_second=args.steps_per_second, nogpu=args.no_gpu)
    client = McpClient(HttpTransport(args.url))
    client.initialize()
    return McpBackend(client)


def main(argv=None, backend_factory=make_backend, stdout=None):
    stdout = stdout or sys.stdout
    args = parse_args(argv)
    configs = {} if args.maneuver in NO_BOBSIM else maneuvers.load_configs(args.bobsim_root)
    runs = build_runs(args, configs)
    if args.crash_log:
        for run in runs:
            run.params.setdefault("crash_log", {"path": f"{maneuvers.MANEUVER_DIR}/{run.id}.crashlog.json"})
    if args.dry_run:
        json.dump([{"id": r.id, "params": r.params, "source": r.source} for r in runs], stdout, indent=2)
        stdout.write("\n")
        return 0
    sha = maneuvers.bobsim_sha(args.bobsim_root) if configs else None
    failed = False
    backend = None
    try:
        backend = backend_factory(args)
        if args.maneuver == "playback":
            text, _ = maneuvers.playback_inputs(args.log.read_text(encoding="utf-8"), args.t_from, args.t_to)
            backend.upload(runs[0].params["playback"]["csv"], text)
        if args.maneuver == "replay":
            for run, w in zip(runs, replay_windows(args), strict=True):
                backend.upload(run.params["playback"]["csv"], replay_inputs(args, w)[0])
        for run in runs:
            backend.prepare(args.level, args.model, args.config)
            sidecar = {
                "maneuver": args.maneuver, "level": args.level, "model": args.model, "config": args.config,
                "source": dict(run.source, bobsim_sha=sha),
            }
            try:
                path = run_maneuver(backend, run.params, args.out, sidecar, timeout_s=args.timeout_s)
            except DriveError as err:
                # An abuse run that breaks the car still has its JSON. Keep going and judge it with the others. A
                # replay window that spins the car is a result too.
                if args.maneuver not in KEEP_GOING:
                    raise
                sys.stderr.write(f"python -m beamng.drive: {err}\n")
                failed = True
                continue
            stdout.write(f"{run.id}: wrote {path}\n")
    except (DriveError, McpError) as err:
        sys.stderr.write(f"python -m beamng.drive: {err}\n")
        return 1
    finally:
        close = getattr(backend, "close", None)
        if close:
            try:
                close(quit=args.quit)
            except DriveError as err:
                sys.stderr.write(f"python -m beamng.drive: {err}\n")
    return 1 if failed else 0
