import argparse
import contextlib
import json
import math
import sys
import time
from pathlib import Path

from beamng import paths
from beamng.course import areas as course_areas
from beamng.course import ghost
from beamng.course import line as course_line
from beamng.course import place as course_place
from beamng.course.layout import CourseError, all_orange, load_course
from beamng.drive.backend import STEPS_PER_SECOND, TECH_PORT, BeamngpyBackend, DriveError, McpBackend
from beamng.drive.mcp import DEFAULT_URL, HttpTransport, McpClient, McpError

SETTLE_S = 2.0
OUT = paths.SIMULATION / "out" / "beamng" / "course"
# A recorded drive stops when the car is this far from the line, in m: the AI has lost it.
LOST_M = 10.0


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
    p.add_argument("--cones", choices=("physics", "visual", "none"), default="physics",
                   help="physics: each cone is a light vehicle. visual: each cone is a static shape that the car "
                        "drives through, for videos, and a hit is the car's footprint touching it. none: only put "
                        "the car at the start")
    p.add_argument("--cone-model", choices=sorted(course_place.CONE_MODELS), default="lhr_fsae_cone")
    p.add_argument("--orange", action="store_true",
                   help="make every cone orange in its own size, as on a drive day with traffic cones. Cones with no "
                        "size of their own, such as the fssim side cones, are small")
    p.add_argument("--sessions", type=lambda v: [s for s in v.split(",") if s],
                   help="cone map files only: keep the cones that these drive sessions saw, as a comma list, for "
                        "example d93 for the morning of 2026-12-08")
    p.add_argument("--measure-s", type=float, default=0.0,
                   help="after placing, measure the frame rate and the cone motion for this many seconds")
    p.add_argument("--dry-run", action="store_true", help="print the fit and the placement and stop")
    p.add_argument("--clear", action="store_true", help="delete the cones of the last course and stop")
    p.add_argument("--reset", action="store_true",
                   help="put the cones of the last course back, set the hit count and the lap times to 0 and stop")
    p.add_argument("--url", default=DEFAULT_URL, help="BeamNG MCP endpoint")
    p.add_argument("--backend", choices=("mcp", "beamngpy"), default="mcp",
                   help="mcp: BeamNG.drive. beamngpy: BeamNG.tech, paused and stepped from Python")
    p.add_argument("--port", type=int, default=TECH_PORT, help="beamngpy only: the BeamNG.tech port")
    p.add_argument("--home", help="beamngpy only: the BeamNG.tech install folder")
    p.add_argument("--user", help="beamngpy only: the BeamNG.tech user folder, for a game that this command starts")
    p.add_argument("--no-launch", action="store_true", help="beamngpy only: never start BeamNG.tech")
    p.add_argument("--no-gpu", action="store_true",
                   help="beamngpy only: start BeamNG.tech with -headless -gfx null. No camera works then")
    p.add_argument("--quit", action="store_true", help="beamngpy only: close BeamNG.tech at the end")
    p.add_argument("--steps-per-second", type=int, default=STEPS_PER_SECOND, help="beamngpy only")
    p.add_argument("--ai-line",
                   help="after placing, the game's AI drives a line: 'bobsim' for the qss_lap.csv that python -m "
                        "beamng.course.bobsim_lap wrote for this course, 'fallback' for a minimum-curvature line made "
                        "here, or a line CSV in the same columns")
    p.add_argument("--ghost-cones", action="store_true",
                   help="--ai-line only: put no physics cones in the game (--cones visual still shows them). Count "
                        "virtual hits from the car's footprint at the cone positions, and measure the tracking "
                        "error. Needs --backend beamngpy")
    p.add_argument("--sample-hz", type=float, default=20.0,
                   help="--ghost-cones only: pose samples per simulated second")
    p.add_argument("--laps", type=int, default=3, help="--ai-line only: laps to drive")
    p.add_argument("--speed-scale", type=float, default=1.0, help="--ai-line only: multiply the line's speeds")
    p.add_argument("--grip", type=float,
                   help="--ai-line only: give the line new point-mass speeds from a GGV, with all its tire limits "
                        "scaled by this. The per-axis options below override it")
    p.add_argument("--grip-lateral", type=float, help="--ai-line only: scale the GGV's lateral limit")
    p.add_argument("--grip-braking", type=float, help="--ai-line only: scale the GGV's straight-line braking")
    p.add_argument("--grip-traction", type=float, help="--ai-line only: scale the GGV's traction limit")
    p.add_argument("--ggv", type=Path,
                   help="--ai-line only: the GGV CSV for these speeds, in BobSim's columns. Default: the one that "
                        "python -m beamng.course.bobsim_lap writes. Give a GGV measured on the BeamNG car to use its "
                        "limits as they are")
    p.add_argument("--model", default=paths.VEHICLE)
    p.add_argument("--config", help="vehicle config. Default: base, or quick with --ai-line")
    args = p.parse_args(argv)
    if args.ai_line and args.config not in (None, "quick"):
        p.error("--ai-line needs --config quick. The game resets the car when the AI puts it on the line, and the "
                "base config then waits for the RTD sequence again, so the AI gets no torque")
    if args.ghost_cones and not args.dry_run:
        if not args.ai_line:
            p.error("--ghost-cones needs --ai-line")
        if args.backend != "beamngpy":
            p.error("--ghost-cones needs --backend beamngpy: it steps the game from Python")
        if not (math.isfinite(args.sample_hz) and args.sample_hz > 0):
            p.error("--sample-hz needs a finite rate above 0 Hz")
        steps = args.steps_per_second / args.sample_hz
        if steps < 1 or abs(steps - round(steps)) > 1e-9:
            p.error(f"--sample-hz {args.sample_hz:g} does not split {args.steps_per_second} steps per second into "
                    "whole steps. Use a rate that divides --steps-per-second, for example 20 Hz for 100")
    # A factor of 0 gives speeds of 0 m/s, so the lap time and the drive's time limit become years.
    for name in ("speed_scale", "grip", "grip_lateral", "grip_braking", "grip_traction"):
        value = getattr(args, name)
        if value is not None and not (math.isfinite(value) and value > 0):
            p.error(f"--{name.replace('_', '-')} needs a finite factor above 0")
    # Below 1 lap, the drive loop stops at once and reports a clean run with no laps.
    if args.laps < 1:
        p.error("--laps needs 1 or more")
    args.config = args.config or ("quick" if args.ai_line else "base")
    if args.course is None and not (args.clear or args.reset):
        p.error("give a course file, or --clear or --reset")
    if args.ai_line and (args.clear or args.reset):
        p.error("--ai-line needs a course file. --clear and --reset stop after the cones and drive no line")
    if args.dry_run and args.course is None:
        p.error("--dry-run needs a course file")
    return args


def cone_mode(args):
    """Whether to place cones and whether they are visual-only. --ghost-cones keeps physics cones out of the game,
    but visual-only cones still show, since nothing touches them."""
    if args.cones == "visual":
        return True, True
    return args.cones == "physics" and not args.ghost_cones, False


def plan(args):
    """The course, its level placement, the area height and a summary. Needs no game."""
    course = load_course(args.course, args.sessions)
    if args.orange:
        course = all_orange(course)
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
        "area": args.area, "counts": course.counts(), "lying": sum(c.lying for c in course.cones),
        "extent_m": [round(max(xs) - min(xs), 1), round(max(ys) - min(ys), 1)],
        "fits": placement.fits, "cones_outside": placement.cones_outside, "clearance_m": placement.clearance_m,
        "origin": [round(placement.x, 3), round(placement.y, 3)], "yaw_deg": round(math.degrees(placement.yaw), 2),
    }
    if course.info:
        summary["left_out"] = {"low_confidence": course.info["low"], "other_sessions": course.info["other_sessions"],
                               "tipped": course.info["tipped"], "pointers_without_yaw": course.info["no_yaw"]}
    return course, placement, z, summary


def grip_factors(args):
    """The lateral, braking and traction factors for the GGV, or None when the line keeps its own speeds."""
    axes = {"lateral": args.grip_lateral, "braking": args.grip_braking, "traction": args.grip_traction}
    if args.grip is None and args.ggv is None and all(v is None for v in axes.values()):
        return None
    base = 1.0 if args.grip is None else args.grip
    return {axis: base if value is None else value for axis, value in axes.items()}


def ai_line(args, course):
    """The line rows (x, y, speed in the course frame), where they came from, and the lap time their speeds give."""
    if args.ai_line == "fallback":
        rows, _ = course_line.fallback_line(course)
        path = course_line.write_line_csv(rows, OUT / course.name / "fallback_line.csv")
    elif args.ai_line == "bobsim":
        path = OUT / course.name / "qss_lap.csv"
        if not path.is_file():
            raise CourseError(f"{path} does not exist. Run python -m beamng.course.bobsim_lap {args.course} in the "
                              "simulation container first, or use --ai-line fallback")
    else:
        path = Path(args.ai_line)
        if not path.is_file():
            raise CourseError(f"{path} does not exist")
    line = course_line.read_line(path)
    factors = grip_factors(args)
    if factors is not None:
        ggv = args.ggv or OUT / course.name / "ggv.csv"
        if not ggv.is_file():
            raise CourseError(f"{ggv} does not exist. Run python -m beamng.course.bobsim_lap in the simulation "
                              "container first, or give --ggv")
        line[:, 2] = course_line.grip_profile(line[:, :2], course_line.read_ggv(ggv), **factors)
    line[:, 2] *= args.speed_scale
    return line, str(path), round(course_line.lap_time(line), 3)


@contextlib.contextmanager
def ai_stops_after(backend):
    stop = course_line.vehicle_code("ai.setMode('disabled')")
    try:
        yield
    except BaseException as err:
        # Raise the drive's error, not the stop's: it says what went wrong.
        try:
            backend._ge(stop)
        except (DriveError, McpError) as stop_err:
            err.add_note(f"The AI did not stop, so it may still drive the car: {stop_err}")
        raise
    backend._ge(stop)


def drive_line(backend, args, line, placement, z, sleep=time.sleep):
    """Lets the AI drive the line and waits for the laps. Returns the lap times and the hits from the extension."""
    points = course_line.world_line(line, placement)
    backend._ge(course_place.reset_code())
    wait = getattr(backend, "advance", None) or sleep
    wait(SETTLE_S)
    backend._ge(course_place.settle_code())
    limit_s = args.laps * max(60.0, 3 * course_line.lap_time(line)) + 30.0
    waited, stats = 0.0, {}
    with ai_stops_after(backend):
        backend._ge(course_line.vehicle_code(course_line.ai_code(points, z, laps=args.laps)))
        while waited < limit_s:
            wait(1.0)
            waited += 1.0
            stats = json.loads(backend._ge(course_place.stats_code(False)))
            laps = stats.get("laps") if isinstance(stats.get("laps"), list) else []
            if len(laps) >= args.laps:
                break
    laps = stats.get("laps") if isinstance(stats.get("laps"), list) else []
    return {"laps": laps, "hits": stats.get("hits"), "waited_s": waited, "text": stats.get("text")}


def record_drive(backend, args, line, placement, z, course):
    """Lets the AI drive the line with no cones in the game, and records the car's pose from Python on the stepped
    game. Stops when the laps are done, at the time limit, or when the car is LOST_M from the line. Returns the lap
    times, the virtual hits and the tracking error from ghost.evaluate()."""
    track = ghost.Line(course_line.world_line(line, placement, step_m=0.5))
    gate = ghost.world_gate(course_place.world_gate(course, placement))
    limit_s = args.laps * max(60.0, 3 * course_line.lap_time(line)) + 30.0
    dt = 1.0 / args.sample_hz
    backend._ge(course_place.reset_code())
    samples, trace, crossings, last, t, hint, lost = [], [], 0, None, 0.0, None, False
    with ai_stops_after(backend):
        backend._ge(course_line.vehicle_code(course_line.ai_code(course_line.world_line(line, placement), z,
                                                                  laps=args.laps)))
        t0 = time.monotonic()
        while t < limit_s and crossings <= args.laps:
            reply = backend._ge(ghost.pose_code())
            if reply == "no vehicle":
                raise DriveError("The player vehicle is gone, so the drive cannot be recorded.")
            pose = ghost.parse_pose(reply)
            samples.append((t, *pose))
            if last is not None and gate.crossing(*last, pose[0], pose[1]) is not None:
                crossings += 1
            last = (pose[0], pose[1])
            hint, offset = track.locate(pose[0], pose[1], hint)
            if abs(offset) > LOST_M:
                hint, offset = track.locate(pose[0], pose[1])
            trace.append([t, *pose, hint, offset])
            if abs(offset) > LOST_M:
                lost = True
                break
            backend.advance(dt)
            t += dt
    out = ghost.evaluate(samples, gate, ghost.world_cones(course, placement), track)
    name = Path(args.ai_line).stem if args.ai_line not in ("bobsim", "fallback") else args.ai_line
    out["trace"] = str(write_trace(trace, OUT / course.name / f"drive_{name}.csv"))
    out.update(sim_s=round(t, 2), wall_s=round(time.monotonic() - t0, 1), lost=lost,
               virtual_hits=sum(lap["hits"] for lap in out["laps"]))
    return out


TRACE_COLUMNS = ("t_s", "x_m", "y_m", "heading_rad", "speed_mps", "station_m", "offset_m")


def write_trace(rows, path):
    """The recorded drive as a CSV: the pose of the ref node, and the station and signed offset on the line, left
    positive."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        f.write(",".join(TRACE_COLUMNS) + "\n")
        for row in rows:
            f.write(",".join("" if v is None else f"{v:.5g}" for v in row) + "\n")
    return path


def make_backend(args):
    if args.backend == "beamngpy":
        return BeamngpyBackend.open(port=args.port, home=args.home, user=args.user, launch=not args.no_launch,
                                    steps_per_second=args.steps_per_second, nogpu=args.no_gpu)
    client = McpClient(HttpTransport(args.url))
    client.initialize()
    return McpBackend(client)


def measure(backend, seconds, clock=time.monotonic, sleep=time.sleep):
    """Frame rate and cone motion over this many seconds. A stepped backend steps that much simulated time and
    times it, a real-time one waits that long. The cones get SETTLE_S to come to rest first."""
    advance = getattr(backend, "advance", None)
    (advance or sleep)(SETTLE_S)
    backend._ge(course_place.settle_code())
    json.loads(backend._ge(course_place.stats_code(True)))
    t0 = clock()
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
        course, placement, z, summary = plan(args) if not (args.clear or args.reset) else (None, None, None, {})
        line = None
        if args.ai_line:
            line, source, line_s = ai_line(args, course)
            summary["ai_line"] = {"source": source, "line_lap_time_s": line_s, "speed_scale": args.speed_scale,
                                  "grip": grip_factors(args), "ggv": str(args.ggv) if args.ggv else None,
                                  "ghost_cones": args.ghost_cones}
    except (CourseError, course_areas.AreaError) as err:
        sys.stderr.write(f"python -m beamng.course: {err}\n")
        return 2
    if args.dry_run:
        summary["cones_level"] = [[k, round(x, 3), round(y, 3)] for k, x, y in
                                  course_place.world_cones(course, placement)]
        json.dump(summary, stdout, indent=2)
        stdout.write("\n")
        return 0
    if not (args.clear or args.reset) and not placement.fits and not args.force:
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
        if args.reset:
            stdout.write(f"put back {backend._ge(course_place.reset_code())} cones\n")
            return 0
        backend.prepare(args.level, args.model, args.config)
        t0 = time.monotonic()
        cones, visual = cone_mode(args)
        result = course_place.place(backend, course, placement, z, model=args.cone_model,
                                    cones=cones, visual=visual)
        result["place_s"] = round(time.monotonic() - t0, 2)
        summary.update(result)
        if args.measure_s > 0:
            summary["measure"] = measure(backend, args.measure_s, sleep=sleep)
        if line is not None and args.ghost_cones:
            summary["ai_line"].update(record_drive(backend, args, line, placement, z, course))
        elif line is not None:
            summary["ai_line"].update(drive_line(backend, args, line, placement, z, sleep=sleep))
        json.dump(summary, stdout, indent=2)
        stdout.write("\n")
    except (DriveError, McpError) as err:
        notes = "".join(f" {note}" for note in getattr(err, "__notes__", ()))
        sys.stderr.write(f"python -m beamng.course: {err}{notes}\n")
        return 1
    finally:
        close = getattr(backend, "close", None)
        if close:
            try:
                close(quit=args.quit)
            except DriveError as err:
                sys.stderr.write(f"python -m beamng.course: {err}\n")
    return 0
