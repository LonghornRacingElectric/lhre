import io
import json
import math

import numpy as np
import pytest

from beamng.drive import cli, maneuvers
from beamng.replay import __main__ as replay
from beamng.replay import core

DEADZONE, PEDAL_MAP, EXPONENT = (0.09, 0.74), [i / 10 for i in range(11)], 1.5


def test_torque_inversion_round_trips_through_the_vcu_pedal_path():
    torque = np.array([0.0, 5.0, 50.0, 105.0, 180.0, 209.0])
    travel = core.travel_for_torque(torque, 210.0, DEADZONE, PEDAL_MAP, EXPONENT)
    assert travel[0] == 0.0
    assert np.all(np.diff(travel) > 0)
    assert core.vcu_fraction(travel, DEADZONE, PEDAL_MAP, EXPONENT) * 210.0 == pytest.approx(torque, abs=1e-6)
    # At half the map the travel is inside the deadzone band, not half the pedal.
    half = core.travel_for_torque(105.0, 210.0, DEADZONE, PEDAL_MAP, EXPONENT)
    assert half == pytest.approx(0.09 + 0.5 ** (1 / 1.5) * 0.65)


def test_torque_inversion_follows_the_map_at_the_motor_speed_and_saturates():
    # Where the power limit cuts the map, the same torque needs more pedal.
    low, high = core.travel_for_torque([100.0, 100.0], [210.0, 140.0], DEADZONE, PEDAL_MAP, EXPONENT)
    assert high > low
    assert core.travel_for_torque(250.0, 210.0, DEADZONE, PEDAL_MAP, EXPONENT) == pytest.approx(DEADZONE[1])
    assert core.travel_for_torque(-20.0, 210.0, DEADZONE, PEDAL_MAP, EXPONENT) == 0.0


def test_vcu_fraction_matches_the_deadzone_and_the_power():
    assert core.vcu_fraction([0.0, 0.09, 0.74, 1.0], DEADZONE, PEDAL_MAP, EXPONENT) == pytest.approx([0, 0, 1, 1])
    assert core.vcu_fraction(0.5, DEADZONE, PEDAL_MAP, EXPONENT) == pytest.approx(((0.5 - 0.09) / 0.65) ** 1.5)


def test_brake_and_steering_inputs_scale_clip_and_keep_their_signs():
    assert core.brake_pedal([-10.0, 0.0, 500.0, 1e5], 0.013, 26.0) == pytest.approx([0, 0, 0.25, 1.0])
    # The game's -1 is full left. The car's handwheel is positive to the left.
    assert core.steering_input([60.0, -60.0, 400.0], 120.0) == pytest.approx([-0.5, 0.5, -1.0])


def test_rear_slip_ratio_is_zero_when_the_wheels_roll_with_the_car():
    fd, r = 3.31, 0.2045
    rolling = 10.0 / r * fd * 60 / (2 * math.pi)
    assert core.rear_slip_ratio([rolling, 1.5 * rolling], [10.0, 10.0], fd, r) == pytest.approx([0.0, 0.5])
    # Near standstill the speed floor keeps the ratio finite.
    assert np.isfinite(core.rear_slip_ratio(100.0, 0.0, fd, r))


def test_sideslip_from_course_wraps_and_is_positive_when_the_nose_points_left():
    assert core.sideslip_from_course([0.2, math.pi - 0.05], [0.0, -math.pi + 0.05]) == pytest.approx(
        [math.degrees(0.2), -math.degrees(0.1)])


def test_kinematic_sideslip_stays_at_zero_in_a_steady_turn_and_grows_in_a_slide():
    t = np.arange(0.0, 2.0, 0.01)
    v, r = np.full_like(t, 10.0), np.full_like(t, 0.5)
    assert np.abs(core.sideslip_kinematic(t, v * r, v, r)).max() < 1e-9
    # The yaw rate runs 0.2 rad/s ahead of the path for 1 s: the nose turns 11.5 deg in.
    beta = core.sideslip_kinematic(t, v * r, v, r + 0.2 * (t < 1.0))
    assert beta[-1] == pytest.approx(math.degrees(0.2 * 1.0), abs=0.2)


def test_model_sideslip_uses_the_signed_forward_speed_and_reaches_180_deg_in_a_spin():
    assert core.model_sideslip([10.0], [-1.0])[0] == pytest.approx(math.degrees(math.atan2(1.0, 10.0)))
    # Sliding sideways, then backwards: the forward speed goes below zero.
    assert core.model_sideslip([0.0, -10.0, -10.0], [-5.0, -1.0, 1.0]) == pytest.approx(
        [90.0, 180.0 - math.degrees(math.atan2(1.0, 10.0)), -180.0 + math.degrees(math.atan2(1.0, 10.0))])
    assert core.model_sideslip([0.0], [0.0])[0] == 0.0


def test_detect_events_finds_each_slide_at_speed_and_joins_close_ones():
    t = np.arange(0.0, 20.0, 0.01)
    b = np.zeros_like(t)
    b[(t > 2.0) & (t < 2.5)] = 12.0
    b[(t > 2.8) & (t < 3.0)] = -15.0     # 0.3 s after the first: the same slide
    b[(t > 8.0) & (t < 8.6)] = 20.0
    b[(t > 14.0) & (t < 14.5)] = 30.0    # too slow to count
    v = np.where(t < 12.0, 10.0, 3.0)
    ev = core.detect_events(t, b, v)
    assert [round(e["t0"], 2) for e in ev] == [2.01, 8.01]
    assert ev[0]["peak_deg"] == -15.0 and ev[0]["dur"] == pytest.approx(0.98, abs=0.02)


def test_pick_windows_starts_at_the_calmest_moment_and_merges_close_slides():
    t = np.arange(0.0, 30.0, 0.01)
    r = np.sin(2 * math.pi * 0.4 * t) + 0.3
    hw = np.zeros_like(t)
    ev = [{"t0": 10.0, "dur": 0.5}, {"t0": 12.0, "dur": 0.4}, {"t0": 25.0, "dur": 0.3}]
    w = core.pick_windows(t, r, hw, ev)
    assert len(w) == 2 and w[0]["events"] == [10.0, 12.0] and w[1]["events"] == [25.0]
    for x, e in ((w[0], ev[0]), (w[1], ev[2])):
        assert e["t0"] - 4.0 <= x["start"] <= e["t0"] - 1.2
        assert abs(np.interp(x["start"], t, r)) < 0.02
    assert w[0]["end"] == pytest.approx(13.9)
    # A slide with no calm moment before it in the data gets no window.
    assert core.pick_windows(t, r, hw, [{"t0": 0.5, "dur": 0.2}]) == []


def test_divergence_time_needs_the_gap_to_hold():
    t = np.arange(0.0, 5.0, 0.01)
    a, b = np.zeros_like(t), np.zeros_like(t)
    b[(t > 1.0) & (t < 1.1)] = 1.0       # a blip shorter than 0.2 s
    b[t > 3.0] = 1.0
    assert core.divergence_time(t, a, b) == pytest.approx(3.0, abs=0.02)
    assert core.divergence_time(t, a, a) == pytest.approx(t[-1])


def _real(t, beta, slip=0.1):
    return {"t_s": t, "speed_mps": np.full_like(t, 10.0), "yaw_rate_radps": np.sin(t),
            "sideslip_deg": beta, "rear_slip": np.full_like(t, slip)}


def test_window_metrics_of_a_perfect_model_and_of_a_spin():
    t = np.arange(0.0, 20.0, 0.01)
    beta = np.where((t > 6.0) & (t < 7.0), 15.0, 0.0)
    real = _real(t, beta)
    w = {"start": 4.0, "end": 9.0, "events": [6.0]}
    k = (t >= 4.0) & (t <= 9.0)
    same = {"t_s": t[k] - 4.0, "speed_mps": real["speed_mps"][k], "yaw_rate_radps": real["yaw_rate_radps"][k],
            "sideslip_deg": beta[k], "rear_slip": real["rear_slip"][k]}
    m = core.window_metrics(real, w, same)
    assert m["yaw_rms"] < 1e-9 and m["speed_error"] == 0 and not m["spin"]
    assert m["onsets"][0]["model_deg"] == pytest.approx(m["onsets"][0]["real_deg"]) == pytest.approx(15.0)
    spin = dict(same, sideslip_deg=np.where(t[k] - 4.0 > 3.0, 90.0, 0.0), rear_slip=np.full(k.sum(), 5.0))
    m = core.window_metrics(real, w, spin)
    assert m["spin"] and m["peak_slip_model"] == pytest.approx(5.0)
    s = core.summarize([m, None])
    assert s["windows"] == 1 and s["spins"] == 1 and math.isnan(s["peak_sideslip_model"])
    # A spin's speed error stays out of the median.
    assert math.isnan(s["speed_error"]) and math.isnan(s["speed_error_2s"])
    r = core.summarize_real(real, [w, {"start": 12.0, "end": 15.0, "events": []}])
    assert r["windows"] == 2 and r["slides"] == 1 and r["onsets"] == 1 and r["spins"] == 0
    assert r["onset_growth"] == pytest.approx(15.0) and r["peak_slip"] == pytest.approx(0.1)
    spun = dict(real, sideslip_deg=np.where(t > 13.0, 90.0, beta))
    assert core.summarize_real(spun, [w, {"start": 12.0, "end": 15.0, "events": []}])["spins"] == 1


def _table(path):
    t = np.arange(0.0, 30.0, 0.01)
    beta = np.where((t > 10.0) & (t < 11.0), 15.0, 0.0)
    cols = {"t_s": t, "speed_mps": np.full_like(t, 10.0), "yaw_rate_radps": 0.5 * np.sin(2 * math.pi * 0.3 * t),
            "ay_mps2": np.zeros_like(t), "handwheel_deg": 30.0 * np.sin(2 * math.pi * 0.3 * t),
            "motor_torque_nm": np.full_like(t, 105.0), "brake_pressure_psi": np.zeros_like(t),
            "motor_rpm": np.full_like(t, 1500.0), "sideslip_deg": beta}
    lines = [",".join(cols)] + [",".join(f"{cols[c][i]:.4f}" for c in cols) for i in range(len(t))]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


CONST = {"lock_deg": 120.0, "final_drive": 3.31, "wheel_radius_m": 0.2045, "deadzone": list(DEADZONE),
         "pedal_map": PEDAL_MAP, "exponent": EXPONENT, "torque_curve": [[0.0, 210.0], [6000.0, 210.0]],
         "full_pedal_decel": 28.0}


def test_prepare_writes_windows_and_drive_logs_that_playback_reads(tmp_path):
    _table(tmp_path / "table.csv")
    meta = replay.prepare(tmp_path / "table.csv", tmp_path / "out", const=CONST)
    assert len(meta["events"]) == 1 and len(meta["windows"]) == 1
    w = meta["windows"][0]
    text, speed = maneuvers.playback_inputs((tmp_path / "out" / f"{w['name']}.log.csv").read_text(), w["start"],
                                            w["end"])
    rows = [r.split(",") for r in text.splitlines()[1:]]
    assert speed == pytest.approx(10.0)
    assert float(rows[0][3]) == pytest.approx(0.09 + 0.5 ** (1 / 1.5) * 0.65, abs=1e-4)
    assert {r[2] for r in rows} == {str(core.FILTER_DIRECT)}
    saved = json.loads((tmp_path / "out" / "windows.json").read_text())
    assert saved["windows"] == meta["windows"] and (tmp_path / "out" / "reference.csv").exists()


def test_read_table_needs_every_column_and_estimates_a_missing_sideslip(tmp_path):
    (tmp_path / "bad.csv").write_text("t_s,speed_mps\n0,1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no column"):
        replay.read_table(tmp_path / "bad.csv")
    _table(tmp_path / "t.csv")
    text = (tmp_path / "t.csv").read_text().splitlines()
    (tmp_path / "k.csv").write_text("\n".join(",".join(line.split(",")[:-1]) for line in text) + "\n")
    assert np.isfinite(replay.read_table(tmp_path / "k.csv")["sideslip_deg"]).all()
    # With a heading and a course, the sideslip is heading minus course.
    rows = [",".join(line.split(",")[:-1]) + ("," + ",".join(core.HEADING_COLUMNS) if i == 0 else ",0.1,0.0")
            for i, line in enumerate(text)]
    (tmp_path / "h.csv").write_text("\n".join(rows) + "\n")
    assert replay.read_table(tmp_path / "h.csv")["sideslip_deg"] == pytest.approx(math.degrees(0.1))
    (tmp_path / "empty.csv").write_text(text[0] + "\n")
    with pytest.raises(ValueError, match="no rows"):
        replay.read_table(tmp_path / "empty.csv")


def test_compare_reads_the_playback_runs_and_writes_the_matrix(tmp_path):
    _table(tmp_path / "table.csv")
    meta = replay.prepare(tmp_path / "table.csv", tmp_path / "out", const=CONST)
    w = meta["windows"][0]
    run = tmp_path / "run"
    run.mkdir()
    t = np.arange(-1.0, w["end"] - w["start"], 0.01)
    rpm = 10.0 / 0.2045 * 3.31 * 60 / (2 * math.pi)
    lines = ["t_s,speed_mps,vy_mps,yaw_rate_radps,motor_rpm"]
    lines += [f"{x:.2f},10.0,0.0,{0.5 * math.sin(2 * math.pi * 0.3 * (w['start'] + x)):.5f},{rpm:.3f}" for x in t]
    (run / f"playback-{w['name']}.csv").write_text("\n".join(lines) + "\n")
    out = io.StringIO()
    assert replay.main(["compare", "--windows", str(tmp_path / "out"), f"flat={run}", f"none={tmp_path}"],
                       stdout=out) == 0
    saved = json.loads((tmp_path / "out" / "summary.json").read_text())
    flat, none = saved["cases"]["flat"], saved["cases"]["none"]
    assert flat["windows"] == 1 and flat["spins"] == 0 and flat["slides_without_spin"] == 0
    assert flat["yaw_rms_early"] < 1e-3 and flat["peak_slip_model"] == pytest.approx(0, abs=1e-3)
    # A folder with no runs still gets its row, and the real car's row does not depend on the runs.
    assert none["windows"] == 0 and saved["real"]["windows"] == 1 and saved["real"]["slides"] == 1
    assert "| Real car | 1 | 0 | 1 |" in out.getvalue()
    assert "| flat | 1 | 0 | 0 |" in out.getvalue() and "| none | 0 | 0 | 0 | - |" in out.getvalue()


def test_drive_cli_replay_makes_one_playback_run_per_window(tmp_path):
    _table(tmp_path / "table.csv")
    meta = replay.prepare(tmp_path / "table.csv", tmp_path / "out", const=CONST)
    out = io.StringIO()
    code = cli.main(["replay", "--windows", str(tmp_path / "out"), "--dry-run"],
                    backend_factory=lambda args: pytest.fail("dry run must not connect"), stdout=out)
    runs = json.loads(out.getvalue())
    assert code == 0 and [r["id"] for r in runs] == [f"playback-{w['name']}" for w in meta["windows"]]
    assert runs[0]["params"]["playback"]["t_from_s"] == meta["windows"][0]["start"]
    with pytest.raises(SystemExit):
        cli.parse_args(["replay"])


def test_model_constants_come_from_the_generator_and_the_vcu_data():
    const = replay.model_constants()
    vcu = json.loads(replay.paths.BEAMNG.joinpath("generator", "data", "orion_vcu.json").read_text())["pedal"]
    assert const["deadzone"] == vcu["travel_deadzone"] and const["exponent"] == vcu["curve_exponent"]
    assert const["final_drive"] == pytest.approx(3.31) and const["wheel_radius_m"] == pytest.approx(0.2045)
    assert 110.0 < const["lock_deg"] < 130.0
    # 1500 N m of brake torque on a car of about 260 kg.
    assert const["full_pedal_decel"] == pytest.approx(1500.0 / 0.2045 / 261.0, rel=0.02)
    assert max(t for _, t in const["torque_curve"]) == pytest.approx(210.0)


def test_main_prepare_writes_the_windows_and_compare_needs_named_folders(tmp_path, monkeypatch):
    _table(tmp_path / "table.csv")
    monkeypatch.setattr(replay, "model_constants", lambda: CONST)
    out = io.StringIO()
    assert replay.main(["prepare", "--table", str(tmp_path / "table.csv"), "--out", str(tmp_path / "o")],
                       stdout=out) == 0
    assert out.getvalue() == f"1 slides, 1 windows in {tmp_path / 'o'}\n"
    events = tmp_path / "events.json"
    events.write_text(json.dumps([{"t0": 20.0, "dur": 0.5}, {"t0": 25.0, "dur": 0.5}]))
    replay.main(["prepare", "--table", str(tmp_path / "table.csv"), "--out", str(tmp_path / "e"),
                 "--events", str(events)], stdout=io.StringIO())
    assert [w["events"] for w in json.loads((tmp_path / "e" / "windows.json").read_text())["windows"]] == [[20.0],
                                                                                                          [25.0]]
    with pytest.raises(SystemExit):
        replay.main(["compare", "--windows", str(tmp_path / "o"), str(tmp_path)])


def test_speed_errors_are_medians_of_the_windows_without_a_spin():
    def row(err, spin):
        return {"spin": spin, "peak_sideslip_model": 60.0 if spin else 3.0, "peak_slip_model": 0.1, "yaw_rms_early": 0.1,
                "divergence_s": 1.0, "speed_error": err, "speed_error_2s": 2 * err, "onsets": []}
    s = core.summarize([row(0.5, False), row(1.0, False), row(4.0, False), row(-9.0, True)])
    assert s["speed_error"] == 1.0 and s["speed_error_2s"] == 2.0


def test_window_metrics_give_the_speed_error_at_2_s():
    t = np.arange(0.0, 10.0, 0.01)
    real = _real(t, np.zeros_like(t))
    w = {"start": 4.0, "end": 9.0, "events": []}
    tm = np.arange(0.0, 5.0, 0.01)
    model = {"t_s": tm, "speed_mps": 10.0 + 0.5 * tm, "yaw_rate_radps": np.sin(4.0 + tm),
             "sideslip_deg": np.zeros_like(tm), "rear_slip": np.zeros_like(tm)}
    assert core.window_metrics(real, w, model)["speed_error_2s"] == pytest.approx(1.0)
    short = {k: v[:150] for k, v in model.items()}
    assert math.isnan(core.window_metrics(real, w, short)["speed_error_2s"])
