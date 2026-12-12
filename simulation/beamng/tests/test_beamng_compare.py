import io
import json
import math
import re

import numpy as np
import pytest

from beamng import paths
from beamng.compare import cli
from beamng.compare import metrics as m
from beamng.compare.build import compare_all
from beamng.compare.data import load_beamng_runs, read_metrics, read_table

LUA = paths.BEAMNG / "lua" / "vehicle" / "extensions" / "lhr_orion" / "maneuver.lua"
DEG_PER_G = 180.0 / math.pi * 9.81


def lua_columns():
    block = re.search(r"local COLUMNS = \{(.*?)\}", LUA.read_text(encoding="utf-8"), re.S).group(1)
    return re.findall(r'"([a-z0-9_]+)"', block)


COLUMNS = lua_columns()


def fmt(value):
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return f"{value:.10g}"


def write_beamng_csv(path, rows):
    lines = [",".join(COLUMNS)] + [",".join(fmt(row.get(c, 0.0)) for c in COLUMNS) for row in rows]
    # csvlib writes no newline after the last row.
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def write_run(folder, run_id, maneuver, params, rows, source=None):
    write_beamng_csv(folder / f"{run_id}.csv", rows)
    sidecar = {"id": run_id, "maneuver": maneuver, "params": params, "status": {"state": "done"},
               "source": source or {"bobsim_sha": "eed0aba", "fit": {"ay_min_magnitude": 1.0, "ay_linear_max": 4.0}}}
    (folder / f"{run_id}.json").write_text(json.dumps(sidecar), encoding="utf-8")


# Linear bicycle in steady state: roadwheel = L r / V + K ay, handwheel = ratio * roadwheel.
L, RATIO, K = 1.55, 5.0, math.radians(1.2) / 9.81
BETA_PER_AY = math.radians(-0.4) / 9.81


def bicycle_rows(speed, ays, rows_per_hold=50, settled=1, hold_offset=0):
    rows = []
    for i, ay in enumerate(ays, start=1):
        r = ay / speed
        road = L * r / speed + K * ay
        for j in range(rows_per_hold):
            rows.append({
                "t_s": i * 10.0 + j * 0.01, "phase": "maneuver", "hold": i + hold_offset, "settled": settled,
                "speed_mps": speed, "vy_mps": speed * math.tan(BETA_PER_AY * ay), "ay_mps2": ay, "yaw_rate_radps": r,
                "handwheel_deg": math.degrees(RATIO * road), "roadwheel_fl_deg": math.degrees(road) + 0.3,
                "roadwheel_fr_deg": math.degrees(road) - 0.3, "wheelbase_m": L,
            })
    return rows


def holds(speed, ays):
    return {"speed": {"target_mps": speed}, "steer": {"mode": "curvature", "holds": [
        {"speed_mps": speed, "curvature_inv_m": a / speed**2} for a in ays]}}


# Parsing


def test_compare_reads_every_column_the_lua_runner_writes():
    needed = {"t_s", "hold", "settled", "speed_mps", "vy_mps", "ay_mps2", "yaw_rate_radps", "handwheel_deg",
              "roadwheel_fl_deg", "roadwheel_fr_deg", "wheelbase_m"}
    assert needed <= set(COLUMNS)


def test_read_table_parses_csvlib_output(tmp_path):
    path = tmp_path / "run.csv"
    path.write_text("t_s,phase,motor_rpm,x\n-0.01,settle,,1e3\n0,maneuver,nan,-nan\n0.01,maneuver,12.5,inf", encoding="utf-8")
    table = read_table(path)
    assert table["phase"] == ["settle", "maneuver", "maneuver"]
    assert np.allclose(table["t_s"], [-0.01, 0.0, 0.01])
    assert np.isnan(table["motor_rpm"][:2]).all() and table["motor_rpm"][2] == 12.5
    assert table["x"][0] == 1000.0 and np.isnan(table["x"][1]) and np.isinf(table["x"][2])


def test_read_table_parses_openmodelica_quoted_headers(tmp_path):
    path = tmp_path / "BobLib.Experiments.Standards.VehicleSim_res.csv"
    path.write_text('"time","accY","chassis.vx"\n0,0,1\n0.5,2.5,3\n', encoding="utf-8")
    table = read_table(path)
    assert list(table) == ["time", "accY", "chassis.vx"]
    assert table["accY"][1] == 2.5


def test_lua_runner_logs_interval_means_of_the_chassis_motion():
    # Point samples of the game's yaw rate aliased the 189 Hz tread-pass ringing of the ref nodes to
    # 11 Hz, which read as 96% yaw overshoot. The runner must read the chassis section that the
    # generator writes, and log means over each interval.
    lua = LUA.read_text(encoding="utf-8")
    assert "v.data.lhr_orion_chassis" in lua and "chassisNodes_nodes" in lua
    log_row = re.search(r"local function logRow\(tm\)(.*?)\nend\n", lua, re.S).group(1)
    assert "getYawAngularVelocity" not in log_row and "sensor" not in log_row
    assert "a.r / a.n" in log_row
    step = re.search(r"local function step\(dt\)(.*?)\nend\n", lua, re.S).group(1)
    assert "accumulate(" in step and "chassisMotion(" in step


def test_sine_metrics_recover_gain_and_lag():
    t = np.arange(0.0, 6.0, 0.01)
    f, start = 1.0, 1.0
    steer = np.where(t >= start, 0.087 * np.sin(2 * np.pi * f * (t - start)), 0.0)
    lag = 0.024
    yaw = np.where(t >= start + lag, 1.7 * 0.087 * np.sin(2 * np.pi * f * (t - start - lag)), 0.0) + 0.01
    ay = np.where(t >= start, 27.0 * 0.087 * np.sin(2 * np.pi * f * (t - start)), 0.0)
    out = m.sine_metrics(t, steer, ay, yaw, f, start)
    assert out["yaw_gain"] == pytest.approx(1.7, rel=1e-3)
    assert out["yaw_phase_deg"] == pytest.approx(-360.0 * f * lag, abs=0.05)
    assert out["ay_gain"] == pytest.approx(27.0, rel=1e-3)
    assert out["ay_phase_deg"] == pytest.approx(0.0, abs=0.05)


def test_read_metrics_with_and_without_a_group_column(tmp_path):
    steady = tmp_path / "steady_state_eval_report_metrics.csv"
    steady.write_text("standard,metric,value,units,description\n"
                      "SteadyStateEval,understeer_gradient_deg_per_g,1.25,deg/g,x\n"
                      "SteadyStateEval,limit_nonlinearity_metric,handwheel,signal,x\n", encoding="utf-8")
    transient = tmp_path / "transient_eval_report_metrics.csv"
    transient.write_text("standard,group,metric,value,units,description\nTransientEval,step,ay_rise_time_s,0.12,s,x\n"
                         "TransientEval,frequency,ay_gain_peak,,(m/s^2)/rad,x\n", encoding="utf-8")
    s, t = read_metrics(steady), read_metrics(transient)
    assert s[("", "understeer_gradient_deg_per_g")] == (1.25, "deg/g")
    assert s[("", "limit_nonlinearity_metric")][0] == "handwheel"
    assert t[("step", "ay_rise_time_s")] == (0.12, "s")
    assert math.isnan(t[("frequency", "ay_gain_peak")][0])


# Steady state


def test_linear_slope_uses_only_the_linear_band():
    ay = np.array([0.5, 1.0, 2.0, 3.0, 4.0, 8.0])
    y = 2.0 * ay + 1.0
    y[0], y[-1] = 100.0, -100.0
    assert m.linear_slope(ay, y, 1.0, 4.0) == pytest.approx(2.0)
    assert math.isnan(m.linear_slope([2.0], [1.0], 1.0, 4.0))


def test_steady_state_metrics_match_the_linear_bicycle(tmp_path):
    ays, speed = [1.0, 2.0, 3.0, 4.0, 6.0], 15.0
    table = read_table_from_rows(tmp_path, bicycle_rows(speed, ays))
    points = m.beamng_steady_points(table, [speed] * len(ays))
    out = m.steady_metrics(points, 1.0, 4.0)
    assert out["understeer_gradient_deg_per_g"] == pytest.approx(math.degrees(K) * 9.81, rel=1e-6)
    assert out["handwheel_angle_gradient_deg_per_g"] == pytest.approx(RATIO * (L / speed**2 + K) * DEG_PER_G, rel=1e-6)
    assert out["roadwheel_angle_gradient_deg_per_g"] == pytest.approx((L / speed**2 + K) * DEG_PER_G, rel=1e-6)
    assert out["sideslip_gradient_deg_per_g"] == pytest.approx(BETA_PER_AY * DEG_PER_G, rel=1e-4)
    assert out["ay_max_mps2"] == pytest.approx(6.0)
    assert out["n_points"] == 5


def test_unsettled_holds_are_left_out_unless_asked(tmp_path):
    rows = bicycle_rows(15.0, [2.0, 3.0]) + bicycle_rows(15.0, [4.0], settled=0, hold_offset=2)
    table = read_table_from_rows(tmp_path, rows)
    assert m.beamng_steady_points(table, [15.0] * 3).ay.tolist() == pytest.approx([2.0, 3.0])
    assert m.beamng_steady_points(table, [15.0] * 3, include_unsettled=True).ay.tolist() == pytest.approx([2.0, 3.0, 4.0])


def read_table_from_rows(tmp_path, rows):
    path = tmp_path / "rows.csv"
    write_beamng_csv(path, rows)
    return read_table(path)


# Step response


def first_order(t, ts, tau):
    return np.where(t >= ts, 1.0 - np.exp(-(t - ts) / tau), 0.0)


def steer_ramp(t, ts, rise, amp):
    return amp * np.clip((t - ts) / rise, 0.0, 1.0)


def test_step_rise_time_matches_a_first_order_lag():
    t = np.arange(0.0, 6.0, 0.001)
    ts, rise, tau = 1.0, 0.02, 0.15
    out = m.step_response(t, steer_ramp(t, ts, rise, 0.1), 3.0 * first_order(t, ts, tau), ts)
    assert out["rise_time_s"] == pytest.approx(tau * math.log(10) - rise / 2, abs=2e-4)
    assert out["gain_dc"] == pytest.approx(30.0, rel=1e-3)
    assert out["overshoot_pct"] == pytest.approx(0.0, abs=1e-6)


def test_step_overshoot_and_peak_time_match_a_second_order_system():
    t = np.arange(0.0, 8.0, 0.001)
    ts, rise, zeta, wn = 1.0, 0.02, 0.4, 10.0
    wd = wn * math.sqrt(1 - zeta**2)
    tau = np.clip(t - ts, 0.0, None)
    y = 1 - np.exp(-zeta * wn * tau) * (np.cos(wd * tau) + zeta / math.sqrt(1 - zeta**2) * np.sin(wd * tau))
    out = m.step_response(t, steer_ramp(t, ts, rise, -0.1), -2.0 * y, ts)
    assert out["overshoot_pct"] == pytest.approx(100 * math.exp(-math.pi * zeta / math.sqrt(1 - zeta**2)), abs=0.01)
    assert out["peak_response_time_s"] == pytest.approx(math.pi / wd - rise / 2, abs=1e-3)
    assert out["gain_dc"] == pytest.approx(20.0, rel=1e-3)


def test_step_metrics_remove_the_pre_step_offset():
    t = np.arange(0.0, 6.0, 0.001)
    ts, tau = 1.0, 0.1
    shifted = m.step_response(t, 0.02 + steer_ramp(t, ts, 0.02, 0.1), 0.5 + first_order(t, ts, tau), ts)
    clean = m.step_response(t, steer_ramp(t, ts, 0.02, 0.1), first_order(t, ts, tau), ts)
    assert shifted["rise_time_s"] == pytest.approx(clean["rise_time_s"], abs=1e-9)
    assert shifted["gain_dc"] == pytest.approx(clean["gain_dc"], rel=1e-9)


def test_smoothing_keeps_the_rise_time_of_a_noisy_step():
    rng = np.random.default_rng(1234)
    t = np.arange(-1.0, 6.0, 0.01)
    ts, tau = 1.0, 0.2
    noisy = 5.0 * first_order(t, ts, tau) + rng.normal(0.0, 0.3, t.size)
    out = m.step_response(t, steer_ramp(t, ts, 0.02, 0.1), m.smooth_by_time(t, noisy, 0.05), ts)
    assert out["rise_time_s"] == pytest.approx(tau * math.log(10) - 0.01, abs=0.03)


def test_moving_average_keeps_a_line_away_from_the_ends():
    y = np.arange(20.0)
    assert m.moving_average(y, 5)[2:-2] == pytest.approx(y[2:-2])
    assert m.moving_average(y, 1) is not None and m.moving_average(np.ones(3), 5).tolist() == [1.0, 1.0, 1.0]


# Acceleration


def test_time_and_distance_to_60_kmh_for_constant_acceleration():
    t = np.arange(-1.0, 6.0, 0.01)
    a = 5.0
    v = np.clip(a * t, 0.0, None)
    out = m.accel_metrics(t, v, 60 / 3.6)
    assert out["time_0_60_s"] == pytest.approx(60 / 3.6 / a, abs=1e-9)
    assert out["distance_0_60_m"] == pytest.approx(0.5 * a * out["time_0_60_s"] ** 2, rel=1e-6)


def test_time_to_60_kmh_for_an_exponential_approach():
    t = np.arange(0.0, 20.0, 0.001)
    vmax, tau = 30.0, 4.0
    target = 60 / 3.6
    assert m.time_to_speed(t, vmax * (1 - np.exp(-t / tau)), target) == pytest.approx(-tau * math.log(1 - target / vmax), abs=1e-5)
    assert math.isnan(m.time_to_speed(t, np.full(t.size, 5.0), target))


# End to end


def write_bobsim(root, steady_points, step_case=None):
    steady = root / "standard-eval-steady-state"
    (steady / "generated_results").mkdir(parents=True)
    (steady / "identity.json").write_text(json.dumps({
        "status": "ok", "bobsim": {"commit": "eed0aba8"}, "bundle": {"bundle_id": "orion-test"}}), encoding="utf-8")
    (steady / "generated_results" / "steady_state_eval_report_metrics.csv").write_text(
        "standard,metric,value,units,description\nSteadyStateEval,metric_source_velocity_mps,15.0,m/s,x\n"
        "SteadyStateEval,understeer_gradient_deg_per_g,9.99,deg/g,x\n", encoding="utf-8")
    for i, (speed, ay, met) in enumerate(steady_points):
        run = steady / "runs" / "VehicleSim" / f"run_{i:04d}"
        run.mkdir(parents=True)
        (run / "manifest.json").write_text(json.dumps({"case": {"_testVel": speed, "targetAy": ay, "useMode": 3}}), encoding="utf-8")
        r = ay / speed
        road = L * r / speed + 2 * K * ay
        (run / "BobLib.Experiments.Standards.VehicleSim_res.csv").write_text(
            '"time","accY","handwheelAngle","leftSteerAngle","rightSteerAngle","yawVel","velX","velY","sideslip",'
            '"steerExcess","steadyStateConditionsMet"\n'
            f"0,0,0,0,0,0,{speed},0,0,0,0\n"
            f"40,{ay},{RATIO * road},{road},{road},{r},{speed},0,{BETA_PER_AY * ay},{2 * K * ay},{met}\n", encoding="utf-8")
    transient = root / "standard-eval-transient" / "generated_results"
    transient.mkdir(parents=True)
    transient.joinpath("transient_eval_report_metrics.csv").write_text(
        "standard,group,metric,value,units,description\n"
        "TransientEval,general,representative_testVel_mps,15.0,m/s,x\n"
        "TransientEval,step,yaw_rise_time_s,0.2,s,x\n", encoding="utf-8")


def step_rows(tau):
    rows = []
    for t in np.arange(-1.0, 6.0, 0.01):
        steer = steer_ramp(np.array([t]), 1.0, 0.02, 5.0)[0]
        resp = first_order(np.array([t]), 1.0, tau)[0]
        rows.append({"t_s": t, "phase": "maneuver", "speed_mps": 15.0, "handwheel_deg": steer,
                     "ay_mps2": 4.0 * resp, "yaw_rate_radps": 0.27 * resp})
    return rows


def test_compare_all_matches_runs_and_falls_back_to_the_metrics_csv(tmp_path):
    drive, bob = tmp_path / "drive", tmp_path / "car"
    drive.mkdir()
    write_run(drive, "steady-state-15mps", "steady-state", holds(15.0, [1.0, 2.0, 3.0, 4.0]),
              bicycle_rows(15.0, [1.0, 2.0, 3.0, 4.0]))
    write_run(drive, "step-steer-15mps-left-5deg", "step-steer",
              {"speed": {"target_mps": 15.0}, "steer": {"mode": "step", "amplitude_deg": 5.0, "start_s": 1.0}},
              step_rows(0.1))
    accel = [{"t_s": t, "speed_mps": max(0.0, 4.0 * t)} for t in np.arange(-1.0, 6.0, 0.01)]
    write_run(drive, "accel-0-60", "accel-0-60", {"metric_speed_mps": 60 / 3.6}, accel, source={"bobsim_file": None})
    write_bobsim(bob, [(15.0, a, 1.0) for a in (1.0, 2.0, 3.0, 4.0)] + [(15.0, 5.0, 0.0)])

    rows, _, targets = compare_all(load_beamng_runs(drive), bob)
    by = {(r.maneuver, r.metric): r for r in rows}

    ug = by[("steady-state", "understeer_gradient_deg_per_g")]
    assert ug.beamng == pytest.approx(math.degrees(K) * 9.81, rel=1e-6)
    assert ug.bobsim == pytest.approx(2 * math.degrees(K) * 9.81, rel=1e-6)
    assert ug.bobsim_source == "runs"
    assert ug.delta_pct == pytest.approx(-50.0, rel=1e-6)
    # The unsettled BobSim point at 5 m/s^2 is left out.
    assert by[("steady-state", "ay_max_mps2")].bobsim == pytest.approx(4.0)

    yaw = by[("step-steer", "yaw_rise_time_s")]
    assert yaw.beamng == pytest.approx(0.1 * math.log(10) - 0.01, abs=0.01)
    assert (yaw.bobsim, yaw.bobsim_source) == (0.2, "metrics csv")
    assert by[("step-steer", "ay_rise_time_s")].bobsim_source == "none"

    t60 = by[("accel-0-60", "time_0_60_s")]
    assert t60.beamng == pytest.approx(60 / 3.6 / 4.0, abs=1e-9) and t60.bobsim_source == "none"
    assert targets["ramp-steer"] is None


def test_cli_writes_the_summary_files(tmp_path):
    drive = tmp_path / "drive"
    drive.mkdir()
    write_run(drive, "steady-state-15mps", "steady-state", holds(15.0, [1.0, 2.0, 3.0]), bicycle_rows(15.0, [1.0, 2.0, 3.0]))
    write_bobsim(tmp_path / "car", [(15.0, a, 1.0) for a in (1.0, 2.0, 3.0)])
    out_dir = tmp_path / "out"
    stdout = io.StringIO()
    code = cli.main(["--beamng", str(drive), "--bobsim", str(tmp_path / "car"), "--out", str(out_dir), "--no-plots"],
                    stdout=stdout)
    assert code == 0
    summary = read_table(out_dir / "summary.csv")
    assert "understeer_gradient_deg_per_g" in summary["metric"]
    md = (out_dir / "summary.md").read_text(encoding="utf-8")
    assert "BobSim `eed0aba8`" in md and "bundle `orion-test`" in md
    assert "| 15 | understeer_gradient_deg_per_g | deg/g |" in md
    assert not list(out_dir.glob("*.png"))


def test_cli_fails_without_beamng_runs(tmp_path, capsys):
    assert cli.main(["--beamng", str(tmp_path / "none"), "--out", str(tmp_path / "out")]) == 1
    assert "no BeamNG runs" in capsys.readouterr().err
