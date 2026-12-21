"""Tests of the replay viewer's game video capture (simulation/beamng/replay/capture.py)."""
import io
import json
import math
import subprocess
import types

import numpy as np
import pytest
import yaml
from PIL import Image

from beamng import paths
from beamng.generator import jbeam_doc
from beamng.replay import capture

REPLAYCAM_LUA = paths.BEAMNG / "lua" / "ge" / "extensions" / "lhr_orion" / "replaycam.lua"


def test_camera_rig_is_the_mod_s_roll_hoop_camera():
    rig = capture.camera_rig()
    row = jbeam_doc.ROLL_HOOP_CAMERA
    assert rig["nodes"] == [row["idCam:"], row["idBack:"], row["idRef:"], row["idUp:"]]
    assert rig["offset"] == row["offset"] and rig["fov_deg"] == 52.0


def test_rigid_pose_follows_the_onboard_camera_math():
    # A car facing +x: back node behind the ref node, up node above it.
    off = {"x": 0.1, "y": 0.2, "z": 0.3}
    pos, fwd, up = capture.rigid_camera_pose([10, 20, 1], [0, 0, 1], [-1, 0, 0.5], [1, 0, 0.5], [1, 0, 1.5], off)
    assert fwd == pytest.approx([1, 0, 0]) and up == pytest.approx([0, 0, 1])
    # The onboard math's "left" is dir x camUp, which points to the right, so the camera moves forward by x, to the
    # left by y and up by z.
    assert pos == pytest.approx([10.1, 20.2, 2.3])
    # A pitched car pitches the camera with it, with no smoothing.
    _, fwd, up = capture.rigid_camera_pose([0, 0, 0], [0, 0, 0], [-1, 0, 0.6], [1, 0, 0.4], [1.1, 0, 1.4], off)
    assert math.degrees(math.asin(-fwd[2])) == pytest.approx(math.degrees(math.atan2(0.2, 2.0)))
    assert np.dot(fwd, up) == pytest.approx(0.0, abs=1e-12)


def test_replaycam_lua_uses_the_same_math_and_answers_twelve_numbers():
    lua = REPLAYCAM_LUA.read_text(encoding="utf-8")
    for key in ("local dir = ref - back", "local camUp = up - ref", "local left = dir:cross(camUp)",
                "camUp = left:cross(dir)", "car + cam + dir * offset.x - left * offset.y + camUp * offset.z",
                "core_vehicle_manager.getVehicleData", "M.setup = setup", "M.pose = pose"):
        assert key in lua, key
    assert lua.count("%.") == 12
    code = capture.replaycam_setup_code(capture.camera_rig())
    assert code.startswith("extensions.load('lhr_orion/replaycam')") and '["f21c", "ufi_rl", "f13l", "spr_fl"]' in code
    # The game doubles the underscore of the folder name, as for the other lhr_orion extensions.
    assert "extensions.lhr__orion_replaycam.setup(" in code and capture.POSE_CODE.endswith("lhr__orion_replaycam.pose()")


def test_parse_pose_reads_the_twelve_numbers_and_rejects_others():
    p = capture.parse_pose("1,2,3,1,0,0,0,0,1,4,5,6")
    assert list(p["pos"]) == [1, 2, 3] and list(p["car"]) == [4, 5, 6]
    with pytest.raises(ValueError):
        capture.parse_pose("not set up")


def test_projection_puts_the_axis_at_the_centre_and_the_fov_edge_at_the_top():
    pos, fwd, up = [0, 0, 1], [1, 0, 0], [0, 0, 1]
    half = math.radians(26.0)
    pts = [[10, 0, 1], [10, 0, 1 + 10 * math.tan(half)], [10, -10 * math.tan(half) * 1280 / 720, 1], [-5, 0, 1]]
    u, v, z, ahead = capture.project(pts, pos, fwd, up, 1280, 720, 52.0)
    assert (u[0], v[0]) == pytest.approx((640, 360))
    assert v[1] == pytest.approx(0.0, abs=1e-9)
    # A point to the right (negative y in a z-up world facing +x) is at the right edge.
    assert u[2] == pytest.approx(1280.0)
    assert list(ahead) == [True, True, True, False] and z[0] == pytest.approx(10.0)


def test_visible_hides_points_off_frame_behind_and_on_the_mask():
    u, v = np.array([10.0, 10.0, -1.0, 50.0]), np.array([10.0, 10.0, 5.0, 50.0])
    ahead = np.array([True, False, True, True])
    mask = np.zeros((100, 100), bool)
    mask[50, 50] = True
    assert list(capture.visible(u, v, ahead, mask, 100, 100)) == [True, False, False, False]


def test_densify_spaces_points_and_draw_path_draws_only_visible_segments():
    x, y = capture.densify([0.0, 10.0], [0.0, 0.0], step=0.25)
    assert len(x) == 41 and np.diff(x) == pytest.approx(0.25)
    img = Image.new("RGB", (100, 100))
    capture.draw_path(img, np.array([10, 90, 90.0]), np.array([50, 50, 90.0]), np.array([True, True, False]))
    assert img.getpixel((50, 50)) == capture.PATH_COLOUR and img.getpixel((90, 70)) == (0, 0, 0)


def test_densify_skips_the_points_without_gps():
    # The replay viewer writes null where it has no GPS, and the JSON reader makes that nan.
    x, y = capture.densify([math.nan, 0.0, 10.0, math.nan], [math.nan, 0.0, 0.0, math.nan], step=0.25)
    assert len(x) == 41 and (x[0], x[-1]) == (0.0, 10.0) and np.all(y == 0.0)
    x, y = capture.densify([math.nan], [math.nan])
    assert len(x) == len(y) == 0


def test_the_path_does_not_cover_a_vehicle_between_two_visible_points(tmp_path):
    frames = tmp_path / "frames"
    frames.mkdir()
    car = (0, 0, 142)
    ann = np.zeros((90, 160, 3), np.uint8)
    # A vehicle across the path, away from its two ends, and one next to it, under the side of the 5 px stroke.
    ann[55:66, 70:91] = car
    ann[66:75, 82] = car
    rows = []
    for k in range(30):
        Image.new("RGB", (160, 90)).save(frames / f"f_{k:05d}.png")
        Image.fromarray(ann).save(frames / f"a_{k:05d}.png")
        rows.append({"frame": k, "sim_time_s": 10 + k / 100, "pos": np.array([0.0, 0, 1]),
                     "fwd": np.array([1.0, 0, 0]), "up": np.array([0.0, 0, 1]), "car": np.array([0.0, 0, 0])})
    # Two path points, 3 m and 30 m ahead: rows 76 and 48 in the middle column, both off the vehicle.
    capture.compose_video(rows, np.arange(30) / 100 - 0.05, 0.2, frames, np.array([[3.0, 0, 0], [30.0, 0, 0]]),
                          tmp_path / "w1.game.mp4", 52.0, vehicle_colours=[car], run_encoder=lambda cmd: None)
    out = Image.open(frames / "out_00000.png")
    assert out.getpixel((80, 70)) == out.getpixel((80, 50)) == capture.PATH_COLOUR
    assert out.getpixel((80, 60)) == (0, 0, 0) and out.getpixel((82, 70)) == (0, 0, 0)


def test_vehicle_mask_picks_the_class_colours():
    a = np.zeros((2, 2, 3), np.uint8)
    a[0, 0] = (0, 0, 142)
    assert capture.vehicle_mask(a, [(0, 0, 142)]).tolist() == [[True, False], [False, False]]
    assert capture.vehicle_colours({"CAR": [0, 0, 142], "ROAD": [1, 2, 3], "truck": (5, 5, 5)}) == [(0, 0, 142),
                                                                                                  (5, 5, 5)]


def test_align_offset_finds_the_clock_offset_from_the_positions():
    run_t = np.arange(-0.7, 5.0, 0.01)
    run_xy = np.c_[10.0 * run_t + 0.5 * run_t ** 2, 3.0 * np.sin(run_t)]
    frame_t = np.arange(100.0, 105.0, 0.01)
    true_offset = 100.6837
    tm = frame_t - true_offset
    frame_xy = np.c_[10.0 * tm + 0.5 * tm ** 2, 3.0 * np.sin(tm)]
    offset, rms = capture.align_offset(frame_t, frame_xy, run_t, run_xy, guess=100.5, span_s=1.0)
    assert offset == pytest.approx(true_offset, abs=5e-4) and rms < 0.01
    with pytest.raises(ValueError):
        capture.align_offset(frame_t, frame_xy, run_t, run_xy, guess=0.0, span_s=1.0)


def test_output_frames_start_at_window_time_zero_at_59_94_fps():
    window_t = np.arange(-0.503, 3.0, 0.01)
    picks = capture.output_frames(window_t, 2.0)
    assert len(picks) == int(2.0 * 60000 / 1001) + 1
    assert abs(window_t[picks[0]]) <= 0.005
    j = 100
    assert abs(window_t[picks[j]] - j * 1001 / 60000) <= 0.005
    # A frame gap of more than one step ends the video there.
    assert capture.output_frames(np.r_[window_t[:100], window_t[150:]], 2.0)[-1] < 100


def test_ffmpeg_command_encodes_59_94_fps_h264():
    cmd = capture.ffmpeg_command("f/out_%05d.png", "v/w.game.mp4")
    assert cmd[:2] == ["ffmpeg", "-y"] and cmd[cmd.index("-framerate") + 1] == "60000/1001"
    assert "libx264" in cmd and cmd[cmd.index("-pix_fmt") + 1] == "yuv420p" and cmd[-1] == "v/w.game.mp4"


def test_a_failed_encode_gives_ffmpeg_s_error_text_on_one_line(monkeypatch):
    seen = {}

    def failed(cmd, **kwargs):
        seen.update(kwargs)
        raise subprocess.CalledProcessError(1, cmd, stderr=b"[out#0/mp4] Error opening output v.mp4: Permission "
                                                           b"denied\r\nError opening output files: Permission denied\n")
    monkeypatch.setattr(capture.subprocess, "run", failed)
    with pytest.raises(RuntimeError) as info:
        capture._encode(["ffmpeg", "-y", "v.mp4"])
    assert str(info.value) == ("ffmpeg stopped with exit code 1: [out#0/mp4] Error opening output v.mp4: Permission "
                               "denied / Error opening output files: Permission denied")
    # check=True keeps a failed encode from going on to the camera CSV. PIPE keeps ffmpeg's text off the console.
    assert seen["check"] is True and seen["stderr"] == subprocess.PIPE


def test_compose_video_draws_the_path_on_the_picked_frames_and_logs_their_pose(tmp_path):
    frames = tmp_path / "frames"
    frames.mkdir()
    rows = []
    for k in range(30):
        Image.new("RGB", (160, 90)).save(frames / f"f_{k:05d}.png")
        rows.append({"frame": k, "sim_time_s": 10 + k / 100, "pos": np.array([0.0, 0, 1]),
                     "fwd": np.array([1.0, 0, 0]), "up": np.array([0.0, 0, 1]), "car": np.array([0.0, 0, 0])})
    window_t = np.arange(30) / 100 - 0.05
    path = np.c_[np.linspace(3, 30, 50), np.zeros(50), np.zeros(50)]
    calls = []
    picks = capture.compose_video(rows, window_t, 0.2, frames, path, tmp_path / "video" / "w1.game.mp4", 52.0,
                                  run_encoder=calls.append)
    assert window_t[picks[0]] == pytest.approx(0.0) and len(picks) == 12
    out = Image.open(frames / "out_00000.png")
    # The ground path from 3 m to 30 m ahead runs from row 76 up to row 48 in the middle column.
    assert out.getpixel((80, 70)) == capture.PATH_COLOUR and out.getpixel((80, 85)) == (0, 0, 0)
    assert calls[0][-1].endswith("w1.game.mp4")
    lines = (tmp_path / "video" / "w1.game.camera.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("video_frame,window_time_s,sim_time_s,cam_x") and len(lines) == 13
    assert lines[1].startswith("0,0.0000,10.0500,")


class Placement:
    x, y, yaw = -500.0, 200.0, 0.5

    def apply(self, px, py):
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return self.x + c * px - s * py, self.y + s * px + c * py


def test_window_plan_maps_the_real_path_and_needs_data_before_the_warmup(tmp_path):
    t = np.arange(-1.0, 3.0, 0.04)
    data = {"name": "w1", "start_clip_s": 100.0, "end_clip_s": 103.5, "origin": {"lat": 30.0, "lon": -97.0},
            "real": {"t": list(t), "x": list(10 * t), "y": [0.0] * len(t), "heading_deg": [0.0] * len(t)},
            "context": {"x": [-50.0, 50.0], "y": [0.0, 0.0]}}
    path = tmp_path / "w1.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    georef = {"origin_lat_deg": 30.0, "origin_lon_deg": -97.0, "x_axis_bearing_deg": 90.0}
    plan = capture.window_plan(path, georef, Placement(), 0.5)
    # Bearing 90 deg puts the course x axis east, so the placement alone turns the path.
    x, y, h = plan["start"]
    assert (x, y) == pytest.approx((-500.0 - 5 * math.cos(0.5), 200.0 - 5 * math.sin(0.5)), abs=1e-6)
    assert h == pytest.approx(0.5) and plan["end_s"] == pytest.approx(3.5)
    with pytest.raises(ValueError, match="--lead-s"):
        capture.window_plan(path, georef, Placement(), 1.5)


def test_window_plan_skips_the_real_headings_that_are_missing(tmp_path):
    # The replay viewer writes a null heading where it has no GPS yet.
    t = np.arange(-1.0, 3.0, 0.04)
    data = {"name": "w1", "start_clip_s": 100.0, "end_clip_s": 103.5, "origin": {"lat": 30.0, "lon": -97.0},
            "real": {"t": list(t), "x": list(10 * t), "y": [0.0] * len(t),
                     "heading_deg": [None] * 5 + [0.0] * (len(t) - 5)},
            "context": {"x": [-50.0, 50.0], "y": [0.0, 0.0]}}
    (tmp_path / "w1.json").write_text(json.dumps(data), encoding="utf-8")
    georef = {"origin_lat_deg": 30.0, "origin_lon_deg": -97.0, "x_axis_bearing_deg": 90.0}
    plan = capture.window_plan(tmp_path / "w1.json", georef, Placement(), 0.5)
    assert plan["start"][2] == pytest.approx(0.5) and np.isnan(plan["heading"][:5]).all()


def test_ground_heights_code_asks_the_game_for_each_point():
    code = capture.ground_heights_code([(1.0, 2.0), (3.0, 4.0)], 55.0)
    assert "jsonDecode('[[1.0, 2.0], [3.0, 4.0]]')" in code and "getSurfaceHeightBelow" in code and "55.0" in code


def test_load_georeference_reads_the_cota_block():
    g = capture.load_georeference(paths.BEAMNG / "course" / "data" / "cota_lot_e_2026_12_08.yaml")
    assert g == {"origin_lat_deg": 30.1391189, "origin_lon_deg": -97.6345131, "x_axis_bearing_deg": 179.68}


def test_compose_video_needs_a_frame_at_window_time_zero(tmp_path):
    with pytest.raises(ValueError, match="window time 0"):
        capture.compose_video([], np.arange(5) / 100 - 0.5, 1.0, tmp_path, np.zeros((2, 3)), tmp_path / "v.mp4", 52.0,
                              run_encoder=lambda cmd: None)


GEOREF = {"origin_lat_deg": 30.1391189, "origin_lon_deg": -97.6345131, "x_axis_bearing_deg": 179.68}


def test_start_placement_puts_the_real_start_pose_on_the_car():
    from beamng.replay import geo

    origin = {"lat": 30.1395, "lon": -97.6350}
    pose = {"x": 0.0, "y": 0.0, "heading": 0.7}
    for level_pose in ((12.0, -40.0, 1.9), (-300.5, 88.25, -2.8)):
        placement = capture.start_placement(GEOREF, origin, pose, level_pose)
        m = geo.LevelMap(GEOREF, placement)
        x, y = m.from_enu(np.array([pose["x"]]), np.array([pose["y"]]), origin["lat"], origin["lon"])
        assert (x[0], y[0]) == pytest.approx(level_pose[:2], abs=1e-6)
        turn = float(m.heading(pose["heading"])) - level_pose[2]
        assert math.atan2(math.sin(turn), math.cos(turn)) == pytest.approx(0.0, abs=1e-9)
        # A point 10 m ahead of the real car lands 10 m ahead of the game car.
        ax, ay = m.from_enu(np.array([10 * math.cos(0.7)]), np.array([10 * math.sin(0.7)]), origin["lat"],
                            origin["lon"])
        assert (ax[0], ay[0]) == pytest.approx((level_pose[0] + 10 * math.cos(level_pose[2]),
                                                level_pose[1] + 10 * math.sin(level_pose[2])), abs=1e-4)
    record = capture.level_map_record(GEOREF, placement)
    assert record["georeference"] == GEOREF and record["placement"]["yaw"] == pytest.approx(placement.yaw)


def test_predict_start_runs_straight_at_the_present_velocity():
    state = capture.parse_car_state("10.0,5.0,0.0,1.0,0.0,12.5")
    assert capture.predict_start(state, -0.1) == pytest.approx((10.0, 6.25, math.pi / 2))
    with pytest.raises(ValueError, match="6 numbers"):
        capture.parse_car_state("no vehicle")


class FakeStatusBackend:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.steps = 0
        self.sim_time_s = 0.0

    def advance(self, seconds):
        self.steps += 1
        self.sim_time_s += seconds

    def status(self, params):
        return self.statuses[min(self.steps, len(self.statuses)) - 1]

    def _ge(self, code):
        assert code == capture.HITS_CODE
        return str(self.steps // 50)


def cold_capturer(statuses, placed):
    params = {"id": "playback-w1", "settle_s": 1.0}
    cap = capture.ColdCapturer(FakeStatusBackend(statuses), None, "unused", params, placed.append)
    cap.frames_dir.rmdir()
    cap.frame = lambda: cap.rows.append({"step": cap.backend.steps})
    return cap


def test_a_capture_deletes_the_frames_of_an_earlier_run_of_its_window(tmp_path):
    frames = tmp_path / "w0174.62"
    frames.mkdir()
    for name in ("f_00000.png", "a_00000.png", "out_00000.png", "out_00450.png", "notes.txt"):
        (frames / name).write_bytes(b"old")
    capture.Capturer(None, None, frames)
    assert sorted(p.name for p in frames.iterdir()) == ["notes.txt"]


def test_a_capture_deletes_only_the_frame_files_it_writes(tmp_path):
    frames = tmp_path / "w0174.62"
    frames.mkdir()
    for name in ("f_reference.png", "a_.png", "out_final.png", "f_00000.jpg", "f_123456.png", "a_00001.png"):
        (frames / name).write_bytes(b"old")
    capture.Capturer(None, None, frames)
    assert sorted(p.name for p in frames.iterdir()) == ["a_.png", "f_00000.jpg", "f_reference.png", "out_final.png"]


def test_run_filmed_takes_only_a_csv_that_this_run_wrote(tmp_path, monkeypatch):
    from beamng.drive import backend as be

    runs = tmp_path / "runs"
    runs.mkdir()
    (runs / "playback-w1.csv").write_text("t_s,x_m\n0.0,1.0\n", encoding="utf-8")
    run = types.SimpleNamespace(id="playback-w1", params={"id": "playback-w1"})
    removed = []
    cap = types.SimpleNamespace(step=None, camera=types.SimpleNamespace(remove=lambda: removed.append(True)))
    args = types.SimpleNamespace(runs=runs)

    def timed_out(backend, params, out, sidecar, **kwargs):
        raise be.DriveError("playback-w1: timed out after 600 s. Last phase: maneuver.")
    monkeypatch.setattr(be, "run_maneuver", timed_out)
    with pytest.raises(be.DriveError, match="timed out"):
        capture.run_filmed(None, run, args, cap, {}, io.StringIO())
    assert removed == [True] and not (runs / "playback-w1.csv").exists()

    # A run that spins the car fails but writes its CSV. Its video still shows the rows it has.
    def spun(backend, params, out, sidecar, **kwargs):
        (out / "playback-w1.csv").write_text("t_s,x_m\n0.0,2.0\n", encoding="utf-8")
        raise be.DriveError("playback-w1 failed: spun")
    monkeypatch.setattr(be, "run_maneuver", spun)
    stdout = io.StringIO()
    assert capture.run_filmed(None, run, args, cap, {}, stdout) == runs / "playback-w1.csv"
    assert stdout.getvalue() == "playback-w1: playback-w1 failed: spun\n"


@pytest.mark.parametrize("error", [RuntimeError("the camera frame was not ready"), FileNotFoundError("ffmpeg"),
                                   subprocess.CalledProcessError(1, ["ffmpeg"])])
def test_main_turns_a_capture_failure_into_one_error_line(error, tmp_path, monkeypatch, capsys):
    from beamng.drive.backend import BeamngpyBackend

    class Game:
        closed = False

        def prepare(self, level, model, config):
            raise error

        def close(self):
            Game.closed = True

    windows = tmp_path / "windows"
    windows.mkdir()
    (windows / "windows.json").write_text(json.dumps({"windows": [{"name": "w1"}], "constants": {}}),
                                          encoding="utf-8")
    (windows / "reference.csv").write_text("t_s,speed_mps\n0.0,1.0\n", encoding="utf-8")
    monkeypatch.setattr(BeamngpyBackend, "open", staticmethod(lambda **kw: Game()))
    code = capture.main(["--viewer", str(tmp_path / "viewer"), "--windows", str(windows), "--runs",
                         str(tmp_path / "runs"), "--frames", str(tmp_path / "frames")])
    assert code == 1 and Game.closed
    assert capsys.readouterr().err == f"python -m beamng.replay.capture: {error}\n"


@pytest.mark.parametrize("names, listed, message", [(["w9"], [{"name": "w1"}], "has no window w9"),
                                                   ([], [], "has no window at all")])
def test_main_stops_when_no_window_matches(names, listed, message, tmp_path, monkeypatch, capsys):
    from beamng.drive.backend import BeamngpyBackend

    windows = tmp_path / "windows"
    windows.mkdir()
    (windows / "windows.json").write_text(json.dumps({"windows": listed, "constants": {}}), encoding="utf-8")
    (windows / "reference.csv").write_text("t_s,speed_mps\n0.0,1.0\n", encoding="utf-8")
    monkeypatch.setattr(BeamngpyBackend, "open", staticmethod(lambda **kw: pytest.fail("no game for no window")))
    argv = ["--viewer", str(tmp_path / "viewer"), "--windows", str(windows), "--runs", str(tmp_path / "runs"),
            "--frames", str(tmp_path / "frames")]
    for name in names:
        argv += ["--window", name]
    assert capture.main(argv) == 1
    assert message in capsys.readouterr().err


class Game:
    """A stand-in for an open BeamngpyBackend that gets through main up to the first window."""

    def __init__(self, prepare_error=None, close_error=None):
        self.prepare_error, self.close_error = prepare_error, close_error
        self.bng = types.SimpleNamespace(camera=types.SimpleNamespace(get_annotations=lambda: {"CAR": [0, 0, 142]}))
        self.closed = False

    def prepare(self, level, model, config):
        if self.prepare_error:
            raise self.prepare_error

    def _call(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def _ge(self, code):
        return "{}"

    def close(self):
        self.closed = True
        if self.close_error:
            raise self.close_error


def capture_argv(tmp_path, *extra):
    windows = tmp_path / "windows"
    windows.mkdir()
    meta = {"windows": [{"name": "w1", "start": 10.0, "end": 12.0}], "decel_per_psi": 0.0215, "regen": False,
            "constants": {"full_pedal_decel": 25.3}}
    (windows / "windows.json").write_text(json.dumps(meta), encoding="utf-8")
    (windows / "reference.csv").write_text("t_s,speed_mps\n0.0,1.0\n", encoding="utf-8")
    return ["--viewer", str(tmp_path / "viewer"), "--windows", str(windows), "--runs", str(tmp_path / "runs"),
            "--frames", str(tmp_path / "frames"), *extra]


def _no_georeference(tmp_path):
    data = yaml.safe_load((paths.BEAMNG / "course" / "data" / "cota_lot_e_2026_12_08.yaml").read_text(encoding="utf-8"))
    del data["lhr_georeference"]
    path = tmp_path / "plain.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return ["--course", str(path)]


@pytest.mark.parametrize("case, message", [
    ("open", "could not reach BeamNG.tech on localhost:25252: refused"),
    ("no course", "none.yaml does not exist"),
    ("no georeference", "plain.yaml has no lhr_georeference block"),
])
def test_main_reports_a_failure_before_the_game_opens_on_one_line(case, message, tmp_path, monkeypatch, capsys):
    from beamng.drive.backend import BeamngpyBackend, DriveError

    def refused(**kwargs):
        raise DriveError("could not reach BeamNG.tech on localhost:25252: refused")
    monkeypatch.setattr(BeamngpyBackend, "open", staticmethod(refused))
    extra = {"open": [], "no course": ["--course", str(tmp_path / "none.yaml")],
             "no georeference": _no_georeference(tmp_path)}[case]
    assert capture.main(capture_argv(tmp_path, *extra)) == 1
    err = capsys.readouterr().err
    assert err.startswith("python -m beamng.replay.capture: ") and err.endswith(f"{message}\n")
    assert err.count("\n") == 1


def test_main_stops_a_followed_start_with_a_too_short_warmup_before_the_game_opens(tmp_path, monkeypatch, capsys):
    from beamng.drive.backend import BeamngpyBackend

    monkeypatch.setattr(BeamngpyBackend, "open", staticmethod(lambda **kw: pytest.fail("the game opened")))
    assert capture.main(capture_argv(tmp_path, "--start", "state", "--follow", "--warmup-s", "0")) == 1
    err = capsys.readouterr().err
    assert err.startswith("python -m beamng.replay.capture: ") and "--follow needs a warm-up of 0.01 s or more" in err


def test_main_stops_when_the_course_does_not_fit_the_area(tmp_path, monkeypatch, capsys):
    from beamng.course import areas
    from beamng.drive.backend import BeamngpyBackend

    placed = []
    monkeypatch.setattr(areas, "get_area", lambda level, name: types.SimpleNamespace(z_m=0.0))
    monkeypatch.setattr(areas, "fit", lambda points, area, clearance, yaw: areas.Placement(1.0, 2.0, 0.0, 0.4, False, 7))
    monkeypatch.setattr(capture, "place_course", lambda *args, **kwargs: placed.append(args))
    monkeypatch.setattr(BeamngpyBackend, "open", staticmethod(lambda **kw: Game()))
    assert capture.main(capture_argv(tmp_path, "--start", "state", "--area", "drag_block")) == 1
    assert not placed
    err = capsys.readouterr().err
    assert "does not fit smallgrid/drag_block: 7 points are off the area" in err and err.count("\n") == 1


@pytest.mark.parametrize("prepare_error, message", [("BeamNG.tech: lost", "BeamNG.tech: lost"),
                                                    (None, "BeamNG.tech: closed")])
def test_main_keeps_the_capture_error_when_the_close_fails_too(prepare_error, message, tmp_path, monkeypatch,
                                                               capsys):
    from beamng.drive.backend import BeamngpyBackend, DriveError

    filmed = []
    game = Game(DriveError(prepare_error) if prepare_error else None, DriveError("BeamNG.tech: closed"))
    monkeypatch.setattr(BeamngpyBackend, "open", staticmethod(lambda **kw: game))
    monkeypatch.setattr(capture, "capture_cold_window", lambda *args, **kwargs: filmed.append(args[6]["name"]))
    assert capture.main(capture_argv(tmp_path)) == 1
    assert game.closed and filmed == ([] if prepare_error else ["w1"])
    assert capsys.readouterr().err == f"python -m beamng.replay.capture: {message}\n"


def test_cold_capturer_places_the_course_just_before_the_window_and_films_from_there(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    stale = {"id": "playback-w1", "state": "done", "phase": "maneuver"}
    running = {"id": "playback-w1", "state": "running", "phase": "approach"}
    settle = dict(running, phase="settle")
    placed = []
    cap = cold_capturer([stale] * 3 + [running] * 400 + [settle] * 1000, placed)
    for _ in range(600):
        cap.step(0.01)
    # The settle phase shows after step 404. Its window time is then -0.995 s, and the course goes down 90 steps later.
    assert placed == [pytest.approx(-0.095)]
    assert cap.placed_at["window_t_s"] == pytest.approx(-0.095)
    assert cap.rows[0] == {"step": 494, "hits": 9} and len(cap.rows) == 600 - 493
    assert capture.parse_hits("none") is None and capture.parse_hits("3") == 3


def test_cold_capturer_stops_if_the_window_starts_or_the_run_ends_first(tmp_path, monkeypatch):
    from beamng.drive.backend import DriveError

    monkeypatch.chdir(tmp_path)
    running = {"id": "playback-w1", "state": "running", "phase": "approach"}
    cap = cold_capturer([running, dict(running, phase="maneuver")], [])
    cap.step(0.01)
    with pytest.raises(DriveError, match="before the course was placed"):
        cap.step(0.01)
    cap = cold_capturer([running, dict(running, state="failed", message="speed target not reached")], [])
    cap.step(0.01)
    with pytest.raises(DriveError, match="speed target not reached"):
        cap.step(0.01)


def test_cones_yaml_keeps_the_course_frame_and_the_georeference(tmp_path):
    from beamng.course.layout import Cone, Course, Pose, load_course

    course = Course("c_d93", "x", [Cone("blue", 1.0, 2.0), Cone("yellow", 3.0, -2.0), Cone("orange_large", 9.0, 0.5),
                                   Cone("orange_small", 5.0, 0.0, lying=True, yaw=0.3)], Pose(-1.0, 0.5, 0.1, "front_wing"))
    path = tmp_path / "c.yaml"
    path.write_text(capture.cones_yaml(course, GEOREF), encoding="utf-8")
    assert capture.load_georeference(path) == GEOREF
    again = load_course(path)
    assert sorted((c.kind, c.x, c.y) for c in again.cones) == sorted((c.kind, c.x, c.y) for c in course.cones)
    assert (again.start.x, again.start.y, again.start.yaw) == (-1.0, 0.5, 0.1)


def test_update_record_adds_keys_to_the_run_json(tmp_path):
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"maneuver": "replay-capture"}), encoding="utf-8")
    capture.update_record(path, {"lhr_level_map": {"a": 1}})
    assert json.loads(path.read_text(encoding="utf-8")) == {"maneuver": "replay-capture", "lhr_level_map": {"a": 1}}


def label_args(**kw):
    import types

    return types.SimpleNamespace(**{"start": "cold", "follow": False, "warmup_s": 0.5, "cones": "physics",
                                    "level": "smallgrid", "config": "drive_day_1208", **kw})


def test_label_says_it_is_the_model_and_how_it_ran():
    import types

    meta = {"decel_per_psi": 0.0215, "regen": True, "constants": {"full_pedal_decel": 25.3}}
    course = types.SimpleNamespace(name="cota_video_d93")
    car = {"config": "Drive day 12/08", "motor_nm": 0.5, "hub_front_nm": 4.55, "hub_rear_nm": 4.75,
           "stop_margin": (2.0, 2.0)}
    parts = capture.setup_parts(label_args(), meta, course, car)
    assert parts[0] == "Drive day 12/08 config (drive_day_1208)" and parts[1].startswith("cold start")
    assert parts[2] == "brakes 0.0215 m/s^2 per psi over 25.3 m/s^2, regen through the brake"
    assert parts[3:] == ["motor friction 0.5 N m", "hub drag 4.55 N m front, 4.75 N m rear with the halfshaft",
                         "steer stops 2 deg past the lock", "level smallgrid", "course cota_video_d93, physics cones"]
    visual = capture.setup_parts(label_args(cones="visual"), meta, course, car)[-1]
    assert visual == "course cota_video_d93, visual-only cones (no contact, hits from the car's footprint)"
    orange = capture.setup_parts(label_args(cones="visual", orange=True), meta, course, car)[-1]
    assert orange.startswith("course cota_video_d93, orange visual-only cones")
    # An older mod: no hub drag, a 6 N m motor friction and unequal stop margins.
    old = capture.car_parts({"motor_nm": 6.0, "hub_front_nm": None, "hub_rear_nm": 0.2, "stop_margin": (0.5, 0.8)})
    assert old == ["motor friction 6 N m", "steer stops 0.5 deg past the inner lock and 0.8 deg past the outer"]
    none = {k: None for k in ("config", "motor_nm", "hub_front_nm", "hub_rear_nm", "stop_margin")}
    parts = capture.setup_parts(label_args(start="state", warmup_s=0.25), dict(meta, regen=False), course, none)
    assert parts[0] == "drive_day_1208 config (drive_day_1208)" and parts[1] == "start state, open warm-up of 0.25 s"
    assert parts[2].endswith("no regen") and parts[3] == "motor friction unknown" and parts[4] == "level smallgrid"
    info = {"setup": ["a, b", "c"], "build": ["mod from lhre 0123abcd, run 2026-12-12"], "window": "w0174.62",
            "clip_start_s": 174.62}
    lines = capture.frame_label(info, 1.234)
    assert lines[0] == "BeamNG model replay, not real. w0174.62, clip 175.85 s (window +1.23 s)"
    assert capture.frame_label(info, 0.5, 2)[0].endswith("(window +0.50 s), cones hit 2")
    assert lines[1:] == ["a, b", "c", "mod from lhre 0123abcd, run 2026-12-12"]
    assert capture.label_text(info)[0] == "BeamNG model replay, not real. w0174.62"
    assert capture.wrap_label(["aaa", "bb", "cccc"], len, 8) == ["aaa, bb", "cccc"]


def test_mod_info_reads_the_installed_drag_steer_stops_and_config_name():
    code = capture.mod_info_code("drive_day_1208")
    assert "vehicles/lhr_orion/lhr_orion.jbeam" in code and "mainMotor" in code
    assert "wheelaxleFL" in code and "wheelaxleRL" in code and "'to_fl'" in code and "longBoundRange" in code
    assert '"vehicles/lhr_orion/info_drive_day_1208.json"' in code and "Configuration" in code
    info = capture.parse_mod_info('{"motor": 0.5, "hubFront": 4.55, "hubRear": 4.75, "stopLong": 0.028, '
                                  '"stopShort": 0.035, "config": "Drive day 12/08"}')
    assert info == {"motor_nm": 0.5, "hub_front_nm": 4.55, "hub_rear_nm": 4.75, "stop_long_m": 0.028,
                    "stop_short_m": 0.035, "config": "Drive day 12/08"}
    assert set(capture.parse_mod_info("{}").values()) == {None}
    assert set(capture.parse_mod_info("not json").values()) == {None}


def test_stop_margin_comes_back_from_the_generators_own_stop_ranges():
    from beamng.generator import build

    model = build.build(with_meshes=False)
    stop = next(x for x in model.beams if x.kind == "steerstop" and x.a == "to_fl")
    inner, outer = capture.stop_margin_deg(stop.options["long_range"], stop.options["short_range"])
    assert inner == pytest.approx(build.STEER_STOP_MARGIN_DEG, abs=0.01)
    assert outer == pytest.approx(build.STEER_STOP_MARGIN_DEG, abs=0.01)
    assert capture.stop_margin_deg(None, 0.03) is None


def test_labeled_video_has_a_band_along_the_bottom_and_the_label_in_its_title(tmp_path):
    frames = tmp_path / "frames"
    frames.mkdir()
    rows = []
    for k in range(30):
        Image.new("RGB", (640, 360), (200, 200, 200)).save(frames / f"f_{k:05d}.png")
        rows.append({"frame": k, "sim_time_s": 10 + k / 100, "pos": np.array([0.0, 0, 1]),
                     "fwd": np.array([1.0, 0, 0]), "up": np.array([0.0, 0, 1]), "car": np.array([0.0, 0, 0])})
    info = {"setup": ["Drive day 12/08 config"], "build": ["mod from lhre 0123abcd, run 2026-12-12"],
            "window": "w1", "clip_start_s": 100.0}
    calls = []
    capture.compose_video(rows, np.arange(30) / 100 - 0.05, 0.2, frames, np.zeros((2, 3)),
                          tmp_path / "w1.game.tag.mp4", 52.0, run_encoder=calls.append, label=info)
    out = Image.open(frames / "out_00000.png")
    assert out.getpixel((630, 10)) == (200, 200, 200)
    assert max(out.getpixel((630, 355))) < 100
    meta = [calls[0][i + 1] for i, a in enumerate(calls[0]) if a == "-metadata"]
    assert meta == ["title=BeamNG model replay, not real. w1",
                    "comment=Drive day 12/08 config. mod from lhre 0123abcd, run 2026-12-12"]
    assert (tmp_path / "w1.game.tag.camera.csv").exists()


def test_model_start_is_the_pose_at_window_time_zero_between_rows():
    model = {"t_s": np.array([-0.0005, 0.0095, 0.0195]), "x_m": np.array([0.0, 0.1, 0.2]),
             "y_m": np.array([5.0, 5.0, 5.0]), "heading_rad": np.array([3.1, -3.1, -3.0])}
    x, y, h = capture.model_start(model)
    assert (x, y) == pytest.approx((0.005, 5.0))
    assert math.atan2(math.sin(h), math.cos(h)) == pytest.approx(math.atan2(math.sin(3.1 + 0.05 * (2 * math.pi - 6.2)),
                                                                             math.cos(3.1 + 0.05 * (2 * math.pi - 6.2))))
