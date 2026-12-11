import json
import math
from dataclasses import dataclass

import numpy as np

from beamng.generator import build as b
from beamng.generator import jbeam_doc
from beamng.generator.jbeam_doc import FLT_MAX, clean, dumps, pos, sig
from beamng.generator.model import CORNERS, corner_point

RIG = "lhr_tirerig"
CORNER = "fl"
WHEEL = "RIG"
CAGE = ("uo", "lo", "to", "ub", "ax1", "ax2")
ARM_LENGTH = 0.6
ARM_SPREAD = 0.4
SLED_X = 0.9
SLED_Y = (0.6, -1.3)
SLED_HEIGHT = 0.5
SLED_NODE_WEIGHT = 40.0
PIVOT_WEIGHT = 10.0
SLED_SPRING = 4.0e7
PIVOT_SPRING = 1.0e7
FRICTION = 0.5
# Each link runs from a sled pivot to an upright node, parallel to the ground and across the rig.
LINKS = {
    "uf": ("uo", (ARM_SPREAD, -ARM_LENGTH, 0.0)),
    "ur": ("uo", (-ARM_SPREAD, -ARM_LENGTH, 0.0)),
    "lf": ("lo", (ARM_SPREAD, -ARM_LENGTH, 0.0)),
    "lr": ("lo", (-ARM_SPREAD, -ARM_LENGTH, 0.0)),
    "to": ("to", (0.0, -ARM_LENGTH, 0.0)),
}


@dataclass
class Rig:
    nodes: dict
    beams: list
    wheel: dict
    doc: dict
    files: dict
    params: dict


def cage_name(key):
    return f"{key}_{CORNER}"


def sled_names():
    return [f"sled{i + 1}" for i in range(8)]


def link_name(key):
    return f"{RIG}_link_{key}"


def _sled(nodes):
    corners = [(sx * SLED_X, y, z) for sx in (1, -1) for y in SLED_Y for z in (0.0, SLED_HEIGHT)]
    for name, p in zip(sled_names(), corners, strict=True):
        role = "skid" if p[2] == 0.0 else "sled"
        b._add(nodes, name, p, SLED_NODE_WEIGHT, [f"{RIG}_sled"], role=role)


def _cage(model, nodes, wheel_center):
    wc = corner_point(model.car, CORNER, "wc")
    for key in CAGE:
        src = model.nodes[cage_name(key)]
        b._add(nodes, src.name, src.pos - wc + wheel_center, src.mass, [f"{RIG}_upright"], src.collision,
               role="unsprung")


# The sled is not part of the car, so its beams keep fixed rates. The budget scales only the links and the upright.
def _sled_beam(nodes, beams, a, c, spring):
    m = nodes[a].mass * nodes[c].mass / (nodes[a].mass + nodes[c].mass)
    b._beam(beams, a, c, "sled", spring, 2 * b.STRUCT_ZETA * math.sqrt(spring * m))


def _layout(model):
    if CORNERS[CORNER][1] <= 0:
        raise ValueError("the rig copies a left corner: its axle node 1 is outboard")
    wc = corner_point(model.car, CORNER, "wc")
    wheel_center = np.array([0.0, 0.0, wc[2]])
    nodes = {}
    _sled(nodes)
    _cage(model, nodes, wheel_center)
    beams = []
    sled = sled_names()
    for i, a in enumerate(sled):
        for c in sled[i + 1:]:
            _sled_beam(nodes, beams, a, c, SLED_SPRING)
    for key, (up, offset) in LINKS.items():
        pivot = f"piv_{key}"
        b._add(nodes, pivot, nodes[cage_name(up)].pos + np.array(offset), PIVOT_WEIGHT, [f"{RIG}_sled"],
               collision=False)
        for s in sled:
            _sled_beam(nodes, beams, pivot, s, PIVOT_SPRING)
        b._beam(beams, pivot, cage_name(up), "link", name=link_name(key))
    cage = [cage_name(k) for k in CAGE]
    for i, a in enumerate(cage):
        for c in cage[i + 1:]:
            b._beam(beams, a, c, "upright")
    b._apply_budget(nodes, beams)
    return nodes, beams, wheel_center


def _nodes_section(nodes):
    rows = [["id", "posX", "posY", "posZ"], {"nodeMaterial": "|NM_METAL"}, {"selfCollision": False}]
    for name in sorted(nodes, key=lambda n: (nodes[n].role, n)):
        n = nodes[name]
        # The skids carry the sled with no friction, so only the Lua controller moves it across the ground.
        opts = {"nodeWeight": sig(n.mass), "collision": n.collision,
                "frictionCoef": 0.0 if n.role == "skid" else FRICTION, "group": n.groups[0]}
        rows.append([name, *pos(n.pos), opts])
    return rows


def _beams_section(beams):
    rows = [["id1:", "id2:"], {"beamType": "|NORMAL", "beamPrecompression": 1}]
    for x in beams:
        opts = {"beamSpring": x.spring, "beamDamp": x.damp, "beamDeform": FLT_MAX, "beamStrength": FLT_MAX,
                **x.options}
        rows.append([x.a, x.b, clean(opts)])
    return rows


def wheel_options(model, overrides=None, tire=None):
    options = jbeam_doc.wheel_options(model.derived, tire)
    for key, value in (overrides or {}).items():
        if key not in options:
            raise KeyError(f"{key} is not a pressure-wheel option of the generator")
        options[key] = value
    return options


def _wheels_section(options):
    rows = [list(jbeam_doc.WHEEL_HEADER)]
    rows += [{k: clean(v)} for k, v in options.items()]
    rows.append([WHEEL, f"{RIG}_hub", f"{RIG}_tire", cage_name("ax1"), cage_name("ax2"), 9999, cage_name("to"), -1,
                 {"brakeTorque": 0, "parkingTorque": 0,
                  "steerAxisUp:": cage_name("uo"), "steerAxisDown:": cage_name("lo")}])
    return rows


def lua_params(nodes):
    frame = sorted(n for n, node in nodes.items() if node.role in ("skid", "sled") or n.startswith("piv_"))
    return {
        "sled_nodes": sled_names(),
        "frame_nodes": frame,
        "load_nodes": [cage_name(k) for k in CAGE],
        "axle_nodes": [cage_name("ax1"), cage_name("ax2")],
        "link_beams": [link_name(k) for k in LINKS],
        "wheel": WHEEL,
        "ground_nodes": sorted(n for n, node in nodes.items() if node.role == "skid"),
    }


def _ref_nodes(nodes):
    sled = {name: nodes[name].pos for name in sled_names()}

    def pick(x, y, z):
        return next(n for n, p in sled.items() if np.allclose(p, (x, y, z)))
    right, left = min(SLED_Y), max(SLED_Y)
    return [["ref:", "back:", "left:", "up:"],
            [pick(SLED_X, right, 0.0), pick(-SLED_X, right, 0.0), pick(SLED_X, left, 0.0),
             pick(SLED_X, right, SLED_HEIGHT)]]


def build_rig(model=None, overrides=None, tire=None):
    model = model or b.build(with_meshes=False)
    nodes, beams, wheel_center = _layout(model)
    options = wheel_options(model, overrides, tire)
    part = {
        "information": {"authors": "Longhorn Racing Electric", "name": "Orion tire rig (generated)", "value": 0},
        "slotType": "main",
        "refNodes": _ref_nodes(nodes),
        "nodes": _nodes_section(nodes),
        "beams": _beams_section(beams),
        "pressureWheels": _wheels_section(options),
    }
    doc = {RIG: part}
    wheel_nodes = 2 * options["numRays"]
    wheel = {
        "options": options,
        "center": wheel_center,
        "mass_kg": wheel_nodes * (options["nodeWeight"] + options["hubNodeWeight"]),
        "spin_inertia_kg_m2": wheel_nodes * (options["nodeWeight"] * options["radius"] ** 2
                                             + options["hubNodeWeight"] * options["hubRadius"] ** 2),
    }
    base = f"vehicles/{RIG}"
    files = {
        f"{base}/{RIG}.jbeam": dumps(doc),
        f"{base}/info.json": json.dumps({
            "Name": "Orion tire rig", "Brand": "Longhorn Racing Electric", "Type": "Car", "Body Style": "Prop",
            "Country": "United States", "Author": "Longhorn Racing Electric",
            "Description": "One Orion wheel on a sled, for tire sweeps. Generated by lhre simulation/beamng/tirerig.",
            "Years": {"min": 2026, "max": 2026}, "default_pc": "base",
        }, indent=2) + "\n",
        f"{base}/base.pc": json.dumps({"format": 2, "model": RIG, "parts": {}, "vars": {}}, indent=2) + "\n",
        f"{base}/info_base.json": json.dumps({
            "Configuration": "Base", "Config Type": "Factory",
            "Description": f"Generated from vehicle.yml sha256 {model.car.sha256[:12]}.",
        }, indent=2) + "\n",
    }
    return Rig(nodes, beams, wheel, doc, files, lua_params(nodes))


def write(rig, out):
    for rel, text in sorted(rig.files.items()):
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
