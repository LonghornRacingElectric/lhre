import argparse
import json
import math
import sys
import time
from pathlib import Path

from beamng import paths
from beamng.course import areas as course_areas
from beamng.course import place as course_place
from beamng.course.layout import CourseError, load_course
from beamng.drive.backend import STEPS_PER_SECOND, TECH_PORT, BeamngpyBackend, DriveError, McpBackend
from beamng.drive.mcp import DEFAULT_URL, HttpTransport, McpClient, McpError


def parse_args(argv):
    p = argparse.ArgumentParser(
        prog="python -m beamng.course",
        description="Place a cone course in a BeamNG level and put Orion at its start.",
    )
    p.add_argument("course", type=Path, nargs="?",
                   help="a Gazebo world .sdf from lhr_gazebo/worlds, or an fssim track .yaml")
    p.add_argument("--level", default="smallgrid")
    p.add_argument("--area", help="a named area of the level in course/data/areas.json. Without it the course "
                                  "origin goes to --at with --yaw-deg, with no fit check")
    p.add_argument("--at", nargs=2, type=float, default=(0.0, 0.0), metavar=("X", "Y"),
                   help="no --area only: level position of the course origin, in m")
    p.add_argument("--z", type=float, default=0.0, help="no --area only: ground height near the course, in m")
    p.add_argument("--yaw-deg", type=float, help="turn the course by this much. With --area the fit tries only it")
    p.add_argument("--clearance", type=float, default=course_areas.CLEARANCE_M,
                   help="space in m between each cone and the area edge or a keep-out")
    p.add_argument("--force", action="store_true", help="place the course even if it does not fit the area")
    p.add_argument("--cones", choices=("physics", "none"), default="physics",
                   help="physics: each cone is a light vehicle. none: only put the car at the start")
    p.add_argument("--cone-model", choices=sorted(course_place.CONE_MODELS), default="lhr_fsae_cone")
    p.add_argument("--measure-s", type=float, default=0.0,
                   help="after placing, measure the frame rate and the cone motion for this many seconds")
    p.add_argument("--dry-run", action="store_true", help="print the fit and the placement and stop")
    p.add_argument("--clear", action="store_true", help="delete the cones of the last course and stop")
    p.add_argument("--url", default=DEFAULT_URL, help="BeamNG MCP endpoint")
    p.add_argument("--backend", choices=("mcp", "beamngpy"), default="mcp",
                   help="mcp: BeamNG.drive. beamngpy: BeamNG.tech, paused and stepped from Python")
    p.add_argument("--port", type=int, default=TECH_PORT, help="beamngpy only: the BeamNG.tech port")
    p.add_argument("--home", help="beamngpy only: the BeamNG.tech install folder")
    p.add_argument("--user", help="beamngpy only: the BeamNG.tech user folder, for a game that this command starts")
    p.add_argument("--no-launch", action="store_true", help="beamngpy only: never start BeamNG.tech")
    p.add_argument("--quit", action="store_true", help="beamngpy only: close BeamNG.tech at the end")
    p.add_argument("--steps-per-second", type=int, default=STEPS_PER_SECOND, help="beamngpy only")
    p.add_argument("--model", default=paths.VEHICLE)
    p.add_argument("--config", default="base")
    args = p.parse_args(argv)
    if args.course is None and not args.clear:
        p.error("give a course file, or --clear")
    return args


def plan(args):
    """The course, its level placement, the area height and a summary. Needs no game."""
    course = load_course(args.course)
    if args.area:
        area = course_areas.get_area(args.level, args.area)
        points = course_areas.course_points(course, course_place.start_points(course.start))
        placement = course_areas.fit(points, area, args.clearance, args.yaw_deg)
        z = area.z_m
    else:
        yaw = math.radians(args.yaw_deg or 0.0)
        placement = course_areas.Placement(args.at[0], args.at[1], yaw, args.clearance, True, 0)
        z = args.z
    cones = course_place.world_cones(course, placement)
    xs, ys = [c[1] for c in cones], [c[2] for c in cones]
    summary = {
        "course": course.name, "source": course.source, "note": course.note, "level": args.level,
        "area": args.area, "counts": course.counts(),
        "extent_m": [round(max(xs) - min(xs), 1), round(max(ys) - min(ys), 1)],
        "fits": placement.fits, "cones_outside": placement.cones_outside, "clearance_m": placement.clearance_m,
        "origin": [round(placement.x, 3), round(placement.y, 3)], "yaw_deg": round(math.degrees(placement.yaw), 2),
    }
    return course, placement, z, summary


def make_backend(args):
    if args.backend == "beamngpy":
        return BeamngpyBackend.open(port=args.port, home=args.home, user=args.user, launch=not args.no_launch,
                                    steps_per_second=args.steps_per_second)
    client = McpClient(HttpTransport(args.url))
    client.initialize()
    return McpBackend(client)


def measure(backend, seconds, clock=time.monotonic, sleep=time.sleep):
    """Frame rate and cone motion over this many seconds. A stepped backend steps that much simulated time and
    times it, a real-time one waits that long."""
    backend._ge(f"extensions.load({json.dumps(course_place.EXTENSION_PATH)}) "
                f"return tostring(extensions.{course_place.EXTENSION_NAME}.settle())")
    json.loads(backend._ge(course_place.stats_code(True)))
    t0 = clock()
    advance = getattr(backend, "advance", None)
    if advance:
        advance(seconds)
    else:
        sleep(seconds)
    wall = clock() - t0
    stats = json.loads(backend._ge(course_place.stats_code(True)))
    if advance:
        steps = round(seconds * backend.steps_per_second)
        stats.update(steps_per_s=round(steps / wall, 2), real_time_factor=round(seconds / wall, 3), wall_s=round(wall, 2))
    elif stats.get("real_s"):
        stats.update(fps=round(stats["frames"] / stats["real_s"], 1),
                     real_time_factor=round(stats["sim_s"] / stats["real_s"], 3))
    return stats


def main(argv=None, backend_factory=make_backend, stdout=None, sleep=time.sleep):
    stdout = stdout or sys.stdout
    args = parse_args(argv)
    try:
        course, placement, z, summary = plan(args) if not args.clear else (None, None, None, {})
    except (CourseError, course_areas.AreaError) as err:
        sys.stderr.write(f"python -m beamng.course: {err}\n")
        return 2
    if args.dry_run:
        summary["cones_level"] = [[k, round(x, 3), round(y, 3)] for k, x, y in
                                  course_place.world_cones(course, placement)]
        json.dump(summary, stdout, indent=2)
        stdout.write("\n")
        return 0
    if not args.clear and not placement.fits and not args.force:
        sys.stderr.write(f"python -m beamng.course: {course.name} does not fit {args.level}/{args.area}: "
                         f"{placement.cones_outside} points are off the area or closer than {args.clearance:g} m to "
                         "its edge or a keep-out. Use --force to place it anyway, or try another area.\n")
        return 3
    backend = None
    try:
        backend = backend_factory(args)
        if args.clear:
            stdout.write(f"deleted {backend._ge(course_place.clear_code())} cones\n")
            return 0
        backend.prepare(args.level, args.model, args.config)
        t0 = time.monotonic()
        result = course_place.place(backend, course, placement, z, model=args.cone_model,
                                    cones=args.cones == "physics")
        result["place_s"] = round(time.monotonic() - t0, 2)
        summary.update(result)
        if args.measure_s > 0:
            summary["measure"] = measure(backend, args.measure_s, sleep=sleep)
        json.dump(summary, stdout, indent=2)
        stdout.write("\n")
    except (DriveError, McpError) as err:
        sys.stderr.write(f"python -m beamng.course: {err}\n")
        return 1
    finally:
        close = getattr(backend, "close", None)
        if close:
            try:
                close(quit=args.quit)
            except DriveError as err:
                sys.stderr.write(f"python -m beamng.course: {err}\n")
    return 0
