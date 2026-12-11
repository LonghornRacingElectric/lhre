import argparse
import json
import sys
from pathlib import Path

from beamng import paths
from beamng.drive.backend import STEPS_PER_SECOND, TECH_PORT, DriveError
from beamng.drive.maneuvers import bobsim_sha
from beamng.drive.mcp import DEFAULT_URL, HttpTransport, McpClient, McpError
from beamng.generator import build as b
from beamng.generator.jbeam_doc import clean
from beamng.tirerig import reference as ref
from beamng.tirerig import rig, runner

OUT = paths.SIMULATION / "out" / "beamng" / "tirerig"


def _value(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _overrides(pairs):
    out = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise SystemExit(f"--set needs KEY=VALUE, not {pair!r}")
        out[key] = _value(value)
    return out


def parse_args(argv):
    p = argparse.ArgumentParser(prog="python -m beamng.tirerig",
                                description="Sweep the slip angle of one Orion wheel in BeamNG and compare with PAC2002.")
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("reference", help="write the PAC2002 curves and metrics from BobSim's MF5.2 code")
    r.add_argument("--load", type=float, action="append", help="vertical load in N. Repeat it. Default: 300, 650, 1100")
    r.add_argument("--out", type=Path, default=OUT)
    g = sub.add_parser("generate", help="write the rig vehicle into a mod folder")
    g.add_argument("--out", type=Path, help="mod folder (default: the BeamNG user folder's mods/unpacked/lhr_orion)")
    g.add_argument("--vehicle", type=Path, help="vehicle.yml (default: the repo's vehicle/vehicle.yml)")
    g.add_argument("--mu-scale", type=float, default=b.GRIP_SCALE, help="scale on the PAC2002 peak friction")
    g.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                   help="change one pressure-wheel option of the rig only. Repeat it")
    g.add_argument("--report", type=Path, help="write the rig wheel options and masses as JSON")
    g.add_argument("--tire", choices=b.TIRE_VARIANTS, default=b.DEFAULT_TIRE,
                   help=f"the tire part to put on the rig (default: {b.DEFAULT_TIRE})")
    u = sub.add_parser("run", help="run the sweeps in the game through its MCP server")
    u.add_argument("--load", type=float, action="append", help="vertical load in N. Repeat it. Default: 300, 650, 1100")
    u.add_argument("--speed", type=float, help="speed in m/s (default: LONGVL of the .tir file)")
    u.add_argument("--alpha", type=float, action="append", help="slip angle in deg. Repeat it. Default: 0 to 12")
    u.add_argument("--control", action="append", default=[], metavar="KEY=VALUE",
                   help="change one controller parameter. Repeat it")
    u.add_argument("--out", type=Path, default=OUT)
    u.add_argument("--url", default=DEFAULT_URL)
    u.add_argument("--backend", choices=("mcp", "beamngpy"), default="mcp",
                   help="mcp: BeamNG.drive in real time. beamngpy: BeamNG.tech, paused and stepped from Python")
    u.add_argument("--port", type=int, default=TECH_PORT, help="beamngpy only: the BeamNG.tech port")
    u.add_argument("--home", help="beamngpy only: the BeamNG.tech install folder. Default: BeamNGpy's BNG_HOME")
    u.add_argument("--user", help="beamngpy only: the BeamNG.tech user folder, for a game that this command starts")
    u.add_argument("--no-launch", action="store_true",
                   help="beamngpy only: connect to a running BeamNG.tech and never start one")
    u.add_argument("--quit", action="store_true", help="beamngpy only: close BeamNG.tech at the end")
    u.add_argument("--steps-per-second", type=int, default=STEPS_PER_SECOND,
                   help="beamngpy only: graphics steps per simulated second. It must divide the 2000 Hz physics")
    u.add_argument("--level", default="smallgrid")
    u.add_argument("--position", type=float, nargs=3, metavar=("X", "Y", "Z"),
                   help="place the rig here after each spawn, in world metres")
    u.add_argument("--timeout-s", type=float, default=600.0, help="wall-clock limit for one load")
    u.add_argument("--dry-run", action="store_true", help="print the parameters of each load and stop")
    return p.parse_args(argv)


def _reference(args, stdout):
    loads = args.load or list(ref.LOADS_N)
    data = ref.reference(loads)
    data["bobsim_sha"] = bobsim_sha(paths.SIMULATION / "bobsim")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "reference.json").write_text(json.dumps(clean(data), indent=2) + "\n", encoding="utf-8", newline="\n")
    stdout.write(f"PAC2002 {data['tir']} at {data['speed_mps']:g} m/s, camber 0, BobSim {data['bobsim_sha'][:7]}\n")
    stdout.write("| Load (N) | Fy peak (N) | C (N/deg) | Mz peak (N m) | Trail (mm) |\n| --- | --- | --- | --- | --- |\n")
    for row in data["loads"]:
        m = row["metrics"]
        stdout.write(f"| {row['load_n']:g} | {m['fy_peak_n']:.0f} at {m['alpha_fy_peak_deg']:.1f} deg | "
                     f"{m['cornering_stiffness_n_per_deg']:.0f} | {m['mz_peak_nm']:.1f} at "
                     f"{m['alpha_mz_peak_deg']:.1f} deg | {1000 * m['pneumatic_trail_m']:.1f} |\n")
    return 0


def _generate(args, stdout):
    model = b.build(args.vehicle, mu_scale=args.mu_scale, with_meshes=False)
    r = rig.build_rig(model, _overrides(args.set), args.tire)
    out = args.out or paths.default_mod_dir()
    rig.write(r, out)
    if args.report:
        args.report.write_text(json.dumps(clean(r.wheel), indent=2) + "\n", encoding="utf-8")
    stdout.write(f"wrote {len(r.files)} files to {out}: wheel {r.wheel['mass_kg']:.2f} kg, "
                 f"spin inertia {r.wheel['spin_inertia_kg_m2']:.3f} kg m^2\n")
    return 0


def _run(args, stdout):
    loads = args.load or list(ref.LOADS_N)
    data = ref.reference(loads)
    speed = args.speed or data["speed_mps"]
    alphas = args.alpha or list(runner.SWEEP_DEG)
    control = _overrides(args.control)
    rig_params = rig.lua_params(rig.build_rig().nodes)
    if args.dry_run:
        runs = [runner.sweep_params(rig_params, load, speed, alphas, control) for load in loads]
        json.dump(runs, stdout, indent=2)
        stdout.write("\n")
        return 0
    sidecar = {"tir": data["tir"], "bobsim_sha": bobsim_sha(paths.SIMULATION / "bobsim"), "backend": args.backend}
    backend = None
    try:
        backend = _backend(args)
        summaries = runner.run_loads(
            backend, rig_params, loads, speed, args.out,
            reference=lambda load: ref.metrics_at(data, load), alphas_deg=alphas, control=control,
            level=args.level, model=rig.RIG, sidecar=sidecar, timeout_s=args.timeout_s,
            log=lambda text: stdout.write(text + "\n"))
    except (DriveError, McpError, ValueError) as err:
        sys.stderr.write(f"python -m beamng.tirerig: {err}\n")
        return 1
    finally:
        close = getattr(backend, "close", None)
        if close:
            try:
                close(quit=args.quit)
            except DriveError as err:
                sys.stderr.write(f"python -m beamng.tirerig: {err}\n")
    stdout.write(runner.table(summaries))
    return 0


def _backend(args):
    if args.backend == "beamngpy":
        if args.position is not None:
            raise ValueError("--position works only with --backend mcp. BeamNG.tech puts the rig at its home pose")
        return runner.TechRigBackend.open(port=args.port, home=args.home, user=args.user, launch=not args.no_launch,
                                          steps_per_second=args.steps_per_second)
    client = McpClient(HttpTransport(args.url))
    client.initialize()
    return runner.RigBackend(client, position=args.position)


def main(argv=None, stdout=None):
    stdout = stdout or sys.stdout
    args = parse_args(argv)
    return {"reference": _reference, "generate": _generate, "run": _run}[args.command](args, stdout)


if __name__ == "__main__":
    sys.exit(main())
