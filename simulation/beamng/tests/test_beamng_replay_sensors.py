"""Tests of the replay's sensor positions: the readings move to the ref node, and the path gap and the game capture
use the GPS antenna point (simulation/beamng/replay/sensors.py, game.py, capture.py and __main__.py)."""
import io
import json
import math

import numpy as np
import pytest

from beamng.replay import __main__ as replay
from beamng.replay import capture, game, geo, sensors

ANTENNA = (-0.10, 0.11)
FAR = (0.88, 0.17)  # the puck by the dash, for a large lever arm
GOPRO = (-0.092, 0.035)
CONST = {"lock_deg": 120.0, "final_drive": 3.31, "wheel_radius_m": 0.2045, "deadzone": [0.09, 0.74],
         "pedal_map": [i / 10 for i in range(11)], "exponent": 1.5, "torque_curve": [[0.0, 210.0], [6000.0, 210.0]],
         "full_pedal_decel": 28.0}
GEOREF = {"origin_lat_deg": 30.1391189, "origin_lon_deg": -97.6345131, "x_axis_bearing_deg": 179.68}


class Placement:
    x, y, yaw = -500.0, 200.0, 0.5

    def apply(self, px, py):
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return self.x + c * px - s * py, self.y + s * px + c * py


def _sideslip(vx, vy):
    """Heading minus course of a velocity in the car's axes, in deg."""
    return -np.degrees(np.arctan2(vy, vx))


def test_the_1208_sensors_sit_where_the_cad_and_the_camera_fit_put_them_from_the_ref_node():
    assert sensors.ref_node_x() == pytest.approx(-0.92)
    hoop = sensors.from_ref_node(sensors.SENSOR_SETS["drive_day_1208_main_hoop"], sensors.ref_node_x())
    puck = sensors.from_ref_node(sensors.SENSOR_SETS["drive_day_1208_dash_puck"], sensors.ref_node_x())
    assert hoop["gps"] == pytest.approx(ANTENNA) and puck["gps"] == pytest.approx(FAR)
    assert hoop["speed"] == puck["speed"] == pytest.approx(GOPRO)
    assert next(iter(sensors.SENSOR_SETS)) == "drive_day_1208_main_hoop"


def test_ref_node_velocity_undoes_the_lever_arms_of_a_rigid_car():
    rng = np.random.default_rng(3)
    vx, vy = rng.uniform(4.0, 20.0, 200), rng.uniform(-3.0, 3.0, 200)
    r = rng.uniform(-2.5, 2.5, 200)
    ax, ay = sensors.point_velocity(vx, vy, r, ANTENNA)
    gx, gy = sensors.point_velocity(vx, vy, r, GOPRO)
    got = sensors.ref_node_velocity(np.hypot(gx, gy), _sideslip(ax, ay), r, ANTENNA, GOPRO)
    np.testing.assert_allclose(got, (vx, vy), atol=1e-9)
    fx, fy = sensors.point_velocity(vx, vy, r, FAR)
    got = sensors.ref_node_velocity(np.hypot(gx, gy), _sideslip(fx, fy), r, FAR, GOPRO)
    np.testing.assert_allclose(got, (vx, vy), atol=1e-9)
    # Points at the ref node change nothing.
    speed, beta, fwd = sensors.ref_node_motion(np.hypot(vx, vy), _sideslip(vx, vy), r, (0, 0), (0, 0))
    np.testing.assert_allclose((speed, beta, fwd), (np.hypot(vx, vy), _sideslip(vx, vy), vx), atol=1e-9)


def test_a_sensor_off_the_ref_node_reads_a_turn_as_more_speed_and_sideslip_of_the_other_sign():
    # A tight right turn with no ref node sideslip: 6 m/s at 2.2 rad/s.
    for point, more_speed, beta_deg in ((FAR, 0.11, 16.9), (ANTENNA, 0.041, -2.0)):
        ax, ay = sensors.point_velocity(6.0, 0.0, -2.2, point)
        assert math.hypot(ax, ay) / 6.0 - 1 == pytest.approx(more_speed, abs=0.005)
        assert _sideslip(ax, ay) == pytest.approx(beta_deg, abs=0.1)
        speed, beta, fwd = sensors.ref_node_motion(math.hypot(ax, ay), _sideslip(ax, ay), -2.2, point, point)
        assert (float(speed), float(beta), float(fwd)) == pytest.approx((6.0, 0.0, 6.0), abs=1e-9)


def test_without_a_sideslip_the_ref_node_moves_along_the_car():
    gx, gy = sensors.point_velocity(8.0, 0.0, 1.5, GOPRO)
    speed, beta, fwd = sensors.ref_node_motion(math.hypot(gx, gy), math.nan, 1.5, ANTENNA, GOPRO)
    assert float(speed) == pytest.approx(8.0) and float(fwd) == pytest.approx(8.0) and math.isnan(beta)


def test_without_a_yaw_rate_the_speed_and_sideslip_stay_as_measured():
    # read_table reads a blank yaw rate cell as nan.
    for course_point, speed_point in (((0.0, 0.0), (0.0, 0.0)), (ANTENNA, GOPRO)):
        speed, beta, fwd = sensors.ref_node_motion(np.array([8.0, 8.0]), np.array([5.0, 5.0]),
                                                   np.array([math.nan, 0.0]), course_point, speed_point)
        np.testing.assert_allclose(speed, 8.0)
        np.testing.assert_allclose(beta, 5.0)
        np.testing.assert_allclose(fwd, 8.0 * math.cos(math.radians(5.0)))
    table = {"speed_mps": np.array([8.0]), "sideslip_deg": np.array([5.0]), "yaw_rate_radps": np.array([math.nan])}
    replay.to_ref_node(table, None)
    assert table["speed_mps"] == pytest.approx([8.0]) and table["sideslip_deg"] == pytest.approx([5.0])


def _turn_table(path, vx=8.0, vy=-0.5, r=1.2):
    t = np.arange(0.0, 30.0, 0.01)
    ax, ay = sensors.point_velocity(vx, vy, r, ANTENNA)
    gx, gy = sensors.point_velocity(vx, vy, r, GOPRO)
    beta = np.where((t > 10.0) & (t < 11.0), _sideslip(ax, ay) + 15.0, _sideslip(ax, ay))
    cols = {"t_s": t, "speed_mps": np.full_like(t, math.hypot(gx, gy)), "yaw_rate_radps": np.full_like(t, r),
            "ay_mps2": np.zeros_like(t), "handwheel_deg": np.full_like(t, 20.0),
            "motor_torque_nm": np.full_like(t, 105.0), "brake_pressure_psi": np.zeros_like(t),
            "motor_rpm": np.full_like(t, 1500.0), "sideslip_deg": beta}
    lines = [",".join(cols)] + [",".join(f"{cols[c][i]:.6f}" for c in cols) for i in range(len(t))]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return math.hypot(vx, vy), _sideslip(vx, vy), _sideslip(ax, ay)


def test_prepare_writes_the_ref_node_speed_sideslip_and_slip_and_keeps_the_gps_sideslip(tmp_path):
    speed, beta, beta_gps = _turn_table(tmp_path / "table.csv")
    meta = replay.prepare(tmp_path / "table.csv", tmp_path / "out", const=CONST,
                          points={"gps": ANTENNA, "speed": GOPRO})
    ref = replay.read_reference(tmp_path / "out" / "reference.csv")
    calm = ref["t_s"] < 9.0
    assert ref["speed_mps"][calm] == pytest.approx(speed, abs=1e-3)
    assert ref["sideslip_deg"][calm] == pytest.approx(beta, abs=0.01)
    assert ref["sideslip_gps_deg"][calm] == pytest.approx(beta_gps, abs=0.01)
    # The rear wheels roll at the forward speed, 8 m/s, not at the 8.02 m/s size of the velocity.
    wheel = 1500.0 * 2 * math.pi / 60 / CONST["final_drive"] * CONST["wheel_radius_m"]
    assert ref["rear_slip"][calm] == pytest.approx(wheel / 8.0 - 1, abs=1e-3)
    assert meta["windows"][0]["speed_mps"] == pytest.approx(speed, abs=1e-3)
    saved = json.loads((tmp_path / "out" / "windows.json").read_text())
    assert saved["sensors_from_ref_node_m"] == {"gps": list(ANTENNA), "speed": list(GOPRO)}
    assert game.gps_antenna(saved) == ANTENNA and game.gps_antenna({}) == (0.0, 0.0)


def test_main_prepare_uses_the_1208_sensors_unless_told_none(tmp_path, monkeypatch):
    _turn_table(tmp_path / "table.csv")
    monkeypatch.setattr(replay, "model_constants", lambda: CONST)
    for args, want in (([], ANTENNA), (["--sensors", "none"], (0.0, 0.0))):
        out = tmp_path / f"o{len(args)}"
        replay.main(["prepare", "--table", str(tmp_path / "table.csv"), "--out", str(out), *args],
                    stdout=io.StringIO())
        assert game.gps_antenna(json.loads((out / "windows.json").read_text())) == pytest.approx(want)


def test_main_gap_takes_the_antenna_from_the_folder_or_from_the_command_line(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(game, "gap_table", lambda data, runs, names, antenna: seen.append(antenna) or {})
    (tmp_path / "w").mkdir()
    (tmp_path / "w" / "windows.json").write_text(json.dumps({"windows": [], "sensors_from_ref_node_m":
                                                             {"gps": list(ANTENNA)}}))
    for extra in ([], ["--antenna", "0.88,0.17"]):
        replay.main(["gap", "--viewer-data", str(tmp_path), "--windows", str(tmp_path / "w"), *extra,
                     f"a={tmp_path}"], stdout=io.StringIO())
    assert seen == [ANTENNA, FAR]
    with pytest.raises(SystemExit):
        replay.main(["gap", "--viewer-data", str(tmp_path), "--windows", str(tmp_path / "w"), "--antenna", "1",
                     f"a={tmp_path}"], stdout=io.StringIO())


def _circle(t, speed=8.0, radius=12.0, heading0=0.3):
    h = heading0 + speed / radius * t
    return {"t_s": t, "t": t, "x": radius * (np.sin(h) - math.sin(heading0)),
            "y": -radius * (np.cos(h) - math.cos(heading0)), "heading": h}


def test_path_gap_compares_the_model_antenna_with_the_gps():
    t = np.arange(-1.0, 4.0, 0.01)
    model = _circle(t)
    gps = dict(model)
    gps["x"], gps["y"] = geo.offset_point(model["x"], model["y"], model["heading"], *ANTENNA)
    assert all(g == pytest.approx(0.0, abs=1e-6) for g in game.path_gap(model, gps, antenna=ANTENNA).values())
    # Scored at the ref node, the same motion shows the lever arm's chord: 2 d sin(dpsi / 2).
    for point in (ANTENNA, FAR):
        gps["x"], gps["y"] = geo.offset_point(model["x"], model["y"], model["heading"], *point)
        d = math.hypot(*point)
        for t_s, g in game.path_gap(model, gps).items():
            assert g == pytest.approx(2 * d * math.sin(8.0 / 12.0 * t_s / 2), abs=1e-3)


def test_the_capture_puts_the_gps_on_the_antenna_and_the_car_under_it(tmp_path):
    pose = (12.0, -40.0, 1.9)
    ax, ay, yaw = capture.antenna_pose(pose, ANTENNA)
    assert math.hypot(ax - 12.0, ay + 40.0) == pytest.approx(math.hypot(*ANTENNA)) and yaw == 1.9
    origin = {"lat": 30.1395, "lon": -97.6350}
    placement = capture.start_placement(GEOREF, origin, {"x": 0.0, "y": 0.0, "heading": 0.7}, (ax, ay, yaw))
    x, y = geo.LevelMap(GEOREF, placement).from_enu(np.array([0.0]), np.array([0.0]), origin["lat"], origin["lon"])
    assert (x[0], y[0]) == pytest.approx((ax, ay), abs=1e-6)
    # The state start puts the ref node under the GPS start, so the car's antenna sits on it.
    t = np.arange(-1.0, 3.0, 0.04)
    data = {"name": "w1", "start_clip_s": 100.0, "end_clip_s": 103.5, "origin": {"lat": 30.0, "lon": -97.0},
            "real": {"t": list(t), "x": list(10 * t), "y": [0.0] * len(t), "heading_deg": [0.0] * len(t)},
            "context": {"x": [-50.0, 50.0], "y": [0.0, 0.0]}}
    (tmp_path / "w1.json").write_text(json.dumps(data), encoding="utf-8")
    georef = {"origin_lat_deg": 30.0, "origin_lon_deg": -97.0, "x_axis_bearing_deg": 90.0}
    plan = capture.window_plan(tmp_path / "w1.json", georef, Placement(), 0.5, ANTENNA)
    sx, sy, sh = plan["start"]
    gx, gy = geo.offset_point(sx, sy, sh, *ANTENNA)
    assert (float(gx), float(gy)) == pytest.approx((float(np.interp(-0.5, t, plan["x"])),
                                                    float(np.interp(-0.5, t, plan["y"]))), abs=1e-6)
    np.testing.assert_allclose(np.hypot(plan["x"] - plan["ref_x"], plan["y"] - plan["ref_y"]), math.hypot(*ANTENNA))


def test_the_real_peak_slip_skips_a_spin_as_the_model_one_does():
    from beamng.replay import core

    t = np.arange(0.0, 10.0, 0.01)
    spin = (t > 6.0) & (t < 7.0)
    real = {"t_s": t, "speed_mps": np.full_like(t, 9.0), "yaw_rate_radps": np.full_like(t, 2.0),
            "sideslip_deg": np.where(spin, 88.0, 5.0), "rear_slip": np.where(spin, 6.0, 0.4)}
    m = core.real_metrics(real, {"start": 2.0, "end": 8.0, "events": []})
    assert m["peak_slip"] == pytest.approx(0.4) and m["peak_sideslip"] == pytest.approx(88.0)
