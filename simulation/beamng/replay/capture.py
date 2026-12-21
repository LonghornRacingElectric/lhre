"""Game video of a replay window from the roll hoop camera, for the replay viewer.

python -m beamng.replay.capture replays a window and films it. It has two starts:

- cold (the default): the cold replay of `python -m beamng.drive replay`. The car drives straight at the window's
  speed, holds it for the settle time and then plays the recorded inputs. Just before the window start, with the game
  paused, the tool puts the drive day's course and the real path where they line up with the car's pose at the
  window start. The run's JSON keeps that map from the GPS to the level, so the replay viewer draws the model path
  through the same map.
- state: the car starts on the real path before the window, with a start state and a warm-up (see game.py), on a
  course that the tool places before the run.

It steps the game at 100 frames per second. After each step it sets a static BeamNGpy camera to the
onboard.rollhoop pose, rigid on the chassis nodes with no smoothing, and takes a frame. Then it:

- aligns the frames to window time with the run's own positions,
- picks the frame nearest to each frame of a 59.94 fps video, with frame 0 at window time 0,
- draws the real GPS path on the ground, hidden where the camera sees a vehicle,
- writes <viewer>/video/<window>.game.mp4 and a CSV of the camera pose of each video frame.

See the README, "Game video for the replay viewer".
"""
import argparse
import datetime
import json
import math
import re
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
# A cold capture puts the course down this long before the window start, in s of window time, and takes frames from
# then on. The car holds a straight line at a constant speed in the settle phase, so its pose at the window start
# comes from its pose and velocity then.
PLACE_LEAD_S = 0.1
# The label along the bottom of each video frame: font size and padding in px, and the band's opacity (0 to 255).
LABEL_FONT_PX = 15
LABEL_PAD_PX = 6
LABEL_BAND_ALPHA = 170
# The course extension's hit count. A visual-only cone counts as hit when the car's footprint touches it.
HITS_CODE = ("local e = extensions.lhr__orion_course if not e then return 'none' end "
             "return tostring(jsonDecode(e.stats(false)).hits)")
CAR_STATE_CODE = ("local v = be:getPlayerVehicle(0) if not v then return 'no vehicle' end "
                  "local p, d, u = v:getPosition(), v:getDirectionVector(), v:getVelocity() "
                  "return string.format('%.5f,%.5f,%.6f,%.6f,%.5f,%.5f', p.x, p.y, d.x, d.y, u.x, u.y)")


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
    """Points along a polyline at most step apart. It skips the points that are not finite: the replay viewer writes
    null where it has no GPS."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    known = np.isfinite(x) & np.isfinite(y)
    x, y = x[known], y[known]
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


def draw_path(image, u, v, ok, colour=PATH_COLOUR, width=PATH_WIDTH_PX, mask=None):
    """Draws the segments of the path whose two ends are visible on a PIL image. The pixels of mask (True = hidden)
    keep their colour, so a segment or the side of its stroke does not cover a vehicle between two visible ends."""
    from PIL import Image, ImageDraw

    before = image.copy() if mask is not None else None
    draw = ImageDraw.Draw(image)
    for i in range(len(u) - 1):
        if ok[i] and ok[i + 1]:
            draw.line([(float(u[i]), float(v[i])), (float(u[i + 1]), float(v[i + 1]))], fill=colour, width=width)
    if before is not None:
        image.paste(before, (0, 0), Image.fromarray(np.where(mask, 255, 0).astype(np.uint8)))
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


def ffmpeg_command(pattern, out_path, fps=OUT_FPS, metadata=None):
    tags = [a for k, v in (metadata or {}).items() for a in ("-metadata", f"{k}={v}")]
    return ["ffmpeg", "-y", "-loglevel", "error", "-framerate", f"{fps.numerator}/{fps.denominator}", "-i",
            str(pattern), "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", *tags, str(out_path)]


def label_text(info):
    """The parts of a video's label that do not change from frame to frame: what the run is and what made it.

    info: window, setup (the config, start, brakes, drag, steer stops, level and cones) and build (the mod commit and
    the run date)."""
    return [f"BeamNG model replay, not real. {info['window']}", *info["setup"], *info["build"]]


def frame_label(info, window_t, hits=None):
    """The label of one frame: the window, its clip time and window time and the cones hit so far, then the setup
    and the build."""
    clip = info["clip_start_s"] + window_t
    first = f"BeamNG model replay, not real. {info['window']}, clip {clip:.2f} s (window {window_t:+.2f} s)"
    if hits is not None:
        first += f", cones hit {hits}"
    return [first, *info["setup"], *info["build"]]


def wrap_label(parts, measure, width_px):
    """Joins label parts with commas into lines no wider than width_px, where it can. measure(text) gives the
    width of a text in px."""
    lines = []
    for part in parts:
        if lines and measure(lines[-1] + ", " + part) <= width_px:
            lines[-1] += ", " + part
        else:
            lines.append(part)
    return lines


def label_font(px=LABEL_FONT_PX):
    from PIL import ImageFont

    return ImageFont.load_default(size=px)


def draw_label(img, lines, font=None):
    """Draws the lines in white on a dark band along the bottom of the image. Returns the image."""
    from PIL import Image, ImageDraw

    font = font or label_font()
    line_h = round(font.size * 1.3)
    band_h = len(lines) * line_h + 2 * LABEL_PAD_PX
    base = img.convert("RGBA")
    band = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(band)
    d.rectangle((0, base.height - band_h, base.width, base.height), fill=(0, 0, 0, LABEL_BAND_ALPHA))
    for i, line in enumerate(lines):
        d.text((LABEL_PAD_PX, base.height - band_h + LABEL_PAD_PX + i * line_h), line, font=font,
               fill=(255, 255, 255, 255))
    return Image.alpha_composite(base, band).convert("RGB")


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
# The frame files that a capture writes: f_ (colour), a_ (annotation) and out_ (video), numbered from 00000.
FRAME_FILE = re.compile(r"(f|a|out)_\d{5,}\.png")


class Capturer:
    """Steps the game one graphics step at a time and takes a camera frame after each step. Use its step method as
    run_maneuver's sleep."""

    def __init__(self, backend, camera, frames_dir, ready_tries=500, sleep=None):
        import time

        self.backend = backend
        self.camera = camera
        self.frames_dir = Path(frames_dir)
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        # ffmpeg reads out_%05d.png up to the first gap, so frames of an earlier, longer run would join the video.
        for old in self.frames_dir.glob("*.png"):
            if FRAME_FILE.fullmatch(old.name):
                old.unlink()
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


class ColdCapturer(Capturer):
    """A Capturer for a cold run. It takes no frames while the car speeds up. When the run's status first shows the
    settle phase, it counts the steps to PLACE_LEAD_S before the window start. Then it calls place(window_t), with
    the game paused, and takes a frame after every step from then on.

    The settle phase starts inside the step that shows it, so its window time is -settle_s plus half a step, to
    within half a step (5 ms)."""

    def __init__(self, backend, camera, frames_dir, params, place, lead_s=PLACE_LEAD_S, **kwargs):
        super().__init__(backend, camera, frames_dir, **kwargs)
        self.params = params
        self.place = place
        self.settle_s = float(params.get("settle_s") or 0.0)
        self.lead_s = lead_s
        self.running = False
        self.countdown = None
        self.window_t = None
        self.placed_at = None

    def step(self, seconds):
        for _ in range(max(1, round(seconds * STEP_HZ))):
            self.backend.advance(1.0 / STEP_HZ)
            if self.placed_at is None:
                self._wait()
            if self.placed_at is not None:
                self.frame()
                self.rows[-1]["hits"] = parse_hits(self.backend._ge(HITS_CODE))

    def _wait(self):
        from beamng.drive.backend import DriveError

        if self.countdown is None:
            status = self.backend.status(self.params) or {}
            if status.get("id") != self.params["id"]:
                return
            if status.get("state") != "running":
                # A status from an earlier run of this window, or the end of this one.
                if self.running:
                    raise DriveError(f"{self.params['id']}: the run ended before the course was placed: "
                                     f"{status.get('message', '')}")
                return
            self.running = True
            if status.get("phase") == "maneuver":
                raise DriveError(f"{self.params['id']}: the window started before the course was placed")
            if status.get("phase") != "settle":
                return
            self.window_t = -self.settle_s + 0.5 / STEP_HZ
            self.countdown = max(0, round((self.settle_s - 0.5 / STEP_HZ - self.lead_s) * STEP_HZ))
        else:
            self.countdown -= 1
            self.window_t += 1.0 / STEP_HZ
        if self.countdown <= 0:
            self.place(self.window_t)
            self.placed_at = {"window_t_s": self.window_t, "sim_time_s": self.backend.sim_time_s}


def parse_hits(text):
    """HITS_CODE's answer: the cones hit so far, or None without a course."""
    return int(text) if text.strip().isdigit() else None


def parse_car_state(text):
    """CAR_STATE_CODE's answer: the ref node's x and y, the forward direction's x and y, and the velocity's x and y."""
    parts = text.split(",")
    if len(parts) != 6:
        raise ValueError(f"expected 6 numbers for the car state, got {text[:80]!r}")
    return [float(x) for x in parts]


def predict_start(state, window_t):
    """The car's level pose (x, y, yaw) at window time 0 from its state at window_t (< 0), on a straight line at a
    constant velocity, as in the settle phase."""
    x, y, dx, dy, vx, vy = state
    ahead = -float(window_t)
    return x + vx * ahead, y + vy * ahead, math.atan2(dy, dx)


def start_placement(georef, origin, pose, level_pose):
    """The course tool's placement that puts the real car at the window start on level_pose.

    origin: the viewer data's origin, {"lat", "lon"}. pose: the viewer data's start_pose, with x and y in m east and
    north of the origin and the heading in rad, counterclockwise from east. level_pose: (x, y, yaw) in the level.
    geo.LevelMap(georef, placement) then maps the real start pose onto level_pose."""
    from beamng.course.areas import Placement
    from beamng.replay import geo

    lat, lon = geo.latlon(pose["x"], pose["y"], origin["lat"], origin["lon"])
    e, n = geo.enu(lat, lon, georef["origin_lat_deg"], georef["origin_lon_deg"])
    cx, cy = (float(v) for v in geo.enu_to_course(e, n, georef["x_axis_bearing_deg"]))
    yaw = float(level_pose[2]) - (float(pose["heading"]) - geo.x_axis_heading(georef["x_axis_bearing_deg"]))
    yaw = math.atan2(math.sin(yaw), math.cos(yaw))
    c, s = math.cos(yaw), math.sin(yaw)
    return Placement(float(level_pose[0]) - (c * cx - s * cy), float(level_pose[1]) - (s * cx + c * cy), yaw,
                     math.nan, True, 0)


def level_map_record(georef, placement):
    """The map from the GPS to the level, for a run's JSON: the georeference and the placement."""
    return {"georeference": {k: float(georef[k]) for k in ("origin_lat_deg", "origin_lon_deg", "x_axis_bearing_deg")},
            "placement": {"x": round(placement.x, 6), "y": round(placement.y, 6), "yaw": round(placement.yaw, 9)}}


def cones_yaml(course, georef):
    """An fssim course YAML of the course's cones in its course frame, with the georeference, for the replay
    viewer's --course."""
    import yaml

    from beamng.course.layout import FSSIM_KEYS

    out = {"note": f"The cones of {course.name}, written by python -m beamng.replay.capture.",
           "lhr_georeference": {k: float(georef[k]) for k in ("origin_lat_deg", "origin_lon_deg",
                                                              "x_axis_bearing_deg")}}
    for key, kind in FSSIM_KEYS.items():
        pts = [[round(c.x, 3), round(c.y, 3)] for c in course.cones if c.kind == kind]
        if pts:
            out[key] = pts
    s = course.start
    out["starting_pose_front_wing"] = [round(s.x, 3), round(s.y, 3), round(s.yaw, 6)]
    return yaml.safe_dump(out, sort_keys=False)


def update_record(json_path, extra):
    """Adds keys to a run's JSON."""
    path = Path(json_path)
    record = json.loads(path.read_text(encoding="utf-8"))
    record.update(extra)
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")


def camera_csv_rows(rows, picks, window_t):
    lines = ["video_frame,window_time_s,sim_time_s,cam_x,cam_y,cam_z,fwd_x,fwd_y,fwd_z,up_x,up_y,up_z,"
             "car_x,car_y,car_z"]
    for j, k in enumerate(picks):
        r = rows[k]
        vals = [*r["pos"], *r["fwd"], *r["up"], *r["car"]]
        lines.append(f"{j},{window_t[k]:.4f},{r['sim_time_s']:.4f}," + ",".join(f"{x:.5f}" for x in vals))
    return "\n".join(lines) + "\n"


def compose_video(rows, window_t, t_end, frames_dir, path_xyz, out_mp4, fov_deg, vehicle_colours=(),
                  run_encoder=None, label=None):
    """Draws the path on the picked frames and encodes them. Returns the picked frame indices.

    label: the label info (see label_text). Each frame gets it along the bottom, and the file gets it as its title
    and comment."""
    from PIL import Image

    font = label_font() if label else None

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
        img = draw_path(img, u, v, visible(u, v, ahead, mask, img.width, img.height), mask=mask)
        if label:
            img = draw_label(img, frame_label(label, float(window_t[k]), r.get("hits")), font)
        img.save(frames_dir / f"out_{j:05d}.png")
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    metadata = None
    if label:
        text = label_text(label)
        metadata = {"title": text[0], "comment": ". ".join(text[1:])}
    cmd = ffmpeg_command(frames_dir / "out_%05d.png", out_mp4, metadata=metadata)
    (run_encoder or _encode)(cmd)
    camera_csv = out_mp4.with_name(out_mp4.name.removesuffix(".mp4") + ".camera.csv")
    camera_csv.write_text(camera_csv_rows(rows, picks, window_t), encoding="utf-8", newline="\n")
    return picks


def _encode(cmd):
    """Runs ffmpeg. A failed encode raises RuntimeError with ffmpeg's error text, so the capture reports it on its one
    error line and ffmpeg does not print it a second time."""
    flags = BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0
    try:
        subprocess.run(cmd, check=True, creationflags=flags, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as err:
        text = (err.stderr or b"").decode("utf-8", "replace")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        raise RuntimeError(f"ffmpeg stopped with exit code {err.returncode}: "
                           f"{' / '.join(lines) or 'no error text'}") from err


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


def window_plan(viewer_json, georef, placement, warmup_s, antenna=(0.0, 0.0)):
    """The window's real path, its context path and the start pose, in level coordinates.

    The real path is the GPS antenna's path. antenna: (forward, left) from the ref node, in m. ref_x and ref_y are
    the ref node's path under it, and the start pose is the ref node's, so a car put there has its antenna on the GPS.
    """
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
    heading = m.heading(geo.unwrap(np.radians(np.asarray(real["heading_deg"], float))))
    ref_x, ref_y = geo.offset_point(rx, ry, heading, -antenna[0], -antenna[1])
    t0 = -warmup_s
    start = (float(np.interp(t0, t, ref_x)), float(np.interp(t0, t, ref_y)), float(np.interp(t0, t, heading)))
    return {"name": d["name"], "t": t, "x": rx, "y": ry, "ref_x": ref_x, "ref_y": ref_y, "heading": heading,
            "context_x": cx, "context_y": cy, "start": start, "end_s": float(d["end_clip_s"] - d["start_clip_s"])}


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
    p.add_argument("--start", choices=("cold", "state"), default="cold",
                   help="cold: the cold replay, with the course put on the car's pose at the window start (default). "
                        "state: a start state and a warm-up on a course placed before the run")
    p.add_argument("--course", type=Path,
                   default=paths.BEAMNG / "course" / "data" / "cota_lot_e_2026_12_08.yaml",
                   help="a course YAML with an lhr_georeference block, such as a cone map file")
    p.add_argument("--sessions", type=lambda v: [s for s in v.split(",") if s],
                   help="cone map files only: keep the cones that these drive sessions saw, such as d93")
    p.add_argument("--cones", choices=("visual", "physics", "none"), default="visual",
                   help="visual: static cones that the car drives through, with hits from its footprint (default). "
                        "physics: light vehicles. none: the real path only")
    p.add_argument("--orange", action="store_true",
                   help="make every cone orange in its own size, as on the drive day. Each cone keeps its side")
    p.add_argument("--level", default="smallgrid")
    p.add_argument("--area", help="--start state: a named area of the level to fit the course in")
    p.add_argument("--at", nargs=2, type=float, default=(0.0, 0.0), metavar=("X", "Y"),
                   help="--start state without --area: the level position of the course origin")
    p.add_argument("--z", type=float, default=0.0, help="without --area: the ground height of the level, in m")
    p.add_argument("--clearance", type=float, default=1.0)
    p.add_argument("--config", default="drive_day_1208")
    p.add_argument("--warmup-s", type=float, default=0.5, help="--start state: the warm-up before the window")
    p.add_argument("--follow", action="store_true",
                   help="--start state: a lead-in on the real path instead of an open warm-up")
    p.add_argument("--runs", type=Path, required=True, help="folder for each run's CSV and JSON")
    p.add_argument("--frames", type=Path, required=True, help="scratch folder for the frames")
    p.add_argument("--tag", help="the video name is <window>.game.<tag>.mp4. Default: <config>_<start>_<level>")
    p.add_argument("--mod-commit", default="not given", help="the lhre commit that the installed mod came from")
    p.add_argument("--date", help="the run date for the label. Default: today")
    p.add_argument("--port", type=int)
    return p.parse_args(argv)


def mod_info_code(config):
    """Reads from the installed mod, for the label: the motor friction, the hub drag on the front and rear wheel
    shafts, the front steer stop's ranges and the config's name. The answer is JSON."""
    return ("local j = jsonReadFile('vehicles/lhr_orion/lhr_orion.jbeam') "
            "local p = j and j.lhr_orion or {} "
            "local o = {motor = p.mainMotor and p.mainMotor.friction} "
            "for _, r in ipairs(p.powertrain or {}) do "
            "if type(r) == 'table' and type(r[5]) == 'table' then "
            "if r[2] == 'wheelaxleFL' then o.hubFront = r[5].friction end "
            "if r[2] == 'wheelaxleRL' then o.hubRear = r[5].friction end end end "
            "for _, r in ipairs(p.beams or {}) do "
            "if type(r) == 'table' and r[1] == 'to_fl' and r[2] == 'lai_fl' and type(r[3]) == 'table' "
            "and r[3].longBoundRange then o.stopLong = r[3].longBoundRange o.stopShort = r[3].shortBoundRange end end "
            f"local i = jsonReadFile({json.dumps(f'vehicles/lhr_orion/info_{config}.json')}) "
            "o.config = i and i.Configuration "
            "return jsonEncode(o)")


def parse_mod_info(text):
    """mod_info_code's answer as a dict. A value that the mod does not have is None."""
    try:
        raw = json.loads(text) if text else {}
    except ValueError:
        raw = {}
    raw = raw if isinstance(raw, dict) else {}

    def num(key):
        try:
            return float(raw[key])
        except (KeyError, TypeError, ValueError):
            return None

    return {"motor_nm": num("motor"), "hub_front_nm": num("hubFront"), "hub_rear_nm": num("hubRear"),
            "stop_long_m": num("stopLong"), "stop_short_m": num("stopShort"),
            "config": raw.get("config") if isinstance(raw.get("config"), str) else None}


_STOP_GEOMETRY = {}


def stop_margin_deg(long_m, short_m):
    """The front steer stops' margin past the inner and the outer lock, in deg, from their beam ranges and the
    generator's geometry of the same commit. None if a range is missing."""
    if long_m is None or short_m is None:
        return None
    if not _STOP_GEOMETRY:
        from beamng.generator import build
        model = build.build(with_meshes=False)
        _STOP_GEOMETRY.update(nodes=model.nodes, steer=model.derived["steering"], length=build.steer_stop_length)
    nodes, steer, length = _STOP_GEOMETRY["nodes"], _STOP_GEOMETRY["steer"], _STOP_GEOMETRY["length"]
    d0 = length(nodes, "fl", 0.0)

    def solve(target, sign):
        # The stop length moves one way through the whole range (the generator's test checks it), so bisect.
        lo, hi = 0.0, 1.2
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if (length(nodes, "fl", sign * mid) - d0) * sign < target:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    # On the left front wheel a left turn (positive) is the inner lock and makes the stop beam longer.
    inner = solve(long_m, 1.0) - steer["inner_angle"]
    outer = solve(short_m, -1.0) - steer["outer_angle"]
    return math.degrees(inner), math.degrees(outer)


def car_parts(car):
    """The label parts that name the installed car's drag and steer stops. car: parse_mod_info's dict, with
    stop_margin (stop_margin_deg's answer) added."""
    parts = ["motor friction unknown" if car.get("motor_nm") is None else f"motor friction {car['motor_nm']:g} N m"]
    if car.get("hub_front_nm") is not None and car.get("hub_rear_nm") is not None:
        parts.append(f"hub drag {car['hub_front_nm']:g} N m front, {car['hub_rear_nm']:g} N m rear with the halfshaft")
    margin = car.get("stop_margin")
    if margin is not None:
        inner, outer = (round(m, 1) for m in margin)
        parts.append(f"steer stops {inner:g} deg past the lock" if inner == outer
                     else f"steer stops {inner:g} deg past the inner lock and {outer:g} deg past the outer")
    return parts


def setup_parts(args, meta, course, car):
    """The label parts that say how the model ran. car: as for car_parts."""
    if args.start == "cold":
        start = "cold start (straight run-up, then the inputs from the window start)"
    else:
        start = f"start state, {'lead-in' if args.follow else 'open warm-up'} of {args.warmup_s:g} s"
    brakes = (f"brakes {meta['decel_per_psi']:g} m/s^2 per psi over {meta['constants']['full_pedal_decel']:g} m/s^2"
              f"{', regen through the brake' if meta.get('regen') else ', no regen'}")
    cones = {"visual": "visual-only cones (no contact, hits from the car's footprint)", "physics": "physics cones",
             "none": "no cones"}[args.cones]
    if getattr(args, "orange", False) and args.cones != "none":
        cones = "orange " + cones
    # A course name ends in its sessions when --sessions picks them.
    return [f"{car.get('config') or args.config} config ({args.config})", start, brakes, *car_parts(car),
            f"level {args.level}", f"course {course.name}, {cones}"]


def make_camera(backend, bng, rig, name, annotations):
    """The static BeamNGpy camera, at the roll hoop camera's present pose."""
    from beamng.drive.backend import DriveError

    setup = backend._ge(replaycam_setup_code(rig))
    if not setup.startswith("ok"):
        raise DriveError(f"replaycam setup: {setup}")
    from beamngpy.sensors import Camera

    pose = parse_pose(backend._ge(POSE_CODE))
    return Camera(f"lhr_replaycam_{name}", bng, None, requested_update_time=-1.0,
                  pos=tuple(pose["pos"]), dir=tuple(pose["fwd"]), up=tuple(pose["up"]),
                  resolution=(WIDTH, HEIGHT), field_of_view_y=rig["fov_deg"], near_far_planes=(0.05, 1000.0),
                  is_render_annotations=annotations, is_render_depth=False, is_static=True, is_dir_world_space=True)


def run_filmed(backend, run, args, cap, sidecar, stdout):
    """Runs the window with the capturer as the runner's sleep. Returns the run's CSV path. A run that fails but
    writes its CSV, such as one that spins the car, still returns it. A run that fails without one raises."""
    from beamng.drive.backend import DriveError, run_maneuver

    csv_path = args.runs / f"{run.id}.csv"
    # A run that fails before it writes its CSV must not get an earlier run's CSV.
    csv_path.unlink(missing_ok=True)
    try:
        try:
            return run_maneuver(backend, run.params, args.runs, sidecar, poll_s=1.0 / STEP_HZ, sleep=cap.step)
        except DriveError as err:
            if not csv_path.exists():
                raise
            stdout.write(f"{run.id}: {err}\n")
            return csv_path
    finally:
        cap.camera.remove()


def film(backend, args, rig, plan, cap, csv_path, probe_z, vehicle_colours, name, stdout, label=None):
    """Aligns the frames to the run, draws the real path and writes the video. Returns the frame count, the
    alignment and the window time of each frame."""
    from beamng.replay import game

    model = game.read_columns(csv_path)
    frame_t = np.array([r["sim_time_s"] for r in cap.rows])
    frame_xy = np.array([r["car"][:2] for r in cap.rows])
    offset, rms = align_offset(frame_t, frame_xy, model["t_s"], np.c_[model["x_m"], model["y_m"]])
    window_t = frame_t - offset
    px, py = densify(np.r_[plan["context_x"]], np.r_[plan["context_y"]])
    pz = ground_heights(backend, px, py, probe_z) + PATH_LIFT_M
    keep = ~np.isnan(pz)
    out = args.viewer / "video" / f"{name}.game.{args.tag}.mp4"
    picks = compose_video(cap.rows, window_t, min(plan["end_s"], float(window_t[-1])), args.frames / name,
                          np.c_[px[keep], py[keep], pz[keep]], out, rig["fov_deg"], vehicle_colours, label=label)
    stdout.write(f"{name}: {len(picks)} video frames, offset rms {rms:.3f} m, {out}\n")
    return {"frames": len(picks), "align_rms_m": rms, "offset_s": offset, "model": model, "video": out.name}


def capture_window(backend, bng, args, rig, georef, placement, z, reference, constants, window, vehicle_colours,
                   stdout, label=None):
    """--start state: the car starts on the real path warmup_s before the window, on the placed course."""
    from beamng.course import place as course_place
    from beamng.drive.backend import DriveError
    from beamng.replay import game

    plan = window_plan(args.viewer / "data" / f"{window['name']}.json", georef, placement, args.warmup_s,
                       gps_antenna(args))
    x, y, yaw = plan["start"]
    answer = backend._ge(course_place.teleport_code(x, y, yaw, z + 3.0))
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
            plan["t"][k], plan["ref_x"][k], plan["ref_y"][k], plan["heading"][k],
            np.interp(window["start"] + plan["t"][k], reference["t_s"], reference["speed_mps"])))
    camera = make_camera(backend, bng, rig, window["name"], bool(vehicle_colours))
    cap = Capturer(backend, camera, args.frames / window["name"])
    sidecar = {"maneuver": "replay-capture", "level": args.level, "model": "lhr_orion", "config": args.config,
               "source": dict(run.source, start="state", warmup_s=args.warmup_s, follow=args.follow)}
    csv_path = run_filmed(backend, run, args, cap, sidecar, stdout)
    result = film(backend, args, rig, plan, cap, csv_path, z + 3.0, vehicle_colours, window["name"], stdout,
                  window_label(label, window))
    update_record(args.runs / f"{run.id}.json", {"lhr_level_map": level_map_record(georef, placement),
                                                 "capture": {"start": "state", "video": result["video"],
                                                             "label": label_text(window_label(label, window))}})
    return {"frames": result["frames"], "align_rms_m": result["align_rms_m"]}


def place_course(backend, course, placement, z, mode, teleport=False):
    """Clears the last course and places this one, with the cones of mode. Without teleport the car stays where it
    is, so a paused run can get its course on the way."""
    from beamng.course import place as course_place

    return course_place.place(backend, course, placement, z, cones=mode != "none", visual=mode == "visual",
                              teleport=teleport)


def model_start(model):
    """The run's level pose at window time 0: x, y and yaw, between the rows on each side of it. The first row of the
    window comes up to one log step after time 0."""
    t = np.asarray(model["t_s"], float)
    h = np.unwrap(np.asarray(model["heading_rad"], float))
    return tuple(float(np.interp(0.0, t, c)) for c in (model["x_m"], model["y_m"], h))


def gps_antenna(args):
    """The GPS antenna (forward, left) from the ref node, in m, from the prepare folder."""
    from beamng.replay import game

    return game.gps_antenna(json.loads((args.windows / "windows.json").read_text(encoding="utf-8")))


def antenna_pose(pose, antenna):
    """The level pose (x, y, yaw) of the GPS antenna on a car whose ref node has the level pose `pose`."""
    from beamng.replay import geo

    x, y = geo.offset_point(pose[0], pose[1], pose[2], *antenna)
    return float(x), float(y), float(pose[2])


def capture_cold_window(backend, bng, args, rig, georef, course, window, vehicle_colours, stdout, label=None):
    """--start cold: the cold replay. The course and the real path go down on the car's pose at the window start,
    with the GPS position at the car's antenna."""
    from beamng.course import place as course_place
    from beamng.drive import maneuvers
    from beamng.drive.backend import DriveError

    data_path = args.viewer / "data" / f"{window['name']}.json"
    viewer = json.loads(data_path.read_text(encoding="utf-8"))
    log = (args.windows / f"{window['name']}.log.csv").read_text(encoding="utf-8")
    inputs, speed = maneuvers.playback_inputs(log, window["start"], window["end"])
    run = maneuvers.playback(window["name"], window["start"], window["end"], speed)
    backend.prepare(args.level, "lhr_orion", args.config)
    backend._ge(course_place.clear_code())
    backend.upload(run.params["playback"]["csv"], inputs)
    placed = {}
    antenna = gps_antenna(args)

    def place(window_t):
        car = parse_car_state(backend._ge(CAR_STATE_CODE))
        start = predict_start(car, window_t)
        placement = start_placement(georef, viewer["origin"], viewer["start_pose"], antenna_pose(start, antenna))
        placed.update(placement=placement, start=start, car=car,
                      cones=place_course(backend, course, placement, args.z, args.cones))

    camera = make_camera(backend, bng, rig, window["name"], bool(vehicle_colours))
    cap = ColdCapturer(backend, camera, args.frames / window["name"], run.params, place)
    sidecar = {"maneuver": "replay-capture", "level": args.level, "model": "lhr_orion", "config": args.config,
               "source": dict(run.source, start="cold")}
    csv_path = run_filmed(backend, run, args, cap, sidecar, stdout)
    if "placement" not in placed:
        raise DriveError(f"{window['name']}: the run ended before the course was placed")
    plan = window_plan(data_path, georef, placed["placement"], 0.0, antenna)
    result = film(backend, args, rig, plan, cap, csv_path, args.z + 3.0, vehicle_colours, window["name"], stdout,
                  window_label(label, window))
    # The exact window time of the placement, from the frame alignment, and how far the predicted start was off.
    exact_t = cap.placed_at["sim_time_s"] - result["offset_s"]
    hits = parse_hits(backend._ge(HITS_CODE))
    x0, y0, h0 = model_start(result["model"])
    px, py, ph = placed["start"]
    err_m = math.hypot(x0 - px, y0 - py)
    err_deg = math.degrees(math.atan2(math.sin(h0 - ph), math.cos(h0 - ph)))
    update_record(args.runs / f"{run.id}.json", {
        "lhr_level_map": level_map_record(georef, placed["placement"]),
        "capture": {"start": "cold", "course": str(args.course), "course_name": course.name,
                    "sessions": args.sessions, "cones": args.cones, "cones_placed": placed["cones"]["cones"],
                    "cones_missed": placed["cones"]["missed"], "cones_hit": hits, "placed_window_t_s": round(cap.placed_at["window_t_s"], 4),
                    "placed_window_t_exact_s": round(exact_t, 4), "predicted_start": [round(v, 4) for v in placed["start"]],
                    "start_error_m": round(err_m, 4), "start_heading_error_deg": round(err_deg, 3),
                    "align_rms_m": round(result["align_rms_m"], 4), "video_frames": result["frames"],
                    "video": result["video"], "label": label_text(window_label(label, window))}})
    stdout.write(f"{window['name']}: start {err_m:.3f} m and {err_deg:.2f} deg from the placed course, "
                 f"{hits} cones hit\n")
    return {"frames": result["frames"], "align_rms_m": result["align_rms_m"], "start_error_m": err_m,
            "cones_hit": hits}


def state_placement(args, course):
    """--start state: the course's placement and ground height, fitted in --area or at --at. Raises ValueError for a
    course that does not fit the area, as `python -m beamng.course` does without --force."""
    from beamng.course import areas as course_areas
    from beamng.course import place as course_place

    if not args.area:
        return course_areas.Placement(*args.at, 0.0, math.nan, True, 0), args.z
    area = course_areas.get_area(args.level, args.area)
    points = course_areas.course_points(course, course_place.start_points(course.start))
    placement = course_areas.fit(points, area, args.clearance, None)
    if not placement.fits:
        raise ValueError(f"{course.name} does not fit {args.level}/{args.area}: {placement.cones_outside} points are "
                         f"off the area or closer than {args.clearance:g} m to its edge or a keep-out. Try another "
                         "area.")
    return placement, area.z_m


def window_label(label, window):
    """The label info of one window: the run's label parts plus the window's name and clip start."""
    return dict(label, window=window["name"], clip_start_s=float(window["start"])) if label else None


def main(argv=None, stdout=None):
    from beamng.course.layout import all_orange, load_course
    from beamng.drive.backend import BeamngpyBackend, DriveError
    from beamng.replay import game

    stdout = stdout or sys.stdout
    args = parse_args(argv)
    backend, error = None, None
    try:
        rig = camera_rig()
        course = load_course(args.course, args.sessions)
        georef = load_georeference(args.course)
        if args.orange:
            course = all_orange(course)
        meta, windows = game.read_windows(args.windows, args.window)
        reference = game.read_columns(args.windows / "reference.csv")
        if args.start == "state":
            game.check_warmup(args.warmup_s, args.follow)
            placement, z = state_placement(args, course)
        args.runs.mkdir(parents=True, exist_ok=True)
        # The viewer draws the same cones with --course.
        (args.runs / f"{course.name}.cones.yaml").write_text(cones_yaml(course, georef), encoding="utf-8",
                                                             newline="\n")
        args.tag = args.tag or f"{args.config}_{args.start}_{args.level}"
        date = args.date or datetime.date.today().isoformat()
        backend = BeamngpyBackend.open(**({"port": args.port} if args.port else {}), launch=False)
        backend.prepare(args.level, "lhr_orion", args.config)
        colours = vehicle_colours(backend._call(backend.bng.camera.get_annotations))
        car = parse_mod_info(backend._ge(mod_info_code(args.config)))
        car["stop_margin"] = stop_margin_deg(car["stop_long_m"], car["stop_short_m"])
        label = {"setup": wrap_label(setup_parts(args, meta, course, car),
                                     label_font().getlength, WIDTH - 2 * LABEL_PAD_PX),
                 "build": [f"mod from lhre {args.mod_commit}, run {date}"]}
        if args.start == "cold":
            for w in windows:
                capture_cold_window(backend, backend.bng, args, rig, georef, course, w, colours, stdout, label)
        else:
            place_course(backend, course, placement, z, args.cones, teleport=True)
            for w in windows:
                capture_window(backend, backend.bng, args, rig, georef, placement, z, reference, meta["constants"],
                               w, colours, stdout, label)
    except (DriveError, ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as err:
        error = err
    finally:
        if backend is not None:
            error = game.close_backend(backend, error)
    if error is not None:
        sys.stderr.write(f"python -m beamng.replay.capture: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
