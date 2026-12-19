import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from beamng.cams import cli, encode, flicker, geometry, render, search, shots, sunprobe, supersample
from beamng.cams.geometry import Z, unit
from beamng.cams.modes import MODES, Overhead, Trackside, cam_params, near_plane
from beamng.cams.rig import POSE, REF_NODE, Log, State, poll_settled
from beamng.drive.mcp import lua_string
from beamng.humandriver import take

LOT = {"angle_rad": 0.0, "u0_m": 0.0, "v0_m": 0.0}
SQUARE = [(-20.0, -30.0), (120.0, -30.0), (120.0, 30.0), (-20.0, 30.0)]
COLUMNS = ("t_s", "x_m", "y_m", "heading_rad", "speed_mps", "ay_mps2", "yaw_rate_radps", "beta_deg")


def write_take(path, t, x, y, heading, speed, ay=None, r=None, beta=None):
    n = len(t)
    cols = [t, x, y, heading, speed, np.zeros(n) if ay is None else ay, np.zeros(n) if r is None else r,
            np.zeros(n) if beta is None else beta]
    rows = [",".join(COLUMNS)] + [",".join(f"{c[i]:.6f}" for c in cols) for i in range(n)]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    return path


def straight_take(path, speed=10.0, end_s=10.0):
    t = np.arange(0.0, end_s + 1e-9, 0.01)
    return write_take(path, t, speed * t, np.zeros(len(t)), np.zeros(len(t)), np.full(len(t), speed))


def pose(p, f=(1.0, 0.0, 0.0), u=(0.0, 0.0, 1.0), v=(0.0, 0.0, 0.0)):
    return [*p, *f, *u, *v]


# Geometry


def test_fov_y_from_x_gives_the_16_9_vertical_angle_and_round_trips():
    assert geometry.fov_y_from_x(90.0, 1920, 1080) == pytest.approx(math.degrees(2 * math.atan(9 / 16)))
    assert geometry.fov_y_from_x(90.0, 1920, 1080) == pytest.approx(58.7155, abs=1e-4)
    for fx in (22.0, 60.0, 118.0):
        assert geometry.fov_x_from_y(geometry.fov_y_from_x(fx, 1920, 1080), 1920, 1080) == pytest.approx(fx)
    assert geometry.fov_y_from_x(60.0, 1080, 1080) == pytest.approx(60.0)


def test_dir_from_points_along_yaw_and_pitch():
    assert geometry.dir_from(0.0, 0.0) == pytest.approx([1.0, 0.0, 0.0])
    assert geometry.dir_from(math.pi / 2, 0.0) == pytest.approx([0.0, 1.0, 0.0], abs=1e-12)
    assert geometry.dir_from(0.0, math.pi / 2) == pytest.approx([0.0, 0.0, 1.0], abs=1e-12)
    assert np.linalg.norm(geometry.dir_from(1.1, -0.3)) == pytest.approx(1.0)


def test_rolled_up_turns_clockwise_as_the_camera_sees_it():
    d = unit([1.0, 0.2, -0.1])
    right, _ = geometry.camera_axes(d)
    for roll in (-0.4, 0.0, 0.3):
        up = geometry.rolled_up(d, roll)
        assert np.linalg.norm(up) == pytest.approx(1.0)
        assert up @ d == pytest.approx(0.0, abs=1e-12)
        assert up @ right == pytest.approx(math.sin(roll))
    assert geometry.rolled_up(d, 0.0)[2] > 0.9
    # The camera looks along +x, so its right is -y: a positive roll tips the up vector toward -y.
    assert geometry.rolled_up(np.array([1.0, 0.0, 0.0]), 0.2)[1] < 0


def test_smooth_damp_converges_with_no_overshoot():
    x, v = 0.0, 0.0
    xs = []
    for _ in range(200):
        x, v = geometry.smooth_damp(x, 1.0, v, 5.0, 0.04)
        xs.append(x)
    assert all(b >= a for a, b in zip(xs, xs[1:], strict=False))
    assert max(xs) <= 1.0
    assert xs[-1] == pytest.approx(1.0, abs=1e-6)
    arr, vel = geometry.smooth_damp(np.zeros(3), np.array([1.0, -2.0, 0.0]), np.zeros(3), 5.0, 0.04)
    assert arr.shape == (3,) and vel.shape == (3,)


def test_lowpass_with_no_time_constant_jumps_to_the_target():
    assert geometry.lowpass(0.0, 2.0, 0.0, 0.04) == 2.0
    assert 0.0 < geometry.lowpass(0.0, 2.0, 0.3, 0.04) < 2.0


def test_shake_is_the_same_for_a_seed_and_stays_inside_its_amplitude():
    ts = np.linspace(0.0, 20.0, 2001)
    a = [geometry.shake(t, 21, 0.08) for t in ts]
    assert a == [geometry.shake(t, 21, 0.08) for t in ts]
    assert a != [geometry.shake(t, 22, 0.08) for t in ts]
    assert max(abs(x) for x in a) <= 0.08
    assert max(abs(x) for x in a) > 0.02


def test_pinhole_gives_zero_on_the_axis_and_the_tangent_at_the_frame_edge():
    pos, d = np.array([1.0, 2.0, 3.0]), unit([1.0, 1.0, 0.0])
    right, up = geometry.camera_axes(d)
    half = math.radians(30.0)
    on_axis, edge, top, behind = geometry.pinhole(pos, d, [pos + 10 * d, pos + 10 * d + 10 * math.tan(half) * right,
                                                           pos + 5 * d + 5 * math.tan(half) * up, pos - d])
    assert on_axis == pytest.approx((10.0, 0.0, 0.0), abs=1e-12)
    assert edge[1] == pytest.approx(math.tan(half)) and edge[2] == pytest.approx(0.0, abs=1e-12)
    assert top[2] == pytest.approx(math.tan(half))
    assert behind[0] < 0 and math.isnan(behind[1])


def test_image_shift_and_the_focal_length_give_back_the_fov():
    rng = np.random.default_rng(3)
    a = rng.uniform(0, 255, (64, 128))
    assert geometry.image_shift_x(a, np.roll(a, 9, axis=1)) == -9
    assert geometry.image_shift_x(a, np.roll(a, -5, axis=1)) == 5
    W, H, fov_x = 1920, 1080, 60.0
    f_px = W / 2 / math.tan(math.radians(fov_x / 2))
    shift = round(f_px * math.tan(math.radians(4.0)))
    fx, fy = geometry.fov_from_shift(-shift, 4.0, W, H)
    assert fx == pytest.approx(fov_x, abs=0.2)
    assert fy == pytest.approx(geometry.fov_y_from_x(fov_x, W, H), abs=0.2)
    assert geometry.fov_from_shift(0, 4.0, W, H) == (None, None)


# Take log, pose and mounts


def test_the_log_reads_the_take_csv_and_interpolates(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    assert log.xy(2.505) == pytest.approx([25.05, 0.0])
    assert log.at("vx", 3.0) == pytest.approx(10.0)
    assert log.at("ax", 3.0) == pytest.approx(0.0)


def test_mount_uses_the_jbeam_frame_left_back_up_from_the_ref_node():
    st = State(0.0, pose((10.0, 20.0, 52.0)), None)
    assert st.l == pytest.approx([0.0, 1.0, 0.0])
    assert st.mount(REF_NODE) == pytest.approx([10.0, 20.0, 52.0])
    assert st.mount(REF_NODE + [1.0, 0.0, 0.0]) == pytest.approx([10.0, 21.0, 52.0])
    assert st.mount(REF_NODE + [0.0, 1.0, 0.0]) == pytest.approx([9.0, 20.0, 52.0])
    assert st.mount(REF_NODE + [0.0, 0.0, 1.0]) == pytest.approx([10.0, 20.0, 53.0])
    assert st.mount_dir([0.0, -1.0, 0.0]) == pytest.approx([1.0, 0.0, 0.0])
    turned = State(0.0, pose((0.0, 0.0, 0.0), f=(0.0, 1.0, 0.0)), None)
    assert turned.mount(REF_NODE + [1.0, 0.0, 0.0]) == pytest.approx([-1.0, 0.0, 0.0])
    assert turned.yaw() == pytest.approx(math.pi / 2)


def test_roll_is_positive_with_the_right_side_down():
    tilt = 0.1
    st = State(0.0, pose((0.0, 0.0, 0.0), u=(0.0, -math.sin(tilt), math.cos(tilt))), None)
    assert st.roll_cw() == pytest.approx(tilt)


class PollGame:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0

    def _ge(self, code):
        assert code == POSE
        self.calls += 1
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def test_poll_settled_waits_until_two_polls_agree():
    a, b = "1,2,3,1,0,0,0,0,1,0,0,0", "1.1,2,3,1,0,0,0,0,1,0,0,0"
    stats, waits = {}, []
    q = poll_settled(PollGame([a, b, b]), stats, sleep=waits.append)
    assert q[0] == pytest.approx(1.1)
    assert stats == {"changed": 1, "polls": 1}
    assert waits == [0.02] * 3


# Cameras


def test_every_mode_gives_a_unit_direction_and_a_unit_up_off_it(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    st = State(3.0, pose((30.0, 0.0, 52.15), v=(10.0, 0.0, 0.0)), log)
    extra = {"trackside": {"tripod": np.array([30.0, 15.0, 53.0])}, "passby": {"tripod": np.array([32.0, 3.0, 52.3])},
             "overhead": {"up_world": np.array([0.0, 1.0, 0.0])}, "orbit": {"phase0": 1.0}}
    for name, cls in MODES.items():
        pos, d, up = cls(**extra.get(name, {})).update(st, 0.04)
        assert np.linalg.norm(d) == pytest.approx(1.0), name
        assert np.linalg.norm(up) == pytest.approx(1.0), name
        assert abs(np.asarray(up) @ d) < 0.9, name
        assert np.isfinite(pos).all(), name
    assert near_plane("gopro") == 0.03 and near_plane("chase") == 0.1


def test_the_trackside_lock_off_aims_at_its_point_and_never_pans(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    tripod, aim = np.array([50.0, 12.0, 53.0]), np.array([50.0, 0.0, 52.5])
    cam = Trackside(tripod=tripod, aim_fixed=aim)
    dirs = []
    for t in (2.0, 4.0, 5.0, 6.0):
        st = State(t, pose((10.0 * t, 0.0, 52.15), v=(10.0, 0.0, 0.0)), log)
        pos, d, _ = cam.update(st, 0.04)
        assert pos is tripod
        dirs.append(d)
    for d in dirs:
        assert d == pytest.approx(unit(aim - tripod), abs=1e-12)


def test_a_panning_trackside_lags_behind_the_car(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    cam = Trackside(tripod=np.array([50.0, 15.0, 53.0]))
    for t in np.arange(3.0, 5.0, 0.04):
        _, d, _ = cam.update(State(t, pose((10.0 * t, 0.0, 52.15), v=(10.0, 0.0, 0.0)), log), 0.04)
    # The lens crosses the car's line about 2 v / omega behind the point that it follows.
    x = cam.tripod[0] - cam.tripod[1] / d[1] * d[0]
    assert (10.0 * 4.96 + 2.5) - x == pytest.approx(2 * 10.0 / cam.omega, abs=0.5)


def test_cam_params_lists_the_fields_as_plain_numbers():
    p = cam_params(Overhead(up_world=np.array([0.0, 1.0, 0.0]), height=32.0))
    assert p["height"] == 32.0 and p["up_world"] == [0.0, 1.0, 0.0] and p["fov_x"] == 60.0
    json.dumps(p)


# Tripod search


def test_point_in_poly_on_a_square():
    assert search.point_in_poly((0.0, 0.0), SQUARE)
    assert not search.point_in_poly((130.0, 0.0), SQUARE)
    assert not search.point_in_poly((0.0, 31.0), SQUARE)


def test_find_tripod_keeps_the_car_in_frame_inside_the_lot_and_off_the_path(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    spec = {"anchor_t": 5.0, "r": [10, 20], "bearing": [30, 150], "h": 1.0, "fill": 0.3, "d_pref": 15}
    W, H, zg = 1920, 1080, 52.0
    found = search.find_tripod(log, 4.0, 6.0, spec, W, H, zg, outline=SQUARE, cones=[(200.0, 200.0)], lot=LOT)
    assert found is not None
    c = np.array(found["tripod"])
    assert search.point_in_poly(c[:2], SQUARE)
    assert abs(c[1]) >= 2.5 and c[2] == pytest.approx(zg + 1.0)
    tx = math.tan(math.radians(found["fov_x"]) / 2) * search.FRAME_FILL
    ty = math.tan(math.radians(geometry.fov_y_from_x(found["fov_x"], W, H)) / 2) * search.FRAME_FILL
    tall = np.arange(2.5, 6.0 + 1e-9, 0.04)
    aim = search.operator_aim(log, tall, zg + 0.35)
    for k, t in enumerate(tall):
        if t < 4.0 - 1e-9:
            continue
        car = np.r_[log.xy(t), zg + 0.35]
        fwd = np.array([1.0, 0.0, 0.0])
        for z, x, y in geometry.pinhole(c, unit(aim[k] - c), (car + 1.5 * fwd, car - 1.4 * fwd, car + Z * 0.75)):
            assert z >= 0.5 and abs(x) <= tx and abs(y) <= ty


def test_find_tripod_skips_spots_outside_the_lot_and_near_a_cone(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    spec = {"anchor_t": 5.0, "r": [10, 20], "bearing": [30, 150], "h": 1.0, "fill": 0.3, "d_pref": 15}
    narrow = [(-20.0, -30.0), (120.0, -30.0), (120.0, 5.0), (-20.0, 5.0)]
    assert search.find_tripod(log, 4.0, 6.0, spec, 1920, 1080, 52.0, outline=narrow, cones=[], lot=LOT) is None
    found = search.find_tripod(log, 4.0, 6.0, spec, 1920, 1080, 52.0, outline=SQUARE, cones=[], lot=LOT)
    near = search.find_tripod(log, 4.0, 6.0, spec, 1920, 1080, 52.0, outline=SQUARE, cones=[found["tripod"][:2]],
                              lot=LOT)
    assert near is None or near["tripod"] != found["tripod"]


def test_find_passby_sits_off_the_line_where_the_car_is_fastest(tmp_path):
    t = np.arange(0.0, 10.0 + 1e-9, 0.01)
    speed = 5.0 + 10.0 * np.exp(-((t - 5.0) ** 2))
    x = np.cumsum(speed) * 0.01
    log = Log(write_take(tmp_path / "take.csv", t, x, np.zeros(len(t)), np.zeros(len(t)), speed))
    found = search.find_passby(log, 0.0, 10.0, {}, 52.0, outline=[(-50, -30), (300, -30), (300, 30), (-50, 30)],
                               cones=[(float(log.xy(5.0)[0]), 1.0)], lot=LOT)
    assert found["pass_t"] == pytest.approx(5.0, abs=0.05)
    assert 2.0 <= abs(found["tripod"][1]) <= 4.0
    assert found["tripod"][2] == pytest.approx(52.3)
    assert found["foreground_cone"]


def test_auto_tripod_stands_outside_the_biggest_slide(tmp_path):
    t = np.arange(0.0, 10.0 + 1e-9, 0.01)
    beta = 20.0 * np.exp(-((t - 6.0) ** 2) * 4)
    log = Log(write_take(tmp_path / "take.csv", t, 10 * t, np.zeros(len(t)), np.zeros(len(t)), np.full(len(t), 10.0),
                         r=np.full(len(t), 0.5), beta=beta))
    xy, tc = search.auto_tripod(log, 0.0, 10.0)
    assert tc == pytest.approx(6.0)
    assert xy[1] < 0 and np.hypot(*(xy - log.xy(tc))) == pytest.approx(24.0)


# Render views and scene


def test_cloud_codes_cast_the_seed_and_the_factor_to_int():
    code = render.cloud_code(14.7)
    assert "regenerateWeatherMap(14)" in code and "setCloudWeatherOffsetKm(0, 0, 0)" in code
    code = render.cloud_render_code(1.0)
    assert "vrtDownsampleFactor = 1 " in code and "shadowLutUpdateGroupSize = 1" in code


def test_sun_and_gfx_codes():
    code = render.sun_code(300.0, 8.0)
    assert "setField('elevation', 0, '8.0')" in code and "setField('azimuth', 0, '300.0')" in code
    code = render.gfx_code("GraphicShadowsQuality=Ultra,GraphicLightingQuality=High")
    ultra, high = lua_string("Ultra"), lua_string("High")
    assert code.startswith(f"settings.setState({{GraphicShadowsQuality = {ultra}, GraphicLightingQuality = {high}}})")


def test_the_view_request_has_the_vertical_fov_post_effects_and_the_view_name():
    code = render.view_request([1, 2, 3], [1, 0, 0], [0, 0, 1], 1920, 1080, 58.71551, 0.03, "V01_F_00001.png",
                               "lhr_cams_V01")
    assert "fov = 58.7155," in code
    assert "filename = '/screenshots/lhr_cams/v01_f_00001.png'" in code
    assert "usePostEffects = true" in code and "copyMainViewExposure = true" in code
    assert "renderViewName = 'lhr_cams_V01'" in code
    assert "quatFromDir(vec3(1.000000, 0.000000, 0.000000), vec3(0.000000, 0.000000, 1.000000))" in code
    assert "resolution = vec3(1920, 1080, 0)" in code and "nearPlane = 0.03" in code
    assert "copyMainViewExposure = false" in render.view_request([0, 0, 0], [1, 0, 0], [0, 0, 1], 64, 36, 40.0, 0.1,
                                                                 "a.png", "v", copy_exposure=False)


class ViewGame:
    def __init__(self, userfolder):
        self.disk = Path(userfolder) / "current" / "screenshots" / "lhr_cams"
        self.code, self.done = [], "nil"

    def _ge(self, code):
        self.code.append(code)
        if "takeScreenshot" in code:
            name = re.search(r"filename = '/screenshots/lhr_cams/([^']+)'", code).group(1)
            w, h = (int(v) for v in re.search(r"resolution = vec3\((\d+), (\d+), 0\)", code).groups())
            Image.new("RGBA", (w, h), (200, 100, 50, 255)).save(self.disk / name)
            self.done = "true"
            return "queued"
        if "tostring(lhr_rv_done)" in code:
            return self.done
        return "ok"


def test_view_capture_turns_the_game_png_into_a_jpg(tmp_path):
    game = ViewGame(tmp_path / "user")
    cap = render.ViewCapture(game, tmp_path / "user", "V01", 64, 36, 90.0, 0.1, sleep=lambda s: None)
    assert "render_renderViews" in game.code[0]
    out = tmp_path / "frames"
    out.mkdir()
    with ThreadPoolExecutor(1) as pool:
        cap.shoot([0, 0, 0], [1, 0, 0], [0, 0, 1], out / "f_00003.jpg", pool, 90).result()
        cap.shoot([0, 0, 0], [1, 0, 0], [0, 0, 1], out / "f_00004.jpg", pool, 90, fov_x=60.0).result()
    request = [c for c in game.code if "takeScreenshot" in c]
    assert f"fov = {geometry.fov_y_from_x(90.0, 64, 36):.4f}," in request[0]
    assert f"fov = {geometry.fov_y_from_x(60.0, 64, 36):.4f}," in request[1]
    assert "v01_f_00003.png" in request[0]
    with Image.open(out / "f_00003.jpg") as im:
        assert im.format == "JPEG" and im.size == (64, 36)
    assert not list(game.disk.glob("*.png"))


def test_set_scene_sets_the_sun_then_the_clouds_then_freezes_them():
    calls = []
    game = SimpleNamespace(bng=SimpleNamespace(env=SimpleNamespace(set_tod=lambda v: calls.append(("tod", v)))),
                           _ge=lambda code: calls.append(code) or "ok")
    render.set_scene(game, 0.235, 300.0, 8.0, 14, True, "GraphicShadowsQuality=Ultra", 1, say=lambda *a: None)
    assert calls[0] == ("tod", 0.235)
    order = ["sunsky", "regenerateWeatherMap(14)", "ForestWindEmitter", "settings.setState", "vrtDownsampleFactor"]
    assert [next(i for i, c in enumerate(calls) if isinstance(c, str) and key in c) for key in order] == [1, 2, 3, 4, 5]
    calls.clear()
    render.set_scene(game, 0.2, 300.0, 8.0, -1, False, None, 0, say=lambda *a: None)
    assert len(calls) == 2


# Shot plans


def test_plan_shots_puts_frame_i_at_take_t0_plus_i_over_fps_on_whole_steps():
    sh = shots.apply_window({"id": "A", "mode": "chase", "take_t0": 2.0, "take_t1": 3.0, "fps": 25})
    assert sh["_warm_from"] == pytest.approx(0.5)
    events = shots.plan_shots([sh, {"id": "B", "take_t0": 0.0, "take_t1": 1.0, "fps": 10}], ["A"])
    frames = {i: k for k, evs in events.items() for s, i, _ in evs if i is not None}
    assert sh["_n"] == 25 and sorted(frames) == list(range(25))
    for i, k in frames.items():
        assert k == round((2.0 + i / 25) * 100)
    assert all(isinstance(k, int) for k in events)
    warm = [k for k, evs in events.items() for _, i, _ in evs if i is None]
    assert min(warm) == round((2.0 - 38 / 25) * 100) and max(warm) < 200
    assert all(dt == pytest.approx(0.04) for evs in events.values() for _, _, dt in evs)


def test_the_warm_up_starts_before_the_plans_own_t0_whatever_the_handles():
    sh = shots.apply_window({"id": "A", "take_t0": 10.0, "take_t1": 12.0, "fps": 50, "take_in": 10.5,
                             "take_out": 11.5}, handle=0.25)
    assert (sh["take_t0"], sh["take_t1"], sh["_warm_from"]) == (10.25, 11.75, 8.5)
    sh = shots.apply_window({"id": "A", "take_t0": 10.0, "take_t1": 12.0, "fps": 50}, handle=0.5, edl=(5.0, 6.0))
    assert (sh["take_in"], sh["take_out"], sh["take_t0"], sh["take_t1"]) == (5.0, 6.0, 4.5, 6.5)
    assert sh["_warm_from"] == pytest.approx(3.0)
    sh = shots.apply_window({"id": "A", "take_t0": 1.0, "take_t1": 2.0, "fps": 25, "take_in": 1.2, "take_out": 1.8},
                            handle=0.5, take_in=1.4, fps=50, res="640x360")
    assert (sh["take_t0"], sh["take_t1"], sh["fps"], sh["res"], sh["_warm_from"]) == (0.9, 2.3, 50, "640x360", 0.0)
    no_handle = shots.apply_window({"id": "A", "take_t0": 1.0, "take_t1": 2.0, "fps": 25}, handle=0.5)
    assert (no_handle["take_t0"], no_handle["take_t1"]) == (1.0, 2.0)


def test_add_checks_polls_every_second_of_take_time():
    events = shots.add_checks({50: ["a"], 420: ["b"]})
    assert list(events) == [50, 100, 200, 300, 400, 420] and events[100] == []
    assert shots.add_checks({}) == {}


def test_edl_windows_reads_the_v_clips(tmp_path):
    edl = tmp_path / "edl.yaml"
    edl.write_text("video:\n"
                   "  - {id: V01, dur: 2.0, note: 'take 2.340'}\n"
                   "  - {id: V02, dur: 1.5, speed: 0.5, note: 'slow, take 10'}\n"
                   "  - {id: T01, dur: 1.0, note: 'take 3.0'}\n"
                   "  - {id: V03, dur: 1.0, note: 'title card'}\n"
                   "audio:\n  - {id: A1, dur: 3}\n"
                   "fps: 25\n", encoding="utf-8")
    assert shots.edl_windows(edl) == {"V01": (2.34, 4.34), "V02": (10.0, 10.75)}


def test_film_and_frame_records(tmp_path):
    sh = shots.apply_window({"id": "V01", "mode": "chase", "take_t0": 1.0, "take_t1": 2.0, "fps": 25,
                             "take_in": 1.5, "take_out": 1.8}, handle=0.25)
    shots.plan_shots([sh], ["V01"])
    film = shots.film_record(sh, 3840, 2160, 2, "png", "png8")
    assert film["res"] == "1920x1080" and film["format"] == "png8" and film["in_frame"] == 6
    assert film["frames"] == sh["_n"] == 20
    log = Log(straight_take(tmp_path / "take.csv"))
    rec = shots.frame_record(3, State(1.37, pose((13.7, 0.0, 52.15)), log), [1, 2, 3], [1, 0, 0], [0, 0, 1], 70.123456)
    assert rec["i"] == 3 and rec["t"] == 1.37 and rec["fov_x"] == 70.1235 and rec["car"][0] == [13.7, 0.0, 52.15]


def test_build_camera_uses_the_camera_block_as_it_is(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    st = State(2.0, pose((20.0, 0.0, 52.15)), log)
    ground = []

    def tripod_at(uvh):
        ground.append(uvh)
        return np.array([uvh[0], uvh[1], 52.0 + uvh[2]]), 52.0

    sh = {"id": "V08", "mode": "trackside", "camera": {"tripod_uv_h": [22.0, 9.0, 0.6], "fov_x": 54, "omega": 3.0,
                                                       "fallback": "x", "focus": 1}}
    cam, info = shots.build_camera(sh, st, log, 1920, 1080, 120.0, np.array([0, 1.0, 0]), tripod_at)
    assert cam.tripod == pytest.approx([22.0, 9.0, 52.6]) and cam.fov_x == 54 and cam.omega == 3.0
    assert info["unused"] == ["focus"] and info["ground_z"] == 52.0
    lock = {"id": "V10", "mode": "trackside", "camera": {"tripod_uv_h": [0, 9, 1], "aim_uv_h": [5, 0, 0.5]}}
    cam, _ = shots.build_camera(lock, st, log, 1920, 1080, 120.0, None, tripod_at)
    assert cam.aim_fixed == pytest.approx([5.0, 0.0, 52.5])
    orbit = {"id": "V05", "mode": "orbit", "camera": {"orbit_deg": 30.0, "radius": 20.0}}
    cam, _ = shots.build_camera(orbit, st, log, 1920, 1080, 120.0, None, tripod_at)
    assert cam.phase0 == pytest.approx(math.radians(30.0)) and cam.radius == 20.0
    cam, _ = shots.build_camera({"id": "O", "mode": "orbit"}, st, log, 1920, 1080, 120.0, None, tripod_at)
    assert cam.phase0 == pytest.approx(math.radians(120.0))


def test_build_camera_searches_with_the_search_block(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    st = State(2.5, pose((25.0, 0.0, 52.15)), log)
    search_kw = {"outline": SQUARE, "cones": [], "lot": LOT}
    sh = {"id": "C07", "mode": "trackside", "take_t0": 4.0, "take_t1": 6.0,
          "search": {"anchor_t": 5.0, "r": [10, 20], "bearing": [30, 150], "h": 1.0, "fill": 0.3, "d_pref": 15,
                     "omega": 7.0}}
    cam, info = shots.build_camera(sh, st, log, 1920, 1080, 120.0, None, None, search_kw)
    assert cam.tripod == pytest.approx(info["search"]["tripod"]) and cam.omega == 7.0
    assert cam.fov_x == info["search"]["fov_x"]
    over = {"id": "C05", "mode": "overhead", "search": {"height": 32.0}}
    cam, _ = shots.build_camera(over, st, log, 1920, 1080, 120.0, np.array([0, 1.0, 0]), None)
    assert cam.height == 32.0 and cam.up_world == pytest.approx([0, 1, 0])
    with pytest.raises(SystemExit, match="needs r, bearing"):
        shots.build_camera({"id": "X", "mode": "trackside", "take_t0": 4.0, "take_t1": 6.0,
                            "search": {"anchor_t": 5.0, "h": 1.0, "fill": 0.3, "d_pref": 15}},
                           st, log, 1920, 1080, 120.0, None, None, search_kw)
    cam, info = shots.build_camera({"id": "T", "mode": "trackside", "take_t0": 4.0, "take_t1": 6.0}, st, log,
                                   1920, 1080, 120.0, None, None)
    assert cam.tripod[2] == pytest.approx(52.0 + shots.AUTO_TRIPOD_H_M) and "auto_tripod_t" in info["search"]


def test_resume_skips_complete_shots_and_films_a_part_filmed_shot_again(tmp_path):
    plan = [shots.apply_window({"id": s, "mode": "chase", "take_t0": 1.0, "take_t1": 1.2, "fps": 10})
            for s in ("A", "B", "C")]
    for sid, n in (("A", 2), ("B", 1)):
        (tmp_path / sid).mkdir()
        lines = []
        for i in range(n):
            (tmp_path / sid / f"f_{i:05d}.png").write_bytes(b"x")
            lines.append(json.dumps({"i": i, "t": 1.0 + i / 10, "file": f"f_{i:05d}.png", "md5": "m"}))
        (tmp_path / f"{sid}.md5.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (tmp_path / f"{sid}.frames.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "B" / "f_00001.part.png").write_bytes(b"half")
    done, ids = shots.resume_scan(plan, ["A", "B", "C"], tmp_path, say=lambda *a: None)
    assert done == {"A": {0, 1}} and ids == ["B", "C"]
    assert not (tmp_path / "B.md5.jsonl").exists() and not (tmp_path / "B.frames.jsonl").exists()
    assert not (tmp_path / "B" / "f_00001.part.png").exists()
    assert (tmp_path / "A.md5.jsonl").exists()


def test_check_take_stops_a_take_that_leaves_the_log(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    assert shots.check_take(State(2.0, pose((20.01, 0.0, 52.0)), log), log, 0.05) == pytest.approx(0.01)
    said = []
    with pytest.raises(SystemExit, match="0.200 m from the take log"):
        shots.check_take(State(2.0, pose((20.0, 0.2, 52.0)), log), log, 0.05, say=said.append)
    assert json.loads(said[0])["dev_m"] == pytest.approx(0.2)


class TakeGame(ViewGame):
    def __init__(self, userfolder, log, csv_text, offset=0.0):
        super().__init__(userfolder)
        self.log, self.csv_text, self.offset = log, csv_text, offset
        self.steps = 0
        self.closed = False
        self.bng = SimpleNamespace(env=SimpleNamespace(set_tod=lambda v: self.code.append(f"tod {v}")))

    def advance(self, seconds):
        self.steps += max(1, round(seconds * 100))

    @property
    def sim_time_s(self):
        return self.steps / 100

    def fetch(self, path):
        return json.dumps({"state": "done", "t_s": 9.0}) if path.endswith(".json") else self.csv_text

    def close(self):
        self.closed = True

    def _ge(self, code):
        if code == POSE:
            t = self.steps / 100
            x, y = self.log.xy(t)
            return f"{x:.5f},{y + self.offset:.5f},52.15,1,0,0,0,0,1,10,0,0"
        if "stats(" in code:
            return json.dumps({"hits": 0})
        return super()._ge(code)


def fake_setup(backend, tag, gains_file, settle_s):
    backend.code.append(f"setup {tag}")
    return "start the driver", {"status": f"{tag}.json", "csv": f"{tag}.csv"}, {}


def shot_args(tmp_path, *extra):
    log = straight_take(tmp_path / "take.csv")
    plan = {"shots": [{"id": "V01", "mode": "chase", "take_t0": 2.0, "take_t1": 2.5, "fps": 10, "res": "64x36"},
                      {"id": "V02", "mode": "overhead", "take_t0": 2.2, "take_t1": 2.4, "fps": 25, "res": "32x18"}]}
    (tmp_path / "list.json").write_text(json.dumps(plan), encoding="utf-8")
    return cli.parse_args(["shots", "--userfolder", str(tmp_path / "user"), "--list", str(tmp_path / "list.json"),
                           "--take-log", str(log), "--out", str(tmp_path / "out"), "--quality", "80", *extra]), log


def test_shots_films_each_frame_on_its_step_and_checks_the_take_md5(tmp_path):
    args, log_path = shot_args(tmp_path, "--gfx", "GraphicShadowsQuality=Ultra")
    game = TakeGame(tmp_path / "user", Log(log_path), log_path.read_text(encoding="utf-8"))
    summary = shots.run_shots(args, lambda a: game, say=lambda *a: None, setup=fake_setup, clock=lambda: 0.0,
                              sleep=lambda s: None)
    out = tmp_path / "out"
    assert sorted(p.name for p in (out / "V01").glob("f_*.jpg")) == [f"f_{i:05d}.jpg" for i in range(5)]
    assert len(list((out / "V02").glob("f_*.jpg"))) == 5
    recs = [json.loads(x) for x in (out / "V01.frames.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["t"] for r in recs] == pytest.approx([2.0, 2.1, 2.2, 2.3, 2.4])
    assert json.loads((out / "V02" / "film.json").read_text(encoding="utf-8"))["frames"] == 5
    assert summary["identical"] and summary["csv_md5"] == take.file_md5(log_path) and summary["hits"] == 0
    assert (out / "cams_shots.csv").read_bytes() == log_path.read_bytes()
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["shots"]["V01"]["take_t_frame0"] == 2.0 and manifest["shots"]["V02"]["camera"]["up_world"]
    setup_at = game.code.index("setup cams_shots")
    start_at = next(i for i, c in enumerate(game.code) if "start the driver" in c)
    sun_at = next(i for i, c in enumerate(game.code) if "sunsky" in c)
    vrt_at = next(i for i, c in enumerate(game.code) if "vrtDownsampleFactor" in c)
    assert setup_at < sun_at < vrt_at < start_at
    assert game.closed


def test_shots_stops_when_the_car_leaves_the_take_log(tmp_path):
    args, log_path = shot_args(tmp_path)
    game = TakeGame(tmp_path / "user", Log(log_path), "", offset=0.3)
    with pytest.raises(SystemExit, match="diverged"):
        shots.run_shots(args, lambda a: game, say=lambda *a: None, setup=fake_setup, clock=lambda: 0.0,
                        sleep=lambda s: None)
    assert game.closed
    assert not list((tmp_path / "out").glob("*/f_*.jpg"))


def test_a_resumed_pass_with_every_shot_complete_opens_no_game(tmp_path):
    args, _ = shot_args(tmp_path, "--resume", "--ids", "V02")
    out = tmp_path / "out"
    (out / "V02").mkdir(parents=True)
    lines = []
    for i in range(5):
        (out / "V02" / f"f_{i:05d}.png").write_bytes(b"x")
        lines.append(json.dumps({"i": i, "file": f"f_{i:05d}.png"}))
    (out / "V02.md5.jsonl").write_text("\n".join(lines), encoding="utf-8")

    def no_game(a):
        raise AssertionError("opened a game")

    assert shots.run_shots(args, no_game, say=lambda *a: None) is None


# Supersampling


def test_the_lanczos_taps_sum_to_one_and_are_symmetric():
    assert supersample.W2.sum() == pytest.approx(1.0)
    assert supersample.W2 == pytest.approx(supersample.W2[::-1])
    assert len(supersample.W2) == 8


def test_a_flat_image_stays_flat():
    a = np.full((8, 12, 3), 0.37, np.float32)
    assert supersample.half_lanczos2(a) == pytest.approx(np.full((4, 6, 3), 0.37), abs=1e-6)


def test_a_black_and_white_pair_averages_in_linear_light(tmp_path):
    Image.fromarray(np.array([[[0] * 3, [255] * 3]] * 2, np.uint8)).save(tmp_path / "pair.png")
    supersample.ss_frame(tmp_path / "pair.png", tmp_path / "one.png")
    assert np.asarray(Image.open(tmp_path / "one.png")).tolist() == [[[188, 188, 188]]]
    img = np.zeros((16, 16, 3), np.uint8)
    img[:, 1::2] = 255
    Image.fromarray(img).save(tmp_path / "big.png")
    md5 = supersample.ss_frame(tmp_path / "big.png", tmp_path / "f_00000.png")
    small = np.asarray(Image.open(tmp_path / "f_00000.png"))
    assert small.shape == (8, 8, 3)
    # Output columns 2 to 5 see no image edge.
    assert (small[:, 2:6] == 188).all()
    assert md5 == take.file_md5(tmp_path / "f_00000.png")
    assert not (tmp_path / "big.png").exists() and not list(tmp_path.glob("*.part.*"))
    supersample.ss_frame(tmp_path / "f_00000.png", tmp_path / "f.jpg", fmt="jpg", delete=False)
    assert Image.open(tmp_path / "f.jpg").format == "JPEG" and (tmp_path / "f_00000.png").exists()


def test_srgb_and_linear_light_round_trip():
    a = np.linspace(0.0, 1.0, 101)
    assert supersample.to_srgb(supersample.to_lin(a)) == pytest.approx(a, abs=1e-9)
    assert supersample.to_srgb(0.5) * 255 == pytest.approx(187.5, abs=0.1)


# Flicker, sun probe and encode


def test_an_alternating_sky_scores_high_and_a_ramp_scores_zero():
    alternating = flicker.flicker_metric([100.0, 110.0] * 10)
    assert alternating["alt_mean"] == 10.0 and alternating["d_p95"] == 10.0
    ramp = flicker.flicker_metric(np.linspace(100.0, 120.0, 20))
    assert ramp["alt_mean"] == 0.0 and ramp["alt_p95"] == 0.0
    assert flicker.flicker_metric([1.0, 2.0]) is None


def test_flicker_measures_the_top_of_each_frame(tmp_path):
    for sid, levels in (("V01", (100, 120, 100, 120)), ("V02", (100, 101, 102, 103))):
        (tmp_path / sid).mkdir()
        for i, lv in enumerate(levels):
            img = np.zeros((20, 10), np.uint8)
            img[:3] = lv
            Image.fromarray(img).save(tmp_path / sid / f"f_{i:05d}.png")
    (tmp_path / "empty").mkdir()
    assert flicker.sky_mean(tmp_path / "V01" / "f_00000.png") == pytest.approx(100.0)
    assert cli.main(["flicker", str(tmp_path), "--out", str(tmp_path / "r" / "flicker.json")]) == 0
    res = json.loads((tmp_path / "r" / "flicker.json").read_text(encoding="utf-8"))
    assert sorted(res) == ["V01", "V02"]
    assert res["V01"]["alt_mean"] == 20.0 and res["V02"]["alt_mean"] == 0.0


def test_sun_dir_is_a_compass_bearing():
    assert sunprobe.sun_dir(0.0, 0.0) == pytest.approx([0.0, 1.0, 0.0], abs=1e-12)
    assert sunprobe.sun_dir(90.0, 0.0) == pytest.approx([1.0, 0.0, 0.0], abs=1e-12)
    assert sunprobe.sun_dir(300.0, 90.0) == pytest.approx([0.0, 0.0, 1.0], abs=1e-12)
    assert list(sunprobe.parse_seeds("3-5")) == [3, 4, 5]
    assert sunprobe.sun_pct({"a": 50.0}, {"a": 100.0}) == {"a": 50}


def test_encode_gives_the_gopro_and_driver_looks_and_the_manifest_fps(tmp_path):
    assert encode.look_filter("gopro", 1920, 1080)[0].endswith("scale=1920:1080:flags=lanczos")
    assert encode.look_filter("driver", 1920, 1080) == ["vignette=angle=PI/4.2"]
    assert encode.look_filter("gopro", 1920, 1080, no_look=True) == [] and encode.look_filter("chase", 1, 1) == []
    cmd = encode.ffmpeg_cmd("in/f_%05d.png", 50, ["vignette"], "o.mp4")
    assert cmd[cmd.index("-framerate") + 1] == "50" and cmd[cmd.index("-vf") + 1] == "vignette"
    assert encode.sheet_picks(101, 5) == [0, 25, 50, 75, 100]
    for name, ext in (("driver", "jpg"), ("V07", "png"), ("zz", "jpg")):
        (tmp_path / "src" / name).mkdir(parents=True)
        Image.new("RGB", (64, 36)).save(tmp_path / "src" / name / f"f_00000.{ext}")
    (tmp_path / "src" / "manifest.json").write_text(json.dumps({"shots": {"V07": {"mode": "gopro", "fps": 50}}}),
                                                    encoding="utf-8")
    cmds = []

    def run(cmd, check):
        assert check
        cmds.append(cmd)
        if "-frames:v" in cmd:
            Image.new("RGB", (64, 36)).save(cmd[-1])

    folders = encode.encode(tmp_path / "src", tmp_path / "enc", fps=25, cols=2, run=run, say=lambda *a: None)
    assert folders == ["driver", "V07", "zz"]
    v07 = next(c for c in cmds if c[-1].endswith("V07.mp4"))
    assert v07[v07.index("-framerate") + 1] == "50" and "lenscorrection" in v07[v07.index("-vf") + 1]
    assert v07[v07.index("-i") + 1].endswith("f_%05d.png")
    assert (tmp_path / "enc" / "contact_sheet.jpg").exists()


def test_downscale_command_writes_each_frame_at_the_new_size(tmp_path):
    (tmp_path / "src").mkdir()
    for i in range(2):
        Image.new("RGB", (64, 36), (255, 128, 0)).save(tmp_path / "src" / f"f_{i:05d}.jpg")
    assert cli.main(["downscale", str(tmp_path / "src"), str(tmp_path / "dst"), "--size", "32x18"]) == 0
    frames = sorted((tmp_path / "dst").glob("f_*.jpg"))
    assert len(frames) == 2 and Image.open(frames[0]).size == (32, 18)


# Command line


def test_the_game_commands_need_the_user_folder(capsys):
    with pytest.raises(SystemExit):
        cli.parse_args(["shots", "--list", "x.json"])
    assert "--userfolder" in capsys.readouterr().err
    args = cli.parse_args(["shots", "--list", "x.json", "--userfolder", "u"])
    assert args.port == cli.TECH_PORT and args.take_log == cli.TAKE_LOG and args.cloud_seed == render.CLOUD_SEED
    assert (args.sun_az, args.sun_el, args.cloud_vrt, args.max_dev, args.ss) == (300.0, 8.0, 1, 0.05, 1)
    assert args.out == cli.OUT / "shots"
    still = cli.parse_args(["still", "--userfolder", "u"])
    assert still.modes.split(",") == list(MODES)
