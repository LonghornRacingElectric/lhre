"""Replay runs that start like the real car: a start state, then a warm-up or a lead-in before the window.

A cold replay (`python -m beamng.drive replay`) drives straight at the window's speed and then plays the inputs. The
real car can already turn at the window start, so the model starts from the wrong state. These runs start the car at
rest, warmup_s before the window start. In the first physics step the game sets the real speed, sideslip and yaw
rate, the wheel spin (with the real rear slip ratio) and the motor speed. Then the tire loads build up while:

- an open warm-up plays the recorded inputs alone, or
- a lead-in (follow) plays the recorded inputs plus a correction toward the real path, which fades out before the
  window start.

From the window start the model gets only the recorded inputs, as in a cold replay. See the README, "Replay a drive
day".
"""
import csv
import json
import math
from pathlib import Path

import numpy as np

from beamng.drive import maneuvers
from beamng.drive.backend import DriveError, run_maneuver
from beamng.replay import geo

# Steps of the lead-in reference, in s.
REFERENCE_DT_S = 0.01
LEAD_IN_DEFAULTS = {"fade_s": 0.5, "lateral_gain": 0.2, "heading_gain": 2.0, "speed_kp": 0.3, "speed_ki": 0.3,
                    "prime_s": 0.2, "floor_s": 0.3}
# The rear slip ratio of the start state stays in these limits. The reference's ratio is noisy at low speed.
REAR_SLIP_LIMITS = (-0.3, 1.0)
GAP_TIMES_S = (1.0, 2.0, 3.0)


def read_columns(path):
    """A CSV of numbers as {column: array}. Cells that are not numbers read as nan."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f"{path} has no rows")

    def num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return math.nan

    return {k: np.array([num(r[k]) for r in rows]) for k in rows[0]}


def start_state(reference, t_clip, wheel_spin=True):
    """The real car's speed, sideslip, yaw rate and rear slip ratio at clip time t_clip, for the start_state."""
    def at(name):
        return float(np.interp(t_clip, reference["t_s"], np.nan_to_num(reference[name])))

    state = {"speed_mps": round(at("speed_mps"), 4), "sideslip_deg": round(at("sideslip_deg"), 3),
             "yaw_rate_radps": round(at("yaw_rate_radps"), 5), "wheel_spin": bool(wheel_spin)}
    if "rear_slip" in reference:
        state["rear_slip"] = round(float(np.clip(at("rear_slip"), *REAR_SLIP_LIMITS)), 4)
    return state


def dead_reckoned_reference(reference, start, lead_s, x0, y0, heading0, dt=REFERENCE_DT_S):
    """The real car's path from lead_s before the window start to the start, from its speed, yaw rate and sideslip.

    The path starts at (x0, y0) with the heading heading0. Returns t (window time), x, y, heading and speed. Over
    2 s the integration drifts little.
    """
    t = np.arange(-lead_s, 1e-9, dt)
    tc = start + t
    v = np.interp(tc, reference["t_s"], reference["speed_mps"])
    r = np.interp(tc, reference["t_s"], reference["yaw_rate_radps"])
    beta = np.radians(np.interp(tc, reference["t_s"], np.nan_to_num(reference["sideslip_deg"])))
    heading = heading0 + np.r_[0.0, np.cumsum(0.5 * (r[1:] + r[:-1]) * np.diff(t))]
    course = heading - beta
    vx, vy = v * np.cos(course), v * np.sin(course)
    x = x0 + np.r_[0.0, np.cumsum(0.5 * (vx[1:] + vx[:-1]) * np.diff(t))]
    y = y0 + np.r_[0.0, np.cumsum(0.5 * (vy[1:] + vy[:-1]) * np.diff(t))]
    return t, x, y, heading, v


def reference_csv(t, x, y, heading, speed):
    """The lead-in reference file that maneuver.lua reads. The heading is unwrapped."""
    lines = ["t_s,x_m,y_m,heading_rad,speed_mps"]
    lines += [f"{a:.3f},{b:.4f},{c:.4f},{d:.5f},{e:.3f}"
              for a, b, c, d, e in zip(t, x, y, np.unwrap(heading), speed, strict=True)]
    return "\n".join(lines) + "\n"


def window_inputs(log_text, window, warmup_s):
    """The recorded inputs from warmup_s before the window start to its end, from the window's drive-log CSV."""
    t_from = window["start"] - warmup_s
    first = float(log_text.splitlines()[1].split(",")[0])
    if first > t_from + 0.02:
        raise ValueError(f"{window['name']}: the window log starts at {first:g} s, after the warm-up start "
                         f"{t_from:g} s. Prepare the windows with a larger --pad-s.")
    text, _ = maneuvers.playback_inputs(log_text, t_from - 0.02, window["end"])
    return text


def throttle_floor(constants):
    """A throttle input inside the VCU pedal dead zone: half its low end. It gives no torque, but the arcade gearbox
    sees a throttle, so it selects drive and keeps its auto brake off while the start state spins the wheels."""
    return round(0.5 * float(constants["deadzone"][0]), 4)


def check_warmup(warmup_s, follow=False):
    """Raises ValueError unless the warm-up is finite and 0 s or more. maneuver.lua starts the window warmup_s after
    it applies the start state, so a negative warm-up starts the window first and the start state never applies.

    With follow, the warm-up must be at least one reference step. A shorter one gives a lead-in reference CSV of
    one row, and maneuver.lua's loadColumns rejects a file with fewer than 2 rows."""
    if not math.isfinite(warmup_s) or warmup_s < 0:
        raise ValueError(f"the warm-up must be 0 s or more, not {warmup_s:g} s")
    if follow and warmup_s < REFERENCE_DT_S:
        raise ValueError(f"--follow needs a warm-up of {REFERENCE_DT_S:g} s or more for the lead-in reference, "
                         f"not {warmup_s:g} s")


def lead_in_run(window, warmup_s, state, follow=False, **gains):
    """The playback run of one window with a start state and a warm-up. Its CSV rows start at window time
    -warmup_s - prime_s. follow adds a reference CSV and the correction toward it."""
    check_warmup(warmup_s, follow)
    run = maneuvers.playback(window["name"], window["start"], window["end"], state["speed_mps"])
    p = run.params
    p["lead_in"] = {"duration_s": float(warmup_s), **LEAD_IN_DEFAULTS, **gains}
    if follow:
        p["lead_in"]["csv"] = f"{maneuvers.MANEUVER_DIR}/{run.id}.lead_in.csv"
    p["start_state"] = dict(state)
    mode = "a lead-in on the real path" if follow else "an open warm-up"
    run.source["note"] = f"lhre playback of a drive log, with a start state and {mode} of {warmup_s:g} s."
    return run


def heading_of(home):
    """The heading of a backend's home pose [x, y, z, dx, dy, dz]."""
    return math.atan2(home[4], home[3])


def read_windows(windows_dir, only=()):
    """A prepare folder's windows.json and its windows that only names, or all of them. Raises ValueError for a name
    that the folder does not have, or when no window is left, so a typo does not pass as a run of nothing."""
    path = Path(windows_dir) / "windows.json"
    meta = json.loads(path.read_text(encoding="utf-8"))
    windows = [w for w in meta["windows"] if not only or w["name"] in only]
    unknown = sorted(set(only) - {w["name"] for w in meta["windows"]})
    if unknown or not windows:
        raise ValueError(f"{path} has no window {', '.join(unknown) or 'at all'}")
    return meta, windows


def close_backend(backend, error=None):
    """Closes the backend. Returns error, or the close's own error when there was none. A lost connection fails the
    close too, and that second error must not hide the first."""
    try:
        backend.close()
    except DriveError as err:
        return error or err
    return error


def run_windows(backend, windows_dir, warmup_s, out, follow=False, wheel_spin=True, level="smallgrid",
                model="lhr_orion", config="base", only=(), timeout_s=600.0, stdout=None):
    """Runs every window of a prepare folder with a start state and a warm-up, from the backend's home pose.

    Returns {window: CSV path, or the error text of a run that failed}.
    """
    windows_dir = Path(windows_dir)
    meta, windows = read_windows(windows_dir, only)
    reference = read_columns(windows_dir / "reference.csv")
    out_paths = {}
    for w in windows:
        inputs = window_inputs((windows_dir / f"{w['name']}.log.csv").read_text(encoding="utf-8"), w, warmup_s)
        run = lead_in_run(w, warmup_s, start_state(reference, w["start"] - warmup_s, wheel_spin), follow=follow,
                          throttle_floor=throttle_floor(meta["constants"]))
        backend.prepare(level, model, config)
        backend.upload(run.params["playback"]["csv"], inputs)
        if follow:
            home = backend.home
            path = dead_reckoned_reference(reference, w["start"], warmup_s, home[0], home[1], heading_of(home))
            backend.upload(run.params["lead_in"]["csv"], reference_csv(*path))
        sidecar = {"maneuver": "replay-start-state", "level": level, "model": model, "config": config,
                   "source": dict(run.source, warmup_s=warmup_s, follow=follow, wheel_spin=wheel_spin)}
        try:
            out_paths[w["name"]] = str(run_maneuver(backend, run.params, out, sidecar, timeout_s=timeout_s))
        except DriveError as err:
            # A window that spins the car is a result too. Keep going, as the cold replay does.
            out_paths[w["name"]] = f"error: {err}"
        if stdout:
            stdout.write(f"{w['name']}: {out_paths[w['name']]}\n")
    return out_paths


def read_model_path(path):
    """A run CSV's window time, position and heading. None if there is no file."""
    p = Path(path)
    if not p.exists():
        return None
    cols = read_columns(p)
    return {"t_s": cols["t_s"], "x": cols["x_m"], "y": cols["y_m"], "heading": np.unwrap(cols["heading_rad"])}


def path_gap(model, real, at=GAP_TIMES_S, antenna=(0.0, 0.0)):
    """The distance between the model and the real car at each time in at, in m, with the real path moved and
    turned onto the model's pose at window time 0. nan where a path has no data.

    model: t_s, x, y, heading (rad) of the ref node. real: t, x, y, heading (rad), as the replay viewer writes them:
    the path of the GPS antenna and the car's heading. antenna: (forward, left) from the ref node, in m. The gap is
    between the model's antenna point and the GPS, so a model that drives the real path has no gap.
    """
    model_t, real_t = np.asarray(model["t_s"], float), np.asarray(real["t"], float)
    if model_t[0] > 0 or real_t[0] > 0:
        return {t: math.nan for t in at}
    mh = geo.unwrap(model["heading"])
    mx, my = geo.offset_point(model["x"], model["y"], mh, *antenna)
    model = {"x": mx, "y": my}
    x0, y0, h0 = (float(np.interp(0.0, model_t, c)) for c in (mx, my, mh))
    rh = geo.unwrap(real["heading"])
    r0 = [float(np.interp(0.0, real_t, c)) for c in (real["x"], real["y"], rh)]
    rx, ry, _ = geo.rigid_to_pose(np.r_[r0[0], real["x"]], np.r_[r0[1], real["y"]], np.r_[r0[2], rh], x0, y0, h0)
    rx, ry = rx[1:], ry[1:]
    out = {}
    for t in at:
        if t > model_t[-1] or t > real_t[-1]:
            out[t] = math.nan
            continue
        dx = np.interp(t, model_t, model["x"]) - np.interp(t, real_t, rx)
        dy = np.interp(t, model_t, model["y"]) - np.interp(t, real_t, ry)
        out[t] = float(math.hypot(dx, dy))
    return out


def viewer_real(path):
    """The real path of one window from the replay viewer's data file: t, x, y and heading in rad."""
    real = json.loads(Path(path).read_text(encoding="utf-8"))["real"]
    return {"t": np.asarray(real["t"], float), "x": np.asarray(real["x"], float), "y": np.asarray(real["y"], float),
            "heading": np.radians(np.asarray(real["heading_deg"], float))}


def gps_antenna(windows_meta):
    """The GPS antenna (forward, left) from the ref node, in m, from a prepare folder's windows.json. A folder from
    before the sensor positions has none: then the antenna is at the ref node."""
    return tuple(windows_meta.get("sensors_from_ref_node_m", {}).get("gps", (0.0, 0.0)))


def gap_table(viewer_data, cases, names, at=GAP_TIMES_S, antenna=(0.0, 0.0)):
    """The median path gap of each case over the windows that have a run, in m.

    cases: (label, run folder) pairs. antenna: as in path_gap. Returns {label: {"windows": n, t: median gap}}.
    """
    out = {}
    for label, folder in cases:
        gaps = {t: [] for t in at}
        n = 0
        for name in names:
            model = read_model_path(Path(folder) / f"playback-{name}.csv")
            if model is None:
                continue
            n += 1
            for t, g in path_gap(model, viewer_real(Path(viewer_data) / f"{name}.json"), at, antenna).items():
                if not math.isnan(g):
                    gaps[t].append(g)
        out[label] = {"windows": n, **{t: (float(np.median(v)) if v else math.nan) for t, v in gaps.items()}}
    return out
