import hashlib
import json
import math
import re
from types import SimpleNamespace

import numpy as np
import pytest

from beamng.course import line as course_line
from beamng.course import place as course_place
from beamng.course.layout import load_course
from beamng.drive.backend import DriveError
from beamng.drive.mcp import lua_string
from beamng.generator.jbeam_doc import LUA_DIR
from beamng.humandriver import benchmark, cli, metrics, showcase, take

LUA = LUA_DIR / "vehicle" / "extensions" / (take.EXTENSION_PATH + ".lua")


def decode_long_string(literal):
    match = re.match(r"\[(=*)\[", literal)
    close = "]" + match.group(1) + "]"
    return literal[match.end():literal.index(close, match.end())]


def opts_for(**kw):
    return take.TakeOptions(gains=take.load_gains(), **kw)


# The course data


def test_the_course_data_is_small_text_and_complete():
    total = sum(p.stat().st_size for p in showcase.DATA.iterdir())
    assert total < 200_000
    for p in showcase.DATA.iterdir():
        assert b"\r\n" not in p.read_bytes(), p.name
    course = load_course(showcase.COURSE_FILE)
    assert len(course.cones) == 238
    assert len(showcase.cone_records()) == 238


def test_the_line_is_a_closed_loop_of_half_metre_steps_with_one_run_per_section():
    xy, k, sections = showcase.load_line()
    assert xy.shape == (806, 2) and k.shape == (806,)
    steps = np.hypot(*np.diff(np.vstack([xy, xy[:1]]), axis=0).T)
    assert steps.max() < 0.55 and steps.min() > 0.45
    runs = [sections[0]] + [s for a, s in zip(sections[:-1], sections[1:], strict=True) if s != a]
    named = [s for s in runs if s]
    assert len(named) == len(set(named))
    for section in showcase.SLIDE_SECTIONS:
        assert section in named
    for z in showcase.SLIDE_SETS["showcase"]:
        assert z["tag"] in named


def test_the_lot_frame_and_the_course_placement_agree():
    pl = showcase.placement()
    for u, v in ((0.0, 0.0), (120.75, 70.5), (-3.0, 250.0)):
        assert pl.apply(u, v) == pytest.approx(tuple(showcase.lot_to_world(u, v)), abs=1e-9)
        assert showcase.world_to_lot(*showcase.lot_to_world(u, v)) == pytest.approx([u, v], abs=1e-9)
    eu, ev = showcase.lot_axes()
    w0, w1 = showcase.lot_to_world(0, 0), showcase.lot_to_world(1, 0)
    assert np.r_[w1 - w0, 0.0] == pytest.approx(eu)
    assert eu @ ev == pytest.approx(0.0, abs=1e-12)
    outline = showcase.lot_outline()
    assert outline.shape[1] == 2 and len(outline) > 3


# The speed profile and the slide zones


def circle(radius, n=400):
    a = np.arange(n) * 2 * math.pi / n
    return np.c_[radius * np.cos(a), radius * np.sin(a)]


def test_speed_profile_holds_the_lateral_limit_on_a_circle_and_caps_at_vmax():
    v = showcase.speed_profile(circle(20.0), 8.0, 3.0, 6.0, 30.0, 3.0)
    assert v == pytest.approx(math.sqrt(8.0 * 20.0), rel=1e-3)
    v = showcase.speed_profile(circle(500.0), 8.0, 3.0, 6.0, 25.0, 3.0)
    assert v.max() == pytest.approx(25.0)


def test_speed_profile_keeps_the_drive_and_brake_limits_between_points():
    # A long straight with a tight hairpin at each end.
    straight = np.c_[np.arange(0.0, 100.0, 0.5), np.zeros(200)]
    a = np.linspace(-math.pi / 2, math.pi / 2, 40)
    turn = np.c_[100 + 4 * np.cos(a), 4 + 4 * np.sin(a)]
    back = np.c_[np.arange(100.0, 0.0, -0.5), np.full(200, 8.0)]
    turn2 = np.c_[-4 * np.cos(a), 4 - 4 * np.sin(a)]
    xy = np.vstack([straight, turn, back, turn2])
    ax, brake = 3.0, 6.0
    v = showcase.speed_profile(xy, 9.0, ax, brake, 40.0, 1.0)
    seg = np.hypot(*(np.roll(xy, -1, axis=0) - xy).T)
    dv2 = np.roll(v, -1) ** 2 - v ** 2
    assert (dv2 <= 2 * ax * seg + 1e-9).all()
    assert (-dv2 <= 2 * brake * seg + 1e-9).all()
    assert v.max() < 40.0


def test_slide_zones_mark_only_their_fraction_of_each_section():
    pl = showcase.placement()
    xy, _, sections = showcase.load_line()
    line, _ = showcase.line_arrays(opts_for(room_clip=False), pl)
    m = np.array(line["m"])
    bt = np.array(line["bt"])
    for z in showcase.SLIDE_SETS["showcase"]:
        ix = np.where(sections == z["tag"])[0]
        sel = ix[int(z["lo"] * len(ix)):int(z["hi"] * len(ix))]
        assert (m[sel] == z["mode"]).all()
        assert (bt[sel] == z["beta"]).all()
        assert (m[np.setdiff1d(ix, sel)] == 0).all()
    named = {z["tag"] for z in showcase.SLIDE_SETS["showcase"]}
    assert (m[~np.isin(sections, list(named))] == 0).all()
    off, _ = showcase.line_arrays(opts_for(slides=False, room_clip=False), pl)
    assert not any(off["m"]) and not any(off["eoff"])


def test_the_aim_offset_ramps_in_and_stays_inside_the_room():
    pl = showcase.placement()
    xy, _, _ = showcase.load_line()
    line, _ = showcase.line_arrays(opts_for(room_clip=False), pl)
    eoff = np.array(line["eoff"])
    biggest = max(abs(z["bias"]) for z in showcase.SLIDE_SETS["showcase"])
    assert np.abs(eoff).max() <= biggest + 1e-9
    w = int(round(12.0 / line["ds"])) | 1
    assert np.abs(np.diff(eoff)).max() <= biggest / w + 2e-3
    clipped, _ = showcase.line_arrays(opts_for(room_clip=True), pl)
    room_l, room_r = showcase.side_room(xy)
    e = np.array(clipped["eoff"])
    assert (e <= np.maximum(room_l, 0) + 1e-3).all() and (e >= -np.maximum(room_r, 0) - 1e-3).all()


def straight_line(n=200, step=0.5):
    return np.c_[np.arange(n) * step, np.zeros(n)]


def test_side_room_takes_the_nearest_boundary_cone_on_each_side():
    xy = straight_line()
    cones = [{"x": 50.0, "y": 1.2, "role": "boundary"}, {"x": 50.0, "y": -2.0, "role": "gate"},
             {"x": 50.0, "y": 0.5, "role": "slalom"}]
    rl, rr = showcase.side_room(xy, margin=1.0, cones=cones)
    i = 100
    assert rl[i] == pytest.approx(0.2)
    assert rr[i] == pytest.approx(1.0)
    assert rl[0] == pytest.approx(8.0) and rr[0] == pytest.approx(8.0)


def test_room_push_moves_the_aim_away_from_a_near_cone_and_no_further_than_asked():
    xy = straight_line(400)
    cones = [{"x": 100.0, "y": 0.6, "role": "boundary"}, {"x": 100.0, "y": -5.0, "role": "boundary"}]
    push = showcase.room_push(0.3, 1.3, 0.5, xy=xy, cones=cones)
    assert push[200] < 0
    assert np.abs(push).max() <= 0.3 + 1e-12
    assert push[0] == 0.0
    assert showcase.room_push(0.3, 1.3, 0.5, xy=xy, cones=[]).max() == 0.0


def test_smooth_line_keeps_the_curvature_sign_convention():
    r = 15.0
    a = np.arange(0, 2 * math.pi, 0.5 / r)
    rng = np.random.default_rng(3)
    x = r * np.cos(a) + rng.normal(0, 0.02, len(a))
    y = r * np.sin(a) + rng.normal(0, 0.02, len(a))
    for sign in (1, -1):
        line = {"x": list(x), "y": list(y), "k": [sign / r] * len(a), "ds": 0.5}
        _, shift = showcase.smooth_line(line, 0.75, 1.5)
        assert np.median(line["k"]) == pytest.approx(sign / r, rel=0.02)
        assert shift < 0.15


def test_gsmooth_keeps_a_constant_and_the_mean():
    assert showcase.gsmooth(np.full(50, 2.0), 3.0) == pytest.approx(2.0)
    rng = np.random.default_rng(1)
    a = rng.normal(size=300)
    assert showcase.gsmooth(a, 4.0).mean() == pytest.approx(a.mean(), abs=1e-12)


def test_gsmooth_with_a_window_under_one_point_keeps_the_input():
    a = np.arange(10.0)
    assert showcase.gsmooth(a, 0.1).tolist() == a.tolist()
    assert showcase.gsmooth(a, 0.0).tolist() == a.tolist()
    line, _, smooth = take.driver_line(opts_for(smooth_xy_m=0.01, smooth_k_m=0.0))
    assert len(line["x"]) == len(line["k"]) == 806 and np.isfinite(line["k"]).all() and smooth[1] == 0.0


def test_smoothing_windows_longer_than_the_loop_keep_one_value_per_point():
    a = np.arange(50.0)
    for w in (1, 49, 50, 51, 101, 151):
        assert len(showcase.periodic_mean(a, w)) == 50
    window = [np.take(a, np.arange(i - 25, i + 26), mode="wrap").mean() for i in range(50)]
    assert showcase.periodic_mean(a, 51) == pytest.approx(window)
    assert len(showcase.gsmooth(a, 20.0)) == 50
    xy = circle(5.0, 60)
    v = showcase.speed_profile(xy, 8.0, 3.0, 6.0, 30.0, 100.0)
    assert len(v) == 60 and v == pytest.approx(math.sqrt(8.0 * 5.0), rel=1e-3)
    line, v = showcase.line_arrays(opts_for(k_smooth_m=1000.0), showcase.placement())
    assert len(v) == len(line["v"]) == len(line["a"]) == len(line["x"]) == 806


# The final take


def test_the_defaults_give_the_final_take():
    # drive_b.py --laps 3 --slides --slide-set b12 --room-clip --room-push 0.5 --room-margin 1.8 --brake 6.0
    # --gains-file gains/s1.json, 2026-12-17. Its summary has profile_lap_s 37.34 and these line numbers.
    out = cli.dry_run(opts_for())
    assert out["profile_lap_s"] == pytest.approx(37.34, abs=0.006)
    assert out["line_smooth_corr_maxshift"] == pytest.approx([0.9159695284858573, 0.054837255796816795], rel=1e-6)
    assert out["slide_points"] == 74
    assert out["gains"] == {"th_kick": 0.4, "kick_s": 0.6, "kb": 0.01, "kbd": 0.006, "th_exit": 0.28, "settle_s": 2.5}
    o = take.TakeOptions()
    assert (o.laps, o.brake, o.slide_set, o.room_clip, o.room_push, o.room_margin, o.cones) == \
        (3, 6.0, "showcase", True, 0.5, 1.8, "visual")


def test_load_gains_merges_overrides_over_the_file_and_sets_the_settle_time(tmp_path):
    f = tmp_path / "g.json"
    f.write_text('{"kb": 0.02, "nm_hz": 3.0}', encoding="utf-8")
    assert take.load_gains(f, {"kb": 0.03}, 1.5) == {"kb": 0.03, "nm_hz": 3.0, "settle_s": 1.5}
    assert take.load_gains(None) == {"settle_s": 2.5}


def test_start_code_loads_the_shipped_extension_with_the_params():
    params = {"line": {"x": [1.0]}, "gains": {"kb": 0.01}, "laps": 3, "csv": "a.csv", "status": "a.json"}
    code = take.start_code(params)
    assert code.startswith(f"extensions.load({lua_string(take.EXTENSION_PATH)}) ")
    assert f"extensions.{take.EXTENSION_NAME}.start(jsonDecode(" in code
    literal = code[code.index("jsonDecode(") + len("jsonDecode("):]
    assert json.loads(decode_long_string(literal)) == params


def test_start_pose_is_behind_the_first_point_facing_along_the_line():
    line = {"x": list(np.arange(100) * 0.5), "y": [0.0] * 100, "ds": 0.5}
    x0, y0, yaw = take.start_pose(line, 8.0)
    assert (x0, y0, yaw) == (line["x"][84], 0.0, 0.0)


def test_start_pose_with_no_offset_starts_on_the_first_point(capsys):
    line = {"x": list(np.arange(100) * 0.5), "y": [0.0] * 100, "ds": 0.5}
    assert take.start_pose(line, 0.0) == take.start_pose(line, 0.2) == (0.0, 0.0, 0.0)
    assert take.start_pose(line, 60.0)[0] == line["x"][80]
    assert cli.main(["--dry-run", "--start-back-m", "0"], open_backend=None) == 0
    first, _, _ = take.driver_line(opts_for())
    assert json.loads(capsys.readouterr().out)["start"][:2] == [first["x"][0], first["y"][0]]


# The Lua driver: what Python can check without the game


def lua_text():
    return LUA.read_text(encoding="utf-8")


def test_the_extension_name_resolves_to_the_file_that_the_generator_ships():
    # Mirrors extNameToLuaPath in the game's lua/common/extensions.lua. The generator copies every .lua under LUA_DIR.
    resolved = take.EXTENSION_NAME.replace("__", "#").replace("_", "/").replace("#", "_")
    assert resolved == take.EXTENSION_PATH
    assert LUA.is_file()


def lua_columns():
    block = re.search(r"local COLUMNS = \{(.*?)\}", lua_text(), re.S).group(1)
    return re.findall(r'"(\w+)"', block)


def test_the_log_columns_match_the_values_that_the_driver_writes():
    text = lua_text()
    args = re.search(r"run\.csv:add\((.*?)\)\n", text, re.S).group(1)
    assert len(args.split(",")) == len(lua_columns()) == 34


def test_the_log_has_every_column_that_the_python_tools_read():
    used = {"t_s", "phase", "x_m", "y_m", "heading_rad", "pitch_deg", "speed_mps", "beta_deg", "yaw_rate_radps",
            "ay_mps2", "e_m", "index", "lap", "hw_cmd_deg", "handwheel_deg", "throttle", "brake"}
    assert used <= set(lua_columns())


def test_the_driver_reads_every_line_field_from_python_and_knows_every_shipped_gain():
    text = lua_text()
    start = text[text.index("local function start(params)"):text.index("local function stop()")]
    read = set(re.findall(r"\bL\.(\w+)", start))
    line, _, _ = take.driver_line(opts_for())
    assert read == set(line)
    gains = set(re.findall(r"\bp\.(\w+)", text))
    assert set(take.load_gains()) <= gains


# The runner, on a stand-in game


class FakeGame:
    def __init__(self, statuses=(), csv_text="t_s,phase\n0,0\n", sim_step=True):
        self.log, self.statuses, self.csv_text = [], list(statuses), csv_text
        self.sim_time_s, self.sim_step, self.closed = 0.0, sim_step, None

    def prepare(self, level, model, config):
        self.log.append(("prepare", level, model, config))

    def _ge(self, code):
        self.log.append(("ge", code))
        if code == course_place.stats_code(False):
            return json.dumps({"hits": 0})
        if code.startswith("local g = scenetree.findObject("):
            return "238|0.0000|0.00|0.00"
        return "ok"

    def advance(self, seconds):
        self.log.append(("advance", seconds))
        if self.sim_step:
            self.sim_time_s += seconds

    def fetch(self, path):
        if path.endswith(".csv"):
            return self.csv_text
        # The game's status file keeps the last status that the driver wrote.
        if len(self.statuses) > 1:
            return json.dumps(self.statuses.pop(0))
        return json.dumps(self.statuses[0]) if self.statuses else ""

    def close(self, quit=False):
        self.closed = quit


class DriverGame(FakeGame):
    def __init__(self, end_at_s=None, frozen=False, csv_text="t_s,phase\n0.0,0\n0.01,1\n"):
        super().__init__(csv_text=csv_text)
        self.state, self.file_state, self.t, self.end_at_s, self.frozen = "running", "running", 0.0, end_at_s, frozen
        self.stops, self.written = 0, ""

    def _ge(self, code):
        if code == course_line.vehicle_code(take.STOP_CODE):
            self.stops += 1
            if self.state == "running":
                self.state = "stopped"
        return super()._ge(code)

    def advance(self, seconds):
        super().advance(seconds)
        if not self.frozen:
            self.t += seconds
        if self.state == "running" and self.end_at_s is not None and self.t >= self.end_at_s:
            self.state = "done"
        # As the Lua driver: the log and the end state reach their files only after the run ends.
        if self.state != "running" and self.file_state == "running":
            self.written, self.file_state = self.csv_text, self.state

    def fetch(self, path):
        if path.endswith(".csv"):
            return self.written
        return json.dumps({"state": self.file_state, "t_s": round(self.t, 3)})


@pytest.fixture
def placed(monkeypatch):
    calls = []

    def fake_place(backend, course, placement, area_z, cones=True, visual=False):
        calls.append({"cones": cones, "visual": visual, "n": len(course.cones), "area_z": area_z})
        return {"cones": len(course.cones), "missed": 0, "off_height": 0, "start": None}

    monkeypatch.setattr(take.course_place, "place", fake_place)
    return calls


def test_setup_places_the_course_puts_the_car_on_the_line_and_clears_the_old_log(placed):
    game = FakeGame()
    code, params, info = take.setup(game, opts_for(), "t1")
    assert game.log[0] == ("prepare", showcase.LEVEL, showcase.MODEL, showcase.CONFIG)
    assert placed == [{"cones": True, "visual": True, "n": 238, "area_z": showcase.AREA_Z}]
    ge = [c for kind, c in [x[:2] for x in game.log] if kind == "ge"]
    x0, y0, yaw = take.start_pose(params["line"], 8.0)
    assert ge[1] == course_place.teleport_code(x0, y0, yaw, showcase.AREA_Z + 3.0)
    assert ("advance", 1.0) in game.log and ge[2] == course_place.reset_code()
    assert "FS:removeFile" in ge[3] and lua_string("lhr_orion/humandriver/t1.csv") in ge[3]
    assert params["csv"] == "lhr_orion/humandriver/t1.csv" and params["status"] == "lhr_orion/humandriver/t1.json"
    assert info["cone_check"] == "238|0.0000|0.00|0.00" and info["placed"]["cones"] == 238
    assert code == take.start_code(params)


def test_setup_without_cones_and_without_prepare(placed):
    game = FakeGame()
    take.setup(game, opts_for(cones="none"), "t2", prepare=False)
    assert placed[0]["cones"] is False
    assert not any(x[0] == "prepare" for x in game.log)
    assert not any(x[1].startswith("local g = scenetree") for x in game.log if x[0] == "ge")


def test_run_to_end_stops_at_the_end_state():
    game = FakeGame([{"state": "running", "t_s": 1}, {"state": "running", "t_s": 2}, {"state": "done", "t_s": 3}])
    assert take.run_to_end(game, "s.json")["state"] == "done"


def test_run_to_end_calls_a_frozen_driver_stalled():
    game = FakeGame([{"state": "running", "t_s": 1}] * 12)
    assert take.run_to_end(game, "s.json")["state"] == "stalled"
    assert sum(1 for x in game.log if x[0] == "advance") == take.STALL_POLLS + 1


def test_run_to_end_stops_at_the_time_limit():
    game = FakeGame()
    status = take.run_to_end(game, "s.json", time_limit_s=2.0)
    assert status == {} and game.sim_time_s == pytest.approx(2.5)


def test_cli_dry_run_needs_no_game(capsys):
    assert cli.main(["--dry-run"], open_backend=None) == 0
    assert json.loads(capsys.readouterr().out)["points"] == 806


def test_cli_saves_the_games_bytes_and_a_summary(tmp_path, placed):
    text = "t_s,phase\n0.0,0\n0.01,1\n"
    game = FakeGame([{"state": "done", "t_s": 3, "laps": [1.0]}], csv_text=text)
    clock = iter([10.0, 12.5])
    rc = cli.main(["--tag", "a", "--out", str(tmp_path), "--quit"], open_backend=lambda **kw: game,
                  clock=lambda: next(clock))
    assert rc == 0 and game.closed is True
    raw = (tmp_path / "a.csv").read_bytes()
    assert raw == text.encode()
    summary = json.loads((tmp_path / "a.json").read_text(encoding="utf-8"))
    assert summary["csv_md5"] == hashlib.md5(raw, usedforsecurity=False).hexdigest() == take.file_md5(tmp_path / "a.csv")
    assert summary["wall_s"] == 2.5 and summary["hits"] == 0 and summary["status"]["state"] == "done"
    assert summary["limits"] == [7.5, 3.5, 6.0, 30.0] and summary["argv"][:2] == ["--tag", "a"]


def test_cli_returns_1_when_the_driver_does_not_finish_and_2_without_a_game(tmp_path, placed):
    game = FakeGame([{"state": "spin", "t_s": 3}])
    assert cli.main(["--out", str(tmp_path)], open_backend=lambda **kw: game, clock=lambda: 0.0) == 1

    def no_game(**kw):
        raise DriveError("could not reach BeamNG.tech")

    assert cli.main(["--out", str(tmp_path)], open_backend=no_game, clock=lambda: 0.0) == 2


def test_cli_returns_1_when_the_game_gives_back_an_empty_log(tmp_path, placed, capsys):
    game = FakeGame([{"state": "done", "t_s": 3}], csv_text="")
    assert cli.main(["--out", str(tmp_path)], open_backend=lambda **kw: game, clock=lambda: 0.0) == 1
    assert "wrote no log" in capsys.readouterr().err


def test_a_take_that_the_runner_cuts_short_stops_the_driver_and_saves_its_log(tmp_path, placed):
    game = DriverGame()
    rc = cli.main(["--tag", "p", "--out", str(tmp_path), "--time-limit-s", "3"], open_backend=lambda **kw: game,
                  clock=lambda: 0.0)
    assert rc == 1 and game.stops == 1
    # The driver is stopped before the backend gives the game back to real time.
    assert game.state == "stopped" and game.closed is False
    assert (tmp_path / "p.csv").read_bytes() == game.csv_text.encode()
    summary = json.loads((tmp_path / "p.json").read_text(encoding="utf-8"))
    assert summary["status"]["state"] == "stopped" and summary["csv_md5"] == take.csv_md5(game.csv_text)


def test_a_stalled_take_keeps_its_state_and_still_saves_the_log(tmp_path, placed):
    game = DriverGame(frozen=True)
    assert cli.main(["--tag", "s", "--out", str(tmp_path)], open_backend=lambda **kw: game, clock=lambda: 0.0) == 1
    assert game.stops == 1 and (tmp_path / "s.csv").read_bytes() == game.csv_text.encode()
    assert json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))["status"]["state"] == "stalled"


def test_the_runner_keeps_a_take_that_ended_and_sends_no_stop(tmp_path, placed):
    game = DriverGame(end_at_s=2.0)
    assert cli.main(["--tag", "d", "--out", str(tmp_path)], open_backend=lambda **kw: game, clock=lambda: 0.0) == 0
    assert game.stops == 0 and (tmp_path / "d.csv").read_bytes() == game.csv_text.encode()
    assert json.loads((tmp_path / "d.json").read_text(encoding="utf-8"))["status"]["state"] == "done"
    assert take.finish(game, {"status": "d.json", "csv": "d.csv"})[1] == game.csv_text and game.stops == 0


# Metrics


def test_reversals_count_two_per_cycle_above_the_rate_threshold():
    t = np.arange(0, 10, 0.01)
    flips, _ = metrics.reversals(30 * np.sin(2 * math.pi * 0.5 * t), metrics.REVERSAL_DEG_S)
    assert len(flips) == 10
    flips, _ = metrics.reversals(5 * np.sin(2 * math.pi * 0.5 * t), metrics.REVERSAL_DEG_S)
    assert len(flips) == 0


def test_hf_fraction_separates_slow_steering_from_chatter():
    t = np.arange(0, 60, 0.01)
    assert metrics.hf_fraction(20 * np.sin(2 * math.pi * 0.5 * t)) < 0.01
    assert metrics.hf_fraction(20 * np.sin(2 * math.pi * 6.0 * t)) > 0.99


def test_cone_gaps_measure_from_the_car_footprint():
    lot = {"angle_rad": 0.0, "u0_m": 0.0, "v0_m": 0.0}
    d = {"x_m": np.arange(0, 20, 0.1), "y_m": np.zeros(200), "heading_rad": np.zeros(200)}
    gaps = metrics.cone_gaps(d, lot=lot, cones=[[10.0, 2.0], [40.0, 0.0]])
    assert gaps[0] == pytest.approx(2.0 - metrics.HALF_WIDTH_M - metrics.CONE_M)
    assert gaps[1] == pytest.approx(40.0 - 19.9 - metrics.FRONT_M - metrics.CONE_M, abs=0.11)


def test_cone_gaps_use_the_rectangle_footprint_that_the_game_uses():
    lot = {"angle_rad": 0.0, "u0_m": 0.0, "v0_m": 0.0}
    d = {"x_m": np.zeros(1), "y_m": np.zeros(1), "heading_rad": np.zeros(1)}
    ahead, behind, corner, side, inside = [1.8, 0.0], [-1.6, 0.0], [1.8, 1.11], [0.0, -1.0], [0.5, 0.3]
    gaps = metrics.cone_gaps(d, lot=lot, cones=[ahead, behind, corner, side, inside])
    assert gaps == pytest.approx([0.15, 0.35, 0.35, 0.14, -0.15])
    turned = dict(d, heading_rad=np.full(1, math.pi / 2))
    assert metrics.cone_gaps(turned, lot=lot, cones=[[0.0, 1.8], [1.0, 0.0]]) == pytest.approx([0.15, 0.14])


def test_braking_zones_merge_when_close(monkeypatch):
    xy, _, _ = showcase.load_line()
    zones, n = metrics.braking_zones([7.5, 3.5, 6.0, 30.0], xy)
    assert n == 806 and len(zones) == 7
    monkeypatch.setattr(metrics, "ZONE_MERGE_M", 0.0)
    assert len(metrics.braking_zones([7.5, 3.5, 6.0, 30.0], xy)[0]) >= 7


def synthetic_log(path, brakes=((10.0, 11.0),), pump=False, beta_peak=18.0):
    pl = showcase.placement()
    line, _ = showcase.line_arrays(opts_for(), pl)
    _, _, sections = showcase.load_line()
    x, y = np.array(line["x"]), np.array(line["y"])
    n = len(x)
    rows = []
    hz, v = 100, 10.0
    s_total = np.r_[0, np.cumsum(np.hypot(np.diff(np.r_[x, x[:1]]), np.diff(np.r_[y, y[:1]])))]
    lap_len = s_total[-1]
    for k in range(int((lap_len * 1.05 / v + 2.0) * hz)):
        t = k / hz
        phase = 0 if t < 2.0 else 1
        s = max(0.0, (t - 2.0) * v)
        lap, sl = int(s // lap_len), s % lap_len
        i = int(np.searchsorted(s_total, sl, side="right") - 1) % n
        j = (i + 1) % n
        heading = math.atan2(y[j] - y[i], x[j] - x[i])
        brake = 0.2 if any(a <= t < b for a, b in brakes) else 0.0
        if pump and 11.5 <= t < 12.0:
            brake = 0.2
        throttle = 0.0 if brake or 10.0 <= t < 12.5 else 0.3
        beta = beta_peak * math.sin(math.pi * (sl - 9.0)) if sections[i] == "S1" else 1.0
        hw = 20 * math.sin(2 * math.pi * 0.3 * t)
        rows.append([t, phase, x[i], y[i], heading, 0.1, v if phase else 0.0, beta, 0.2, 0.0, i + 1, lap, hw, hw,
                     throttle, brake])
    cols = ["t_s", "phase", "x_m", "y_m", "heading_rad", "pitch_deg", "speed_mps", "beta_deg", "yaw_rate_radps",
            "e_m", "index", "lap", "hw_cmd_deg", "handwheel_deg", "throttle", "brake"]
    path.write_text(",".join(cols) + "\n" + "\n".join(",".join(repr(float(c)) for c in r) for r in rows) + "\n",
                    encoding="utf-8")
    summary = {"status": {"state": "done", "laps": [40.3]}, "hits": 0, "limits": [7.5, 3.5, 6.0, 30.0]}
    path.with_suffix(".json").write_text(json.dumps(summary), encoding="utf-8")


def test_score_reads_a_log_and_its_summary(tmp_path):
    p = tmp_path / "s.csv"
    synthetic_log(p)
    m = metrics.score(p)
    assert m["settle_s"] == 2.0 and m["laps_s"] == [40.3] and m["state"] == "done"
    assert m["hw"]["rev_per_s"] == pytest.approx(0.6, abs=0.05)
    assert m["brake"]["applications"] == 1 and m["brake"]["pumps"] == 0
    assert m["speed_kmh"]["max"] == 36.0
    assert set(m["slide_peaks"]) == set(showcase.SLIDE_SECTIONS)
    assert m["slide_peaks"]["S1"][0] > 1.0 and m["slide_peaks"]["keyhole"][0] == 1.0
    assert m["cones_under_0p10"] == 0 and m["cone_min_gap_m"] > 0.1


def test_score_counts_a_second_squeeze_with_no_throttle_as_a_pump(tmp_path):
    p = tmp_path / "s.csv"
    synthetic_log(p, pump=True)
    m = metrics.score(p)
    assert m["brake"]["applications"] == 2 and m["brake"]["pumps"] == 1
    assert metrics.verdict(m)["brake<=1/zone"] is False


def test_score_counts_two_squeezes_in_one_zone_pass_against_the_target(tmp_path):
    p = tmp_path / "s.csv"
    synthetic_log(p, brakes=((10.0, 11.0), (12.5, 13.0)))
    m = metrics.score(p)
    assert m["brake"]["applications"] == 2 and m["brake"]["pumps"] == 0
    assert m["brake"]["max_per_zone_pass_nearest"] == 2
    assert metrics.verdict(m)["brake<=1/zone"] is False


def test_score_without_a_summary_uses_the_default_limits_of_the_runner(tmp_path, monkeypatch):
    p = tmp_path / "s.csv"
    synthetic_log(p)
    p.with_suffix(".json").unlink()
    seen, real = [], metrics.braking_zones
    monkeypatch.setattr(metrics, "braking_zones",
                        lambda limits, xy, smooth_m: seen.append([*limits, smooth_m]) or real(limits, xy, smooth_m))
    m = metrics.score(p)
    o = take.TakeOptions()
    assert seen == [[o.ay, o.ax, o.brake, o.vmax, o.k_smooth_m]] == [[7.5, 3.5, 6.0, 30.0, 3.0]]
    assert m["brake"]["profile_zones_per_lap"] == 7 and m["state"] is None


def test_score_finds_the_braking_zones_with_the_takes_own_smoothing(tmp_path, monkeypatch):
    xy, _, _ = showcase.load_line()
    limits = take.limits(take.TakeOptions())
    assert metrics.braking_zones(limits, xy, 3.0) != metrics.braking_zones(limits, xy, 30.0)
    p = tmp_path / "s.csv"
    synthetic_log(p)
    summary = json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))
    p.with_suffix(".json").write_text(json.dumps(dict(summary, k_smooth_m=30.0)), encoding="utf-8")
    seen, real = [], metrics.braking_zones
    monkeypatch.setattr(metrics, "braking_zones",
                        lambda limits, xy, smooth_m: seen.append(smooth_m) or real(limits, xy, smooth_m))
    metrics.score(p)
    assert seen == [30.0]
    assert cli.summary(SimpleNamespace(tag="t", argv=[]), take.TakeOptions(k_smooth_m=30.0),
                       {"profile_lap_s": 1.0, "cone_check": None, "placed": None, "line_smooth_corr_maxshift": 0},
                       {}, {}, "", 0.0)["k_smooth_m"] == 30.0


def test_metrics_reports_a_log_with_no_drive_rows_and_scores_the_others(tmp_path, capsys):
    stopped = tmp_path / "stopped.csv"
    stopped.write_text("t_s,phase,index,lap\n0.0,0,1,0\n0.01,0,1,0\n", encoding="utf-8")
    stopped.with_suffix(".json").write_text(json.dumps({"status": {"state": "stopped"}}), encoding="utf-8")
    good = tmp_path / "good.csv"
    synthetic_log(good)
    assert metrics.main([str(stopped), str(good)]) == 0
    first, second = (json.loads(line) for line in capsys.readouterr().out.splitlines())
    assert first["state"] == "stopped" and "no drive-phase rows" in first["error"]
    assert first["pass"] == {"drove": False}
    assert second["tag"] == "good" and "error" not in second and "3_laps" in second["pass"]


def brake_trace(pos, brakes, nline=806, lap_at=790):
    pos = np.asarray(pos)
    brake = np.zeros(len(pos))
    for a, b in brakes:
        brake[(pos >= a) & (pos < b)] = 0.2
    return {"index": pos % nline + 1.0, "lap": (pos - lap_at) // nline, "brake": brake,
            "throttle": np.where(brake > 0, 0.0, 0.3)}


def test_brakes_in_one_zone_pass_share_one_key_wherever_the_lap_count_steps():
    # The lap count steps at index 790, in the approach of the zone from index 10 to 73.
    D = brake_trace(np.arange(790, 2000), [(1586, 1591), (1632, 1637)])
    assert D["lap"][1586 - 790] == 0 and D["lap"][1632 - 790] == 1
    assert metrics.brake_stats(D, [], [(10, 73)], 806)["max_per_zone_pass_nearest"] == 2
    # Two passes of the zone from index 300 to 360: in it on lap 0, then in its approach on lap 1.
    D = brake_trace(np.arange(790, 2000), [(1126, 1131), (1872, 1877)])
    assert metrics.brake_stats(D, [], [(300, 360)], 806)["max_per_zone_pass_nearest"] == 1


def verdict_input(**kw):
    m = {"hw": {"rev_per_s": 1.9, "hf_frac": 0.002, "rate_p95": 255.0},
         "brake": {"pumps": 0, "max_per_zone_pass_nearest": 1},
         "throttle": {"fast_rev_pairs_lt_167ms": 0}, "hits_game": 0, "cones_under_0p10": 0,
         "laps_s": [39.0, 38.5, 38.6], "state": "done", "beta_max": 22.0,
         "slide_peaks": {"S1": [19.9], "keyhole": [19.3], "N1": [22.0]}}
    m.update(kw)
    return m


def test_verdict_passes_a_clean_take_and_names_each_failed_target():
    assert all(metrics.verdict(verdict_input()).values())
    v = metrics.verdict(verdict_input(slide_peaks={"S1": [19.9], "keyhole": [19.3], "N1": [27.8]},
                                      laps_s=[42.49, 40.92, 40.98], hits_game=1))
    assert [k for k, ok in v.items() if not ok] == ["0_hits", "laps<=39.4", "slides_15_25"]
    assert metrics.verdict(verdict_input(hw={"rev_per_s": 4.1, "hf_frac": 0.1, "rate_p95": 400}))["hw_rev<=4"] is False
    assert metrics.verdict(verdict_input(state="spin"))["no_spin"] is False
    two = verdict_input(brake={"pumps": 0, "max_per_zone_pass_nearest": 2})
    assert [k for k, ok in metrics.verdict(two).items() if not ok] == ["brake<=1/zone"]


def test_metrics_cli_writes_json(tmp_path, capsys):
    p = tmp_path / "s.csv"
    synthetic_log(p)
    out = tmp_path / "m.json"
    assert metrics.main([str(p), "--json", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))[0]["pass"]["brake<=1/zone"] is True
    assert json.loads(capsys.readouterr().out)["tag"] == "s"


# The real-driver benchmark


def test_stretches_keep_runs_of_at_least_n_samples():
    ok = np.array([1, 1, 0, 1, 1, 1, 0, 0, 1, 1, 1, 1], bool)
    assert benchmark.stretches(ok, 3) == [(3, 6), (8, 12)]
    assert benchmark.stretches(np.zeros(5, bool), 1) == []


def test_benchmark_stats_count_reversals_and_high_frequency_power():
    t = np.arange(0, 20, 1 / benchmark.FS)
    s = benchmark.stats([40 * np.sin(2 * math.pi * 0.5 * t)])
    assert s["seconds"] == 20.0 and s["rev_per_s"] == 1.0 and s["hf_frac"] < 0.01
    assert benchmark.stats([40 * np.sin(2 * math.pi * 5.0 * t)])["hf_frac"] > 0.99


def test_benchmark_gives_zero_not_nan_for_a_still_handwheel(tmp_path, capsys):
    for still in (np.zeros(200), np.full(200, 12.0)):
        s = benchmark.stats([still])
        assert s["hf_frac"] == 0.0 and s["rev_per_s"] == 0.0 and s["rate_p95"] == 0.0
    p = tmp_path / "s.csv"
    p.write_text("t_s,speed_mps,hw_cmd_deg\n" + "".join(f"{k / 100},10.0,0.0\n" for k in range(1000)), encoding="utf-8")
    assert benchmark.main([str(p)]) == 0

    def no_constant(name):
        raise AssertionError(f"{name} is not JSON")

    assert json.loads(capsys.readouterr().out, parse_constant=no_constant)["s"]["hf_frac"] == 0.0


def test_benchmark_reads_real_traces_and_drops_slow_and_short_stretches(tmp_path):
    fs = benchmark.FS
    n = int(10 * fs)
    theta = 30 * np.sin(2 * math.pi * 0.4 * np.arange(n) / fs)
    v = np.full(n, 10.0)
    v[int(5 * fs):int(5.5 * fs)] = 1.0
    ok = np.ones(n, bool)
    np.savez(tmp_path / "final_93.npz", theta=theta, ok=ok, v=v)
    segs = benchmark.real_segments(tmp_path, ["93"])
    assert [len(s) for s in segs] == [int(5 * fs), int(4.5 * fs)]


def test_benchmark_resamples_a_log_to_20_hz_by_5_sample_means(tmp_path):
    p = tmp_path / "s.csv"
    rows = ["t_s,phase,speed_mps,hw_cmd_deg"] + [f"{k / 100},{0 if k < 3 else 1},{k / 2},{float(k)}" for k in range(13)]
    p.write_text("\n".join(rows) + "\n", encoding="utf-8")
    hw, v = benchmark.sim_log(p)
    assert hw.tolist() == [5.0, 10.0] and v.tolist() == [2.5, 5.0]


def test_benchmark_scores_only_the_moving_stretches_of_a_log(tmp_path):
    # As for the real driver: faster than 3 m/s for 4 s or more. The launch, a short stretch and a slow gap drop out.
    k = np.arange(2000)  # 20 s at 100 Hz
    v = np.where(k < 200, 1.0, 10.0)
    v[800:900] = 2.0
    v[1700:1800] = 2.0
    p = tmp_path / "s.csv"
    rows = ["t_s,phase,speed_mps,hw_cmd_deg"] + [f"{i / 100},1,{b},{30 * math.sin(i / 100)}" for i, b in enumerate(v)]
    p.write_text("\n".join(rows) + "\n", encoding="utf-8")
    segs = benchmark.sim_segments(p)
    assert [len(s) for s in segs] == [int(6 * benchmark.FS), int(8 * benchmark.FS)]
    assert benchmark.main([str(p)]) == 0


def test_benchmark_names_a_log_with_no_speed(tmp_path, capsys):
    p = tmp_path / "s.csv"
    p.write_text("t_s,hw_cmd_deg\n" + "".join(f"{k / 100},0.0\n" for k in range(1000)), encoding="utf-8")
    assert benchmark.main([str(p)]) == 0
    assert "no speed_mps column" in json.loads(capsys.readouterr().out)["s"]["error"]


def test_benchmark_names_a_source_with_nothing_to_score(tmp_path, capsys):
    fs = benchmark.FS
    n = int(10 * fs)
    np.savez(tmp_path / "final_93.npz", theta=np.zeros(n), ok=np.ones(n, bool), v=np.full(n, 1.0))
    log = tmp_path / "s.csv"
    log.write_text("t_s,phase,speed_mps,hw_cmd_deg\n" + "".join(f"{k / 100},0,10.0,1.0\n" for k in range(50)),
                   encoding="utf-8")
    assert benchmark.main([str(log), "--real-dir", str(tmp_path), "--clips", "93"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert "no handwheel segment" in out["real_driver"]["error"] and "no handwheel segment" in out["s"]["error"]
    assert benchmark.stats([np.zeros(2)]) == benchmark.stats([])


def test_benchmark_cli(tmp_path, capsys):
    p = tmp_path / "s.csv"
    t = np.arange(0, 10, 0.01)
    p.write_text("t_s,speed_mps,hw_cmd_deg\n" + "\n".join(f"{a},10.0,{30 * math.sin(a)}" for a in t) + "\n",
                 encoding="utf-8")
    assert benchmark.main([str(p)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert set(out) == {"s"} and out["s"]["seconds"] == 10.0


def test_the_time_limit_reaches_the_driver():
    assert cli.options(cli.parse_args(["--time-limit-s", "600"])).gains["time_limit_s"] == 600.0
    assert cli.options(cli.parse_args([])).gains["time_limit_s"] == take.TIME_LIMIT_S
    line, _, _ = take.driver_line(opts_for())
    opts = cli.options(cli.parse_args(["--time-limit-s", "600"]))
    sent = take.start_code(take.driver_params(opts, "t", line))
    assert '"time_limit_s": 600.0' in sent and "time_limit_s" in set(re.findall(r"\bp\.(\w+)", lua_text()))


def test_options_turn_flags_into_the_take_options():
    args = cli.parse_args(["--no-slides", "--no-room-clip", "--gains", '{"kb": 0.5}', "--settle-s", "1.0"])
    o = cli.options(args)
    assert o.slides is False and o.room_clip is False and o.gains["kb"] == 0.5 and o.gains["settle_s"] == 1.0
    assert isinstance(o, take.TakeOptions)
