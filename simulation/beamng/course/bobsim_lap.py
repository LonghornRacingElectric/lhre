"""Runs BobSim's lap study on a course, in the simulation container (make shell, or docker compose run sim). It writes
the boundary gates and BobSim's outputs: qss_lap.csv (the racing line and speed profile), ggv.csv (the limits it used),
summary.json (the lap time) and identity.json. The first run of a car compiles its Lite model, which takes minutes."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from beamng.course import line
from beamng.course.layout import CourseError, load_course
from beamng.paths import REPO, SIMULATION

VEHICLE = Path(os.environ.get("BOBSIM_VEHICLE", REPO / "vehicle" / "vehicle.yml"))
# python -m beamng.course --ai-line bobsim reads the line from here.
OUT = SIMULATION / "out" / "beamng" / "course"
# BobSim's LITE_LAP_SPEEDS (Makefile).
SPEEDS_MPS = (6, 10, 13, 14, 15, 30, 35)
SAFETY_MARGIN_M = 0.15
SAMPLE_STEP_M = 0.5


def lap_command(vehicle, boundary, cache, runs, mode):
    """BobSim's Lite lap study with our car and the course corridor. The car's own power limit holds."""
    return [sys.executable, "-m", "app.server.lite_setup", "--vehicle", str(vehicle),
            "--base", str(cache / "driving"), "--cache", str(cache / "native"),
            "--study", "lap", "--speeds", *map(str, SPEEDS_MPS), "--directions", "8",
            "--track", str(boundary), "--line", mode, "--step", str(SAMPLE_STEP_M), "--margin", str(SAFETY_MARGIN_M),
            "--out", str(runs)]


def newest_run(runs):
    """The folder of the lap that BobSim just wrote. Each run has its own lap-<id>."""
    return max((p.parent for p in runs.glob("lap-*/summary.json")), key=lambda p: (p / "summary.json").stat().st_mtime_ns)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m beamng.course.bobsim_lap", description=__doc__)
    p.add_argument("course", type=Path)
    p.add_argument("--sessions", type=lambda v: [s for s in v.split(",") if s],
                   help="cone map files only: keep the cones that these drive sessions saw, as a comma list")
    p.add_argument("--out", type=Path, help=f"default: {OUT}/<course name>")
    p.add_argument("--vehicle", type=Path, default=VEHICLE)
    p.add_argument("--mode", default="minimum_curvature", choices=("centerline", "minimum_curvature"))
    args = p.parse_args(argv)
    try:
        course = load_course(args.course, args.sessions)
        pairs = line.gates(course)
    except CourseError as err:
        sys.stderr.write(f"python -m beamng.course.bobsim_lap: {err}\n")
        return 2
    out = (args.out or OUT / course.name).resolve()
    boundary = line.write_boundary_csv(pairs, out / "boundary.csv")
    cache = (OUT / "bobsim").resolve()
    status = subprocess.run(lap_command(args.vehicle.resolve(), boundary, cache, cache / "native", args.mode),
                            check=False).returncode
    if status:
        sys.stderr.write(f"python -m beamng.course.bobsim_lap: BobSim stopped with status {status}\n")
        return status
    run = newest_run(cache / "native")
    for name, copy in (("lap.csv", "qss_lap.csv"), ("ggv.csv", "ggv.csv"), ("summary.json", "summary.json")):
        shutil.copy(run / name, out / copy)
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    identity = {
        "course": course.name, "course_file": str(args.course), "line_mode": args.mode, "model": summary["model"],
        "vehicle": str(args.vehicle), "vehicle_sha256": hashlib.sha256(args.vehicle.read_bytes()).hexdigest(),
        "bobsim_sha": os.environ.get("BOBSIM_SHA", ""), "lhre_sha": os.environ.get("LHRE_SHA", ""),
    }
    (out / "identity.json").write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8")
    keep = ("lap_time_s", "length_m", "min_speed_mps", "max_speed_mps")
    print(json.dumps({**{k: summary.get(k) for k in keep}, "out": str(out)}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
