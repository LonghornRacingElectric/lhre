import json
import math
import sys
from dataclasses import dataclass, field

import numpy as np

from beamng.generator import aero, tire
from beamng.generator.kinematics import Corner, dihedral, unit
from beamng.generator.model import CORNERS, GRAVITY, TIRE_DIR, corner_point, load_car, mirror, to_beamng
from beamng.paths import BEAMNG, SIMULATION, VEHICLE

MESH_SPEC = BEAMNG / "mesh" / "meshes.json"
# Only the box nodes carry the rigid body meshes. The pickups move on their mounts, and a mesh mapped to
# them bends: the rear wing ribs came through its skins.
CHASSIS_GROUP = "lhr_orion_chassis"

OMEGA_MAX = 3500.0
STRUCT_ZETA = 0.05
PICKUP_WEIGHT = 1.5
REF_WEIGHT = 0.5
CAMERA_WEIGHT = 0.5
AXLE_NODE_WEIGHT = 0.5
NUM_RAYS = 16
TIRE_NODE_WEIGHT = 0.1
HUB_NODE_WEIGHT = 0.055
AXLE_HALF_SPAN = 0.09
UPRIGHT_ARM = 0.07
ARB_LEVER_X = 0.25
ARB_INSET_Y = 0.15
WHEEL_TRAVEL = 0.045
BUMP_STOP_FACTOR = 10.0
BOX_MOUNTS = 8
BOX_CORNER_SHARE = 1.0
BRAKE_MU_MARGIN = 1.3
PARKING_TORQUE = 150.0
TIRE_PRESSURE_PSI = 12.0
BATTERY_KWH = 6.0
DESIRED_SPRING = {"box": 4.0e7, "mount": 2.0e7, "frame": 5.0e6, "link": 3.0e7, "upright": 3.0e7}
STOCK_TIRE_NODE_WEIGHT = 0.115
# The tread and sidewall rates at this scale of the stock values were calibrated and ran stable in 0.40.6.
TREAD_SPRING_SCALE = 0.075 / STOCK_TIRE_NODE_WEIGHT
STOCK_HUB_NODE_WEIGHT = 0.3
STOCK_HUB_OMEGA = 3920.0
HUB_OMEGA = 2400.0
DAMPER_CUTOFF_HZ = 60
CAMERA_POSITION = (-0.45, 0.0, 0.85)
REF_SPACING = 0.25


@dataclass
class Node:
    name: str
    pos: np.ndarray
    mass: float
    groups: list
    collision: bool = True
    role: str = "chassis"


@dataclass
class Beam:
    a: str
    b: str
    kind: str
    spring: float = 0.0
    damp: float = 0.0
    options: dict = field(default_factory=dict)


@dataclass
class Model:
    car: object
    nodes: dict
    beams: list
    derived: dict
    jbeam: dict
    files: dict


def _link_split(inner, outer, cg):
    seg = outer - np.mean(inner, axis=0)
    f = float(np.clip((cg - np.mean(inner, axis=0)) @ seg / (seg @ seg), 0.0, 1.0))
    return f


def _second_moment(inertia):
    return np.trace(inertia) / 2.0 * np.eye(3) - inertia


def _combine(bodies):
    mass = sum(b.mass for b in bodies)
    cg = sum(b.mass * b.cg for b in bodies) / mass
    inertia = np.zeros((3, 3))
    for b in bodies:
        d = b.cg - cg
        inertia += b.inertia + b.mass * ((d @ d) * np.eye(3) - np.outer(d, d))
    return mass, cg, inertia


def _wheel_mass():
    return 2 * NUM_RAYS * (TIRE_NODE_WEIGHT + HUB_NODE_WEIGHT)


def _suspension(car):
    out = {}
    for name, axle in car.axles.items():
        c = Corner(axle)
        q0 = c.pose(0.0)
        rk = c.rocker(q0)
        spring_node = "lo" if axle.rod_to == "lower" else "uo"
        mr_s = c.shock_motion_ratio()
        mr_b = c.length_ratio(spring_node, axle.points["bc_rod"])
        side_x = -1.0 if name == "front" else 1.0
        lo = axle.points["lo"]
        arb_axis = np.array([lo[0] + side_x * ARB_LEVER_X, lo[1] - ARB_INSET_Y, lo[2]])
        g_eq = c.derivative(lambda q, a=arb_axis, lo=lo: dihedral(q["lo"], a, mirror(a), mirror(lo)))
        g_real = c.bar_gain()
        k_b = axle.spring_rate * (mr_s / mr_b) ** 2
        preload = -(rk["shock_length"] - axle.spring_free_length) * mr_b / mr_s
        out[name] = {
            "corner": c,
            "spring_node": spring_node,
            "shock_length": rk["shock_length"],
            "shock_motion_ratio": mr_s,
            "beam_motion_ratio": mr_b,
            "beam_length": float(np.linalg.norm(axle.points[spring_node] - axle.points["bc_rod"])),
            "wheel_rate": axle.spring_rate * mr_s ** 2,
            "beam_spring": k_b,
            "beam_preload": preload,
            "wheel_preload_force": -axle.spring_rate * (rk["shock_length"] - axle.spring_free_length) * mr_s,
            "arb_axis": arb_axis,
            "arb_gain_real": g_real,
            "arb_gain_equivalent": g_eq,
            "arb_wheel_rate": axle.stabar_rate * g_real ** 2,
            "arb_spring": axle.stabar_rate * (g_real / g_eq) ** 2,
        }
    return out


def _steering(car, susp):
    c = susp["front"]["corner"]
    target = car.steer_max_angle

    def mean_angle(e):
        return 0.5 * (c.steer_angle(e) - c.steer_angle(-e))
    lo, hi = 0.0, 0.08
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if mean_angle(mid) < target else (lo, mid)
    extent = 0.5 * (lo + hi)
    rod = unit(car.axles["front"].points["to"] - car.axles["front"].points["tri"])
    rack = extent / abs(rod[1])
    lock = rack / car.axles["front"].rack_travel_per_rev * 360.0
    return {
        "tie_rod_extent": extent,
        "rack_travel": rack,
        "steering_wheel_lock_deg": lock,
        "inner_angle": c.steer_angle(extent),
        "outer_angle": -c.steer_angle(-extent),
        "rate": car.steer_max_rate / car.steer_max_angle,
    }


def _add(nodes, name, pos, mass, groups, collision=True, role="chassis"):
    if name in nodes:
        raise ValueError(f"duplicate node {name}")
    nodes[name] = Node(name, np.asarray(pos, float), float(mass), list(groups), collision, role)


def _corner_nodes(car, susp, nodes):
    wheel_mass = _wheel_mass()
    for c, (axle_name, side) in CORNERS.items():
        axle = car.axles[axle_name]
        body = "lhr_orion_body"
        uca, lca, tie, up = (f"lhr_orion_{g}_{c}" for g in ("uca", "lca", "tierod", "upright"))
        p = {k: corner_point(car, c, k) for k in ("ufi", "uai", "lfi", "lai", "tri", "uo", "lo", "to", "wc", "bc_rod")}
        upright_each = (axle.unsprung.mass - wheel_mass - 2 * AXLE_NODE_WEIGHT) / 4.0
        if upright_each < 0.15:
            raise ValueError(f"{c}: unsprung mass leaves {upright_each:.3f} kg per upright node")
        masses = {k: PICKUP_WEIGHT for k in ("ufi", "uai", "lfi", "lai", "tri")}
        masses.update(uo=upright_each, lo=upright_each, to=upright_each, ub=upright_each)
        for link, inner, outer in (("upper_control_arm", ("ufi", "uai"), "uo"),
                                   ("lower_control_arm", ("lfi", "lai"), "lo"),
                                   ("tie_rod", ("tri",), "to")):
            body_ = axle.links[link]
            cg = body_.cg if side > 0 else mirror(body_.cg)
            f = _link_split(np.array([p[k] for k in inner]), p[outer], cg)
            masses[outer] += f * body_.mass
            for k in inner:
                masses[k] += (1 - f) * body_.mass / len(inner)
        _add(nodes, f"ufi_{c}", p["ufi"], masses["ufi"], [body, uca])
        _add(nodes, f"uai_{c}", p["uai"], masses["uai"], [body, uca])
        _add(nodes, f"lfi_{c}", p["lfi"], masses["lfi"], [body, lca])
        _add(nodes, f"lai_{c}", p["lai"], masses["lai"], [body, lca])
        _add(nodes, f"tri_{c}", p["tri"], masses["tri"], [body, tie])
        _add(nodes, f"spr_{c}", p["bc_rod"], PICKUP_WEIGHT, [body])
        arb = susp[axle_name]["arb_axis"]
        _add(nodes, f"arb_{c}", arb if side > 0 else mirror(arb), PICKUP_WEIGHT, [body], collision=False)
        _add(nodes, f"uo_{c}", p["uo"], masses["uo"], [up, uca], role="unsprung")
        _add(nodes, f"lo_{c}", p["lo"], masses["lo"], [up, lca], role="unsprung")
        _add(nodes, f"to_{c}", p["to"], masses["to"], [up, tie], role="unsprung")
        # uo, lo and the axle nodes lie in one plane, so the upright needs a node on each side of it to resist steer.
        back = -np.sign(p["to"][0] - p["wc"][0]) * UPRIGHT_ARM
        ub = np.array([p["wc"][0] + back, p["wc"][1], p["wc"][2]])
        _add(nodes, f"ub_{c}", ub, masses["ub"], [up], collision=False, role="unsprung")
        out = np.array([0.0, side * AXLE_HALF_SPAN, 0.0])
        _add(nodes, f"ax1_{c}", p["wc"] + out, AXLE_NODE_WEIGHT, [up], collision=False, role="unsprung")
        _add(nodes, f"ax2_{c}", p["wc"] - out, AXLE_NODE_WEIGHT, [up], collision=False, role="unsprung")


def _targets(car):
    bodies = [car.sprung, car.driver]
    for axle_name, side in CORNERS.values():
        axle = car.axles[axle_name]
        for b in [axle.unsprung, *axle.links.values()]:
            bodies.append(type(b)(b.mass, b.cg if side > 0 else mirror(b.cg), b.inertia))
    total_mass, total_cg, _ = _combine(bodies)
    sd_mass, sd_cg, sd_inertia = _combine([car.sprung, car.driver])
    return total_mass, total_cg, sd_mass, sd_cg, sd_inertia


def _solve_box(car, nodes, wheel_points):
    total_mass, total_cg, sd_mass, _, sd_inertia = _targets(car)
    chassis = [n for n in nodes.values() if n.role == "chassis"]
    base = {n.name: (PICKUP_WEIGHT if n.name.split("_")[0] in ("ufi", "uai", "lfi", "lai", "tri", "spr", "arb")
                     else n.mass) for n in chassis}
    fixed_moment = sum(n.mass * n.pos for n in nodes.values())
    fixed_moment = fixed_moment + sum(_wheel_mass() * w for w in wheel_points)
    box_mass = sd_mass - sum(base.values())
    if box_mass <= 0:
        raise ValueError("chassis pickups take more than the sprung mass")
    box_cg = (total_mass * total_cg - fixed_moment) / box_mass
    chassis_cg = (box_mass * box_cg + sum(base[n.name] * n.pos for n in chassis)) / sd_mass
    s_target = _second_moment(sd_inertia)
    s_rem = s_target - sum(base[n.name] * np.outer(n.pos - chassis_cg, n.pos - chassis_cg) for n in chassis)
    d = box_cg - chassis_cg
    s_box = s_rem - box_mass * np.outer(d, d)
    vals, vecs = np.linalg.eigh(s_box)
    order = [int(np.argmax(np.abs(vecs[i, :]))) for i in range(3)]
    if sorted(order) != [0, 1, 2]:
        raise ValueError("box principal axes are not close to the vehicle axes")
    vecs = vecs[:, order]
    vals = vals[order]
    vecs = vecs * np.sign(np.diag(vecs))
    if np.min(vals) <= 0:
        raise ValueError(f"chassis pickups leave no positive second moment for the box: {vals}")
    corner_mass = BOX_CORNER_SHARE * box_mass
    half = np.sqrt(vals / corner_mass)
    names = []
    for i, signs in enumerate([(sx, sy, sz) for sx in (1, -1) for sy in (1, -1) for sz in (1, -1)]):
        pos = box_cg + vecs @ (np.array(signs) * half)
        name = f"box{i + 1}"
        _add(nodes, name, pos, corner_mass / 8.0, ["lhr_orion_body", CHASSIS_GROUP])
        names.append(name)
    if BOX_CORNER_SHARE < 1.0:
        # A heavy centre node lets the corners sit wider for the same inertia. A wider box is stiffer in torsion.
        _add(nodes, "box9", box_cg, box_mass - corner_mass, ["lhr_orion_body", CHASSIS_GROUP])
        names.append("box9")
    return names, {"box_mass": box_mass, "box_cg": box_cg, "box_half_size": half, "box_axes": vecs,
                   "total_mass": total_mass, "total_cg": total_cg}


def _beam(beams, a, b, kind, spring=0.0, damp=0.0, **options):
    beams.append(Beam(a, b, kind, spring, damp, options))


def _nearest(nodes, name, candidates, count):
    p = nodes[name].pos
    return sorted(candidates, key=lambda n: (float(np.linalg.norm(nodes[n].pos - p)), n))[:count]


def _structure(nodes, beams, box):
    for i, a in enumerate(box):
        for b in box[i + 1:]:
            _beam(beams, a, b, "box")
    for n in sorted(nodes):
        node = nodes[n]
        if node.role == "chassis" and n not in box and n != "cam":
            for b in _nearest(nodes, n, box, BOX_MOUNTS):
                _beam(beams, n, b, "mount")
    for left, right in (("fl", "fr"), ("rl", "rr")):
        # The pickups of one axle sit on one stiff frame section. Without these beams each pickup hangs
        # on mounts to the box nodes behind it, which are soft across the car.
        section = [f"{k}_{c}" for c in (left, right) for k in ("ufi", "uai", "lfi", "lai", "tri", "spr")]
        for i, a in enumerate(section):
            for b in section[i + 1:]:
                _beam(beams, a, b, "frame")
    for c in CORNERS:
        for a, b in (("ufi", "uo"), ("uai", "uo"), ("lfi", "lo"), ("lai", "lo")):
            _beam(beams, f"{a}_{c}", f"{b}_{c}", "link")
        if c.startswith("r"):
            _beam(beams, f"tri_{c}", f"to_{c}", "link")
        up = [f"{k}_{c}" for k in ("uo", "lo", "to", "ub", "ax1", "ax2")]
        for i, a in enumerate(up):
            for b in up[i + 1:]:
                _beam(beams, a, b, "upright")


def _external_load(name):
    if name.startswith(("ax1_", "ax2_")):
        hub = DESIRED_HUB["hubSideBeamSpring"]
        return 2 * NUM_RAYS * hub
    return 0.0


def _apply_budget(nodes, beams):
    load = {n: _external_load(n) for n in nodes}
    desired = {}
    for b in beams:
        if b.kind in DESIRED_SPRING:
            desired[id(b)] = DESIRED_SPRING[b.kind]
            load[b.a] += DESIRED_SPRING[b.kind]
            load[b.b] += DESIRED_SPRING[b.kind]
        else:
            load[b.a] += b.spring
            load[b.b] += b.spring
    fixed = {n: _external_load(n) for n in nodes}
    for b in beams:
        if b.kind not in DESIRED_SPRING:
            fixed[b.a] += b.spring
            fixed[b.b] += b.spring
    scale = {}
    for n, node in nodes.items():
        free = load[n] - fixed[n]
        room = node.mass * OMEGA_MAX ** 2 - fixed[n]
        if room <= 0:
            raise ValueError(f"node {n}: fixed springs alone exceed the stability budget")
        scale[n] = 1.0 if free <= 0 else min(1.0, room / free)
    for b in beams:
        if id(b) in desired:
            b.spring = desired[id(b)] * min(scale[b.a], scale[b.b])
            m_red = nodes[b.a].mass * nodes[b.b].mass / (nodes[b.a].mass + nodes[b.b].mass)
            b.damp = 2 * STRUCT_ZETA * math.sqrt(b.spring * m_red)


def tire_node_loads(options):
    side = max(options["wheelSideBeamSpring"], options["wheelSideBeamSpringExpansion"])
    tread = (2 * (options["wheelTreadBeamSpring"] + options["wheelTreadReinfBeamSpring"]
                  + options["wheelPeripheryBeamSpring"] + options["wheelPeripheryReinfBeamSpring"] + side)
             + options["wheelReinfBeamSpring"])
    hub = (2 * (options["hubTreadBeamSpring"] + options["hubPeripheryBeamSpring"] + side)
           + options["hubSideBeamSpring"] + options["hubReinfBeamSpring"] + options["wheelReinfBeamSpring"])
    return {"tread": tread, "hub": hub}


HUB_SCALE = HUB_NODE_WEIGHT / STOCK_HUB_NODE_WEIGHT * (HUB_OMEGA / STOCK_HUB_OMEGA) ** 2
DESIRED_HUB = {
    "hubSideBeamSpring": 901000 * HUB_SCALE,
    "hubReinfBeamSpring": 901000 * HUB_SCALE,
    "hubTreadBeamSpring": 701000 * HUB_SCALE,
    "hubPeripheryBeamSpring": 701000 * HUB_SCALE,
}


def node_spring_load(nodes, beams):
    load = {n: _external_load(n) for n in nodes}
    for b in beams:
        load[b.a] += b.spring
        load[b.b] += b.spring
    return load


def _damper_options(curve, ratio, same_sense):
    rows = curve.table
    comp = [(v, f) for v, f in rows if v > 0]
    reb = [(-v, -f) for v, f in rows if v < 0]

    def fit(points):
        knee = min(points, key=lambda vf: abs(vf[0] - 0.05))
        slow = knee[1] / knee[0]
        top = max(points)
        fast = (top[1] - knee[1]) / (top[0] - knee[0])
        return slow, fast, knee[0]
    c_slow, c_fast, knee = fit(comp)
    r_slow, r_fast, _ = fit(reb)
    scale = ratio ** 2
    if not same_sense:
        c_slow, c_fast, r_slow, r_fast = r_slow, r_fast, c_slow, c_fast
    return {
        "beamDamp": c_slow * scale, "beamDampFast": c_fast * scale,
        "beamDampRebound": r_slow * scale, "beamDampReboundFast": r_fast * scale,
        "beamDampVelocitySplit": knee / abs(ratio) if ratio else knee,
    }


def _damper_resolver():
    bobsim = str(SIMULATION / "bobsim")
    if bobsim not in sys.path:
        sys.path.insert(0, bobsim)
    try:
        from common.damper_curves import resolve_damper_curve
    except ImportError as err:
        raise RuntimeError("BobSim is missing at simulation/bobsim. Run make init in simulation/.") from err
    return resolve_damper_curve


def _suspension_beams(car, susp, nodes, beams, steer):
    resolve_damper_curve = _damper_resolver()

    for c, (axle_name, side) in CORNERS.items():
        s = susp[axle_name]
        axle = car.axles[axle_name]
        sn = f"{s['spring_node']}_{c}"
        spr = f"spr_{c}"
        _beam(beams, sn, spr, "spring", s["beam_spring"], 0.0,
              precompressionRange=s["beam_preload"], name=f"spring_{c}")
        ratio = s["shock_motion_ratio"] / s["beam_motion_ratio"]
        same = s["shock_motion_ratio"] * s["beam_motion_ratio"] > 0
        opts = _damper_options(resolve_damper_curve(axle.damper), ratio, same)
        _beam(beams, sn, spr, "damper", 0.0, opts.pop("beamDamp"), name=f"damper_{c}", **opts)
        travel = abs(s["beam_motion_ratio"]) * WHEEL_TRAVEL
        _beam(beams, sn, spr, "bumpstop", BUMP_STOP_FACTOR * s["beam_spring"], 0.0, travel=travel)
        if axle_name == "front":
            sign = -side
            _beam(beams, f"tri_{c}", f"to_{c}", "hydro", 0.0, 0.0,
                  extentFactor=sign * steer["tie_rod_extent"],
                  steeringWheelLock=steer["steering_wheel_lock_deg"],
                  inRate=steer["rate"], outRate=steer["rate"])


def _hydro_spring(nodes, beams):
    for b in beams:
        if b.kind == "hydro":
            m = min(nodes[b.a].mass, nodes[b.b].mass)
            b.spring = DESIRED_SPRING["link"] * min(1.0, m * OMEGA_MAX ** 2 / (4 * DESIRED_SPRING["link"]))
            b.damp = 2 * STRUCT_ZETA * math.sqrt(b.spring * m / 2)


def build(vehicle_yml=None, mu_scale=1.0, with_meshes=True, mesh_spec=MESH_SPEC):
    car = load_car(vehicle_yml) if vehicle_yml else load_car()
    susp = _suspension(car)
    steer = _steering(car, susp)
    nodes = {}
    _corner_nodes(car, susp, nodes)
    ref_x = float(car.sprung.cg[0])
    for name, offset in (("ref", (0, 0, 0)), ("refb", (-REF_SPACING, 0, 0)),
                         ("refl", (0, REF_SPACING, 0)), ("refu", (0, 0, REF_SPACING))):
        _add(nodes, name, np.array([ref_x, 0.0, 0.15]) + offset, REF_WEIGHT, ["lhr_orion_body"], collision=False)
    _add(nodes, "cam", CAMERA_POSITION, CAMERA_WEIGHT, [], collision=False)
    wheel_points = [corner_point(car, c, "wc") for c in CORNERS]
    box, box_info = _solve_box(car, nodes, wheel_points)
    beams = []
    _structure(nodes, beams, box)
    _suspension_beams(car, susp, nodes, beams, steer)
    _hydro_spring(nodes, beams)
    _apply_budget(nodes, beams)
    tir = {}
    for axle_name, axle in car.axles.items():
        tir[axle_name] = tire.read_tir(TIRE_DIR / f"{axle.tire_template}.tir")
    # Aero loads go into the rigid box, as the wing mounts take them into the frame.
    low_box = sorted(box, key=lambda n: (nodes[n].pos[2], n))[:4]
    aero_info = aero.coefficients(car, nodes, tuple(sorted(low_box)))
    derived = {
        "suspension": {k: {kk: vv for kk, vv in v.items() if kk != "corner"} for k, v in susp.items()},
        "steering": steer,
        "box": box_info,
        # The maneuver logs the motion of these heavy nodes. The light ref nodes ring at the tread-pass frequency.
        "chassis_nodes": sorted(box),
        "aero": aero_info,
        "tire": {k: tire.tire_settings(v, car.axles[k].wheel_radius, car.axles[k].tire_vertical_stiffness, mu_scale)
                 for k, v in tir.items()},
        "wheel_mass": _wheel_mass(),
        "omega_max": OMEGA_MAX,
    }
    from beamng.generator import jbeam_doc
    doc = jbeam_doc.assemble(car, nodes, beams, derived, with_meshes, mesh_spec)
    files = jbeam_doc.files(car, doc, derived)
    return Model(car, nodes, beams, derived, doc, files)


def vehicle_json(model):
    return json.loads(model.files[f"vehicles/{VEHICLE}/{VEHICLE}.jbeam"])


__all__ = ["build", "node_spring_load", "to_beamng", "GRAVITY"]
