"""Runs BobSim's lap sim on a course, in the simulation container (make shell, or docker compose run sim). It writes
the boundary gates, a lap config built on BobSim's default, and BobSim's outputs: qss_lap.csv (the racing line and
speed profile), summary.json (the lap times) and identity.json. This file imports BobSim, as ADR-040 allows here."""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

import yaml

from beamng.course import line
from beamng.course.layout import CourseError, load_course
from beamng.paths import REPO, SIMULATION

VEHICLE = Path(os.environ.get("BOBSIM_VEHICLE", REPO / "vehicle" / "vehicle.yml"))
# python -m beamng.course --ai-line bobsim reads the line from here.
OUT = SIMULATION / "out" / "beamng" / "course"


def lap_config(default, vehicle, boundary, out_dir, ggv_dir, mode, dof):
    """BobSim's default lap config with our car, the course corridor and our output folders. The event has no power
    cap, so the car's own limit holds."""
    config = dict(default)
    config["vehicle"] = str(vehicle)
    config["model_dof"] = dof
    config["event"] = {"name": "autocross"}
    config["track"] = {**default["track"], "boundary_csv": str(boundary), "sample_step_m": 0.5}
    config["racing_line"] = {**default["racing_line"], "mode": mode}
    config["qss"] = {**default["qss"], "ggv_csv": str(ggv_dir / "ggv_{model_dof}dof.csv")}
    config["output"] = {"directory": str(out_dir)}
    return config


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m beamng.course.bobsim_lap", description=__doc__)
    p.add_argument("course", type=Path)
    p.add_argument("--sessions", type=lambda v: [s for s in v.split(",") if s],
                   help="cone map files only: keep the cones that these drive sessions saw, as a comma list")
    p.add_argument("--out", type=Path, help=f"default: {OUT}/<course name>")
    p.add_argument("--vehicle", type=Path, default=VEHICLE)
    p.add_argument("--mode", default="minimum_curvature", choices=("centerline", "minimum_curvature",
                                                                   "minimum_time_qss"))
    p.add_argument("--dof", type=int, default=3, choices=(3, 6, 10, 14))
    p.add_argument("--scenario", default="both", choices=("qss", "transient", "both"))
    args = p.parse_args(argv)
    try:
        course = load_course(args.course, args.sessions)
        pairs = line.gates(course)
    except CourseError as err:
        sys.stderr.write(f"python -m beamng.course.bobsim_lap: {err}\n")
        return 2
    out = (args.out or OUT / course.name).resolve()
    boundary = line.write_boundary_csv(pairs, out / "boundary.csv")
    from common.vehicle_io import repo_root
    from simulations.lap.lap_time_eval_sim import DEFAULT_CONFIG, run_lap_time_evaluation
    default = yaml.safe_load(Path(DEFAULT_CONFIG).read_text(encoding="utf-8"))
    config = lap_config(default, args.vehicle.resolve(), boundary, out, (OUT / "ggv").resolve(), args.mode, args.dof)
    config_path = out / "lap_config.yml"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    summary = run_lap_time_evaluation(config_path, scenario=args.scenario)
    identity = {
        "course": course.name, "course_file": str(args.course), "line_mode": args.mode, "model_dof": args.dof,
        "vehicle": str(args.vehicle), "vehicle_sha256": hashlib.sha256(args.vehicle.read_bytes()).hexdigest(),
        "bobsim_sha": os.environ.get("BOBSIM_SHA", ""), "lhre_sha": os.environ.get("LHRE_SHA", ""),
        "bobsim_root": str(repo_root()),
    }
    (out / "identity.json").write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8")
    keep = ("optimized_qss_lap_time_s", "transient_lap_time_s", "track_length_m", "qss_max_speed_mps",
            "line_optimizer_converged", "qss_converged", "transient_completed_lap")
    print(json.dumps({**{k: summary.get(k) for k in keep}, "out": str(out)}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
