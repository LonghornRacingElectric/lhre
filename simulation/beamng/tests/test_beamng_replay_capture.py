"""Tests of the replay viewer's game video capture (simulation/beamng/replay/capture.py)."""
import json
import math

import numpy as np
import pytest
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
