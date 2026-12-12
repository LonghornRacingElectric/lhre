"""Game video of a replay window from the roll hoop camera, for the replay viewer.

python -m beamng.replay.capture puts the COTA course of the drive day on a level area, puts the car on the real path
before the window, and replays the window with a start state (see game.py). It steps the game at 100 frames per
second. After each step it sets a static BeamNGpy camera to the onboard.rollhoop pose, rigid on the chassis nodes
with no smoothing, and takes a frame. Then it:

- aligns the frames to window time with the run's own positions,
- picks the frame nearest to each frame of a 59.94 fps video, with frame 0 at window time 0,
- draws the real GPS path on the ground, hidden where the camera sees a vehicle,
- writes <viewer>/video/<window>.game.mp4 and a CSV of the camera pose of each video frame.

See the README, "Game video for the replay viewer".
"""
import argparse
import json
import math
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np

STEP_HZ = 100
OUT_FPS = Fraction(60000, 1001)
WIDTH, HEIGHT = 1280, 720
# The game names the extension after its folder and file, with each underscore of the folder doubled.
REPLAYCAM_PATH = "lhr_orion/replaycam"
REPLAYCAM_NAME = "lhr__orion_replaycam"
PATH_COLOUR = (255, 148, 4)
PATH_WIDTH_PX = 5
# Path points are this far apart after densify, in m. A point hides when the camera sees a vehicle there.
PATH_STEP_M = 0.25
PATH_LIFT_M = 0.02
# Time after the teleport for the suspension to settle, in s.
SETTLE_S = 0.4
# Windows priority class for the encode: below normal, so other work on the PC keeps its share.
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


def camera_rig():
    """The onboard.rollhoop camera of the mod: its node names (cam, back, ref, up), offset and vertical FOV."""
    from beamng.generator import jbeam_doc

    row = jbeam_doc.ROLL_HOOP_CAMERA
    return {"nodes": [row[k] for k in ("idCam:", "idBack:", "idRef:", "idUp:")], "offset": dict(row["offset"]),
            "fov_deg": float(row["fov"])}


def _unit(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


def rigid_camera_pose(car, cam, back, ref, up, offset):
    """The camera position, forward and up from the node positions (relative to car), as replaycam.lua and the
    game's onboard camera mode compute them."""
    car, cam, back, ref, up = (np.asarray(a, float) for a in (car, cam, back, ref, up))
    fwd = _unit(ref - back)
    left = _unit(np.cross(fwd, up - ref))
    cam_up = _unit(np.cross(left, fwd))
    pos = car + cam + fwd * offset["x"] - left * offset["y"] + cam_up * offset["z"]
    return pos, fwd, cam_up


def parse_pose(text):
    """replaycam.pose()'s answer: camera position, forward, up and the vehicle position."""
    parts = [float(x) for x in text.split(",")]
    if len(parts) != 12:
        raise ValueError(f"not a camera pose: {text[:80]}")
    return {"pos": np.array(parts[0:3]), "fwd": np.array(parts[3:6]), "up": np.array(parts[6:9]),
            "car": np.array(parts[9:12])}


def focal_px(height, fov_y_deg):
    return (height / 2) / math.tan(math.radians(fov_y_deg) / 2)


def project(points, pos, fwd, up, width=WIDTH, height=HEIGHT, fov_y_deg=52.0, near=0.1):
    """Pixel column, row and depth along the view of world points, and whether each is in front of the camera."""
    pts = np.atleast_2d(np.asarray(points, float))
    fwd = _unit(fwd)
    right = _unit(np.cross(fwd, up))
    cam_up = np.cross(right, fwd)
    d = pts - np.asarray(pos, float)
    z = d @ fwd
    f = focal_px(height, fov_y_deg)
    safe = np.where(z > near, z, np.inf)
    u = width / 2 + f * (d @ right) / safe
    v = height / 2 - f * (d @ cam_up) / safe
    return u, v, z, z > near


def densify(x, y, step=PATH_STEP_M):
    """Points along a polyline at most step apart."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    s = np.r_[0.0, np.cumsum(np.hypot(np.diff(x), np.diff(y)))]
    if s[-1] == 0:
        return x[:1], y[:1]
    t = np.linspace(0.0, s[-1], max(2, int(math.ceil(s[-1] / step)) + 1))
    return np.interp(t, s, x), np.interp(t, s, y)


def visible(u, v, ahead, mask=None, width=WIDTH, height=HEIGHT):
    """Points in the frame, in front of the camera and not on a hidden pixel of mask (True = hidden)."""
    ok = ahead & (u >= 0) & (u < width) & (v >= 0) & (v < height)
    if mask is not None:
        iu = np.clip(np.nan_to_num(u, nan=0).astype(int), 0, width - 1)
        iv = np.clip(np.nan_to_num(v, nan=0).astype(int), 0, height - 1)
        ok &= ~mask[iv, iu]
    return ok


def draw_path(image, u, v, ok, colour=PATH_COLOUR, width=PATH_WIDTH_PX):
    """Draws the segments of the path whose two ends are visible on a PIL image."""
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    for i in range(len(u) - 1):
        if ok[i] and ok[i + 1]:
            draw.line([(float(u[i]), float(v[i])), (float(u[i + 1]), float(v[i + 1]))], fill=colour, width=width)
    return image


def align_offset(frame_t, frame_xy, run_t, run_xy, guess=None, span_s=3.0, step_s=0.0005):
    """The offset between the game's step time and the run's window time (window time = frame_t - offset), by the
    vehicle positions. Returns the offset and the rms position error in m."""
    frame_t, run_t = np.asarray(frame_t, float), np.asarray(run_t, float)
    frame_xy, run_xy = np.asarray(frame_xy, float), np.asarray(run_xy, float)
    centre = guess if guess is not None else frame_t[0] - run_t[0]
    best = (math.inf, centre)
    for o in np.arange(centre - span_s, centre + span_s + step_s / 2, step_s):
        tm = frame_t - o
        k = (tm >= run_t[0]) & (tm <= run_t[-1])
        if k.sum() < 10:
            continue
        ex = frame_xy[k, 0] - np.interp(tm[k], run_t, run_xy[:, 0])
        ey = frame_xy[k, 1] - np.interp(tm[k], run_t, run_xy[:, 1])
        err = float(np.mean(ex * ex + ey * ey))
        if err < best[0]:
            best = (err, float(o))
    if math.isinf(best[0]):
        raise ValueError("the frames and the run do not overlap")
    return best[1], math.sqrt(best[0])


def output_frames(window_t, t_end, fps=OUT_FPS):
    """For each frame of the output video from window time 0 to t_end: the index of the nearest captured frame."""
    window_t = np.asarray(window_t, float)
    out = []
    j = 0
    while j / fps <= t_end + 1e-9:
        target = float(j / fps)
        k = int(np.argmin(np.abs(window_t - target)))
        if abs(window_t[k] - target) > 1.0 / STEP_HZ:
            break
        out.append(k)
        j += 1
    return out


def ffmpeg_command(pattern, out_path, fps=OUT_FPS):
    return ["ffmpeg", "-y", "-loglevel", "error", "-framerate", f"{fps.numerator}/{fps.denominator}", "-i",
            str(pattern), "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(out_path)]


def vehicle_mask(annotation, colours):
    """Pixels whose annotation colour is one of colours (the vehicle classes), as a bool array (True = hidden)."""
    a = np.asarray(annotation)[..., :3]
    mask = np.zeros(a.shape[:2], bool)
    for c in colours:
        mask |= np.all(a == np.asarray(c, a.dtype), axis=-1)
    return mask


def vehicle_colours(annotations):
    """The annotation colours of the vehicle classes, from BeamNGpy's class name to colour map."""
    return [tuple(int(x) for x in c) for name, c in annotations.items() if name.upper() in ("CAR", "VEHICLE", "TRUCK")]


def replaycam_setup_code(rig):
    names = json.dumps(rig["nodes"])
    off = rig["offset"]
    return (f"extensions.load('{REPLAYCAM_PATH}') return extensions.{REPLAYCAM_NAME}.setup(jsonDecode('{names}'), "
            f"{{x = {off['x']!r}, y = {off['y']!r}, z = {off['z']!r}}})")


POSE_CODE = f"return extensions.{REPLAYCAM_NAME}.pose()"


class Capturer:
    """Steps the game one graphics step at a time and takes a camera frame after each step. Use its step method as
    run_maneuver's sleep."""

    def __init__(self, backend, camera, frames_dir, ready_tries=500, sleep=None):
        import time

        self.backend = backend
        self.camera = camera
        self.frames_dir = Path(frames_dir)
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        self.ready_tries = ready_tries
        self.sleep = sleep or (lambda: time.sleep(0.002))
        self.rows = []

    def frame(self):
        pose = parse_pose(self.backend._ge(POSE_CODE))
        cam = self.camera
        cam.set_position(tuple(pose["pos"]), world_space=True)
        cam.set_direction(tuple(pose["fwd"]))
        cam.set_up(tuple(pose["up"]))
        rid = cam.send_ad_hoc_poll_request()
        for _ in range(self.ready_tries):
            if cam.is_ad_hoc_poll_request_ready(rid):
                break
            self.sleep()
        else:
            raise RuntimeError("the camera frame was not ready")
        data = cam.collect_ad_hoc_poll_request(rid)
        k = len(self.rows)
        data["colour"].convert("RGB").save(self.frames_dir / f"f_{k:05d}.png")
        if data.get("annotation") is not None:
            data["annotation"].convert("RGB").save(self.frames_dir / f"a_{k:05d}.png")
        self.rows.append({"frame": k, "sim_time_s": self.backend.sim_time_s, **pose})

    def step(self, seconds):
        for _ in range(max(1, round(seconds * STEP_HZ))):
            self.backend.advance(1.0 / STEP_HZ)
            self.frame()


def camera_csv_rows(rows, picks, window_t):
    lines = ["video_frame,window_time_s,sim_time_s,cam_x,cam_y,cam_z,fwd_x,fwd_y,fwd_z,up_x,up_y,up_z,"
             "car_x,car_y,car_z"]
    for j, k in enumerate(picks):
        r = rows[k]
        vals = [*r["pos"], *r["fwd"], *r["up"], *r["car"]]
        lines.append(f"{j},{window_t[k]:.4f},{r['sim_time_s']:.4f}," + ",".join(f"{x:.5f}" for x in vals))
    return "\n".join(lines) + "\n"


def compose_video(rows, window_t, t_end, frames_dir, path_xyz, out_mp4, fov_deg, vehicle_colours=(),
                  run_encoder=None):
    """Draws the path on the picked frames and encodes them. Returns the picked frame indices."""
    from PIL import Image

    frames_dir = Path(frames_dir)
    picks = output_frames(window_t, t_end)
    if not picks:
        raise ValueError("no captured frame is at window time 0: the run may have ended before the window start")
    for j, k in enumerate(picks):
        r = rows[k]
        img = Image.open(frames_dir / f"f_{k:05d}.png").convert("RGB")
        mask = None
        ann = frames_dir / f"a_{k:05d}.png"
        if vehicle_colours and ann.exists():
            mask = vehicle_mask(np.asarray(Image.open(ann).convert("RGB")), vehicle_colours)
        u, v, _, ahead = project(path_xyz, r["pos"], r["fwd"], r["up"], img.width, img.height, fov_deg)
        draw_path(img, u, v, visible(u, v, ahead, mask, img.width, img.height)).save(frames_dir / f"out_{j:05d}.png")
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = ffmpeg_command(frames_dir / "out_%05d.png", out_mp4)
    (run_encoder or _encode)(cmd)
    camera_csv = out_mp4.with_name(out_mp4.name.removesuffix(".mp4") + ".camera.csv")
    camera_csv.write_text(camera_csv_rows(rows, picks, window_t), encoding="utf-8", newline="\n")
    return picks


def _encode(cmd):
    flags = BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0
    subprocess.run(cmd, check=True, creationflags=flags)


def ground_heights_code(xy, probe_z):
    pts = json.dumps([[round(float(x), 3), round(float(y), 3)] for x, y in xy])
    return (f"local p = jsonDecode('{pts}') local out = {{}} for i, c in ipairs(p) do "
            f"local h = be:getSurfaceHeightBelow(vec3(c[1], c[2], {probe_z!r})) "
            "out[i] = (h and h > -1e6) and string.format('%.3f', h) or 'nan' end return table.concat(out, ',')")


def ground_heights(backend, x, y, probe_z, batch=400):
    out = []
    for i in range(0, len(x), batch):
        text = backend._ge(ground_heights_code(list(zip(x[i:i + batch], y[i:i + batch], strict=True)), probe_z))
        out += [float(h) for h in text.split(",")]
    return np.array(out)


def window_plan(viewer_json, georef, placement, warmup_s):
    """The window's real path, its context path and the start pose, in level coordinates."""
    from beamng.replay import geo

    d = json.loads(Path(viewer_json).read_text(encoding="utf-8"))
    real, ctx, origin = d["real"], d["context"], d["origin"]
    t = np.asarray(real["t"], float)
    if -t[0] < warmup_s - 1e-6:
        raise ValueError(f"{d['name']}: the viewer data starts {-t[0]:g} s before the window, less than the "
                         f"{warmup_s:g} s warm-up. Build the viewer data with a larger --lead-s.")
    m = geo.LevelMap(georef, placement)
    rx, ry = m.from_enu(np.asarray(real["x"]), np.asarray(real["y"]), origin["lat"], origin["lon"])
    cx, cy = m.from_enu(np.asarray(ctx["x"]), np.asarray(ctx["y"]), origin["lat"], origin["lon"])
    heading = m.heading(np.unwrap(np.radians(np.asarray(real["heading_deg"], float))))
    t0 = -warmup_s
    start = (float(np.interp(t0, t, rx)), float(np.interp(t0, t, ry)), float(np.interp(t0, t, heading)))
    return {"name": d["name"], "t": t, "x": rx, "y": ry, "heading": heading, "context_x": cx, "context_y": cy,
            "start": start, "end_s": float(d["end_clip_s"] - d["start_clip_s"])}


def load_georeference(course_yaml):
    import yaml

    data = yaml.safe_load(Path(course_yaml).read_text(encoding="utf-8"))
    if "lhr_georeference" not in data:
        raise ValueError(f"{course_yaml} has no lhr_georeference block")
    return data["lhr_georeference"]


def parse_args(argv):
    from beamng import paths

    p = argparse.ArgumentParser(prog="python -m beamng.replay.capture",
                                description="Game video of replay windows from the roll hoop camera.")
    p.add_argument("--viewer", type=Path, required=True, help="the replay viewer folder (data/ and video/)")
    p.add_argument("--windows", type=Path, required=True, help="the prepare output folder (inputs and reference)")
    p.add_argument("--window", action="append", default=[], help="a window name. Repeat it. Default: all")
    p.add_argument("--course", type=Path,
                   default=paths.BEAMNG / "course" / "data" / "cota_lot_e_2026_12_08.yaml")
    p.add_argument("--level", default="hirochi_raceway")
    p.add_argument("--area", default="drag_block")
    p.add_argument("--clearance", type=float, default=1.0)
    p.add_argument("--config", default="drive_day_1208")
    p.add_argument("--warmup-s", type=float, default=0.5)
    p.add_argument("--follow", action="store_true", help="a lead-in on the real path instead of an open warm-up")
    p.add_argument("--runs", type=Path, required=True, help="folder for each run's CSV and JSON")
    p.add_argument("--frames", type=Path, required=True, help="scratch folder for the frames")
    p.add_argument("--no-cones", action="store_true")
    p.add_argument("--port", type=int)
    return p.parse_args(argv)


def capture_window(backend, bng, args, rig, georef, placement, area, reference, constants, window, vehicle_colours,
                   stdout):
    from beamng.course import place as course_place
    from beamng.drive.backend import DriveError, run_maneuver
    from beamng.replay import game

    plan = window_plan(args.viewer / "data" / f"{window['name']}.json", georef, placement, args.warmup_s)
    x, y, yaw = plan["start"]
    answer = backend._ge(course_place.teleport_code(x, y, yaw, area.z_m + 3.0))
    if not answer.startswith("ok"):
        raise DriveError(f"{window['name']}: teleport failed: {answer}")
    backend.advance(SETTLE_S)
    inputs = game.window_inputs((args.windows / f"{window['name']}.log.csv").read_text(encoding="utf-8"), window,
                                args.warmup_s)
    run = game.lead_in_run(window, args.warmup_s, game.start_state(reference, window["start"] - args.warmup_s),
                           follow=args.follow, throttle_floor=game.throttle_floor(constants))
    backend.upload(run.params["playback"]["csv"], inputs)
    if args.follow:
        k = plan["t"] <= 1e-9
        backend.upload(run.params["lead_in"]["csv"], game.reference_csv(
            plan["t"][k], plan["x"][k], plan["y"][k], plan["heading"][k],
            np.interp(window["start"] + plan["t"][k], reference["t_s"], reference["speed_mps"])))
    setup = backend._ge(replaycam_setup_code(rig))
    if not setup.startswith("ok"):
        raise DriveError(f"replaycam setup: {setup}")
    from beamngpy.sensors import Camera

    pose = parse_pose(backend._ge(POSE_CODE))
    camera = Camera(f"lhr_replaycam_{window['name']}", bng, None, requested_update_time=-1.0,
                    pos=tuple(pose["pos"]), dir=tuple(pose["fwd"]), up=tuple(pose["up"]),
                    resolution=(WIDTH, HEIGHT), field_of_view_y=rig["fov_deg"], near_far_planes=(0.05, 1000.0),
                    is_render_annotations=bool(vehicle_colours), is_render_depth=False, is_static=True,
                    is_dir_world_space=True)
    frames = args.frames / window["name"]
    cap = Capturer(backend, camera, frames)
    try:
        sidecar = {"maneuver": "replay-capture", "level": args.level, "model": "lhr_orion", "config": args.config,
                   "source": dict(run.source, warmup_s=args.warmup_s, follow=args.follow)}
        try:
            csv_path = run_maneuver(backend, run.params, args.runs, sidecar, poll_s=1.0 / STEP_HZ, sleep=cap.step)
        except DriveError as err:
            stdout.write(f"{window['name']}: {err}\n")
            csv_path = args.runs / f"{run.id}.csv"
    finally:
        camera.remove()
    model = game.read_columns(csv_path)
    frame_t = np.array([r["sim_time_s"] for r in cap.rows])
    frame_xy = np.array([r["car"][:2] for r in cap.rows])
    offset, rms = align_offset(frame_t, frame_xy, model["t_s"], np.c_[model["x_m"], model["y_m"]])
    window_t = frame_t - offset
    px, py = densify(np.r_[plan["context_x"]], np.r_[plan["context_y"]])
    pz = ground_heights(backend, px, py, area.z_m + 3.0) + PATH_LIFT_M
    keep = ~np.isnan(pz)
    picks = compose_video(cap.rows, window_t, min(plan["end_s"], float(window_t[-1])), frames,
                          np.c_[px[keep], py[keep], pz[keep]],
                          args.viewer / "video" / f"{window['name']}.game.mp4", rig["fov_deg"], vehicle_colours)
    stdout.write(f"{window['name']}: {len(picks)} video frames, offset rms {rms:.3f} m, "
                 f"{args.viewer / 'video' / (window['name'] + '.game.mp4')}\n")
    return {"frames": len(picks), "align_rms_m": rms}


def main(argv=None, stdout=None):
    from beamng.course import areas as course_areas
    from beamng.course import place as course_place
    from beamng.course.layout import load_course
    from beamng.drive.backend import BeamngpyBackend, DriveError
    from beamng.replay import game

    stdout = stdout or sys.stdout
    args = parse_args(argv)
    rig = camera_rig()
    georef = load_georeference(args.course)
    course = load_course(args.course)
    area = course_areas.get_area(args.level, args.area)
    points = course_areas.course_points(course, course_place.start_points(course.start))
    placement = course_areas.fit(points, area, args.clearance, None)
    meta = json.loads((args.windows / "windows.json").read_text(encoding="utf-8"))
    reference = game.read_columns(args.windows / "reference.csv")
    windows = [w for w in meta["windows"] if not args.window or w["name"] in args.window]
    backend = BeamngpyBackend.open(**({"port": args.port} if args.port else {}), launch=False)
    try:
        backend.prepare(args.level, "lhr_orion", args.config)
        course_place.place(backend, course, placement, area.z_m, cones=not args.no_cones)
        colours = vehicle_colours(backend._call(backend.bng.camera.get_annotations))
        for w in windows:
            capture_window(backend, backend.bng, args, rig, georef, placement, area, reference, meta["constants"], w,
                           colours, stdout)
    except (DriveError, ValueError) as err:
        sys.stderr.write(f"python -m beamng.replay.capture: {err}\n")
        return 1
    finally:
        backend.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
