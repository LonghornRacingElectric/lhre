import math
from dataclasses import dataclass

import numpy as np

from beamng.compare import metrics as m
from beamng.compare.data import TARGETS, case_speed, load_bobsim_target

STEADY_UNITS = {
    "understeer_gradient_deg_per_g": "deg/g",
    "handwheel_angle_gradient_deg_per_g": "deg/g",
    "roadwheel_angle_gradient_deg_per_g": "deg/g",
    "sideslip_gradient_deg_per_g": "deg/g",
    "ay_max_mps2": "m/s^2",
}
# Our name -> BobSim metrics CSV name, where they differ.
BOBSIM_NAMES = {"ay_max_mps2": "ay_max"}
STEP_UNITS = {
    "ay_rise_time_s": "s", "yaw_rise_time_s": "s",
    "ay_peak_response_time_s": "s", "yaw_peak_response_time_s": "s",
    "ay_overshoot_pct": "%", "yaw_overshoot_pct": "%",
    "ay_gain_dc": "(m/s^2)/rad", "yaw_gain_dc": "(rad/s)/rad",
}
ACCEL_UNITS = {"time_0_60_s": "s", "distance_0_60_m": "m"}
SPEED_TOL = 0.05


@dataclass
class Row:
    maneuver: str
    metric: str
    unit: str
    speed_mps: float
    beamng: float
    bobsim: float
    bobsim_source: str
    run_id: str

    @property
    def delta(self):
        return self.beamng - self.bobsim

    @property
    def delta_pct(self):
        return self.delta / abs(self.bobsim) * 100.0 if self.bobsim and math.isfinite(self.bobsim) else math.nan


def _fit_band(run):
    fit = run.source.get("fit") or {}
    return float(fit.get("ay_min_magnitude", 1.0)), float(fit.get("ay_linear_max", 4.0))


def _csv_value(target, name, speed, group=""):
    if target is None:
        return math.nan
    source_speed = target.metric("metric_source_velocity_mps", group)
    if not math.isfinite(source_speed):
        source_speed = target.metric("representative_testVel_mps", "general")
    if not math.isfinite(source_speed) or abs(source_speed - speed) > SPEED_TOL:
        return math.nan
    return target.metric(BOBSIM_NAMES.get(name, name), group)


def _rows(maneuver, run_id, speed, units, ours, theirs, source):
    rows = []
    for name, unit in units.items():
        bob, src = theirs.get(name, math.nan), source
        if not math.isfinite(bob):
            src = "none"
        rows.append(Row(maneuver, name, unit, speed, ours.get(name, math.nan), bob, src, run_id))
    return rows


def compare_steady(runs, target, include_unsettled=False):
    rows, plot = [], []
    bob_points = m.bobsim_steady_points(target.runs) if target else None
    for run in runs:
        holds = run.params["steer"]["holds"]
        points = m.beamng_steady_points(run.table, [h["speed_mps"] for h in holds], include_unsettled)
        ay_min, ay_max = _fit_band(run)
        for speed in sorted({h["speed_mps"] for h in holds}):
            ours = m.steady_metrics(points.at_speed(speed, SPEED_TOL), ay_min, ay_max)
            theirs, source = {}, "runs"
            if bob_points is not None and bob_points.speed.size:
                theirs = m.steady_metrics(bob_points.at_speed(speed, SPEED_TOL), ay_min, ay_max)
            if not any(math.isfinite(theirs.get(k, math.nan)) for k in STEADY_UNITS):
                theirs = {k: _csv_value(target, k, speed) for k in STEADY_UNITS}
                source = "metrics csv"
            rows += _rows("steady-state", run.id, speed, STEADY_UNITS, ours, theirs, source)
            bob_at = bob_points.at_speed(speed, SPEED_TOL) if bob_points is not None else None
            plot.append((speed, points.at_speed(speed, SPEED_TOL), bob_at))
    return rows, plot


def _beamng_step(run, smooth_s):
    t = run.table["t_s"]
    ay = m.smooth_by_time(t, run.table["ay_mps2"], smooth_s)
    steer = np.radians(run.table["handwheel_deg"])
    step_time = float(run.params["steer"]["start_s"])
    return t, steer, ay, run.table["yaw_rate_radps"], step_time


def compare_step(runs, target, smooth_s):
    rows, plot = [], []
    for run in runs:
        speed = float(run.params["speed"]["target_mps"])
        amp = math.radians(float(run.params["steer"]["amplitude_deg"]))
        t, steer, ay, yaw, step_time = _beamng_step(run, smooth_s)
        ours = m.step_metrics(t, steer, ay, yaw, step_time)
        theirs, source, bob_series = {}, "runs", None
        for case, table in (target.runs if target else []):
            if float(case.get("useMode", -1)) != 2 or abs(case_speed(case) - speed) > SPEED_TOL:
                continue
            if abs(float(case.get("frRampSteerHeight", math.nan)) - amp) > 1e-6:
                continue
            bob_step = float(case.get("steerStart", 1.0))
            theirs = m.step_metrics(table["time"], table["handwheelAngle"], table["accY"], table["yawVel"], bob_step)
            bob_series = (table["time"] - bob_step, table["accY"], table["yawVel"])
            break
        if not theirs:
            theirs = {k: _csv_value(target, k, speed, "step") for k in STEP_UNITS}
            source = "metrics csv"
        rows += _rows("step-steer", run.id, speed, STEP_UNITS, ours, theirs, source)
        plot.append((speed, (t - step_time, ay, yaw), bob_series))
    return rows, plot


SINE_UNITS = {"ay_gain": "(m/s^2)/rad", "yaw_gain": "(rad/s)/rad", "ay_phase_deg": "deg", "yaw_phase_deg": "deg"}


def _bobsim_sine(target, speed, freq):
    """BobSim's metrics CSV keeps the gains at the peak frequency and the phases at 0.5 Hz and 1 Hz."""
    out = {}
    tag = {0.5: "0p5hz", 1.0: "1hz"}.get(round(freq, 3))
    if tag:
        out["ay_phase_deg"] = _csv_value(target, f"ay_phase_{tag}", speed, "frequency")
        out["yaw_phase_deg"] = _csv_value(target, f"yaw_phase_{tag}", speed, "frequency")
    for name in ("ay", "yaw"):
        if abs(_csv_value(target, f"{name}_gain_peak_freq", speed, "frequency") - freq) < 1e-6:
            out[f"{name}_gain"] = _csv_value(target, f"{name}_gain_peak", speed, "frequency")
    return out


def compare_sine(runs, target, smooth_s):
    rows = []
    for run in runs:
        st = run.params["steer"]
        speed = float(run.params["speed"]["target_mps"])
        t = run.table["t_s"]
        ay = m.smooth_by_time(t, run.table["ay_mps2"], smooth_s)
        steer = np.radians(run.table["handwheel_deg"])
        ours = m.sine_metrics(t, steer, ay, run.table["yaw_rate_radps"], float(st["freq_hz"]), float(st["start_s"]),
                              int(st.get("analyze_after_cycles", 1)))
        theirs = _bobsim_sine(target, speed, float(st["freq_hz"]))
        rows += _rows("sine-steer", run.id, speed, SINE_UNITS, ours, theirs, "metrics csv")
    return rows


def _ramp_metrics(t, ay, handwheel_rad, steer_excess, start_s, ay_min, ay_max):
    mask = np.asarray(t) >= start_s
    unused = np.full(int(mask.sum()), math.nan)
    pts = m.SteadyPoints(speed=unused, ay=np.asarray(ay)[mask], handwheel=np.asarray(handwheel_rad)[mask],
                         roadwheel=unused, yaw_rate=unused, sideslip=unused, steer_excess=np.asarray(steer_excess)[mask])
    out = m.steady_metrics(pts, ay_min, ay_max)
    return {k: out[k] for k in ("understeer_gradient_deg_per_g", "handwheel_angle_gradient_deg_per_g", "ay_max_mps2")}


def compare_ramp(runs, target, smooth_s):
    units = {k: STEADY_UNITS[k] for k in ("understeer_gradient_deg_per_g", "handwheel_angle_gradient_deg_per_g", "ay_max_mps2")}
    rows = []
    for run in runs:
        speed = float(run.params["speed"]["target_mps"])
        ay_min, ay_max = _fit_band(run)
        t = run.table["t_s"]
        p = m.beamng_points(run.table, np.ones(len(t), dtype=bool))
        ay = m.smooth_by_time(t, run.table["ay_mps2"], smooth_s)
        ours = _ramp_metrics(t, ay, p.handwheel, p.steer_excess, float(run.params["steer"]["start_s"]), ay_min, ay_max)
        theirs, source = {}, "runs"
        for case, table in (target.runs if target else []):
            if abs(case_speed(case) - speed) <= SPEED_TOL:
                theirs = _ramp_metrics(table["time"], table["accY"], table["handwheelAngle"], table["steerExcess"],
                                       float(case.get("steerStart", 0.0)), ay_min, ay_max)
                break
        if not theirs:
            theirs = {k: _csv_value(target, k, speed) for k in units}
            source = "metrics csv"
        rows += _rows("ramp-steer", run.id, speed, units, ours, theirs, source)
    return rows


def compare_accel(runs):
    rows = []
    for run in runs:
        target = float(run.params.get("metric_speed_mps", 60.0 / 3.6))
        ours = m.accel_metrics(run.table["t_s"], run.table["speed_mps"], target)
        rows += _rows("accel-0-60", run.id, 0.0, ACCEL_UNITS, ours, {}, "none")
    return rows


def compare_all(beamng_runs, bobsim_root, smooth_s=0.05, include_unsettled=False):
    targets = {name: load_bobsim_target(bobsim_root / folder) for name, folder in TARGETS.items()}
    by = {}
    for run in beamng_runs:
        by.setdefault(run.maneuver, []).append(run)
    rows, plots = [], {}
    if "steady-state" in by:
        r, plots["steady-state"] = compare_steady(by["steady-state"], targets["steady-state"], include_unsettled)
        rows += r
    if "step-steer" in by:
        r, plots["step-steer"] = compare_step(by["step-steer"], targets["step-steer"], smooth_s)
        rows += r
    if "sine-steer" in by:
        rows += compare_sine(by["sine-steer"], targets["step-steer"], smooth_s)
    if "ramp-steer" in by:
        rows += compare_ramp(by["ramp-steer"], targets["ramp-steer"], smooth_s)
    if "accel-0-60" in by:
        rows += compare_accel(by["accel-0-60"])
    return rows, plots, targets
