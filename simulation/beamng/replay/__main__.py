"""python -m beamng.replay prepare|compare|run|gap. See the README, "Replay a drive day"."""
import argparse
import csv
import json
import math
import sys
from pathlib import Path

import numpy as np

from beamng import paths
from beamng.replay import core, game, sensors

# The 2026-12-08 drive day: front line pressure against the car's deceleration at the pitch axis, binned from 0 to
# 600 psi above the coasting deceleration. See the README, "Replay a drive day".
DECEL_PER_PSI = 0.013


def read_table(path):
    """The aligned table as arrays, with sideslip_deg filled in if the table has none."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f"{path} has no rows")
    missing = [c for c in core.TABLE_COLUMNS if c not in rows[0]]
    if missing:
        raise ValueError(f"{path} has no column {', '.join(missing)}")

    def col(name):
        return np.array([float(r[name]) if r[name] not in ("", "nan") else math.nan for r in rows])

    table = {c: col(c) for c in core.TABLE_COLUMNS}
    if core.SIDESLIP_COLUMN in rows[0]:
        table["sideslip_deg"] = col(core.SIDESLIP_COLUMN)
    elif all(c in rows[0] for c in core.HEADING_COLUMNS):
        table["sideslip_deg"] = core.sideslip_from_course(*(col(c) for c in core.HEADING_COLUMNS))
    else:
        table["sideslip_deg"] = core.sideslip_kinematic(table["t_s"], table["ay_mps2"], table["speed_mps"],
                                                        table["yaw_rate_radps"])
    return table


def model_constants():
    """The numbers of the mod that the inputs depend on, from the generator."""
    from beamng.generator import build as b, jbeam_doc

    m = b.build(with_meshes=False)
    vcu = json.loads(b.VCU_FILE.read_text(encoding="utf-8"))["pedal"]
    points, _ = jbeam_doc.torque_curve()
    mass = sum(n.mass for n in m.nodes.values()) + 4 * b._wheel_mass()
    radius = float(m.car.axles["rear"].wheel_radius)
    return {
        "lock_deg": float(m.derived["steering"]["steering_wheel_lock_deg"]),
        "final_drive": float(m.car.data["powertrain"]["pDriveline"]["finalDriveRatio"]),
        "wheel_radius_m": radius,
        "deadzone": [float(x) for x in vcu["travel_deadzone"]],
        "pedal_map": [float(x) for x in vcu["pedal_map"]],
        "exponent": float(vcu["curve_exponent"]),
        "torque_curve": [[float(r), float(t)] for r, t in points],
        "full_pedal_decel": b.BRAKE_TORQUE_TOTAL / radius / mass,
        "mass_kg": mass,
    }


def inputs(table, const, decel_per_psi, regen=False):
    """The game inputs for each row: steering, throttle and brake. regen asks for the car's negative motor torque
    through the brake."""
    rpm, tq = np.array(const["torque_curve"]).T
    map_nm = np.interp(np.abs(table["motor_rpm"]), rpm, tq)
    extra = (core.regen_decel(table["motor_torque_nm"], const["final_drive"], const["wheel_radius_m"],
                              const["mass_kg"]) if regen else 0.0)
    return {
        "steering": core.steering_input(table["handwheel_deg"], const["lock_deg"]),
        "throttle": core.travel_for_torque(table["motor_torque_nm"], map_nm, const["deadzone"], const["pedal_map"],
                                           const["exponent"]),
        "brake": core.brake_pedal(table["brake_pressure_psi"], decel_per_psi, const["full_pedal_decel"],
                                  extra_decel=extra),
    }


def write_window_log(path, table, inp, start, end, pad=0.5):
    """A drive-log CSV of the window, in the columns `python -m beamng.drive playback` reads."""
    k = (table["t_s"] >= start - pad) & (table["t_s"] <= end + pad)
    lines = ["t_s,steering_raw,steering_filter,throttle_raw,throttle_filter,brake_raw,speed_mps"]
    for i in np.flatnonzero(k):
        lines.append(f"{table['t_s'][i]:.3f},{inp['steering'][i]:.5f},{core.FILTER_DIRECT},{inp['throttle'][i]:.4f},"
                     f"{core.FILTER_DIRECT},{inp['brake'][i]:.4f},{table['speed_mps'][i]:.3f}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def to_ref_node(table, points=None):
    """Moves the table's speed and sideslip to the ref node, in place. points: {"gps": (forward, left), "speed":
    (forward, left)} from the ref node, in m, for the point whose course the sideslip uses and the point whose speed
    the speed column gives. None: both are at the ref node. Keeps the measured sideslip as sideslip_gps_deg, for the
    heading (heading = course + sideslip at the same point). Returns the ref node's forward speed."""
    points = points or {"gps": (0.0, 0.0), "speed": (0.0, 0.0)}
    table["sideslip_gps_deg"] = table["sideslip_deg"]
    table["speed_mps"], table["sideslip_deg"], vx = sensors.ref_node_motion(
        table["speed_mps"], table["sideslip_deg"], table["yaw_rate_radps"], points["gps"], points["speed"])
    return vx


def prepare(table_path, out, events_path=None, threshold=8.0, decel_per_psi=DECEL_PER_PSI, const=None,
            model_brake_decel=None, regen=False, pad_s=0.5, points=None):
    """Picks the windows and writes their inputs. points: the sensor points of to_ref_node."""
    table = read_table(table_path)
    const = dict(const or model_constants())
    if model_brake_decel:
        const["full_pedal_decel"] = model_brake_decel
    vx = to_ref_node(table, points)
    # The rear wheels roll on the ground at the ref node's forward speed: the rear axle centre is on the centreline.
    table["rear_slip"] = core.rear_slip_ratio(table["motor_rpm"], vx, const["final_drive"], const["wheel_radius_m"])
    if events_path:
        events = json.loads(Path(events_path).read_text(encoding="utf-8"))
    else:
        events = core.detect_events(table["t_s"], table["sideslip_deg"], table["speed_mps"], threshold=threshold)
    windows = core.pick_windows(table["t_s"], table["yaw_rate_radps"], table["handwheel_deg"], events)
    inp = inputs(table, const, decel_per_psi, regen)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for w in windows:
        w["speed_mps"] = round(float(np.interp(w["start"], table["t_s"], table["speed_mps"])), 3)
        write_window_log(out / f"{w['name']}.log.csv", table, inp, w["start"], w["end"], pad=pad_s)
    ref = ["t_s,speed_mps,yaw_rate_radps,sideslip_deg,rear_slip,sideslip_gps_deg"]
    ref += [f"{t:.3f},{v:.4f},{r:.5f},{b:.3f},{s:.4f},{g:.3f}" for t, v, r, b, s, g in
            zip(table["t_s"], table["speed_mps"], table["yaw_rate_radps"], table["sideslip_deg"], table["rear_slip"],
                table["sideslip_gps_deg"], strict=True)]
    (out / "reference.csv").write_text("\n".join(ref) + "\n", encoding="utf-8", newline="\n")
    pts = points or {"gps": (0.0, 0.0), "speed": (0.0, 0.0)}
    meta = {"table": str(table_path), "decel_per_psi": decel_per_psi, "regen": regen,
            "pad_s": pad_s, "sensors_from_ref_node_m": {k: list(v) for k, v in pts.items()}, "constants": const,
            "events": events, "windows": windows}
    (out / "windows.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8", newline="\n")
    return meta


def read_run(run_dir, name, const):
    """A playback run's CSV from the start of the replay, or None if the run has none."""
    p = Path(run_dir) / f"playback-{name}.csv"
    if not p.exists():
        return None
    with open(p, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if float(r["t_s"]) >= 0]
    if len(rows) < 10:
        return None

    def col(k):
        return np.array([float(r[k]) for r in rows])

    speed, vy = col("speed_mps"), col("vy_mps")
    # speed_mps in a playback CSV is the forward speed. The real car's speed is the size of the velocity.
    return {"t_s": col("t_s"), "speed_mps": np.copysign(np.hypot(speed, vy), speed),
            "yaw_rate_radps": col("yaw_rate_radps"), "sideslip_deg": core.model_sideslip(speed, vy),
            "rear_slip": core.rear_slip_ratio(col("motor_rpm"), speed, const["final_drive"],
                                              const["wheel_radius_m"])}


def read_reference(path):
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return {k: np.array([float(r[k]) for r in rows]) for k in rows[0]}


COLUMNS = (("spins", "Spins", "d"), ("slides_without_spin", "Slides over 10 deg, no spin", "d"),
           ("peak_sideslip_model", "Median peak sideslip, no spin (deg)", ".1f"),
           ("peak_slip_model", "Median peak rear slip ratio", ".2f"),
           ("onset_growth_model", "Median sideslip growth at the real onsets (deg)", ".1f"),
           ("onsets_followed", "Onsets followed by over 5 deg", "d"),
           ("yaw_rms_early", "Yaw rate rms, first 2 s (rad/s)", ".2f"),
           ("divergence_s", "Median time to yaw divergence (s)", ".1f"),
           ("speed_error", "Median speed error, no spin (m/s)", "+.1f"),
           ("speed_error_2s", "Median speed error at 2 s, no spin (m/s)", "+.1f"))


def compare(windows_dir, runs):
    """The real car's row and {name: summary} for each (name, run folder)."""
    meta = json.loads((Path(windows_dir) / "windows.json").read_text(encoding="utf-8"))
    real = read_reference(Path(windows_dir) / "reference.csv")
    out = {}
    for name, run_dir in runs:
        results = []
        for w in meta["windows"]:
            m = read_run(run_dir, w["name"], meta["constants"])
            results.append(core.window_metrics(real, w, m) if m else None)
        out[name] = core.summarize(results)
    return core.summarize_real(real, meta["windows"]), out


def _cell(value, fmt):
    return "-" if value is None or (isinstance(value, float) and math.isnan(value)) else format(value, fmt)


def table_md(real, summary):
    lines = ["| Case | Windows | " + " | ".join(c[1] for c in COLUMNS) + " |",
             "| --- | ---: |" + " ---: |" * len(COLUMNS)]
    lines.append(f"| Real car | {real['windows']} | {real['spins']} | {real['slides']} | "
                 f"{_cell(real['peak_sideslip'], '.1f')} | "
                 f"{_cell(real['peak_slip'], '.2f')} | {_cell(real['onset_growth'], '.1f')} | {real['onsets']} | "
                 + " | ".join("-" * (len(COLUMNS) - 6)) + " |")
    for name, s in summary.items():
        lines.append(f"| {name} | {s['windows']} | " + " | ".join(_cell(s[k], f) for k, _, f in COLUMNS) + " |")
    return "\n".join(lines) + "\n"


def gap_md(table):
    times = game.GAP_TIMES_S
    lines = ["| Case | Windows | " + " | ".join(f"Median path gap at {t:g} s (m)" for t in times) + " |",
             "| --- | ---: |" + " ---: |" * len(times)]
    for label, row in table.items():
        lines.append(f"| {label} | {row['windows']} | " + " | ".join(_cell(row[t], ".2f") for t in times) + " |")
    return "\n".join(lines) + "\n"


def run_command(args, stdout, backend_factory=None):
    """The start-state runs on BeamNG.tech, stepped from Python."""
    from beamng.drive.backend import BeamngpyBackend, DriveError

    factory = backend_factory or (lambda: BeamngpyBackend.open(
        **({"port": args.port} if args.port else {}), launch=not args.no_launch, nogpu=args.no_gpu))
    backend, error, paths_out = None, None, {}
    try:
        # The game can take minutes to open, so check the inputs first.
        game.check_warmup(args.warmup_s, args.follow)
        game.read_windows(args.windows, args.only)
        backend = factory()
        paths_out = game.run_windows(backend, args.windows, args.warmup_s, args.out, follow=args.follow,
                                     wheel_spin=not args.no_wheel_spin, level=args.level, model=args.model,
                                     config=args.config, only=args.only, stdout=stdout)
    except (DriveError, ValueError, OSError) as err:
        error = err
    finally:
        if backend is not None:
            error = game.close_backend(backend, error)
    if error is not None:
        sys.stderr.write(f"python -m beamng.replay: {error}\n")
        return 1
    return 0 if all(not v.startswith("error") for v in paths_out.values()) else 1


def _point(text):
    """forward,left in m."""
    parts = text.split(",")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"{text!r} is not forward,left")
    return tuple(float(x) for x in parts)


def main(argv=None, stdout=None):
    stdout = stdout or sys.stdout
    p = argparse.ArgumentParser(prog="python -m beamng.replay",
                                description="Replay a drive day's inputs on lhr_orion and compare the yaw and slip.")
    sub = p.add_subparsers(dest="cmd", required=True)
    pp = sub.add_parser("prepare", help="pick the windows and write their inputs")
    pp.add_argument("--table", type=Path, required=True, help="the aligned table of the drive (CSV)")
    pp.add_argument("--out", type=Path, default=paths.SIMULATION / "out" / "beamng" / "replay")
    pp.add_argument("--events", type=Path, help="JSON list of slides ({t0, dur}) instead of the sideslip detection")
    pp.add_argument("--threshold-deg", type=float, default=8.0, help="sideslip that marks a slide")
    pp.add_argument("--decel-per-psi", type=float, default=DECEL_PER_PSI, help="the car's braking in m/s^2 per psi")
    pp.add_argument("--model-brake-decel", type=float,
                    help="the model's measured braking in m/s^2 per unit of brake input. Default: from the brake torque")
    pp.add_argument("--regen", action="store_true", help="ask for the car's negative motor torque through the brake")
    pp.add_argument("--pad-s", type=float, default=0.5, help="inputs written before and after each window, in s")
    pp.add_argument("--sensors", choices=(*sensors.SENSOR_SETS, "none"), default=next(iter(sensors.SENSOR_SETS)),
                    help="where the GPS antenna and the speed sensor sat, to move the table to the ref node. "
                         "none: the table already belongs to the ref node")
    pc = sub.add_parser("compare", help="compare replay runs with the drive")
    pc.add_argument("--windows", type=Path, required=True, help="the prepare output folder")
    pc.add_argument("runs", nargs="+", help="name=run folder, one for each case")
    pr = sub.add_parser("run", help="replay each window with a start state and a warm-up, on BeamNG.tech")
    pr.add_argument("--windows", type=Path, required=True, help="the prepare output folder")
    pr.add_argument("--out", type=Path, required=True, help="folder for the CSV and JSON of each run")
    pr.add_argument("--warmup-s", type=float, required=True, help="time before the window start, in s")
    pr.add_argument("--follow", action="store_true",
                    help="correct toward the real path in the warm-up (a lead-in), not only the recorded inputs")
    pr.add_argument("--no-wheel-spin", action="store_true", help="set the body velocity only, not the wheel spin")
    pr.add_argument("--level", default="smallgrid")
    pr.add_argument("--model", default=paths.VEHICLE)
    pr.add_argument("--config", default="base")
    pr.add_argument("--only", action="append", default=[], help="run only this window. Repeat it to pick more")
    pr.add_argument("--port", type=int, help="the BeamNG.tech port")
    pr.add_argument("--no-launch", action="store_true", help="connect to a running BeamNG.tech, never start one")
    pr.add_argument("--no-gpu", action="store_true", help="start BeamNG.tech with -headless -gfx null")
    pg = sub.add_parser("gap", help="the path gap of replay runs at 1, 2 and 3 s, from the replay viewer's data")
    pg.add_argument("--viewer-data", type=Path, required=True, help="the replay viewer's data folder")
    pg.add_argument("--windows", type=Path, required=True, help="the prepare output folder")
    pg.add_argument("--antenna", type=_point, help="the GPS antenna as forward,left from the ref node, in m. "
                    "Default: from the prepare folder")
    pg.add_argument("runs", nargs="+", help="name=run folder, one for each case")
    args = p.parse_args(argv)
    if args.cmd == "prepare":
        points = (None if args.sensors == "none"
                  else sensors.from_ref_node(sensors.SENSOR_SETS[args.sensors], sensors.ref_node_x()))
        meta = prepare(args.table, args.out, args.events, args.threshold_deg, args.decel_per_psi,
                       model_brake_decel=args.model_brake_decel, regen=args.regen, pad_s=args.pad_s, points=points)
        stdout.write(f"{len(meta['events'])} slides, {len(meta['windows'])} windows in {args.out}\n")
        return 0
    if args.cmd == "run":
        return run_command(args, stdout)
    runs = []
    for r in args.runs:
        if "=" not in r:
            p.error(f"{r!r} is not name=folder")
        runs.append(tuple(r.split("=", 1)))
    if args.cmd == "gap":
        meta = json.loads((args.windows / "windows.json").read_text(encoding="utf-8"))
        names = [w["name"] for w in meta["windows"]]
        antenna = args.antenna or game.gps_antenna(meta)
        stdout.write(gap_md(game.gap_table(args.viewer_data, runs, names, antenna=antenna)))
        return 0
    real, summary = compare(args.windows, runs)
    md = table_md(real, summary)
    (args.windows / "summary.md").write_text(md, encoding="utf-8", newline="\n")
    (args.windows / "summary.json").write_text(json.dumps({"real": real, "cases": summary}, indent=1) + "\n",
                                               encoding="utf-8", newline="\n")
    stdout.write(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
