import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np

from beamng.mesh import dae
from beamng.mesh.vehicle import VEHICLE_TO_BEAMNG, write_vehicle
from beamng.paths import REPO

VEHICLE = "lhr_fsae_cone"
SLOT = f"{VEHICLE}_type"
NODE_GROUP = VEHICLE
AUTHOR = "Longhorn Racing Electric"
CONE_GEOMETRY = REPO / "autonomy" / "ros2" / "src" / "lhr_trackgen" / "lhr_trackgen" / "cone_geometry.py"
TIP_MASS_SHARE = 0.2
# A cone at the FSG mass with 30 Hz beams made the game unstable when Orion ran over it. A cone of 3 times the mass with
# stiffer beams did not (see the README). Orion is about 200 times heavier than the cone, so a knocked cone leaves at
# about the same speed and slides about as far.
MASS_SCALE = 3.0
FREQUENCY_HZ = 43.3
DAMPING_RATIO = 0.34
# Each node has 4 beams. Their damping must keep c dt / m below 0.4 at the game's physics step.
PHYSICS_DT = 0.0005
FRICTION = 1.0
ROUGHNESS = 0.5
CREASE_DEG = 30.0
# The course tool's visual-only cones are static shapes with no collision, one shape file for each cone kind, under
# this folder of the mod.
STATIC_DIR = "art/shapes/lhr_course"
STATIC_PREFIX = "lhr_cone"
BASE_NODES = {"base_fl": (1, -1), "base_fr": (-1, -1), "base_rl": (1, 1), "base_rr": (-1, 1)}
BEAMS = [("base_fl", "base_fr"), ("base_fr", "base_rr"), ("base_rr", "base_rl"), ("base_rl", "base_fl"),
         ("base_fl", "base_rr"), ("base_fr", "base_rl"),
         ("base_fl", "tip"), ("base_fr", "tip"), ("base_rl", "tip"), ("base_rr", "tip")]
TRIANGLES = [("tip", "base_fr", "base_fl"), ("tip", "base_rr", "base_fr"), ("tip", "base_rl", "base_rr"),
             ("tip", "base_fl", "base_rl"), ("base_rl", "base_fl", "base_fr"), ("base_rl", "base_fr", "base_rr")]


def load_cone_geometry(path=CONE_GEOMETRY):
    name = "lhr_trackgen_cone_geometry"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def label(config):
    return config.replace("_", " ").title()


def cone_materials(config, spec, prefix=VEHICLE):
    return [dae.DaeMaterial(f"{prefix}_mat_{config}_{role}", (*color, 1.0), 0.0, ROUGHNESS)
            for role, color in (("body", spec.color), ("stripe", spec.stripe_color))]


def cone_mesh(config, spec, geometry, prefix=VEHICLE):
    faces, colors = geometry.cone_triangles(spec)
    points = np.asarray(faces, dtype=float).reshape(-1, 3) @ VEHICLE_TO_BEAMNG.T
    positions, index = np.unique(points + 0.0, axis=0, return_inverse=True)
    body, stripe = (m.name for m in cone_materials(config, spec, prefix))
    face_names = [stripe if tuple(color) == tuple(spec.stripe_color) else body for color in colors]
    return dae.build_mesh(f"{prefix}_{config}", positions, index.reshape(-1, 3), face_names,
                          crease_deg=CREASE_DEG)


def static_shape(config):
    """The game path of the static shape of a cone kind, for a TSStatic."""
    return f"/{STATIC_DIR}/{STATIC_PREFIX}_{config}.dae"


def build_static_cones(out_root, geometry):
    """One shape file for each cone kind, with the cone's base centre at the origin, and their materials. The
    materials have their own names, so they do not clash with those of the cone vehicle."""
    directory = Path(out_root) / STATIC_DIR
    directory.mkdir(parents=True, exist_ok=True)
    files, materials = {}, []
    for config, spec in geometry.CONE_SPECS.items():
        own = cone_materials(config, spec, STATIC_PREFIX)
        materials += own
        files[f"{STATIC_PREFIX}_{config}.dae"] = dae.write_dae([cone_mesh(config, spec, geometry, STATIC_PREFIX)], own)
    files["main.materials.json"] = dae.materials_json(materials, VEHICLE)
    written = []
    for name, text in sorted(files.items()):
        path = directory / name
        path.write_bytes(text.encode("utf-8"))
        written.append(path)
    return written


def cone_part(config, spec):
    half = spec.base_width_m / 2.0
    mass = spec.mass_kg * MASS_SCALE
    base_mass = mass * (1.0 - TIP_MASS_SHARE) / len(BASE_NODES)
    spring = base_mass * (2.0 * math.pi * FREQUENCY_HZ) ** 2
    damp = 2.0 * DAMPING_RATIO * math.sqrt(spring * base_mass)
    nodes = [["id", "posX", "posY", "posZ"], {"group": NODE_GROUP}, {"nodeMaterial": "|NM_PLASTIC"},
             {"frictionCoef": FRICTION}, {"collision": True}, {"selfCollision": False},
             {"nodeWeight": round(base_mass, 6)}]
    nodes += [[name, round(sx * half, 6), round(sy * half, 6), 0.0] for name, (sx, sy) in BASE_NODES.items()]
    nodes += [{"nodeWeight": round(mass * TIP_MASS_SHARE, 6)},
              ["tip", 0.0, 0.0, round(spec.height_m, 6)], {"group": ""}]
    beams = [["id1:", "id2:"], {"beamType": "|NORMAL", "beamSpring": round(spring, 1), "beamDamp": round(damp, 3),
                                "beamDeform": "FLT_MAX", "beamStrength": "FLT_MAX"}]
    return {
        "information": {"authors": AUTHOR, "name": f"FSAE Cone, {label(config)}"},
        "slotType": SLOT,
        "flexbodies": [["mesh", "[group]:"], [f"{VEHICLE}_{config}", [NODE_GROUP]]],
        "cameraExternal": {"distance": 2.0, "distanceMin": 1.0, "fov": 65,
                           "offset": {"x": 0.0, "y": 0.0, "z": round(spec.height_m / 2.0, 6)}},
        "refNodes": [["ref:", "back:", "left:", "up:"], ["base_fr", "base_rr", "base_fl", "tip"]],
        "nodes": nodes,
        "beams": beams + [list(beam) for beam in BEAMS],
        "triangles": [["id1:", "id2:", "id3:"]] + [list(triangle) for triangle in TRIANGLES],
    }


def _json_bytes(data):
    return (json.dumps(data, indent=2) + "\n").encode("utf-8")


def build_cones(out_root, geometry=None):
    geometry = geometry or load_cone_geometry()
    configs = list(geometry.CONE_SPECS.items())
    meshes = [cone_mesh(config, spec, geometry) for config, spec in configs]
    materials = [m for config, spec in configs for m in cone_materials(config, spec)]
    result = write_vehicle(out_root, VEHICLE, meshes, materials, {})
    jbeam = {VEHICLE: {
        "information": {"authors": AUTHOR, "name": "FSAE Cone"},
        "slotType": "main",
        "slots": [["type", "default", "description"],
                  [SLOT, f"{VEHICLE}_{configs[0][0]}", "Cone Type", {"coreSlot": True}]],
    }}
    jbeam.update({f"{VEHICLE}_{config}": cone_part(config, spec) for config, spec in configs})
    files = {f"{VEHICLE}.jbeam": jbeam,
             "info.json": {"Name": "FSAE Cone (LHR)", "Author": AUTHOR, "Type": "Prop",
                           "default_pc": configs[0][0]}}
    for config, spec in configs:
        files[f"{config}.pc"] = {"format": 2, "mainPartName": VEHICLE, "model": VEHICLE,
                                 "parts": {SLOT: f"{VEHICLE}_{config}"}, "vars": {}}
        files[f"info_{config}.json"] = {"Configuration": label(config), "Weight": round(spec.mass_kg * MASS_SCALE, 6)}
    for name, data in sorted(files.items()):
        path = result.directory / name
        path.write_bytes(_json_bytes(data))
        result.files.append(path)
    result.files += build_static_cones(out_root, geometry)
    return result
