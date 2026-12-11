import math
import subprocess
from dataclasses import dataclass
from pathlib import Path

import yaml

from beamng.drive.backend import MANEUVER_DIR

CONFIGS = {
    "steady-state": "simulations/response/mbd/steady_state/steady_state_eval_config.yml",
    "step-steer": "simulations/response/mbd/transient/transient_eval_config.yml",
    "ramp-steer": "simulations/response/mbd/ramp_steer/ramp_steer_eval_config.yml",
}
TRANSIENT_CODE = "simulations/response/mbd/transient/transient_eval_sim.py"
# TransientEvalSim._step_stop_time ends a step case 5 s after stepTime.
STEP_STOP_AFTER_S = 5.0
ACCEL_METRIC_KMH = 60.0
ACCEL_END_KMH = 65.0
ACCEL_TIMEOUT_S = 20.0

SPEED_DEFAULTS = {
    "kp": 0.4, "ki": 0.2, "brake_gain": 1.0,
    "accel_limit_mps2": 3.0, "tolerance_mps": 0.2, "approach_timeout_s": 60.0,
}
CURVATURE_DEFAULTS = {"kp_deg_m": 150.0, "ki_deg_m_s": 400.0, "record_s": 1.0, "filter_s": 0.3, "max_sideslip_ratio": 0.35}


@dataclass
class Run:
    id: str
    params: dict
    source: dict


def load_configs(bobsim_root):
    root = Path(bobsim_root)
    configs = {}
    for name, rel in CONFIGS.items():
        path = root / rel
        if not path.is_file():
            raise FileNotFoundError(f"{path} does not exist. Run make init in simulation/ to check out BobSim.")
        configs[name] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return configs


def bobsim_sha(bobsim_root):
    try:
        out = subprocess.run(["git", "-C", str(bobsim_root), "rev-parse", "HEAD"],
                             check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


def _base(run_id, maneuver, log_hz, settle_s):
    return {
        "id": run_id, "maneuver": maneuver,
        "csv": f"{MANEUVER_DIR}/{run_id}.csv", "status": f"{MANEUVER_DIR}/{run_id}.status.json",
        "log_hz": log_hz, "settle_s": settle_s, "throttle_mode": "pi", "speed": dict(SPEED_DEFAULTS),
    }


def _floats(value):
    return [float(v) for v in (value if isinstance(value, (list, tuple)) else [value])]


def _select(values, speeds):
    if not speeds:
        return values
    picked = [v for v in values if any(abs(v - s) < 1e-9 for s in speeds)]
    missing = [s for s in speeds if not any(abs(v - s) < 1e-9 for v in values)]
    if missing:
        raise ValueError(f"BobSim defines no case at {missing} m/s. It defines {values} m/s.")
    return picked


def velocity_caps(sweep):
    raw = sweep.get("maxAyByVelocity") or {}
    if isinstance(raw, dict):
        return {float(v): float(cap) for v, cap in raw.items()}
    if all(isinstance(item, (list, tuple)) and len(item) == 2 for item in raw):
        return {float(v): float(cap) for v, cap in raw}
    raise ValueError("sweep.maxAyByVelocity has a form that lhre does not read. Read BobSim's steady_state_eval_sim.py.")


def ay_cap(sweep, velocity):
    cap = next((c for v, c in velocity_caps(sweep).items() if abs(v - velocity) <= 1e-9), None)
    return cap if cap is not None else max(abs(a) for a in _floats(sweep["targetAys"]))


def target_ays(sweep, velocity):
    cap = ay_cap(sweep, velocity)
    return [abs(a) for a in _floats(sweep["targetAys"]) if a != 0.0 and abs(a) <= cap + 1e-9]


def steady_state(cfg, speeds=(), radius=None, log_hz=100.0, settle_s=3.0, steer_gains=None):
    sweep = cfg["sweep"]
    init = cfg["simulation"]["init_parameters"]
    steer = {
        "mode": "curvature",
        "ay_rate_mps3": float(init["steadyStateAyRampRate"]),
        "ay_tolerance_mps2": float(init["steadyStateAyTolerance"]),
        "speed_tolerance_mps": float(init["steadyStateSpeedTolerance"]),
        "yaw_acc_tolerance_radps2": float(init["steadyStateYawRateDerivativeTolerance"]),
        "hold_s": float(init["steadyHoldDuration"]),
        "timeout_s": float(init["steadyStateSettleTimeout"]),
        "max_handwheel_deg": math.degrees(float(init["steadyStateMaxHandwheel"])),
        **CURVATURE_DEFAULTS,
        **(steer_gains or {}),
    }
    source = {
        "bobsim_file": CONFIGS["steady-state"],
        "keys": ["sweep.testVels", "sweep.targetAys", "sweep.maxAyByVelocity", "simulation.init_parameters.steadyStateAyRampRate",
                 "simulation.init_parameters.steadyStateAyTolerance", "simulation.init_parameters.steadyStateSpeedTolerance",
                 "simulation.init_parameters.steadyStateYawRateDerivativeTolerance", "simulation.init_parameters.steadyHoldDuration",
                 "simulation.init_parameters.steadyStateSettleTimeout", "simulation.init_parameters.steadyStateMaxHandwheel"],
        "fit": {"ay_min_magnitude": float(cfg["fit"]["ay_min_magnitude"]), "ay_linear_max": float(cfg["fit"]["ay_linear_max"])},
    }
    velocities = _select(_floats(sweep["testVels"]), speeds)
    if radius is None:
        groups = [(f"steady-state-{v:g}mps", [(v, a) for a in target_ays(sweep, v)]) for v in velocities]
    else:
        holds = [(v, v * v / radius) for v in velocities if v * v / radius <= ay_cap(sweep, v) + 1e-9]
        groups = [(f"steady-state-r{radius:g}m", holds)]
    runs = []
    for run_id, holds in groups:
        if not holds:
            raise ValueError(f"{run_id}: no hold is inside the BobSim lateral acceleration caps.")
        params = _base(run_id, "steady-state", log_hz, settle_s)
        params["speed"]["target_mps"] = holds[0][0]
        params["steer"] = dict(steer, holds=[{"speed_mps": v, "curvature_inv_m": a / (v * v)} for v, a in holds])
        runs.append(Run(run_id, params, source))
    return runs


def step_steer(cfg, speeds=(), log_hz=100.0, settle_s=3.0):
    test = cfg["test"]
    step_time = float(test["stepTime"])
    rise = float(test["stepDuration"])
    signs = {"left": 1.0, "right": -1.0}
    source = {
        "bobsim_file": CONFIGS["step-steer"],
        "keys": ["test.testVel", "test.stepTime", "test.steerStep_deg", "test.stepDuration", "test.directions"],
        "code": f"{TRANSIENT_CODE} TransientEvalSim._step_stop_time (stepTime + {STEP_STOP_AFTER_S:g} s)",
    }
    runs = []
    for v in _select(_floats(test["testVel"]), speeds):
        for amp in _floats(test["steerStep_deg"]):
            for direction in test.get("directions", ["left"]):
                run_id = f"step-steer-{v:g}mps-{direction}-{amp:g}deg"
                params = _base(run_id, "step-steer", log_hz, settle_s)
                params["speed"]["target_mps"] = v
                params["duration_s"] = step_time + STEP_STOP_AFTER_S
                params["steer"] = {"mode": "step", "amplitude_deg": signs[direction] * amp, "start_s": step_time, "rise_s": rise}
                runs.append(Run(run_id, params, source))
    return runs


def sine_steer(cfg, speeds=(), log_hz=100.0, settle_s=3.0):
    """BobSim's continuous sine steer: a slalom at each sweep frequency, from the transient config."""
    test = cfg["test"]
    start = float(test["stepTime"])
    cycles = int(test.get("n_cycles", 5))
    skip = int(test.get("analyze_cycles_after", 1))
    signs = {"left": 1.0, "right": -1.0}
    direction = test.get("representative_cont_direction", "left")
    source = {
        "bobsim_file": CONFIGS["step-steer"],
        "keys": ["test.testVel", "test.stepTime", "test.sweep_freq_hz", "test.sweep_amp_deg", "test.n_cycles",
                 "test.analyze_cycles_after", "test.representative_cont_direction"],
        "code": f"{TRANSIENT_CODE} TransientEvalSim._continuous_metrics",
    }
    runs = []
    for v in _select(_floats(test["testVel"]), speeds):
        for freq in _floats(test["sweep_freq_hz"]):
            for amp in _floats(test["sweep_amp_deg"]):
                run_id = f"sine-steer-{v:g}mps-{freq:g}hz-{amp:g}deg"
                params = _base(run_id, "sine-steer", log_hz, settle_s)
                params["speed"]["target_mps"] = v
                params["duration_s"] = start + cycles / freq + 0.2
                params["steer"] = {"mode": "sine", "amplitude_deg": signs[direction] * amp, "start_s": start,
                                   "freq_hz": freq, "cycles": cycles, "analyze_after_cycles": skip}
                runs.append(Run(run_id, params, source))
    return runs


def ramp_steer(cfg, speeds=(), log_hz=100.0, settle_s=3.0):
    sim = cfg["simulation"]
    init = sim["init_parameters"]
    source = {
        "bobsim_file": CONFIGS["ramp-steer"],
        "keys": ["sweep.testVels", "sweep.maxAy", "simulation.init_parameters.steerStart",
                 "simulation.init_parameters.handwheelRampRate", "simulation.stop_time"],
        "fit": {"ay_min_magnitude": float(cfg["fit"]["ay_min_magnitude"]), "ay_linear_max": float(cfg["fit"]["ay_linear_max"])},
    }
    runs = []
    for v in _select(_floats(cfg["sweep"]["testVels"]), speeds):
        run_id = f"ramp-steer-{v:g}mps"
        params = _base(run_id, "ramp-steer", log_hz, settle_s)
        params["speed"]["target_mps"] = v
        params["duration_s"] = float(sim["stop_time"])
        params["steer"] = {
            "mode": "ramp", "start_s": float(init["steerStart"]),
            "rate_degps": math.degrees(float(init["handwheelRampRate"])),
            "max_ay_mps2": float(cfg["sweep"]["maxAy"]),
        }
        runs.append(Run(run_id, params, source))
    return runs


def accel_0_60(log_hz=100.0, settle_s=1.0):
    run_id = "accel-0-60"
    params = _base(run_id, "accel-0-60", log_hz, settle_s)
    params["throttle_mode"] = "full"
    params["end_speed_mps"] = ACCEL_END_KMH / 3.6
    params["duration_s"] = ACCEL_TIMEOUT_S
    params["metric_speed_mps"] = ACCEL_METRIC_KMH / 3.6
    params["steer"] = {"mode": "none"}
    source = {"bobsim_file": None, "note": "lhre definition. BobSim has no 0 to 60 km/h run."}
    return [Run(run_id, params, source)]


TOP_SPEED_DURATION_S = 25.0


def top_speed(log_hz=100.0, settle_s=1.0):
    """Full throttle from rest in a straight line for 25 s, long enough to reach the motor speed limit."""
    run_id = "top-speed"
    params = _base(run_id, "top-speed", log_hz, settle_s)
    params["throttle_mode"] = "full"
    params["duration_s"] = TOP_SPEED_DURATION_S
    params["steer"] = {"mode": "none"}
    source = {"bobsim_file": None, "note": "lhre definition. Checks the inverter speed clamp at about 6000 rpm."}
    return [Run(run_id, params, source)]


# Driver-like abuse that the BobSim evaluations do not cover. Times are from the start of the maneuver phase.
ABUSE_EVENT_S = 0.5
ABUSE_STEER_RISE_S = 0.1
ABUSE_CORNER_SPEED_MPS = 22.0
ABUSE_CORNER_LOCK_FRACTION = 0.1
ABUSE_CORNER_POWER_S = 4.0
# A tightening turn: the handwheel turns smoothly to half lock in 8 s at a held speed, past the grip limit.
ABUSE_TIGHTEN_SPEEDS_MPS = (22.0, 27.0)
ABUSE_TIGHTEN_LOCK_FRACTION = 0.5
ABUSE_TIGHTEN_RAMP_S = 8.0
# A cone on the centre line, far enough ahead that the car hits it at the held speed. The game engine watcher sees the
# cone once per frame, so the run is slow: at 5 m/s the car moves 1.5 cm in a 3 ms frame and 17 cm in a 33 ms frame.
ABUSE_CONE_SPEED_MPS = 5.0
ABUSE_CONE_AHEAD_M = 30.0
ABUSE_CONE_CONFIG = "orange_small"
# Power through a mild corner as Gray drives it, on a gamepad: the stick and the right trigger go through the game's
# gamepad filter. The corner is 36 and 54 km/h with the stick at 15% of lock, and the trigger ramps in 0.15 s.
GAMEPAD_CORNER_SPEEDS_MPS = (10.0, 15.0)
GAMEPAD_CORNER_LOCK_FRACTION = 0.15
GAMEPAD_STICK_RISE_S = 0.2
GAMEPAD_TRIGGER_S = 3.0
GAMEPAD_TRIGGER_RAMP_S = 0.15
GAMEPAD_TRIGGERS = (0.5, 1.0)
# The game's steering assists act on the gamepad and keyboard filters only. These are Gray's settings: the oversteer
# and understeer reduction are off. The runner sets them for each filtered run and then sets the old values back, so a
# run does not depend on the settings of the user folder. With the defaults, the oversteer reduction turned the stick
# by up to 5% of the lock in the gamepad corner, and the yaw swing grew from 0.37 to 0.58 rad/s.
FILTERED_RUN_SETTINGS = {"steeringStabilizationEnabled": False, "steeringUndersteerReductionEnabled": False}


def _abuse_run(run_id, speed, lock_fraction, pedals, duration_s, log_hz, settle_s, input_filter="direct",
               steer_start_s=ABUSE_EVENT_S, rise_s=ABUSE_STEER_RISE_S, full_throttle=False, yaw_check=False):
    params = _base(run_id, "abuse", log_hz, settle_s)
    params["speed"]["target_mps"] = speed
    params["steer"] = {"mode": "step", "lock_fraction": lock_fraction, "start_s": steer_start_s, "rise_s": rise_s}
    params["pedals"] = pedals
    params["duration_s"] = duration_s
    params["input_filter"] = input_filter
    params["wheel_log"] = True
    params["event_s"] = steer_start_s if not pedals else min([steer_start_s] + [p["t_s"] for p in pedals])
    params["yaw_check"] = yaw_check
    if full_throttle:
        params["throttle_mode"] = "full"
    return Run(run_id, params, {"bobsim_file": None, "note": "lhre abuse run. BobSim has no such case."})


def abuse(log_hz=100.0, settle_s=1.0, only=()):
    """Hard braking, fast steering to full lock and power in a corner, with direct and keyboard steering."""
    brake = [{"t_s": ABUSE_EVENT_S, "throttle": 0.0, "brake": 1.0}]
    runs = []
    for speed in (27.0, 37.0):
        for pct in (0, 30, 100):
            runs.append(_abuse_run(f"abuse-brake-{speed:g}mps-steer{pct}", speed, pct / 100, brake, 4.5, log_hz, settle_s))
    for throttle in (0, 100):
        runs.append(_abuse_run(f"abuse-lock-{ABUSE_CORNER_SPEED_MPS:g}mps-throttle{throttle}", ABUSE_CORNER_SPEED_MPS, 1.0,
                               [{"t_s": ABUSE_EVENT_S, "throttle": throttle / 100, "brake": 0.0}], 3.0, log_hz, settle_s))
    power = [{"t_s": ABUSE_CORNER_POWER_S, "throttle": 1.0, "brake": 0.0}]
    runs.append(_abuse_run(f"abuse-corner-power-{ABUSE_CORNER_SPEED_MPS:g}mps", ABUSE_CORNER_SPEED_MPS,
                           ABUSE_CORNER_LOCK_FRACTION, power, ABUSE_CORNER_POWER_S + 3.0, log_hz, settle_s,
                           steer_start_s=0.0, rise_s=1.0, yaw_check=True))
    # Half pedal, as a player on a pad or a pedal often gives. The VCU pedal curve matters here, not at full pedal.
    half = [{"t_s": ABUSE_CORNER_POWER_S, "throttle": 0.5, "brake": 0.0}]
    runs.append(_abuse_run(f"abuse-corner-halfpower-{ABUSE_CORNER_SPEED_MPS:g}mps", ABUSE_CORNER_SPEED_MPS,
                           ABUSE_CORNER_LOCK_FRACTION, half, ABUSE_CORNER_POWER_S + 3.0, log_hz, settle_s,
                           steer_start_s=0.0, rise_s=1.0, yaw_check=True))
    runs.append(_abuse_run("abuse-launch-lock", 0.0, 1.0, [], 4.0, log_hz, settle_s, steer_start_s=0.0,
                           full_throttle=True))
    for speed in ABUSE_TIGHTEN_SPEEDS_MPS:
        run = _abuse_run(f"abuse-tighten-{speed:g}mps", speed, 0.0, [], ABUSE_TIGHTEN_RAMP_S + 2.0, log_hz, settle_s)
        run.params["steer"] = {"mode": "ramp", "start_s": ABUSE_EVENT_S,
                               "rate_lock_fraction": ABUSE_TIGHTEN_LOCK_FRACTION / ABUSE_TIGHTEN_RAMP_S,
                               "max_lock_fraction": ABUSE_TIGHTEN_LOCK_FRACTION}
        runs.append(run)
    cone = _abuse_run("abuse-cone-nose", ABUSE_CONE_SPEED_MPS, 0.0, [], 8.0, log_hz, settle_s)
    cone.params["steer"] = {"mode": "none"}
    cone.params["cone"] = {"ahead_m": ABUSE_CONE_AHEAD_M, "config": ABUSE_CONE_CONFIG}
    runs.append(cone)
    for speed in GAMEPAD_CORNER_SPEEDS_MPS:
        for trigger in GAMEPAD_TRIGGERS:
            rid = f"abuse-gamepad-corner-{speed:g}mps-thr{trigger * 100:.0f}"
            pedals = [{"t_s": GAMEPAD_TRIGGER_S, "throttle": trigger, "brake": 0.0, "ramp_s": GAMEPAD_TRIGGER_RAMP_S}]
            run = _abuse_run(rid, speed, GAMEPAD_CORNER_LOCK_FRACTION, pedals, GAMEPAD_TRIGGER_S + 3.0, log_hz,
                             settle_s, input_filter="gamepad", steer_start_s=0.0, rise_s=GAMEPAD_STICK_RISE_S,
                             yaw_check=True)
            run.params["pedal_filter"] = "gamepad"
            run.params["game_settings"] = dict(FILTERED_RUN_SETTINGS)
            # The drive logger records the run, with the camera, as it would for Gray's key press.
            run.params["logger"] = f"{MANEUVER_DIR}/{rid}.log.csv"
            runs.append(run)
    # The game's keyboard filter limits the steering rate and the lock at speed, as a player on keys has it.
    for run in list(runs):
        if run.id in ("abuse-brake-27mps-steer100", "abuse-lock-22mps-throttle0", "abuse-lock-22mps-throttle100",
                      "abuse-corner-power-22mps"):
            params = dict(run.params, input_filter="keyboard", game_settings=dict(FILTERED_RUN_SETTINGS))
            kid = f"{run.id}-kbd"
            params.update(id=kid, csv=f"{MANEUVER_DIR}/{kid}.csv", status=f"{MANEUVER_DIR}/{kid}.status.json")
            runs.append(Run(kid, params, run.source))
    if only:
        unknown = sorted(set(only) - {r.id for r in runs})
        if unknown:
            raise ValueError(f"no abuse run named {unknown}")
        runs = [r for r in runs if r.id in only]
    return runs


# The columns of a drive log that a playback needs.
PLAYBACK_COLUMNS = ("t_s", "steering_raw", "steering_filter", "throttle_raw", "throttle_filter", "brake_raw")


def playback_inputs(log_text, t_from, t_to):
    """The rows of a drive log (the logger's CSV) between t_from and t_to, with only the input columns, and the speed
    at t_from. The game replays them through the filters they were recorded with."""
    lines = [line for line in log_text.splitlines() if line.strip()]
    header = lines[0].split(",")
    missing = [c for c in PLAYBACK_COLUMNS + ("speed_mps",) if c not in header]
    if missing:
        raise ValueError(f"the drive log has no column {', '.join(missing)}")
    idx = {c: header.index(c) for c in PLAYBACK_COLUMNS + ("speed_mps",)}
    rows = [line.split(",") for line in lines[1:]]
    picked = [r for r in rows if t_from <= float(r[idx["t_s"]]) <= t_to]
    if len(picked) < 2:
        raise ValueError(f"the drive log has fewer than 2 rows from {t_from:g} s to {t_to:g} s")
    speed = float(picked[0][idx["speed_mps"]])
    out = [",".join(PLAYBACK_COLUMNS)] + [",".join(r[idx[c]] for c in PLAYBACK_COLUMNS) for r in picked]
    return "\n".join(out) + "\n", speed


def playback(name, t_from, t_to, speed, log_hz=100.0, settle_s=1.0):
    """Drive straight at the recorded speed, then replay a drive log's raw inputs from t_from to t_to."""
    rid = f"playback-{name}"
    params = _base(rid, "playback", log_hz, settle_s)
    params["speed"]["target_mps"] = max(speed, 0.0)
    params["steer"] = {"mode": "playback"}
    params["playback"] = {"csv": f"{MANEUVER_DIR}/inputs/{name}.csv", "t_from_s": t_from, "t_to_s": t_to}
    params["duration_s"] = t_to - t_from
    params["wheel_log"] = True
    params["logger"] = f"{MANEUVER_DIR}/{rid}.log.csv"
    return Run(rid, params, {"bobsim_file": None, "note": "lhre playback of a drive log."})
