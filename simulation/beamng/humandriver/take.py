import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from beamng.course import line as course_line
from beamng.course import place as course_place
from beamng.course.layout import load_course
from beamng.drive.mcp import lua_string
from beamng.humandriver import showcase

EXTENSION_PATH = "lhr_orion/humandriver"
EXTENSION_NAME = "lhr__orion_humandriver"
GAME_DIR = "lhr_orion/humandriver"
LOG_HZ = 100
STATES_RUNNING = ("running", "idle")
TIME_LIMIT_S = 400.0
STALL_POLLS = 10
STOP_POLLS = 20
STOP_CODE = f"local e = extensions.{EXTENSION_NAME} if e then e.stop() end"

CONE_CHECK = (
    "local g = scenetree.findObject({group}) if not g then return 'no group' end "
    "local n, worst, wx, wy = 0, 0, 0, 0 "
    "for k = 0, g:getCount() - 1 do local o = g:getObject(k) "
    "local ok, p = pcall(function() return Sim.upcast(o):getPosition() end) "
    "if ok and p then local h = be:getSurfaceHeightBelow(vec3(p.x, p.y, p.z + 1)) "
    "n = n + 1 if h and h > -1e6 and math.abs(p.z - h) > math.abs(worst) then worst, wx, wy = p.z - h, p.x, p.y end end end "
    "return string.format('%d|%.4f|%.2f|%.2f', n, worst, wx, wy)"
)


@dataclass
class TakeOptions:
    ay: float = 7.5
    ax: float = 3.5
    brake: float = 6.0
    vmax: float = 30.0
    k_smooth_m: float = 3.0
    slides: bool = True
    slide_set: str = "showcase"
    bias_tail_m: float = 0.0
    room_clip: bool = True
    room_push: float = 0.5
    room_margin: float = 1.8
    smooth_xy_m: float = 0.75
    smooth_k_m: float = 1.5
    start_back_m: float = 8.0
    settle_s: float = 2.5
    laps: int = 3
    cones: str = "visual"
    config: str = showcase.CONFIG
    gains: dict = field(default_factory=dict)


def limits(opts):
    return [opts.ay, opts.ax, opts.brake, opts.vmax]


def load_gains(gains_file=showcase.GAINS_FILE, overrides=None, settle_s=2.5):
    gains = {}
    if gains_file:
        gains.update(json.loads(Path(gains_file).read_text(encoding="utf-8")))
    gains.update(overrides or {})
    gains["settle_s"] = settle_s
    return gains


def game_paths(tag):
    return f"{GAME_DIR}/{tag}.json", f"{GAME_DIR}/{tag}.csv"


def driver_line(opts, pl=None):
    pl = pl or showcase.placement()
    line, vprof = showcase.line_arrays(opts, pl)
    smooth = showcase.smooth_line(line, opts.smooth_xy_m, opts.smooth_k_m) if opts.smooth_xy_m > 0 else None
    if opts.room_push > 0:
        push = showcase.room_push(opts.room_push, opts.room_margin, line["ds"])
        line["eoff"] = [round(float(a + b), 3) for a, b in zip(line["eoff"], push, strict=True)]
    return line, vprof, smooth


def driver_params(opts, tag, line):
    status_path, csv_path = game_paths(tag)
    return {"line": line, "gains": opts.gains, "laps": opts.laps, "csv": csv_path, "status": status_path,
            "log_hz": LOG_HZ}


def start_code(params):
    return (f"extensions.load({lua_string(EXTENSION_PATH)}) "
            f"extensions.{EXTENSION_NAME}.start(jsonDecode({lua_string(json.dumps(params))}))")


def start_pose(line, start_back_m):
    n = len(line["x"])
    k = (n - int(round(start_back_m / line["ds"]))) % n
    x0, y0 = line["x"][k], line["y"][k]
    return x0, y0, math.atan2(line["y"][(k + 1) % n] - y0, line["x"][(k + 1) % n] - x0)


def setup(backend, opts, tag, prepare=True):
    pl = showcase.placement()
    line, vprof, smooth = driver_line(opts, pl)
    if prepare:
        backend.prepare(showcase.LEVEL, showcase.MODEL, opts.config)
    course = load_course(showcase.COURSE_FILE)
    placed = course_place.place(backend, course, pl, showcase.AREA_Z, cones=opts.cones != "none",
                                visual=opts.cones == "visual")
    cone_check = backend._ge(CONE_CHECK.format(group=lua_string(course_place.STATIC_GROUP))) \
        if opts.cones == "visual" else ""
    x0, y0, yaw = start_pose(line, opts.start_back_m)
    backend._ge(course_place.teleport_code(x0, y0, yaw, showcase.AREA_Z + 3.0))
    backend.advance(1.0)
    backend._ge(course_place.reset_code())
    status_path, csv_path = game_paths(tag)
    backend._ge(f"FS:directoryCreate({lua_string(GAME_DIR)}, true) FS:removeFile({lua_string(status_path)}) "
                f"FS:removeFile({lua_string(csv_path)}) return 'ok'")
    params = driver_params(opts, tag, line)
    info = {"placed": {k: placed.get(k) for k in ("cones", "missed", "off_height")}, "cone_check": cone_check,
            "profile_lap_s": round(showcase.profile_lap_s(line, vprof), 2), "line_smooth_corr_maxshift": smooth}
    return start_code(params), params, info


def start(backend, code):
    return backend._ge(course_line.vehicle_code(code))


def run_to_end(backend, status_path, poll_s=0.5, time_limit_s=TIME_LIMIT_S):
    status, stalls = {}, 0
    while True:
        backend.advance(poll_s)
        text = backend.fetch(status_path)
        if text.strip():
            last = status.get("t_s")
            status = json.loads(text)
            if status.get("state") not in STATES_RUNNING:
                break
            stalls = stalls + 1 if status.get("t_s") == last else 0
            if stalls >= STALL_POLLS:
                status["state"] = "stalled"
                break
        if backend.sim_time_s > time_limit_s:
            break
    return status


def read_status(backend, status_path):
    text = backend.fetch(status_path)
    return json.loads(text) if text.strip() else {}


def running(status):
    return status.get("state", "running") in STATES_RUNNING


def stop(backend, status_path, polls=STOP_POLLS, poll_s=0.1):
    status = read_status(backend, status_path)
    if not running(status):
        return status
    # The driver writes its log only when it ends, so wait for its end state.
    backend._ge(course_line.vehicle_code(STOP_CODE))
    for _ in range(polls):
        backend.advance(poll_s)
        status = read_status(backend, status_path) or status
        if not running(status):
            break
    return status


def finish(backend, params):
    stop(backend, params["status"])
    backend.advance(0.2)
    stats = json.loads(backend._ge(course_place.stats_code(False)))
    return stats, backend.fetch(params["csv"])


def csv_md5(text):
    return hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()


def file_md5(path):
    return hashlib.md5(Path(path).read_bytes(), usedforsecurity=False).hexdigest()
