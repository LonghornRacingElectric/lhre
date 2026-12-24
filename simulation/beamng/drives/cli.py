import argparse
import json
import math
import shutil
import sys
from pathlib import Path

from beamng.course.layout import CourseError
from beamng.drive.backend import STEPS_PER_SECOND, TECH_PORT, BeamngpyBackend, DriveError
from beamng.drives import recorder, scenario
from beamng.drives.rig import rig
from beamng.drives.shared import vehicle
from beamng.paths import SIMULATION

OUT = SIMULATION / "out" / "beamng" / "drives"
MB_PER_S = 90


def parse_args(argv):
    p = argparse.ArgumentParser(prog="python -m beamng.drives",
                                description="Record labelled drives of Orion in BeamNG.tech as ROS 2 bags.")
    p.add_argument("scenarios", nargs="+", metavar="scenario",
                   help="a scenario file, a folder of them, or the name of a file in beamng/drives/scenarios")
    p.add_argument("--plan", action="store_true", help="print where everything goes and stop. Needs no game")
    p.add_argument("--out", type=Path, default=OUT, help="the folder for the drive folders")
    p.add_argument("--min-free-gb", type=float, default=10.0,
                   help="do not start a drive that would leave less than this free on the disk of --out, in GB")
    p.add_argument("--port", type=int, default=TECH_PORT, help="the BeamNG.tech port")
    p.add_argument("--home", help="the BeamNG.tech install folder, for a game that this command starts")
    p.add_argument("--user", help="the BeamNG.tech user folder, for a game that this command starts")
    p.add_argument("--no-launch", action="store_true", help="connect to a running BeamNG.tech and never start one")
    p.add_argument("--quit", action="store_true", help="close BeamNG.tech at the end")
    return p.parse_args(argv)


def find(names, folder=scenario.FOLDER):
    out = []
    for name in names:
        path = Path(name)
        if path.is_dir():
            out += sorted(path.glob("*.yml"))
        elif path.is_file():
            out.append(path)
        elif (folder / f"{name}.yml").is_file():
            out.append(folder / f"{name}.yml")
        else:
            raise scenario.ScenarioError(f"no scenario {name}. Known: "
                                         f"{', '.join(sorted(p.stem for p in folder.glob('*.yml')))}")
    if len({p.stem for p in out}) != len(out):
        raise scenario.ScenarioError("two scenarios have the same name")
    return out


def summary(spec, plan):
    x, y, yaw = plan.start
    return {"name": spec.name, "course": plan.course.name, "cones": len(plan.course.cones),
            "start": [round(x, 2), round(y, 2)], "heading_deg": round(math.degrees(yaw), 1),
            "sun_azimuth_deg": round(plan.sun_azimuth_deg, 1), "sun_elevation_deg": round(spec.light.sun_elevation_deg, 1),
            "length_s": spec.end_ms / 1000, "size_mb": round(MB_PER_S * spec.end_ms / 1000)}


def room_for(spec, out, keep_gb, free=lambda path: shutil.disk_usage(path).free):
    need = MB_PER_S * 1e6 * spec.end_ms / 1000
    if free(out) - need < keep_gb * 1e9:
        raise DriveError(f"{spec.name} needs about {need / 1e9:.1f} GB, and {out} has {free(out) / 1e9:.1f} GB free")


def main(argv=None, open_backend=BeamngpyBackend.open):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        specs = [scenario.read(path) for path in find(args.scenarios)]
        plans = [scenario.plan(spec) for spec in specs]
        for spec, plan in zip(specs, plans, strict=True):
            print(json.dumps(summary(spec, plan)))
        if args.plan:
            return 0
        used = [str(args.out / spec.name) for spec in specs if (args.out / spec.name).exists()]
        if used:
            raise DriveError(f"already recorded: {', '.join(used)}")
        args.out.mkdir(parents=True, exist_ok=True)
        backend = open_backend(port=args.port, home=args.home, user=args.user, launch=not args.no_launch, headless=True,
                               steps_per_second=STEPS_PER_SECOND)
    except (scenario.ScenarioError, CourseError, DriveError) as err:
        print(err, file=sys.stderr)
        return 2
    car = vehicle()
    try:
        for spec, plan in zip(specs, plans, strict=True):
            room_for(spec, args.out, args.min_free_gb)
            print(json.dumps(recorder.record(backend, plan, spec, car, rig(car), args.out / spec.name)), flush=True)
    except DriveError as err:
        print(err, file=sys.stderr)
        return 1
    finally:
        backend.close(quit=args.quit)
    return 0
