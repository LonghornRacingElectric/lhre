import json
from functools import lru_cache
from pathlib import Path

import numpy as np

from beamng.generator import driver_pose as pose
from beamng.paths import BEAMNG, VEHICLE

SPEC = BEAMNG / "mesh" / "driver_meshes.json"
SLOT = f"{VEHICLE}_driver"
MODEL_PART = f"{VEHICLE}_driver_suit"
MANNEQUIN_PART = f"{VEHICLE}_driver_mannequin"
MANNEQUIN_MESH = f"{VEHICLE}_driver"
CONTROLLER = "lhr_orion_cockpit/driver"
CREDITS = f"vehicles/{VEHICLE}/{SLOT}_CREDITS.txt"
CONTROLLER_NAME = "lhr_orion_driver"
FRAME = "lhr_sw"
BODY_GROUP = f"{VEHICLE}_chassis"
# The arm solver's limits and weights. The README (Driver, Arms) gives each one.
ARM_LIMITS = {"reach": 0.995, "protract_m": 0.001, "flex_deg": 65.0, "dev_deg": 30.0, "twist_deg": 85.0,
              "turn_max_deg": 30.0, "roll_max_deg": 90.0, "limit_weight": 10.0, "body_weight": 40.0,
              "miss_weight": 10.0, "twist_weight": 1000.0, "turn_weight": 0.5, "roll_weight": 0.3, "smooth_weight": 5.0,
              "elbow_weight": 0.5, "elbow_drop_m": 0.15, "elbow_height_weight": 1.0, "step_window_deg": 6.0,
              "elbow_step_deg": 1.0, "turn_step_deg": 1.0, "roll_step_deg": 1.0}
TABLE_STEP_DEG = 2.0
HEAD_LEAN = {"tau_s": 0.3, "roll_deg_per_mps2": 0.8, "roll_max_deg": 12.0, "yaw_deg_per_radps": 12.0,
             "yaw_max_deg": 15.0}


def spec():
    return json.loads(SPEC.read_text(encoding="utf-8"))


def in_mod(mod_dir, s=None):
    s = s or spec()
    folder = Path(mod_dir) / "vehicles" / s["vehicle"]
    return (folder / f"{s['dae']}.dae").is_file() and (folder / s["materials_file"]).is_file()


def default_part(model):
    # A default part whose meshes are not in the mod shows errors in the game.
    return MODEL_PART if model else MANNEQUIN_PART


def slots(default):
    return [["type", "default", "description"], [SLOT, default, "Driver"]]


def take_mannequin(doc):
    part = doc[VEHICLE]
    if "flexbodies" not in part:
        return None
    rows = part["flexbodies"]
    found = [r for r in rows[1:] if r[0] == MANNEQUIN_MESH]
    part["flexbodies"] = [r for r in rows if not (isinstance(r, list) and r[0] == MANNEQUIN_MESH)]
    return found[0] if found else None


def frame_basis(s=None):
    from beamng.mesh.vehicle import prop_basis
    return prop_basis((s or spec())["steering_column"])[1]


def arm_tables(lock_deg, s=None):
    s = s or spec()
    return _arm_tables(float(lock_deg), json.dumps(s, sort_keys=True))


@lru_cache(maxsize=4)
def _arm_tables(lock_deg, s_json):
    from beamng.generator.cockpit import NODE_SPAN
    s = json.loads(s_json)
    p = s["pose"]
    basis = frame_basis(s)
    thetas = pose.table_thetas(lock_deg, TABLE_STEP_DEG)
    # The GLB arms differ by a few mm, which sends the solver to other poses, so the right arm mirrors the left.
    left = pose.arm_solution(p["arms"]["l"], s["steering_column"], p["body"], thetas, ARM_LIMITS)
    out = {}
    for side, solution in (("l", left), ("r", pose.mirror_solution(left))):
        rows = pose.arm_rows(p["arms"][side], s["steering_column"], basis, NODE_SPAN, thetas, solution, ARM_LIMITS)
        out[side] = [[round(float(v), 6) + 0.0 for v in row] for row in rows]
    return out


def controller_config(lock_deg, s=None):
    s = s or spec()
    a = s["animations"]
    basis = frame_basis(s)
    tables = arm_tables(lock_deg, s)
    return {
        "steeringLockDeg": lock_deg,
        "arms": [{"upper": a[f"upperarm_{side}"]["func"], "fore": a[f"forearm_{side}"]["func"],
                  "hand": a[f"hand_{side}"]["func"], "rows": tables[side]} for side in ("l", "r")],
        "head": {"func": a["head"]["func"],
                 "rollAxis": [round(float(v), 6) + 0.0 for v in basis @ np.array([1.0, 0.0, 0.0])],
                 "neckAxis": [round(float(v), 6) + 0.0 for v in basis @ pose.unit(s["pose"]["neck_axis"])],
                 "tauS": HEAD_LEAN["tau_s"], "rollDegPerMps2": HEAD_LEAN["roll_deg_per_mps2"],
                 "rollMaxDeg": HEAD_LEAN["roll_max_deg"], "yawDegPerRadps": HEAD_LEAN["yaw_deg_per_radps"],
                 "yawMaxDeg": HEAD_LEAN["yaw_max_deg"]},
    }


def props(s=None):
    from beamng.generator.jbeam_doc import pos
    s = s or spec()
    meshes = {m["prop"]: m["mesh"] for m in s["meshes"] if "prop" in m}
    rows = [["func", "mesh", "idRef:", "idX:", "idY:", "baseRotation", "rotation", "translation", "min", "max",
             "offset", "multiplier"]]
    zero = {"x": 0, "y": 0, "z": 0}
    for name, a in s["animations"].items():
        place = {"baseTranslationGlobal": dict(zip("xyz", pos(a["point_m"]), strict=True))}
        # The controller sets the rotation, the translation and the value in each frame.
        rows.append([a["func"], meshes[name], f"{FRAME}_ref", f"{FRAME}_x", f"{FRAME}_y", zero, dict(zero),
                     dict(zero), 0, 1, 0, 1, place])
    return rows


def harness_rows(driver_name):
    from beamng.generator import cockpit
    return [[m["mesh"], m["groups"]] for m in cockpit.spec()["meshes"] if m.get("driver") == driver_name]


def parts(derived, mannequin_row, with_meshes=True, s=None):
    from beamng.generator.jbeam_doc import clean
    s = s or spec()
    lock = float(derived["steering"]["steering_wheel_lock_deg"])
    head = ["mesh", "[group]:", "nonFlexMaterials"]
    model = {"information": {"authors": "Longhorn Racing Electric", "name": "Driver in the team race suit",
                             "value": 0},
             "slotType": SLOT}
    mannequin = {"information": {"authors": "Longhorn Racing Electric",
                                 "name": "Driver mannequin (autonomy model, still)", "value": 0},
                 "slotType": SLOT}
    if with_meshes:
        body = [m for m in s["meshes"] if "groups" in m]
        model.update({
            "controller": [["fileName"], [CONTROLLER, {"name": CONTROLLER_NAME}]],
            CONTROLLER_NAME: controller_config(lock, s),
            "props": props(s),
            "flexbodies": [head, *[[m["mesh"], m["groups"]] for m in body], *harness_rows("suit")],
        })
        mannequin["flexbodies"] = [head, *([mannequin_row] if mannequin_row is not None else []),
                                   *harness_rows("mannequin")]
    return clean({MODEL_PART: model, MANNEQUIN_PART: mannequin})


def credits(s=None):
    # CC BY 4.0 asks for the helmet credit wherever the helmet goes, so every mod carries it.
    return "\n".join((s or spec())["credits"]) + "\n"


def files(derived, mannequin_row, with_meshes=True):
    from beamng.generator.jbeam_doc import dumps
    return {f"vehicles/{VEHICLE}/{SLOT}.jbeam": dumps(parts(derived, mannequin_row, with_meshes)),
            CREDITS: credits()}
