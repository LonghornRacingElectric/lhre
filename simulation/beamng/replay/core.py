"""Open-loop replay of a drive day on lhr_orion: the inputs, the windows and the metrics.

The functions here need no game and no data, so the tests cover them. `python -m beamng.replay` reads the data and
writes the files. See the README, "Replay a drive day".

Signs: yaw rate, lateral acceleration and handwheel angle are positive to the left. Sideslip is heading minus course,
so it is positive when the nose points left of the path.
"""
import math

import numpy as np

# The aligned table of a drive day: one row per sample, on one clock. See the README for where each column comes from.
TABLE_COLUMNS = ("t_s", "speed_mps", "yaw_rate_radps", "ay_mps2", "handwheel_deg", "motor_torque_nm",
                 "brake_pressure_psi", "motor_rpm")
# Optional: a sideslip already estimated, or the gyro heading and the GPS course to estimate it from.
SIDESLIP_COLUMN = "sideslip_deg"
HEADING_COLUMNS = ("heading_rad", "course_rad")
# The game's input filter for recorded inputs: no smoothing.
FILTER_DIRECT = 2


def vcu_fraction(travel, deadzone, pedal_map, exponent):
    """The VCU's torque fraction for a pedal travel: the deadzone, the pedal map, then the power."""
    lo, hi = deadzone
    x = np.clip((np.asarray(travel, float) - lo) / (hi - lo), 0.0, 1.0)
    grid = np.linspace(0.0, 1.0, len(pedal_map))
    return np.interp(x, grid, pedal_map) ** exponent


def travel_for_torque(torque_nm, map_nm, deadzone, pedal_map, exponent):
    """The pedal travel that makes the VCU ask for torque_nm when the map gives map_nm. 0 for no drive torque.

    The logged motor torque already holds the driver's pedal, the VCU and the motor. So a replay that asks for the
    same torque does not depend on how the log's pedal channel was filtered.
    """
    frac = np.clip(np.asarray(torque_nm, float) / np.maximum(np.asarray(map_nm, float), 1e-9), 0.0, 1.0)
    grid = np.linspace(0.0, 1.0, len(pedal_map))
    x = np.interp(frac ** (1.0 / exponent), pedal_map, grid)
    lo, hi = deadzone
    return np.where(frac > 0, lo + x * (hi - lo), 0.0)


def brake_pedal(pressure_psi, decel_per_psi, full_pedal_decel, min_psi=5.0, extra_decel=0.0):
    """The game's brake input for a line pressure: the car's measured deceleration per psi over the model's
    deceleration at full pedal, without lock. Pressure below min_psi counts as none. extra_decel (for example the
    car's regeneration, in m/s^2) adds to the pressure's deceleration."""
    psi = np.maximum(np.asarray(pressure_psi, float), 0.0)
    extra = np.maximum(np.asarray(extra_decel, float), 0.0)
    want = np.where(psi >= min_psi, psi, 0.0) * decel_per_psi + extra
    return np.clip(want / full_pedal_decel, 0.0, 1.0)


def regen_decel(torque_nm, final_drive, wheel_radius_m, mass_kg):
    """The deceleration of the car's negative motor torque, in m/s^2. The game car has no regeneration with
    one-pedal driving off, so a replay can ask for it through the brake."""
    return np.maximum(-np.asarray(torque_nm, float), 0.0) * final_drive / wheel_radius_m / mass_kg


def steering_input(handwheel_deg, lock_deg):
    """The game's steering input: -1 is full left. The car's handwheel is positive to the left."""
    return np.clip(-np.asarray(handwheel_deg, float) / lock_deg, -1.0, 1.0)


def rear_slip_ratio(motor_rpm, speed_mps, final_drive, wheel_radius_m, min_speed=0.5):
    """The driven axle's slip ratio from the motor speed: the mean rear wheel speed over the car's speed, less 1."""
    wheel = np.asarray(motor_rpm, float) * 2 * math.pi / 60 / final_drive * wheel_radius_m
    return wheel / np.maximum(np.asarray(speed_mps, float), min_speed) - 1.0


def sideslip_from_course(heading_rad, course_rad):
    """Heading minus course, wrapped to -180..180 deg."""
    d = np.asarray(heading_rad, float) - np.asarray(course_rad, float)
    return np.degrees((d + math.pi) % (2 * math.pi) - math.pi)


def sideslip_kinematic(t, ay, speed, yaw_rate, min_speed=3.0):
    """Sideslip from d(beta)/dt = r - ay / v, integrated from 0. It drifts, so use it over a few seconds only."""
    rate = np.asarray(yaw_rate, float) - np.asarray(ay, float) / np.maximum(np.asarray(speed, float), min_speed)
    dt = np.diff(np.asarray(t, float), prepend=t[0])
    return np.degrees(np.cumsum(rate * dt))


def model_sideslip(vx, vy):
    """Heading minus course of a model run, from -180 to 180 deg.

    vx is the signed forward speed: speed_mps in a playback CSV goes below zero when the car spins. vy is positive to
    the left.
    """
    return -np.degrees(np.arctan2(np.asarray(vy, float), np.asarray(vx, float)))


def detect_events(t, sideslip_deg, speed, threshold=8.0, min_speed=6.0, gap_s=0.5):
    """Slides: each time |sideslip| passes threshold at speed. Returns [{"t0", "dur", "peak_deg"}].

    A slide ends where |sideslip| falls under half the threshold. A slide that starts within gap_s of the last one's
    end joins it.
    """
    t, b, v = (np.asarray(x, float) for x in (t, sideslip_deg, speed))
    b = np.where(np.isfinite(b), b, 0.0)
    events, i, n = [], 0, len(t)
    while i < n:
        if abs(b[i]) >= threshold and v[i] >= min_speed:
            j = i
            while j < n - 1 and abs(b[j + 1]) >= threshold / 2:
                j += 1
            peak = float(b[i:j + 1][np.argmax(np.abs(b[i:j + 1]))])
            if events and t[i] - (events[-1]["t0"] + events[-1]["dur"]) <= gap_s:
                last = events[-1]
                last["dur"] = round(float(t[j] - last["t0"]), 3)
                last["peak_deg"] = peak if abs(peak) > abs(last["peak_deg"]) else last["peak_deg"]
            else:
                events.append({"t0": round(float(t[i]), 3), "dur": round(float(t[j] - t[i]), 3), "peak_deg": peak})
            i = j + 1
        else:
            i += 1
    return events


def pick_windows(t, yaw_rate, handwheel_deg, events, lead=(4.0, 1.2), tail_s=1.5, max_s=10.0, steer_weight=0.004):
    """One window for each slide, from the calmest moment lead[0] to lead[1] s before it to tail_s after it.

    The calmest moment has the smallest |yaw rate| + steer_weight |handwheel|, so the car, which starts each run
    driving straight, starts close to the real car. A window that would start inside the last one joins it, up to
    max_s long.
    """
    t, r, hw = (np.asarray(x, float) for x in (t, yaw_rate, handwheel_deg))
    score = np.abs(r) + steer_weight * np.abs(hw)
    out = []
    for e in sorted(events, key=lambda e: e["t0"]):
        cand = np.flatnonzero((t >= e["t0"] - lead[0]) & (t <= e["t0"] - lead[1]))
        if len(cand) == 0:
            continue
        i = cand[np.argmin(score[cand])]
        start, end = round(float(t[i]), 2), round(e["t0"] + e["dur"] + tail_s, 2)
        if out and start < out[-1]["end"] and end - out[-1]["start"] <= max_s:
            out[-1]["end"] = max(out[-1]["end"], end)
            out[-1]["events"].append(e["t0"])
            continue
        out.append({"name": f"w{start:07.2f}", "start": start, "end": end, "events": [e["t0"]]})
    return out


def divergence_time(t, a, b, limit=0.5, hold_s=0.2):
    """The time until a and b differ by more than limit for hold_s. The last time if they never do."""
    t = np.asarray(t, float)
    bad = np.abs(np.asarray(a, float) - np.asarray(b, float)) > limit
    run = 0.0
    for i in range(1, len(t)):
        run = run + (t[i] - t[i - 1]) if bad[i] else 0.0
        if run >= hold_s:
            return float(t[i] - hold_s)
    return float(t[-1])


def onset_growth(t, beta, t0, direction, before=0.3, after=1.0):
    """How far the sideslip moves in the given direction from before the onset t0 to its peak in the next after s."""
    t, beta = np.asarray(t, float), np.asarray(beta, float)
    k = (t >= t0 - before) & (t <= t0 + after)
    if not k.any():
        return math.nan
    start = float(np.interp(t0 - before, t, beta))
    return float(np.max(direction * (np.clip(beta[k], -60, 60) - start)))


def _median(values):
    values = [v for v in values if v is not None and math.isfinite(v)]
    return float(np.median(values)) if values else math.nan


def real_metrics(real, window, slip_mask_deg=30.0):
    """The real car over one window: its peak |sideslip|, its peak rear slip ratio and each slide's growth.

    real: the reference table as arrays (t_s, speed_mps, yaw_rate_radps, sideslip_deg, rear_slip). The rear slip
    ratio skips samples past slip_mask_deg of sideslip or under 3 m/s, as window_metrics does for the model: there
    the forward speed goes to zero and the ratio means nothing.
    """
    t, beta = real["t_s"], np.nan_to_num(real["sideslip_deg"])
    k = (t >= window["start"]) & (t <= window["end"])
    slip = np.where((np.abs(beta) < slip_mask_deg) & (np.asarray(real["speed_mps"], float) > 3.0),
                    np.asarray(real["rear_slip"], float), np.nan)
    onsets = []
    for t0 in window["events"]:
        kk = (t >= t0 - 0.3) & (t <= t0 + 1.0)
        seg = beta[kk] - float(np.interp(t0 - 0.3, t, beta))
        direction = float(np.sign(seg[np.argmax(np.abs(seg))])) if kk.any() else 1.0
        onsets.append({"t0": t0, "direction": direction or 1.0,
                       "real_deg": onset_growth(t, beta, t0, direction or 1.0)})
    return {"peak_sideslip": float(np.max(np.abs(beta[k]))) if k.any() else math.nan,
            "peak_slip": float(np.nanmax(slip[k])) if np.isfinite(slip[k]).any() else math.nan,
            "onsets": onsets}


def window_metrics(real, window, model, skip_s=0.5, spin_deg=45.0, slip_mask_deg=30.0):
    """Compare one model run with the real car over one window.

    model: the run's t_s from the window start, speed_mps, yaw_rate_radps, sideslip_deg and rear_slip. The yaw and
    speed errors skip the first skip_s, where the model settles from straight driving. The rear slip ratio skips
    samples past slip_mask_deg of sideslip, where a spinning car has no useful slip ratio.
    """
    tm = np.asarray(model["t_s"], float)
    t_real = window["start"] + tm
    r_ref = np.interp(t_real, real["t_s"], real["yaw_rate_radps"])
    v_ref = np.interp(t_real, real["t_s"], real["speed_mps"])
    r_m, v_m = np.asarray(model["yaw_rate_radps"], float), np.asarray(model["speed_mps"], float)
    k = tm >= skip_s
    early = k & (tm <= skip_s + 2.0)
    beta_m = np.asarray(model["sideslip_deg"], float)
    slip = np.where((np.abs(beta_m) < slip_mask_deg) & (v_m > 3.0), np.asarray(model["rear_slip"], float), np.nan)
    onsets = [dict(o, model_deg=onset_growth(t_real, beta_m, o["t0"], o["direction"]))
              for o in real_metrics(real, window)["onsets"]]
    return {
        "yaw_rms": float(np.sqrt(np.mean((r_m[k] - r_ref[k]) ** 2))),
        "yaw_rms_early": float(np.sqrt(np.mean((r_m[early] - r_ref[early]) ** 2))),
        "divergence_s": divergence_time(tm, r_m, r_ref),
        "speed_error": float(np.mean(v_m[k] - v_ref[k])),
        "speed_error_2s": (float(np.interp(2.0, tm, v_m) - np.interp(window["start"] + 2.0, real["t_s"],
                                                                     real["speed_mps"]))
                           if tm[-1] >= 2.0 else math.nan),
        "spin": bool(np.nanmax(np.abs(beta_m)) > spin_deg),
        "peak_sideslip_model": float(np.nanmax(np.abs(beta_m))),
        "peak_slip_model": float(np.nanmax(slip)) if np.isfinite(slip).any() else math.nan,
        "onsets": onsets,
    }


def summarize_real(real, windows, slide_deg=10.0, spin_deg=45.0):
    """The real car's row: the same medians and counts as summarize, over every window."""
    rows = [real_metrics(real, w) for w in windows]
    onsets = [o for r in rows for o in r["onsets"]]
    return {
        "windows": len(rows),
        "spins": sum(r["peak_sideslip"] > spin_deg for r in rows),
        "slides": sum(r["peak_sideslip"] >= slide_deg for r in rows),
        "peak_sideslip": _median([r["peak_sideslip"] for r in rows]),
        "peak_slip": _median([r["peak_slip"] for r in rows]),
        "onset_growth": _median([o["real_deg"] for o in onsets]),
        "onsets": len(onsets),
    }


def summarize(results, slide_deg=10.0, onset_deg=5.0):
    """One row for a model: the medians and counts over its windows. results: the window_metrics of each window,
    None for a window with no run."""
    rows = [r for r in results if r is not None]
    calm = [r for r in rows if not r["spin"]]
    onsets = [o for r in rows for o in r["onsets"]]
    return {
        "windows": len(rows),
        "spins": sum(r["spin"] for r in rows),
        "slides_without_spin": sum(r["peak_sideslip_model"] >= slide_deg for r in calm),
        "peak_sideslip_model": _median([r["peak_sideslip_model"] for r in calm]),
        "peak_slip_model": _median([r["peak_slip_model"] for r in rows]),
        "yaw_rms_early": float(np.mean([r["yaw_rms_early"] for r in rows])) if rows else math.nan,
        "divergence_s": _median([r["divergence_s"] for r in rows]),
        # A spin stops the car, so its speed error says nothing about the drag or the brakes.
        "speed_error": _median([r["speed_error"] for r in calm]),
        "speed_error_2s": _median([r["speed_error_2s"] for r in calm]),
        "onset_growth_model": _median([o["model_deg"] for o in onsets]),
        "onsets_followed": sum(o["model_deg"] > onset_deg for o in onsets),
        "onsets": len(onsets),
    }
