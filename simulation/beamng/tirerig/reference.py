import sys

import numpy as np

from beamng.generator.model import load_car, tire_file
from beamng.paths import REPO, SIMULATION
from beamng.tirerig.metrics import metrics

LOADS_N = (300.0, 650.0, 1100.0)
ALPHA_MAX_DEG = 12.0
FINE_STEP_DEG = 0.25
SIGN_CONVENTION = ("BobLib z-up wheel frame: x forward, y left, z up. alpha = atan2(-vy, vx) at the wheel centre. "
                   "Positive alpha gives positive Fy. An aligning moment is a negative Mz.")


def _bobsim():
    root = str(SIMULATION / "bobsim")
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from bobsim.vehicle.mf52 import MF52Tire
        from bobsim.vehicle.vehicle_io import parse_tir
    except ImportError as err:
        raise RuntimeError("BobSim is missing at simulation/bobsim. Run make init in simulation/.") from err
    return parse_tir, MF52Tire


def tire_path(vehicle_yml=None):
    car = load_car(vehicle_yml) if vehicle_yml else load_car()
    files = {tire_file(car, axle).resolve() for axle in car.axles}
    if len(files) != 1:
        raise ValueError(f"the axles use different tire templates: {sorted(file.stem for file in files)}")
    return files.pop()


def pac_tire(path):
    parse_tir, mf52 = _bobsim()
    coefficients = parse_tir(path)
    return mf52(coefficients), coefficients


def fine_grid(alpha_max_deg=ALPHA_MAX_DEG, step_deg=FINE_STEP_DEG):
    return [round(i * step_deg, 6) for i in range(int(round(alpha_max_deg / step_deg)) + 1)]


def sweep(tire, load_n, alpha_deg, speed_mps):
    alpha = np.radians(np.asarray(alpha_deg, float))
    fx, fy, _, _, mz = tire.evaluate(float(load_n), alpha, 0.0, 0.0, float(speed_mps))
    return {"alpha_deg": [float(x) for x in alpha_deg], "fx_n": fx.tolist(), "fy_n": fy.tolist(),
            "mz_nm": mz.tolist()}


def _shown(path):
    try:
        return path.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(path)


def reference(loads=LOADS_N, alpha_deg=None, path=None):
    path = path or tire_path()
    tire, coefficients = pac_tire(path)
    for load in loads:
        if not tire.fz_min_n <= load <= tire.fz_max_n:
            raise ValueError(f"load {load:g} N is outside the .tir range {tire.fz_min_n:g} to {tire.fz_max_n:g} N")
    speed = float(coefficients["LONGVL"])
    grid = list(alpha_deg) if alpha_deg is not None else fine_grid()
    rows = []
    for load in loads:
        curve = sweep(tire, load, grid, speed)
        rows.append({"load_n": float(load), "metrics": metrics(curve["alpha_deg"], curve["fy_n"], curve["mz_nm"]),
                     "curve": curve})
    return {"tir": _shown(path), "speed_mps": speed, "camber_deg": 0.0, "kappa": 0.0,
            "sign_convention": SIGN_CONVENTION, "loads": rows}


def metrics_at(ref, load_n):
    for row in ref["loads"]:
        if abs(row["load_n"] - load_n) < 1e-6:
            return row["metrics"]
    raise KeyError(f"no reference at {load_n:g} N")
