import csv
import io
import json
import time
from pathlib import Path

from beamng.drive.backend import BeamngpyBackend, DriveError, McpBackend, run_maneuver
from beamng.drive.mcp import lua_string
from beamng.tirerig.metrics import compare, metrics

RIG_DIR = "lhr_orion/tirerig"
EXTENSION_PATH = "lhr_orion/tirerig"
# extensions.lua maps "_" in a name to "/", so the folder lhr_orion needs "__".
EXTENSION_NAME = "lhr__orion_tirerig"
SWEEP_DEG = (0.0, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0)
CONTROL = {
    "accel_mps2": 3.0, "alpha_rate_degps": 5.0, "load_rate_nps": 1000.0, "settle_s": 1.0, "record_s": 1.0,
    "spinup_hold_s": 2.0, "spinup_timeout_s": 30.0, "speed_settle_mps": 0.1, "speed_tolerance_mps": 0.5,
    "alpha_tolerance_deg": 1.0, "heading_tolerance_deg": 10.0, "speed_kp": 10.0, "speed_ki": 25.0,
    "force_i_max_n": 5000.0, "yaw_kp": 25.0, "yaw_kd": 10.0, "yaw_ki": 40.0, "torque_i_max_nm": 2000.0,
    "rate_filter_s": 0.01, "link_filter_s": 0.05, "link_sign": 1, "raw_hz": 50.0, "alpha_ki": 4.0,
    "alpha_filter_s": 0.05, "alpha_corr_max_deg": 8.0, "camber_ki": 2000.0, "camber_force_max_n": 3000.0,
}
POINT_COLUMNS = ("point", "t_s", "samples", "alpha_cmd_deg", "alpha_deg", "speed_mps", "fx_n", "fy_n", "fz_n",
                 "mz_nm", "fy_std_n", "mz_std_nm", "inclination_deg", "ctrl_fx_n", "ctrl_fy_n", "down_force_n",
                 "wheel_av_radps", "wc_height_m")


def run_id(load_n, speed_mps):
    return f"tirerig_{load_n:g}N_{speed_mps:g}mps".replace(".", "p")


def sweep_params(rig_params, load_n, speed_mps, alphas_deg=SWEEP_DEG, control=None):
    alphas = [float(a) for a in alphas_deg]
    if not alphas or any(a < 0 for a in alphas) or alphas != sorted(alphas):
        raise ValueError("the slip angles must be zero or more and in increasing order")
    unknown = set(control or {}) - set(CONTROL)
    if unknown:
        raise KeyError(f"unknown control parameters: {sorted(unknown)}")
    rid = run_id(load_n, speed_mps)
    return {
        "id": rid, "csv": f"{RIG_DIR}/{rid}.csv", "points": f"{RIG_DIR}/{rid}.points.csv",
        "status": f"{RIG_DIR}/{rid}.status.json", "load_n": float(load_n), "speed_mps": float(speed_mps),
        "alphas_deg": alphas, **CONTROL, **(control or {}), **rig_params,
    }


def start_code(params):
    payload = json.dumps(params, sort_keys=True)
    return (
        f"extensions.load({lua_string(EXTENSION_PATH)}) "
        f"return extensions.{EXTENSION_NAME}.start(jsonDecode({lua_string(payload)}))"
    )


class RigBackend(McpBackend):
    def __init__(self, client, position=None, settle_s=3.0, **kwargs):
        super().__init__(client, **kwargs)
        self.position = position
        self.settle_s = settle_s

    def prepare(self, level, model, config):
        super().prepare(level, model, config)
        # A spawn replaces the vehicle where it was. After a rig failure that can be far from the level.
        if self.position is not None:
            x, y, z = self.position
            self.client.call("set_position", pos={"x": x, "y": y, "z": z}, rot={"x": 0, "y": 0, "z": 0, "w": 1})
            self.sleep(self.settle_s)
        self.client.call("make_dir", path=RIG_DIR)

    def start(self, params):
        for key in ("status", "csv", "points"):
            self.client.call("delete_file", path=params[key])
        self.client.call("run_lua_vehicle", code=start_code(params))


class TechRigBackend(BeamngpyBackend):
    """The rig on BeamNG.tech, paused and stepped from Python. The backend puts the rig at the level's home pose
    before each load, so it needs no position."""

    def prepare(self, level, model, config):
        super().prepare(level, model, config)
        self._ge(f"FS:directoryCreate({lua_string(RIG_DIR)}, true) return 'ok'")

    def start(self, params):
        self._start_vehicle(params, start_code(params), [params[k] for k in ("status", "csv", "points")])


def read_points(text):
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise DriveError("the points CSV has no rows")
    missing = set(POINT_COLUMNS) - set(rows[0])
    if missing:
        raise DriveError(f"the points CSV has no columns {sorted(missing)}")
    return {k: [float(r[k]) for r in rows] for k in POINT_COLUMNS}


def summarize(points, load_n, speed_mps, reference_metrics=None):
    measured = metrics(points["alpha_deg"], points["fy_n"], points["mz_nm"])
    out = {
        "load_n": float(load_n), "speed_mps": float(speed_mps),
        "fz_mean_n": sum(points["fz_n"]) / len(points["fz_n"]),
        "speed_min_mps": min(points["speed_mps"]), "speed_max_mps": max(points["speed_mps"]),
        "inclination_max_deg": max(abs(x) for x in points["inclination_deg"]),
        "wc_height_zero_slip_m": points["wc_height_m"][min(range(len(points["alpha_deg"])),
                                                           key=lambda i: abs(points["alpha_deg"][i]))],
        "metrics": measured,
    }
    if reference_metrics is not None:
        out["reference"] = reference_metrics
        out["compare"] = compare(measured, reference_metrics)
    return out


def table(summaries):
    lines = ["| Load (N) | Metric | BeamNG | PAC2002 | Error | Tolerance |", "| --- | --- | --- | --- | --- | --- |"]
    for s in summaries:
        for key, row in s.get("compare", {}).items():
            lines.append(f"| {s['load_n']:g} | {key} | {row['measured']:.5g} | {row['reference']:.5g} | "
                         f"{row['error_pct']:+.1f}% | {row['tolerance_pct']:g}% |")
    return "\n".join(lines) + "\n"


def run_loads(backend, rig_params, loads, speed_mps, out_dir, reference=None, alphas_deg=SWEEP_DEG, control=None,
              level="smallgrid", model="lhr_tirerig", config="base", sidecar=None, timeout_s=600.0, log=print,
              clock=time.monotonic, sleep=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summaries = []
    for load in loads:
        backend.prepare(level, model, config)
        params = sweep_params(rig_params, load, speed_mps, alphas_deg, control)
        run_maneuver(backend, params, out_dir, dict(sidecar or {}, level=level, model=model, config=config),
                     timeout_s=timeout_s, clock=clock, sleep=sleep)
        text = backend.fetch(params["points"])
        (out_dir / f"{params['id']}.points.csv").write_text(text, encoding="utf-8", newline="\n")
        summary = summarize(read_points(text), load, speed_mps, reference(load) if reference else None)
        summary["id"] = params["id"]
        (out_dir / f"{params['id']}.summary.json").write_text(json.dumps(summary, indent=2) + "\n",
                                                               encoding="utf-8", newline="\n")
        summaries.append(summary)
        log(f"{params['id']}: wrote {out_dir / (params['id'] + '.summary.json')}")
    (out_dir / "summary.md").write_text(table(summaries), encoding="utf-8", newline="\n")
    return summaries
