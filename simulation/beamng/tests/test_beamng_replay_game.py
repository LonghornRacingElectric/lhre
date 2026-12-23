"""Tests of the replay's start-state runs, path gap and level map (simulation/beamng/replay/game.py and geo.py)."""
import json
import math

import numpy as np
import pytest

from beamng import paths
from beamng.drive import maneuvers
from beamng.replay import core, game, geo
from beamng.replay import __main__ as cli

MANEUVER_LUA = paths.BEAMNG / "lua" / "vehicle" / "extensions" / "lhr_orion" / "maneuver.lua"


def _reference(t, speed=10.0, yaw=0.5, slip_deg=2.0, rear=0.1):
    n = len(t)
    return {"t_s": t, "speed_mps": np.full(n, speed), "yaw_rate_radps": np.full(n, yaw),
            "sideslip_deg": np.full(n, slip_deg), "rear_slip": np.full(n, rear)}


def test_enu_and_latlon_are_inverse_and_scale_by_the_earth_radius():
    e, n = geo.enu(30.001, -97.0, 30.0, -97.0)
    assert e == pytest.approx(0.0) and n == pytest.approx(math.radians(0.001) * geo.EARTH_R_M)
    lat, lon = geo.latlon(123.0, -45.0, 30.0, -97.0)
    assert geo.enu(lat, lon, 30.0, -97.0) == pytest.approx((123.0, -45.0))


@pytest.mark.parametrize("bearing", [0.0, 90.0, 179.68, 270.0])
def test_course_frame_x_axis_points_along_its_bearing(bearing):
    b = math.radians(bearing)
    # One metre along the bearing (clockwise from north) is (sin b, cos b) east and north.
    x, y = geo.enu_to_course(math.sin(b), math.cos(b), bearing)
    assert (x, y) == pytest.approx((1.0, 0.0), abs=1e-12)
    # Its left is the bearing less 90 deg.
    x, y = geo.enu_to_course(-math.cos(b), math.sin(b), bearing)
    assert (x, y) == pytest.approx((0.0, 1.0), abs=1e-12)


class Shift:
    """A placement: (x, y) + R(yaw) p, as course/areas.py Placement.apply."""

    def __init__(self, x, y, yaw):
        self.x, self.y, self.yaw = x, y, yaw

    def apply(self, px, py):
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return self.x + c * px - s * py, self.y + s * px + c * py


def test_level_map_puts_the_georeference_origin_at_the_placement_and_keeps_headings_consistent():
    georef = {"origin_lat_deg": 30.0, "origin_lon_deg": -97.0, "x_axis_bearing_deg": 120.0}
    m = geo.LevelMap(georef, Shift(-500.0, 200.0, 1.0))
    x, y = m.from_latlon(30.0, -97.0)
    assert (x[0], y[0]) == pytest.approx((-500.0, 200.0))
    # A step along an east-north heading moves the level point along the mapped heading.
    h = 0.7
    lat, lon = geo.latlon([0.0, math.cos(h)], [0.0, math.sin(h)], 30.0005, -97.0003)
    x, y = m.from_latlon(lat, lon)
    # The two flat-earth origins differ by 60 m, so the scales differ a little: 1e-5 rad.
    turn = math.atan2(y[1] - y[0], x[1] - x[0]) - float(m.heading(h))
    assert math.remainder(turn, 2 * math.pi) == pytest.approx(0.0, abs=1e-5)
    ex, ey = m.from_enu([1.0], [2.0], 30.0005, -97.0003)
    lat, lon = geo.latlon(1.0, 2.0, 30.0005, -97.0003)
    assert (ex[0], ey[0]) == pytest.approx(tuple(v[0] for v in m.from_latlon(lat, lon)))


def test_rigid_to_pose_and_offset_point():
    x, y, h = geo.rigid_to_pose([1.0, 2.0], [0.0, 0.0], [0.0, 0.0], 10.0, 5.0, math.pi / 2)
    assert x == pytest.approx([10.0, 10.0]) and y == pytest.approx([5.0, 6.0]) and h == pytest.approx([math.pi / 2] * 2)
    assert geo.offset_point(0.0, 0.0, math.pi / 2, 1.0, 0.5) == pytest.approx((-0.5, 1.0))


def test_start_state_takes_the_reference_at_the_warmup_start_and_limits_the_rear_slip():
    t = np.arange(0.0, 10.0, 0.01)
    ref = _reference(t, rear=3.0)
    ref["speed_mps"] = 5.0 + t
    ref["sideslip_deg"][:] = np.nan
    s = game.start_state(ref, 4.5)
    assert s == {"speed_mps": pytest.approx(9.5), "sideslip_deg": 0.0, "yaw_rate_radps": 0.5, "wheel_spin": True,
                 "rear_slip": game.REAR_SLIP_LIMITS[1]}
    assert not game.start_state(ref, 4.5, wheel_spin=False)["wheel_spin"]


def test_dead_reckoned_reference_drives_the_real_arc():
    t = np.arange(0.0, 10.0, 0.01)
    t_out, x, y, h, v = game.dead_reckoned_reference(_reference(t, speed=10.0, yaw=0.5, slip_deg=0.0), 5.0, 1.0,
                                                     3.0, 4.0, 0.2)
    assert t_out[0] == pytest.approx(-1.0) and t_out[-1] == pytest.approx(0.0, abs=1e-9)
    assert h[-1] - h[0] == pytest.approx(0.5, rel=1e-3) and v == pytest.approx(10.0)
    # A circle of radius 20 m: the chord of 0.5 rad.
    assert math.hypot(x[-1] - 3.0, y[-1] - 4.0) == pytest.approx(2 * 20.0 * math.sin(0.25), rel=1e-3)
    text = game.reference_csv(t_out, x, y, h, v)
    assert text.startswith("t_s,x_m,y_m,heading_rad,speed_mps\n-1.000,3.0000,4.0000,0.20000,10.000\n")


def _log(t0, t1):
    rows = [",".join(maneuvers.PLAYBACK_COLUMNS) + ",speed_mps"]
    rows += [f"{t:.3f},0.1,2,0.2,2,0,9" for t in np.arange(t0, t1, 0.04)]
    return "\n".join(rows) + "\n"


def test_window_inputs_need_a_log_that_covers_the_warmup():
    w = {"name": "w1", "start": 10.0, "end": 12.0}
    text = game.window_inputs(_log(8.0, 12.5), w, 1.5)
    assert float(text.splitlines()[1].split(",")[0]) <= 8.5 and text.splitlines()[0] == ",".join(maneuvers.PLAYBACK_COLUMNS)
    with pytest.raises(ValueError, match="--pad-s"):
        game.window_inputs(_log(9.5, 12.5), w, 1.5)


def test_lead_in_run_carries_the_start_state_and_a_reference_only_when_it_follows():
    w = {"name": "w1", "start": 10.0, "end": 12.0}
    state = {"speed_mps": 9.0, "sideslip_deg": 1.0, "yaw_rate_radps": 0.3, "wheel_spin": True, "rear_slip": 0.1}
    open_run = game.lead_in_run(w, 0.5, state)
    assert open_run.params["lead_in"]["duration_s"] == 0.5 and "csv" not in open_run.params["lead_in"]
    assert open_run.params["start_state"] == state and open_run.params["steer"] == {"mode": "playback"}
    assert open_run.params["lead_in"]["prime_s"] > 0 and open_run.params["lead_in"]["floor_s"] > 0
    follow = game.lead_in_run(w, 1.5, state, follow=True, lateral_gain=0.1)
    assert follow.params["lead_in"]["csv"].endswith("playback-w1.lead_in.csv")
    assert follow.params["lead_in"]["lateral_gain"] == 0.1 and follow.params["lead_in"]["heading_gain"] == 2.0


def test_lead_in_run_needs_a_warmup_of_0_s_or_more():
    w = {"name": "w1", "start": 10.0, "end": 12.0}
    state = {"speed_mps": 9.0, "sideslip_deg": 1.0, "yaw_rate_radps": 0.3, "wheel_spin": True}
    assert game.lead_in_run(w, 0.0, state).params["lead_in"]["duration_s"] == 0.0
    for bad in (-0.1, math.nan, math.inf):
        with pytest.raises(ValueError, match="warm-up must be 0 s or more"):
            game.lead_in_run(w, bad, state)


def test_a_followed_lead_in_needs_a_warmup_of_one_reference_step():
    # A shorter warm-up gives a one-row reference CSV, which maneuver.lua's loadColumns rejects in the game.
    w = {"name": "w1", "start": 10.0, "end": 12.0}
    state = {"speed_mps": 9.0, "sideslip_deg": 1.0, "yaw_rate_radps": 0.3, "wheel_spin": True}
    for short in (0.0, 0.005):
        with pytest.raises(ValueError, match="--follow needs a warm-up of 0.01 s or more"):
            game.lead_in_run(w, short, state, follow=True)
    assert game.lead_in_run(w, 0.0, state).params["lead_in"]["duration_s"] == 0.0
    step = game.REFERENCE_DT_S
    assert game.lead_in_run(w, step, state, follow=True).params["lead_in"]["duration_s"] == step
    # The shortest warm-up that passes gives the 2 rows that loadColumns needs.
    real = {"t_s": np.array([0.0, 20.0]), "speed_mps": np.array([9.0, 9.0]), "yaw_rate_radps": np.zeros(2),
            "sideslip_deg": np.zeros(2)}
    path = game.dead_reckoned_reference(real, 10.0, step, 0.0, 0.0, 0.0)
    assert len(game.reference_csv(*path).splitlines()) == 1 + 2


def test_lua_has_the_start_state_and_the_warmup():
    lua = MANEUVER_LUA.read_text(encoding="utf-8")
    for key in ("setBodyMotion", "spinWheels", "w.treadNodes", "applyForceVector", "getNodeMass", "outputAV1",
                "cumulativeGearRatio", 'enterPhase("lead_in")', "leadInCommand", "loadLeadIn", "params.lead_in.csv",
                "if not run.leadRef then return st, stf, th, thf, br end", "run.injectAt", "li.throttle_floor",
                "chassisCentre()"):
        assert key in lua, key
    # Node positions are relative to the car. A world position in the same sum breaks far from the level origin.
    start = lua.index("local function spinWheels")
    assert "getPositionXYZ" not in lua[start:lua.index("local function leadInCommand")]
    for key in ():
        assert key in lua, key


def _track(t, speed=10.0, radius=None, heading0=0.0):
    if radius is None:
        return {"t_s": t, "t": t, "x": speed * t * math.cos(heading0), "y": speed * t * math.sin(heading0),
                "heading": np.full_like(t, heading0)}
    h = heading0 + speed / radius * t
    return {"t_s": t, "t": t, "x": radius * (np.sin(h) - math.sin(heading0)),
            "y": -radius * (np.cos(h) - math.cos(heading0)), "heading": h}


def test_path_gap_is_zero_for_the_same_motion_anywhere_and_grows_with_a_speed_error():
    t = np.arange(-1.0, 4.0, 0.04)
    real = _track(t, radius=15.0)
    model = _track(np.arange(-0.5, 3.5, 0.01), radius=15.0)
    model["x"], model["y"], model["heading"] = geo.rigid_to_pose(model["x"], model["y"], model["heading"],
                                                                  100.0, -20.0, 2.0, at=50)
    assert all(g == pytest.approx(0.0, abs=1e-6) for g in game.path_gap(model, real).values())
    fast = _track(np.arange(0.0, 3.5, 0.01), speed=11.0)
    gaps = game.path_gap(fast, _track(t, speed=10.0))
    assert [gaps[k] for k in (1.0, 2.0, 3.0)] == pytest.approx([1.0, 2.0, 3.0], abs=1e-6)


def test_path_gap_is_nan_past_the_end_or_before_the_start():
    t = np.arange(0.0, 2.5, 0.01)
    gaps = game.path_gap(_track(t), _track(np.arange(-1.0, 4.0, 0.04)))
    assert gaps[2.0] == pytest.approx(0.0, abs=1e-9) and math.isnan(gaps[3.0])
    late = _track(np.arange(0.2, 3.0, 0.01))
    assert all(math.isnan(g) for g in game.path_gap(late, _track(t)).values())


def test_path_gap_skips_the_real_headings_that_are_missing():
    # The replay viewer writes null headings where it has no GPS yet, and viewer_real reads them as nan.
    t = np.arange(-1.0, 4.0, 0.04)
    real = _track(t, radius=15.0)
    real["heading"] = np.where(t < -0.5, np.nan, real["heading"])
    model = _track(np.arange(-0.5, 3.5, 0.01), radius=15.0)
    assert all(g == pytest.approx(0.0, abs=1e-6) for g in game.path_gap(model, real).values())
    h = geo.unwrap([math.nan, 3.1, -3.1, math.nan])
    assert math.isnan(h[0]) and h[2] == pytest.approx(2 * math.pi - 3.1) and math.isnan(h[3])


def _write_run(path, track):
    lines = ["t_s,x_m,y_m,heading_rad"]
    lines += [f"{a:.3f},{b:.4f},{c:.4f},{d:.5f}" for a, b, c, d in zip(track["t_s"], track["x"], track["y"],
                                                                       track["heading"], strict=True)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_gap_table_takes_the_median_over_the_windows_with_a_run(tmp_path):
    t = np.arange(-1.0, 4.0, 0.04)
    data = tmp_path / "data"
    data.mkdir()
    for name in ("w1", "w2"):
        real = _track(t)
        (data / f"{name}.json").write_text(json.dumps({"real": {"t": list(t), "x": list(real["x"]),
                                                                "y": list(real["y"]),
                                                                "heading_deg": [0.0] * len(t)}}), encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    _write_run(run / "playback-w1.csv", _track(np.arange(0.0, 3.5, 0.01), speed=12.0))
    table = game.gap_table(data, [("fast", run)], ["w1", "w2"])
    assert table["fast"]["windows"] == 1 and table["fast"][2.0] == pytest.approx(4.0, abs=1e-3)
    assert "| fast | 1 | 2.00 | 4.00 | 6.00 |" in cli.gap_md(table)


class FakeBackend:
    def __init__(self):
        self.home = [5.0, 6.0, 0.0, 0.0, 1.0, 0.0]
        self.files = {}
        self.prepared = 0

    def prepare(self, level, model, config):
        self.prepared += 1

    def upload(self, path, text):
        self.files[path] = text


def test_run_windows_uploads_the_inputs_and_the_reference_and_keeps_going_after_a_failed_run(tmp_path, monkeypatch):
    t = np.arange(0.0, 20.0, 0.04)
    win = tmp_path / "win"
    win.mkdir()
    windows = [{"name": "w1", "start": 10.0, "end": 12.0}, {"name": "w2", "start": 14.0, "end": 16.0}]
    (win / "windows.json").write_text(json.dumps({"windows": windows, "constants": {"deadzone": [0.09, 0.74]}}),
                                      encoding="utf-8")
    ref = _reference(t)
    lines = ["t_s,speed_mps,yaw_rate_radps,sideslip_deg,rear_slip"]
    lines += [f"{a:.3f},10,0.5,2,0.1" for a in t]
    (win / "reference.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for w in windows:
        (win / f"{w['name']}.log.csv").write_text(_log(w["start"] - 2.0, w["end"] + 0.5), encoding="utf-8")
    calls = []

    def fake_run(backend, params, out, sidecar, timeout_s):
        calls.append((params, sidecar))
        if params["id"] == "playback-w2":
            raise game.DriveError("spun")
        return out / f"{params['id']}.csv"

    monkeypatch.setattr(game, "run_maneuver", fake_run)
    backend = FakeBackend()
    out = game.run_windows(backend, win, 1.5, tmp_path / "out", follow=True, config="drive_day_1208")
    assert out["w1"].endswith("playback-w1.csv") and out["w2"] == "error: spun"
    params, sidecar = calls[0]
    assert params["start_state"]["speed_mps"] == pytest.approx(ref["speed_mps"][0])
    assert sidecar["config"] == "drive_day_1208" and sidecar["source"]["follow"] and backend.prepared == 2
    assert params["lead_in"]["throttle_floor"] == 0.045
    reference = backend.files[params["lead_in"]["csv"]].splitlines()
    assert reference[1].startswith("-1.500,5.0000,6.0000,1.57080")
    assert backend.files[params["playback"]["csv"]].splitlines()[1].startswith("8.4")


def _run_args(windows, **kw):
    import types

    return types.SimpleNamespace(**{"windows": windows, "warmup_s": 0.5, "out": windows / "out", "follow": False,
                                    "no_wheel_spin": False, "level": "smallgrid", "model": "lhr_orion",
                                    "config": "base", "only": [], **kw})


def _windows_folder(path, names):
    path.mkdir()
    (path / "windows.json").write_text(json.dumps({"windows": [{"name": n} for n in names]}), encoding="utf-8")
    return path


class ClosingBackend:
    def __init__(self, close_error=None):
        self.close_error = close_error
        self.closed = False

    def close(self):
        self.closed = True
        if self.close_error:
            raise game.DriveError(self.close_error)


@pytest.mark.parametrize("names, kw, message", [
    (["w1"], {"only": ["typo"]}, "has no window typo"),
    ([], {}, "has no window at all"),
    (["w1"], {"warmup_s": -0.1}, "the warm-up must be 0 s or more, not -0.1 s"),
    (["w1"], {"warmup_s": 0.0, "follow": True}, "--follow needs a warm-up of 0.01 s or more for the lead-in "
                                                 "reference, not 0 s"),
])
def test_run_command_stops_on_bad_inputs_before_it_opens_the_game(names, kw, message, tmp_path, capsys):
    args = _run_args(_windows_folder(tmp_path / "win", names), **kw)
    assert cli.run_command(args, None, backend_factory=lambda: pytest.fail("the game opened")) == 1
    err = capsys.readouterr().err
    assert err.startswith("python -m beamng.replay: ") and err.endswith(f"{message}\n") and err.count("\n") == 1


@pytest.mark.parametrize("run_error, message", [("BeamNG.tech: lost", "BeamNG.tech: lost"),
                                                (None, "BeamNG.tech: closed")])
def test_run_command_keeps_the_run_error_when_the_close_fails_too(run_error, message, tmp_path, monkeypatch,
                                                                  capsys):
    def run_windows(backend, *args, **kwargs):
        if run_error:
            raise game.DriveError(run_error)
        return {"w1": "playback-w1.csv"}

    monkeypatch.setattr(game, "run_windows", run_windows)
    backend = ClosingBackend("BeamNG.tech: closed")
    args = _run_args(_windows_folder(tmp_path / "win", ["w1"]))
    assert cli.run_command(args, None, backend_factory=lambda: backend) == 1
    assert backend.closed and capsys.readouterr().err == f"python -m beamng.replay: {message}\n"


def test_brake_pedal_ignores_pressure_noise_and_adds_the_regeneration():
    pedal = core.brake_pedal([0.0, 3.0, 100.0, 100.0], 0.02, 20.0, extra_decel=[0.0, 0.0, 0.0, 1.0])
    assert pedal == pytest.approx([0.0, 0.0, 0.1, 0.15])
    assert core.brake_pedal([0.0], 0.02, 20.0, extra_decel=[2.0])[0] == pytest.approx(0.1)
    assert core.brake_pedal([5000.0], 0.02, 20.0)[0] == 1.0
    assert core.regen_decel([-10.0, 5.0], 4.0, 0.2, 400.0) == pytest.approx([0.5, 0.0])


def test_prepare_takes_the_measured_model_braking_and_pads_the_windows(tmp_path):
    t = np.arange(0.0, 30.0, 0.04)
    n = len(t)
    table = tmp_path / "table.csv"
    cols = {"t_s": t, "speed_mps": np.full(n, 10.0), "yaw_rate_radps": np.where((t > 12) & (t < 13), 1.5, 0.0),
            "ay_mps2": np.zeros(n), "handwheel_deg": np.zeros(n), "motor_torque_nm": np.full(n, -10.0),
            "brake_pressure_psi": np.full(n, 100.0), "motor_rpm": np.full(n, 1500.0),
            "sideslip_deg": np.where((t > 12) & (t < 13), 15.0, 0.0)}
    table.write_text(",".join(cols) + "\n" + "\n".join(",".join(f"{cols[k][i]:.4f}" for k in cols)
                                                       for i in range(n)) + "\n", encoding="utf-8")
    const = {"lock_deg": 120.0, "final_drive": 4.0, "wheel_radius_m": 0.2, "deadzone": [0.09, 0.74],
             "pedal_map": [0.0, 1.0], "exponent": 1.0, "torque_curve": [[0, 200], [6000, 200]],
             "full_pedal_decel": 28.0, "mass_kg": 400.0}
    meta = cli.prepare(table, tmp_path / "out", const=const, decel_per_psi=0.02, model_brake_decel=25.0,
                       regen=True, pad_s=2.0)
    assert meta["constants"]["full_pedal_decel"] == 25.0 and const["full_pedal_decel"] == 28.0
    w = meta["windows"][0]
    log = (tmp_path / "out" / f"{w['name']}.log.csv").read_text(encoding="utf-8").splitlines()
    assert float(log[1].split(",")[0]) == pytest.approx(w["start"] - 2.0, abs=0.04)
    # 100 psi at 0.02 plus 0.5 m/s^2 of regeneration, over 25 m/s^2 per unit of brake input.
    assert float(log[1].split(",")[5]) == pytest.approx((2.0 + 0.5) / 25.0, abs=1e-4)


def test_throttle_floor_is_inside_the_vcu_dead_zone():
    assert game.throttle_floor({"deadzone": [0.09, 0.74]}) == 0.045
