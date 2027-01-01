import hashlib
import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml

from beamng.paths import REPO

AXLES = ("front", "rear")
CORNERS = {"fl": ("front", 1.0), "fr": ("front", -1.0), "rl": ("rear", 1.0), "rr": ("rear", -1.0)}
GRAVITY = 9.81

VEHICLE_YML = REPO / "vehicle" / "vehicle.yml"
BOBSIM = REPO / "simulation" / "bobsim"
AUTONOMY_YML = REPO / "vehicle" / "autonomy.yml"
VEHICLE_LOADER = REPO / "vehicle" / "loader" / "python" / "vehicle_loader" / "__init__.py"


def vehicle_loader():
    name = "vehicle_loader"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, VEHICLE_LOADER)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            del sys.modules[name]
            raise
    return sys.modules[name]


def to_beamng(p):
    p = np.asarray(p, dtype=float)
    return np.array([p[1], -p[0], p[2]])


def mirror(p):
    p = np.asarray(p, dtype=float)
    return np.array([p[0], -p[1], p[2]])


@dataclass(frozen=True)
class Body:
    mass: float
    cg: np.ndarray
    inertia: np.ndarray


@dataclass(frozen=True)
class Axle:
    name: str
    points: dict
    rod_to: str
    spring_rate: float
    spring_free_length: float
    damper: dict
    stabar_rate: float
    rack_travel_per_rev: float
    wheel_radius: float
    tire_vertical_stiffness: float
    tire_vertical_damping: float
    tire_template: str
    wheel_inertia: float
    unsprung: Body
    links: dict


@dataclass(frozen=True)
class Car:
    source: Path
    sha256: str
    data: dict
    sprung: Body
    driver: Body
    axles: dict
    brake_front_bias: float
    torsional_stiffness: float
    steer_max_angle: float
    steer_max_rate: float


def _body(block):
    return Body(float(block["mass_kg"]), np.asarray(block["cg_m"], float), np.asarray(block["inertia_kg_m2"], float))


def _linear_rate(table):
    rows = np.asarray(table, float)
    slopes = np.diff(rows[:, 1]) / np.diff(rows[:, 0])
    if not np.allclose(slopes, slopes[0], rtol=1e-9) or rows[0, 1] != 0:
        raise ValueError("Only linear spring tables through the origin are supported.")
    return float(slopes[0])


def _axle(name, block):
    s, a = block["suspension"], block["actuation"]
    bc, arb = a["bellcrank"], a["stabar"]
    points = {
        "ufi": s["upper_fore_i_m"], "uai": s["upper_aft_i_m"],
        "lfi": s["lower_fore_i_m"], "lai": s["lower_aft_i_m"],
        "uo": s["upper_o_m"], "lo": s["lower_o_m"], "to": s["tie_o_m"],
        "wc": s["wheel_center_m"], "tri": block["steering"]["rack_pickup_m"],
        "rod_mount": a["rod_mount_m"], "shock_mount": a["shock"]["mount_m"],
        "bc_pivot": bc["pivot_m"], "bc_axis": bc["axis"],
        "bc_rod": bc["pickups_m"]["rod"], "bc_shock": bc["pickups_m"]["shock"],
        "bc_stabar": bc["pickups_m"]["stabar"],
        "arb_arm": arb["arm_end_m"], "arb_bar": arb["bar_end_m"],
    }
    masses = block["masses"]
    return Axle(
        name=name,
        points={k: np.asarray(v, float) for k, v in points.items()},
        rod_to=a["rod_to"],
        spring_rate=_linear_rate(a["shock"]["spring_table"]["table"]),
        spring_free_length=float(a["shock"]["free_length_m"]),
        damper=a["shock"],
        stabar_rate=float(arb["rate_n_m_per_rad"]),
        rack_travel_per_rev=float(block["steering"]["rack_travel_per_rev_m"]),
        wheel_radius=float(block["wheel"]["radius_m"]),
        tire_vertical_stiffness=float(block["tire"]["vertical_stiffness_n_per_m"]),
        tire_vertical_damping=float(block["tire"]["vertical_damping_n_s_per_m"]),
        tire_template=block["tire"]["template"],
        wheel_inertia=float(block["tire"]["wheel_inertia_kg_m2"]),
        unsprung=_body(masses["unsprung"]),
        links={k: _body(masses[k]) for k in ("upper_control_arm", "lower_control_arm", "tie_rod")},
    )


def load_car(path=VEHICLE_YML, autonomy_yml=AUTONOMY_YML):
    path = Path(path)
    raw = path.read_bytes()
    data = yaml.safe_load(raw)
    if data.get("schema") != "boblib.vehicle.v1":
        raise ValueError(f"{path}: expected schema boblib.vehicle.v1, got {data.get('schema')!r}")
    for axle in AXLES:
        if data["architecture"][axle] != "bellcrank_stabar":
            raise ValueError(f"{path}: {axle} architecture {data['architecture'][axle]!r} is not bellcrank_stabar")
    autonomy = vehicle_loader().load_vehicle(Path(autonomy_yml))
    return Car(
        source=path,
        sha256=hashlib.sha256(raw).hexdigest(),
        data=data,
        sprung=_body(data["sprung_mass"]),
        driver=_body(data["driver_mass"]),
        axles={axle: _axle(axle, data[axle]) for axle in AXLES},
        brake_front_bias=float(data["brake"]["front_bias"]),
        torsional_stiffness=float(data["body"]["torsional_stiff_n_m_per_rad"]),
        steer_max_angle=autonomy.max_steer_rad,
        steer_max_rate=autonomy.max_steer_rate_rad_s,
    )


def tire_file(car, axle):
    """The .tir file of an axle. BobSim resolves a relative paths.tire_templates from its own root, so this does too."""
    return BOBSIM / car.data["paths"]["tire_templates"] / f"{car.axles[axle].tire_template}.tir"


def corner_point(car, corner, key):
    axle, side = CORNERS[corner]
    p = car.axles[axle].points[key]
    return p if side > 0 else mirror(p)
