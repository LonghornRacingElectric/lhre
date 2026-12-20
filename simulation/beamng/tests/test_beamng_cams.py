import hashlib
import json
import math
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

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


def test_camera_axes_and_pinhole_work_for_a_camera_that_looks_straight_up_or_down():
    for d in (np.array([0.0, 0.0, -1.0]), np.array([0.0, 0.0, 1.0])):
        right, up = geometry.camera_axes(d)
        assert np.linalg.norm(right) == pytest.approx(1.0) and np.linalg.norm(up) == pytest.approx(1.0)
        assert right @ d == pytest.approx(0.0) and up @ d == pytest.approx(0.0) and right @ up == pytest.approx(0.0)
        assert np.linalg.norm(geometry.rolled_up(d, 0.3)) == pytest.approx(1.0)
    right, up = geometry.camera_axes(np.array([0.0, 0.0, -1.0]))
    assert right == pytest.approx([1.0, 0.0, 0.0]) and up == pytest.approx([0.0, 1.0, 0.0])
    near_right, near_up = geometry.camera_axes(unit([0.0, 1e-6, -1.0]))
    assert near_right == pytest.approx(right, abs=1e-5) and near_up == pytest.approx(up, abs=1e-5)
    (z, x, y), = geometry.pinhole(np.array([0.0, 0.0, 20.0]), np.array([0.0, 0.0, -1.0]), [[2.0, 1.0, 0.0]])
    assert (z, x, y) == pytest.approx((20.0, 0.1, 0.05))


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


def test_json_vectors_in_a_camera_block_become_arrays(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    st = State(3.0, pose((30.0, 0.0, 52.15), v=(10.0, 0.0, 0.0)), log)
    assert Trackside().tripod is None and Trackside().aim_fixed is None and Overhead().up_world is None
    plan = json.loads('{"over": {"up_world": [0, 1, 0], "height": 30}, '
                      '"lock": {"tripod": [50, 12, 53], "aim_fixed": [50, 0, 52.5]}, "pan": {"tripod": [30, 15, 53]}}')
    pos, _, up = Overhead(**plan["over"]).update(st, 0.04)
    assert pos[2] == pytest.approx(82.15) and up == pytest.approx([0.0, 1.0, 0.0])
    _, d, _ = Trackside(**plan["lock"]).update(st, 0.04)
    assert d == pytest.approx(unit([0.0, -12.0, -0.5]), abs=1e-12)
    pos, d, _ = Trackside(**plan["pan"]).update(st, 0.04)
    assert isinstance(pos, np.ndarray) and np.isfinite(d).all()
    cam, _ = shots.build_camera({"id": "V09", "mode": "overhead", "camera": plan["over"]}, st, log, 1920, 1080, 120.0,
                                np.array([1.0, 0.0, 0.0]), None)
    assert cam.update(st, 0.04)[2] == pytest.approx([0.0, 1.0, 0.0])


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


def one_spot(log, anchor_t, lens):
    rel = np.asarray(lens) - log.xy(anchor_t)
    return {"anchor_t": anchor_t, "r": [float(np.hypot(*rel))] * 2,
            "bearing": [math.degrees(math.atan2(rel[1], rel[0]))] * 2}


def test_find_tripod_measures_the_clearance_to_the_path_between_its_samples(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv", speed=30.0))
    lens = np.array([91.5, 2.2])
    path = np.c_[log.x[::10], log.y[::10]]
    assert search.nearest(path, lens) > 2.5 and search.path_dist(path, lens) == pytest.approx(2.2)
    spec = {**one_spot(log, 1.0, lens), "h": 0.7, "fill": 0.3, "d_pref": 40}
    kw = {"outline": SQUARE, "cones": [], "lot": LOT}
    assert search.find_tripod(log, 1.0, 2.0, spec, 1920, 1080, 52.0, **kw) is None
    found = search.find_tripod(log, 1.0, 2.0, {**spec, "clear": 2.0}, 1920, 1080, 52.0, **kw)
    assert found["tripod"][:2] == pytest.approx(lens)


def test_find_passby_measures_the_clearance_to_the_path_between_its_samples(tmp_path):
    ta, tb = np.arange(0.0, 5.0 - 1e-9, 0.01), np.arange(5.0, 5.8 - 1e-9, 0.01)
    t = np.r_[ta, tb]
    x = np.r_[10.0 * ta, 50.0 - 60.0 * (tb - 5.0)]
    y = np.r_[np.zeros(len(ta)), np.full(len(tb), 3.5)]
    speed = np.r_[10.0 + 5.0 * np.exp(-((ta - 2.5) ** 2)), np.full(len(tb), 60.0)]
    log = Log(write_take(tmp_path / "take.csv", t, x, y, np.zeros(len(t)), speed))
    path = np.c_[log.x[::5], log.y[::5]]
    assert search.nearest(path, np.array([25.0, 2.0])) > 1.6 > search.path_dist(path, np.array([25.0, 2.0]))
    found = search.find_passby(log, 0.0, 5.0, {}, 52.0, outline=SQUARE, cones=[], lot=LOT)
    assert found["pass_t"] == pytest.approx(2.5, abs=0.05) and found["tripod"][1] == pytest.approx(-2.0)


def test_the_tripod_and_pass_by_searches_take_a_one_frame_window(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    spec = {"anchor_t": 5.0, "r": [10, 20], "bearing": [30, 150], "h": 1.0, "fill": 0.3, "d_pref": 15}
    kw = {"outline": SQUARE, "cones": [], "lot": LOT}
    found = search.find_tripod(log, 5.01, 5.02, spec, 1920, 1080, 52.0, **kw)
    assert found is not None and found["dist_m"][0] <= found["dist_m"][2]
    with pytest.raises(ValueError, match="check_from 7.0 s is after the end of the window"):
        search.find_tripod(log, 5.0, 6.0, {**spec, "check_from": 7.0}, 1920, 1080, 52.0, **kw)
    passby = search.find_passby(log, 5.013, 5.017, {}, 52.0, **kw)
    assert passby["pass_t"] == pytest.approx(5.015, abs=0.006)


def test_fill_at_anchor_uses_the_distance_at_the_anchor_time_outside_the_window(tmp_path):
    log = Log(straight_take(tmp_path / "take.csv"))
    spec = {**one_spot(log, 3.0, [30.0, 15.0]), "h": 1.0, "fill": 0.3, "d_pref": 15, "fill_at": "anchor"}
    found = search.find_tripod(log, 4.0, 6.0, spec, 1920, 1080, 52.0, outline=SQUARE, cones=[], lot=LOT)
    assert found["dist_m"][1] == 15.0
    assert found["fov_x"] == pytest.approx(math.degrees(2 * math.atan(search.CAR_LEN / (2 * 0.3 * 15.0))), abs=0.01)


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


class NoFileGame(ViewGame):
    def __init__(self, userfolder, answer):
        super().__init__(userfolder)
        self.answer = answer

    def _ge(self, code):
        if "takeScreenshot" in code:
            self.code.append(code)
            self.done = self.answer
            return "queued"
        return super()._ge(code)


def test_view_capture_raises_when_the_render_view_fails_or_never_answers(tmp_path):
    for answer in ("false", "nil"):
        game = NoFileGame(tmp_path / "user", answer)
        cap = render.ViewCapture(game, tmp_path / "user", "V01", 64, 36, 90.0, 0.1, sleep=lambda s: None)
        with ThreadPoolExecutor(1) as pool, pytest.raises(RuntimeError, match=f"lhr_rv_done is {answer}"):
            cap.shoot([0, 0, 0], [1, 0, 0], [0, 0, 1], tmp_path / "f_00000.jpg", pool, 90)


def test_view_capture_does_not_take_a_png_that_an_earlier_run_left(tmp_path):
    game = NoFileGame(tmp_path / "user", "true")
    cap = render.ViewCapture(game, tmp_path / "user", "V01", 64, 36, 90.0, 0.1, sleep=lambda s: None)
    Image.new("RGB", (64, 36)).save(game.disk / "v01_f_00003.png")
    with ThreadPoolExecutor(1) as pool:
        frame = cap.shoot([0, 0, 0], [1, 0, 0], [0, 0, 1], tmp_path / "f_00003.jpg", pool, 90)
        with pytest.raises(FileNotFoundError, match="did not write"):
            frame.result()
    assert not (tmp_path / "f_00003.jpg").exists()


def test_the_view_request_refuses_a_name_that_could_break_the_lua_string():
    for file_name, view_name in (("v01'..os.exit()..'.png", "lhr_cams_V01"), ("v01.png", "lhr_cams_V]] x")):
        with pytest.raises(ValueError, match="not a plain name"):
            render.view_request([0, 0, 0], [1, 0, 0], [0, 0, 1], 64, 36, 40.0, 0.1, file_name, view_name)
    assert "fx.strength = 0.5 end" in render.motion_blur_code("0.5")
    with pytest.raises(ValueError):
        render.motion_blur_code("1 os.exit()")


class FakeCamera:
    def __init__(self, name, bng, vehicle, resolution, **kw):
        self.W, self.H = resolution
        self.removed = False

    def set_position(self, pos, world_space=True):
        self.pos = pos

    def set_direction(self, d):
        self.d = d

    def set_up(self, up):
        self.up = up

    def send_ad_hoc_poll_request(self):
        return 1

    def is_ad_hoc_poll_request_ready(self, rid):
        return True

    def collect_ad_hoc_poll_request(self, rid):
        return {"colour": Image.new("RGBA", (self.W, self.H), (200, 100, 50, 255))}

    def remove(self):
        self.removed = True


def test_the_sensor_capture_supersamples_through_its_post(tmp_path):
    cap = render.SensorCapture(None, None, "V01", 64, 36, 60.0, 0.1, camera_cls=FakeCamera, sleep=lambda s: None)
    with ThreadPoolExecutor(1) as pool:
        cap.shoot([0, 0, 0], [1, 0, 0], [0, 0, 1], tmp_path / "f_00000.jpg", pool, 90).result()
        cap.post = lambda img, p: supersample.ss_frame(img, p)
        md5 = cap.shoot([0, 0, 0], [1, 0, 0], [0, 0, 1], tmp_path / "f_00001.png", pool, 90).result()
    assert Image.open(tmp_path / "f_00000.jpg").size == (64, 36)
    assert Image.open(tmp_path / "f_00001.png").size == (32, 18) and md5 == take.file_md5(tmp_path / "f_00001.png")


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


@pytest.mark.parametrize("mode", ["trackside", "passby"])
def test_build_camera_refuses_a_tripod_mode_with_no_tripod(mode, tmp_path):
    # A still or any other caller fails here, before the first update needs the tripod.
    log = Log(straight_take(tmp_path / "take.csv"))
    st = State(2.0, pose((20.0, 0.0, 52.15)), log)
    sh = {"id": "T9", "mode": mode, "camera": {"fov_x": 54}}
    with pytest.raises(SystemExit, match=f"T9: a {mode} camera block needs tripod_uv_h"):
        shots.build_camera(sh, st, log, 1920, 1080, 120.0, None, lambda uvh: pytest.fail("no tripod asked"))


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


@pytest.mark.parametrize("summary, extra, code", [
    ({"identical": True, "status": {"state": "done"}}, [], 0),
    ({"identical": False, "status": {"state": "done"}}, [], 1),
    ({"identical": True, "status": {"state": "stalled"}}, [], 1),
    ({"identical": True, "status": {}}, [], 1),
    ({"identical": False, "status": {}}, ["--no-finish"], 0),
    (None, ["--resume"], 0),
])
def test_shots_exits_1_when_the_take_did_not_end_done_with_the_take_md5(summary, extra, code, tmp_path,
                                                                          monkeypatch, capsys):
    args, _ = shot_args(tmp_path)
    argv = ["shots", "--userfolder", str(args.userfolder), "--list", str(args.list), "--take-log",
            str(args.take_log), "--out", str(args.out), *extra]
    monkeypatch.setattr(shots, "run_shots", lambda a, factory, say: summary)
    assert cli.main(argv) == code
    assert ("may not match the edit" in capsys.readouterr().out) == (code == 1)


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


def test_a_pass_at_ss_1_logs_each_frame_so_a_resumed_pass_skips_it(tmp_path):
    args, log_path = shot_args(tmp_path)
    game = TakeGame(tmp_path / "user", Log(log_path), log_path.read_text(encoding="utf-8"))
    shots.run_shots(args, lambda a: game, say=lambda *a: None, setup=fake_setup, clock=lambda: 0.0,
                    sleep=lambda s: None)
    out = tmp_path / "out"
    for sid in ("V01", "V02"):
        recs = [json.loads(x) for x in (out / f"{sid}.md5.jsonl").read_text(encoding="utf-8").splitlines()]
        assert sorted(r["i"] for r in recs) == list(range(5))
        for r in recs:
            assert hashlib.md5((out / sid / r["file"]).read_bytes(), usedforsecurity=False).hexdigest() == r["md5"]
    assert not list(out.glob("*/*.part.*")) and not list(game.disk.glob("*.png"))
    said = []
    resumed, _ = shot_args(tmp_path, "--resume")
    assert shots.run_shots(resumed, no_game, say=lambda *a: said.append(a)) is None
    assert ("V01", "complete, skipped") in said and ("V02", "complete, skipped") in said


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


def no_game(args):
    raise AssertionError("opened a game")


def film(args, game, say=lambda *a: None, camera_cls=None):
    return shots.run_shots(args, lambda a: game, say=say, setup=fake_setup, clock=lambda: 0.0, sleep=lambda s: None,
                           camera_cls=camera_cls)


def new_game(tmp_path, log_path):
    return TakeGame(tmp_path / "user", Log(log_path), log_path.read_text(encoding="utf-8"))


def test_shots_refuses_a_bad_plan_before_it_opens_the_game(tmp_path):
    args, _ = shot_args(tmp_path)
    cases = [({"id": "T1", "mode": "trackside", "camera": {"fov_x": 30}}, "T1: a trackside camera block needs tripod"),
             ({"id": "P1", "mode": "passby", "camera": {"omega": 5}}, "P1: a passby camera block needs tripod_uv_h"),
             ({"id": "../V01", "mode": "chase"}, "a shot id must be a string of letters"),
             ({"id": "V01'", "mode": "chase"}, "a shot id must be a string of letters"),
             ({"id": 7, "mode": "chase"}, "7: a shot id must be a string of letters"),
             ({"id": "X1", "mode": "drone"}, "X1: the mode 'drone' is not one of chase")]
    for shot, msg in cases:
        shot.update({"take_t0": 2.0, "take_t1": 2.5, "fps": 10, "res": "64x36"})
        (tmp_path / "list.json").write_text(json.dumps({"shots": [shot]}), encoding="utf-8")
        with pytest.raises(SystemExit, match=re.escape(msg)):
            shots.run_shots(args, no_game, say=lambda *a: None)
    args.ids = "V09"
    with pytest.raises(SystemExit, match="V09: the shot list has no shot with this id"):
        shots.run_shots(args, no_game, say=lambda *a: None)
    assert shots.check_plan([{"id": "T2", "mode": "trackside", "camera": {"tripod": [1, 2, 3]}}], ["T2"]) is None


def test_free_gb_measures_the_drive_of_the_nearest_folder_that_exists(tmp_path):
    seen = []

    def usage(p):
        seen.append(Path(p))
        return SimpleNamespace(free=5e9)

    assert shots.free_gb(tmp_path / "out" / "deeper", usage) == 5.0
    assert shots.free_gb(tmp_path, usage) == 5.0
    assert seen == [tmp_path.resolve()] * 2


def test_a_supersampled_pass_stops_when_the_capture_folder_drive_is_low(tmp_path, monkeypatch):
    # The capture folder can be a junction to a drive that is neither the output drive nor the game drive.
    monkeypatch.setattr(shots, "free_gb", lambda p: 1.0 if "lhr_cams" in str(p) else 100.0)
    args, log_path = shot_args(tmp_path, "--ss", "2", "--min-free-gb", "4")
    with pytest.raises(SystemExit, match="under 4.0 GB free on the output, game or capture drive"):
        film(args, new_game(tmp_path, log_path))


class DropGame(TakeGame):
    def __init__(self, *a, drop=(), **kw):
        super().__init__(*a, **kw)
        self.drop = set(drop)

    def _ge(self, code):
        m = re.search(r"filename = '/screenshots/lhr_cams/([^']+)'", code)
        if m and m.group(1) in self.drop:
            self.code.append(code)
            self.done = "true"
            return "queued"
        return super()._ge(code)


def test_shots_stops_when_a_frame_does_not_land(tmp_path):
    args, log_path = shot_args(tmp_path)
    game = DropGame(tmp_path / "user", Log(log_path), log_path.read_text(encoding="utf-8"), drop={"v01_f_00002.png"})
    with pytest.raises(SystemExit, match="frame 2 of V01 failed"):
        film(args, game)
    assert game.closed and not (tmp_path / "out" / "manifest.json").exists()


def test_a_fresh_pass_deletes_the_old_frames_of_each_shot_that_it_films(tmp_path):
    args, log_path = shot_args(tmp_path, "--ids", "V01")
    out = tmp_path / "out"
    for sid in ("V01", "V02"):
        (out / sid).mkdir(parents=True)
        for i in range(8):
            Image.new("RGB", (8, 8)).save(out / sid / f"f_{i:05d}.jpg")
        (out / sid / "f_00009.png").write_bytes(b"old")
    film(args, new_game(tmp_path, log_path))
    assert sorted(p.name for p in (out / "V01").glob("f_*")) == [f"f_{i:05d}.jpg" for i in range(5)]
    assert len(list((out / "V02").glob("f_*"))) == 9


def test_resume_films_a_complete_shot_again_when_its_settings_changed(tmp_path):
    args, log_path = shot_args(tmp_path, "--ss", "2", "--resume")
    out = tmp_path / "out"
    assert film(args, new_game(tmp_path, log_path))["identical"]
    saved = json.loads((out / "V01" / "film.json").read_text(encoding="utf-8"))
    assert saved["res"] == "64x36" and saved["config"]["plan"]["res"] == "64x36"
    assert saved["config"]["take_md5"] == take.file_md5(log_path) and saved["config"]["sun_el"] == 8.0
    v02 = {p.name: p.read_bytes() for p in (out / "V02").glob("f_*.png")}
    assert len(v02) == 5 and shots.run_shots(args, no_game, say=lambda *a: None) is None
    (out / "V01" / "f_00003.png").unlink()
    said = []
    film(args, new_game(tmp_path, log_path), say=lambda *a: said.append(a))
    assert ("V02", "complete, skipped") in said and ("V01", "4 of 5 frames,", "filmed again") in said
    assert {p.name: p.read_bytes() for p in (out / "V02").glob("f_*.png")} == v02
    smaller, _ = shot_args(tmp_path, "--ss", "2", "--resume", "--res-all", "32x18")
    said.clear()
    film(smaller, new_game(tmp_path, log_path), say=lambda *a: said.append(a))
    assert ("V01", "filmed with other settings,", "filmed again") in said and ("V02", "complete, skipped") in said
    assert Image.open(out / "V01" / "f_00000.png").size == (32, 18)
    assert {p.name: p.read_bytes() for p in (out / "V02").glob("f_*.png")} == v02


def test_capture_both_supersamples_the_sensor_and_resumes_each_folder(tmp_path):
    args, log_path = shot_args(tmp_path, "--ss", "2", "--resume", "--capture", "both", "--ids", "V01")
    out = tmp_path / "out"
    film(args, new_game(tmp_path, log_path), camera_cls=FakeCamera)
    for folder in ("V01", "V01_sensor"):
        assert Image.open(out / folder / "f_00000.png").size == (64, 36)
        assert json.loads((out / folder / "film.json").read_text(encoding="utf-8"))["res"] == "64x36"
        assert len((out / f"{folder}.md5.jsonl").read_text(encoding="utf-8").splitlines()) == 5
    (out / "V01_sensor" / "f_00004.png").unlink()
    said = []
    film(args, new_game(tmp_path, log_path), say=lambda *a: said.append(a), camera_cls=FakeCamera)
    assert ("V01", "4 of 5 frames,", "filmed again") in said
    assert (out / "V01_sensor" / "f_00004.png").exists()


def test_the_manifest_keeps_the_shots_of_earlier_runs_into_the_folder(tmp_path):
    for sid in ("V01", "V02"):
        args, log_path = shot_args(tmp_path, "--ids", sid)
        film(args, new_game(tmp_path, log_path))
    manifest = json.loads((tmp_path / "out" / "manifest.json").read_text(encoding="utf-8"))
    assert sorted(manifest["shots"]) == ["V01", "V02"] and manifest["summary"]["ids"] == ["V02"]
    tagged = json.loads((tmp_path / "out" / "cams_shots.manifest.json").read_text(encoding="utf-8"))
    assert sorted(tagged["shots"]) == ["V02"]


def test_shots_takes_only_a_supersample_factor_of_1_or_2(capsys):
    for ss in (1, 2):
        assert cli.parse_args(["shots", "--list", "x.json", "--userfolder", "u", "--ss", str(ss)]).ss == ss
    for ss in (3, 4):
        with pytest.raises(SystemExit):
            cli.parse_args(["shots", "--list", "x.json", "--userfolder", "u", "--ss", str(ss)])
        assert "argument --ss: invalid choice" in capsys.readouterr().err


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


def test_the_png16_format_writes_16_bit_bgr_through_opencv(tmp_path, monkeypatch):
    calls = []

    def imwrite(name, a, params):
        calls.append((a, params))
        Path(name).write_bytes(a.tobytes())
        return True

    monkeypatch.setitem(sys.modules, "cv2", SimpleNamespace(imwrite=imwrite, IMWRITE_PNG_COMPRESSION=16))
    img = np.zeros((4, 4, 3), np.uint8)
    img[..., 0] = 255
    Image.fromarray(img).save(tmp_path / "red.png")
    md5 = supersample.ss_frame(tmp_path / "red.png", tmp_path / "f_00000.png", fmt="png16")
    (a, params), = calls
    assert a.dtype == np.uint16 and a.shape == (2, 2, 3) and params == [16, 3]
    assert (a[..., 2] == 65535).all() and (a[..., :2] == 0).all()
    assert md5 == take.file_md5(tmp_path / "f_00000.png")
    assert not (tmp_path / "red.png").exists() and not list(tmp_path.glob("*.part.*"))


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


def fake_ffmpeg(frames=None, cmds=None):
    def run(cmd, check):
        assert check
        if cmds is not None:
            cmds.append(cmd)
        if "-frames:v" in cmd:
            k = int(re.search(r"eq\(n\\,(\d+)\)", cmd[cmd.index("-vf") + 1]).group(1))
            if frames is None or k < frames[Path(cmd[cmd.index("-i") + 1]).stem]:
                Image.new("RGB", (64, 36)).save(cmd[-1])
    return run


def shot_folders(src, counts, film=None, ext="jpg"):
    for sid, n in counts.items():
        (src / sid).mkdir(parents=True)
        for i in range(n):
            Image.new("RGB", (16, 9)).save(src / sid / f"f_{i:05d}.{ext}")
        if film is not None:
            (src / sid / "film.json").write_text(json.dumps(film[sid]), encoding="utf-8")


def picks_of(cmds):
    picks = {}
    for c in cmds:
        if "-frames:v" in c:
            k = int(re.search(r"eq\(n\\,(\d+)\)", c[c.index("-vf") + 1]).group(1))
            picks.setdefault(Path(c[c.index("-i") + 1]).stem, []).append(k)
    return picks


def test_encode_reads_the_mode_and_fps_of_each_folder_from_its_film_json(tmp_path):
    src = tmp_path / "src"
    films = {"V01": {"mode": "gopro", "fps": 50}, "A_1": {"mode": "driver", "fps": 25},
             "A_1_sensor": {"mode": "driver", "fps": 25}}
    shot_folders(src, dict.fromkeys(films, 1), films, "png")
    (src / "manifest.json").write_text(json.dumps({"shots": {"A": {"mode": "gopro", "fps": 100}}}), encoding="utf-8")
    cmds = []
    encode.encode(src, tmp_path / "enc", cols=2, run=fake_ffmpeg(None, cmds), say=lambda *a: None)
    mp4 = {Path(c[-1]).stem: c for c in cmds if c[-1].endswith(".mp4")}
    assert mp4["V01"][mp4["V01"].index("-framerate") + 1] == "50"
    assert "lenscorrection" in mp4["V01"][mp4["V01"].index("-vf") + 1]
    for name in ("A_1", "A_1_sensor"):
        assert mp4[name][mp4[name].index("-framerate") + 1] == "25"
        assert mp4[name][mp4[name].index("-vf") + 1] == "vignette=angle=PI/4.2"


def test_the_contact_sheet_picks_frames_inside_each_shot_and_labels_them_at_its_fps(tmp_path, monkeypatch):
    src = tmp_path / "src"
    counts = {"V01": 51, "V02": 3}
    shot_folders(src, counts, dict.fromkeys(counts, {"mode": "chase", "fps": 50}))
    labels = []
    text = ImageDraw.ImageDraw.text
    monkeypatch.setattr(ImageDraw.ImageDraw, "text",
                        lambda self, xy, s, *a, **k: labels.append(s) or text(self, xy, s, *a, **k))
    cmds = []
    encode.encode(src, tmp_path / "enc", cols=3, run=fake_ffmpeg(counts, cmds), say=lambda *a: None)
    assert picks_of(cmds) == {"V01": [0, 25, 50], "V02": [0, 1, 2]}
    assert {"frame 25 (0.50 s)", "frame 50 (1.00 s)", "frame 2 (0.04 s)"} <= set(labels)


def test_the_contact_sheet_stops_when_ffmpeg_gives_no_thumbnail(tmp_path):
    shot_folders(tmp_path / "src", {"V01": 3})
    with pytest.raises(SystemExit, match="V01: ffmpeg gave no frame 1 of 3"):
        encode.encode(tmp_path / "src", tmp_path / "enc", cols=3, run=fake_ffmpeg({"V01": 1}), say=lambda *a: None)


def test_a_one_column_contact_sheet_takes_the_middle_frame(tmp_path):
    assert encode.sheet_picks(7, 1) == [3] and encode.sheet_picks(1, 1) == [0]
    shot_folders(tmp_path / "src", {"V01": 7})
    cmds = []
    encode.encode(tmp_path / "src", tmp_path / "enc", cols=1, run=fake_ffmpeg({"V01": 7}, cmds), say=lambda *a: None)
    assert picks_of(cmds) == {"V01": [3]}
    assert Image.open(tmp_path / "enc" / "contact_sheet.jpg").size == (encode.THUMB[0] + encode.LABEL_W,
                                                                         encode.THUMB[1])
    with pytest.raises(SystemExit, match="--cols is 0"):
        encode.encode(tmp_path / "src", tmp_path / "enc", cols=0, run=fake_ffmpeg(), say=lambda *a: None)


def test_flicker_test_with_seq_renders_each_frame_at_its_own_fov(tmp_path):
    shots_dir = tmp_path / "film"
    shots_dir.mkdir()
    recs = [{"i": i, "fov_x": 40.0 + 10.0 * i, "cam": [[0, 0, 0], [1, 0, 0], [0, 0, 1]]} for i in range(3)]
    (shots_dir / "V01.frames.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    args = cli.parse_args(["flicker-test", "--userfolder", str(tmp_path / "user"), "--film", str(shots_dir),
                           "--shot", "V01", "--frame", "0", "--n", "3", "--seq", "--variants", "still",
                           "--res", "64x36", "--out", str(tmp_path / "out")])
    game = TakeGame(tmp_path / "user", None, "")
    res = flicker.flicker_test(game, args, say=lambda *a: None, setup=lambda *a: None)
    fovs = [float(re.search(r"fov = ([\d.]+),", c).group(1)) for c in game.code if "takeScreenshot" in c]
    assert fovs == pytest.approx([geometry.fov_y_from_x(f, 64, 36) for f in (40.0, 50.0, 60.0)], abs=1e-4)
    assert len(res["still"]["sky"]) == 3 and game.closed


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
