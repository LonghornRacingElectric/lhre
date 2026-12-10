import argparse
import json
import sys
from pathlib import Path

from beamng import paths
from beamng.drive import maneuvers
from beamng.drive.backend import BeamngpyBackend, DriveError, McpBackend, run_maneuver
from beamng.drive.mcp import DEFAULT_URL, HttpTransport, McpClient, McpError

MANEUVERS = ("steady-state", "step-steer", "sine-steer", "ramp-steer", "accel-0-60", "top-speed", "abuse")
NO_BOBSIM = ("accel-0-60", "top-speed", "abuse")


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
    p.add_argument("--backend", choices=("mcp", "beamngpy"), default="mcp")
    p.add_argument("--level", default="smallgrid")
    p.add_argument("--model", default=paths.VEHICLE)
    p.add_argument("--config", default="base")
    p.add_argument("--log-hz", type=float, default=100.0)
    p.add_argument("--settle-s", type=float, help="time at speed before the maneuver starts")
    p.add_argument("--timeout-s", type=float, default=600.0, help="wall-clock limit for one run")
    p.add_argument("--steer-kp", type=float, help="steady-state curvature loop gain in deg m")
    p.add_argument("--steer-ki", type=float, help="steady-state curvature loop gain in deg m/s")
    p.add_argument("--bobsim-root", type=Path, default=paths.SIMULATION / "bobsim")
    p.add_argument("--dry-run", action="store_true", help="print the maneuver parameters and stop")
    p.add_argument("--only", action="append", default=[], help="abuse only: run this abuse run id. Repeat it to pick more")
    args = p.parse_args(argv)
    if args.radius is not None and args.maneuver != "steady-state":
        p.error("--radius works only with steady-state")
    if args.radius is not None and args.radius <= 0:
        p.error("--radius must be positive")
    return args


def build_runs(args, configs):
    common = {"log_hz": args.log_hz}
    if args.settle_s is not None:
        common["settle_s"] = args.settle_s
    if args.maneuver == "accel-0-60":
        return maneuvers.accel_0_60(**common)
    if args.maneuver == "top-speed":
        return maneuvers.top_speed(**common)
    if args.maneuver == "abuse":
        return maneuvers.abuse(only=args.only, **common)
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
        return BeamngpyBackend()
    client = McpClient(HttpTransport(args.url))
    client.initialize()
    return McpBackend(client)


def main(argv=None, backend_factory=make_backend, stdout=None):
    stdout = stdout or sys.stdout
    args = parse_args(argv)
    configs = {} if args.maneuver in NO_BOBSIM else maneuvers.load_configs(args.bobsim_root)
    runs = build_runs(args, configs)
    if args.dry_run:
        json.dump([{"id": r.id, "params": r.params, "source": r.source} for r in runs], stdout, indent=2)
        stdout.write("\n")
        return 0
    sha = maneuvers.bobsim_sha(args.bobsim_root) if configs else None
    failed = False
    try:
        backend = backend_factory(args)
        for run in runs:
            backend.prepare(args.level, args.model, args.config)
            sidecar = {
                "maneuver": args.maneuver, "level": args.level, "model": args.model, "config": args.config,
                "source": dict(run.source, bobsim_sha=sha),
            }
            try:
                path = run_maneuver(backend, run.params, args.out, sidecar, timeout_s=args.timeout_s)
            except DriveError as err:
                # An abuse run that breaks the car still has its JSON. Keep going and judge it with the others.
                if args.maneuver != "abuse":
                    raise
                sys.stderr.write(f"python -m beamng.drive: {err}\n")
                failed = True
                continue
            stdout.write(f"{run.id}: wrote {path}\n")
    except (DriveError, McpError, NotImplementedError) as err:
        sys.stderr.write(f"python -m beamng.drive: {err}\n")
        return 1
    return 1 if failed else 0
