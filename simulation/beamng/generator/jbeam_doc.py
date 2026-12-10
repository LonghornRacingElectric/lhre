import json
import math

import numpy as np

from beamng.generator import build as b
from beamng.generator.model import CORNERS, to_beamng
from beamng.paths import BEAMNG, VEHICLE

LUA_DIR = BEAMNG / "lua"
FLT_MAX = "FLT_MAX"
WHEEL_NAMES = {c: c.upper() for c in CORNERS}


def sig(x, digits=7):
    if isinstance(x, (bool, str)) or x is None:
        return x
    x = float(x)
    if x == 0 or not math.isfinite(x):
        return 0.0 if x == 0 else x
    return float(f"{x:.{digits}g}")


def pos(p):
    q = to_beamng(p)
    return [round(float(v), 6) + 0.0 for v in q]


def clean(obj):
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if isinstance(obj, (bool, str)) or obj is None:
        return obj
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        return sig(obj)
    if isinstance(obj, np.ndarray):
        return clean(obj.tolist())
    raise TypeError(f"cannot write {type(obj)}")


def _nodes_section(nodes):
    rows = [["id", "posX", "posY", "posZ"], {"nodeMaterial": "|NM_METAL"}, {"frictionCoef": 0.5},
            {"selfCollision": False}]
    for name in sorted(nodes, key=lambda n: (nodes[n].role, n)):
        n = nodes[name]
        if name == "cam":
            continue
        opts = {"nodeWeight": sig(n.mass), "collision": n.collision}
        if n.groups:
            opts["group"] = n.groups if len(n.groups) > 1 else n.groups[0]
        rows.append([name, *pos(n.pos), opts])
    return rows


def _beam_row(beam):
    common = {"beamDeform": FLT_MAX, "beamStrength": FLT_MAX}
    k = beam.kind
    if k in b.DESIRED_SPRING or k == "spring":
        opts = {"beamSpring": beam.spring, "beamDamp": beam.damp, **common}
        if k == "spring":
            opts.update(beam.options)
    elif k == "damper":
        opts = {"beamType": "|BOUNDED", "beamLongBound": 1, "beamShortBound": 1, "beamSpring": 0,
                "beamDamp": beam.damp, "beamLimitSpring": 0, "beamLimitDamp": 0, "dampCutoffHz": b.DAMPER_CUTOFF_HZ,
                **beam.options, **common}
    elif k == "bumpstop":
        travel = beam.options["travel"]
        opts = {"beamType": "|BOUNDED", "beamLongBound": 1, "beamShortBound": 1, "beamSpring": 0, "beamDamp": 0,
                "beamLimitSpring": beam.spring, "beamLimitDamp": 2 * 0.3 * math.sqrt(beam.spring * 1.0),
                "longBoundRange": travel, "shortBoundRange": travel, "boundZone": 0.01,
                "beamLimitDampRebound": 0, "dampCutoffHz": 500, **common}
    else:
        raise ValueError(k)
    return [beam.a, beam.b, clean(opts)]


def _beams_section(beams):
    rows = [["id1:", "id2:"], {"beamType": "|NORMAL", "beamPrecompression": 1}]
    rows += [_beam_row(x) for x in beams if x.kind != "hydro"]
    return rows


def _hydros_section(beams):
    rows = [["id1:", "id2:"]]
    for x in beams:
        if x.kind == "hydro":
            rows.append([x.a, x.b, clean({"beamSpring": x.spring, "beamDamp": x.damp, "beamDeform": FLT_MAX,
                                          "beamStrength": FLT_MAX, **x.options})])
    return rows


def _torsionbars(derived):
    rows = [["id1:", "id2:", "id3:", "id4:"]]
    for axle, (left, right) in (("front", ("fl", "fr")), ("rear", ("rl", "rr"))):
        k = derived["suspension"][axle]["arb_spring"]
        rows.append([f"lo_{left}", f"arb_{left}", f"arb_{right}", f"lo_{right}",
                     clean({"spring": k, "damp": 0.02 * k, "deform": FLT_MAX, "strength": FLT_MAX,
                            "name": f"arb_{axle}"})])
    return rows


def _brake_torques(car, derived):
    mu = max(t["mu_nominal"] for t in derived["tire"].values())
    total = mu * derived["box"]["total_mass"] * b.GRAVITY * car.axles["front"].wheel_radius * b.BRAKE_MU_MARGIN
    return {"front": total * car.brake_front_bias / 2, "rear": total * (1 - car.brake_front_bias) / 2}


WHEEL_HEADER = ["name", "hubGroup", "group", "node1:", "node2:", "nodeS", "nodeArm:", "wheelDir"]


def wheel_options(derived):
    t = derived["tire"]["front"]
    if derived["tire"]["front"] != derived["tire"]["rear"]:
        raise ValueError("front and rear tires differ; per-axle tire settings are not written yet")
    stock = b.TREAD_SPRING_SCALE
    return {
        "numRays": b.NUM_RAYS, "radius": t["radius"], "tireWidth": t["tireWidth"],
        "hubRadius": t["hubRadius"], "hubWidth": t["hubWidth"], "hasTire": True,
        "nodeWeight": b.TIRE_NODE_WEIGHT, "hubNodeWeight": b.HUB_NODE_WEIGHT,
        "pressurePSI": b.TIRE_PRESSURE_PSI,
        "enableTireLbeams": True, "enableTreadReinfBeams": True, "enableTirePeripheryReinfBeams": True,
        "enableTireReinfBeams": False, "enableTireSideReinfBeams": False, "enableHubcaps": False,
        "disableMeshBreaking": True, "disableHubMeshBreaking": True, "disableTriangleBreaking": True,
        "wheelSideBeamSpring": t["wheelSideBeamSpring"], "wheelSideBeamDamp": 25,
        "wheelSideBeamSpringExpansion": 261000 * stock, "wheelSideBeamDampExpansion": 30,
        "wheelSideTransitionZone": 0.1, "wheelSideBeamPrecompression": 0.99,
        # L-beams 3 and 6 times stiffer fit the PAC2002 cornering stiffness, but under wheelspin the rear tires failed.
        "wheelReinfBeamSpring": 16000 * stock, "wheelReinfBeamDamp": 150 * stock,
        "wheelReinfBeamDampCutoffHz": 500, "wheelReinfBeamPrecompression": 0.99,
        "wheelTreadBeamSpring": 121000 * stock, "wheelTreadBeamDamp": 52 * stock,
        "wheelTreadBeamDampCutoffHz": 500, "wheelTreadBeamPrecompression": 0.99,
        "wheelTreadReinfBeamSpring": 81000 * stock, "wheelTreadReinfBeamDamp": 45 * stock,
        "wheelTreadReinfBeamDampCutoffHz": 500, "wheelTreadReinfBeamPrecompression": 0.99,
        "wheelPeripheryBeamSpring": 61000 * stock, "wheelPeripheryBeamDamp": 25 * stock,
        "wheelPeripheryBeamDampCutoffHz": 500, "wheelPeripheryBeamPrecompression": 0.99,
        "wheelPeripheryReinfBeamSpring": 61000 * stock, "wheelPeripheryReinfBeamDamp": 25 * stock,
        "wheelPeripheryReinfBeamDampCutoffHz": 500, "wheelPeripheryReinfBeamPrecompression": 0.99,
        **{k: v for k, v in b.DESIRED_HUB.items()},
        "hubSideBeamDamp": 4, "hubReinfBeamDamp": 4, "hubTreadBeamDamp": 4, "hubPeripheryBeamDamp": 4,
        "wheelSideBeamDeform": FLT_MAX, "wheelSideBeamStrength": FLT_MAX,
        "wheelTreadBeamDeform": FLT_MAX, "wheelTreadBeamStrength": FLT_MAX,
        "wheelPeripheryBeamDeform": FLT_MAX, "wheelPeripheryBeamStrength": FLT_MAX,
        "hubBeamDeform": FLT_MAX, "hubBeamStrength": FLT_MAX,
        "nodeMaterial": "|NM_RUBBER", "hubNodeMaterial": "|NM_METAL", "triangleCollision": False,
        "dragCoef": 0, "selfCollision": False, "collision": True,
        "frictionCoef": t["frictionCoef"], "slidingFrictionCoef": t["slidingFrictionCoef"],
        "noLoadCoef": t["noLoadCoef"], "fullLoadCoef": t["fullLoadCoef"],
        "loadSensitivitySlope": t["loadSensitivitySlope"],
        "stribeckExponent": 2, "treadCoef": 0, "softnessCoef": 1,
        "axleBeams": [], "enableBrakeThermals": False, "enableABS": False,
    }


def _wheels_section(car, derived):
    rows = [list(WHEEL_HEADER)]
    rows += [{k: clean(v)} for k, v in wheel_options(derived).items()]
    brakes = _brake_torques(car, derived)
    for c, (axle, side) in CORNERS.items():
        rows.append([WHEEL_NAMES[c], f"lhr_orion_hub_{c}", f"lhr_orion_tire_{c}", f"ax1_{c}", f"ax2_{c}", 9999,
                     f"to_{c}", 1 if side < 0 else -1,
                     clean({"brakeTorque": brakes[axle], "parkingTorque": b.PARKING_TORQUE if axle == "rear" else 0,
                            "steerAxisUp:": f"uo_{c}", "steerAxisDown:": f"lo_{c}"})])
    return rows


def _torque_curve(car):
    pt = car.data["powertrain"]
    peak = min(float(pt["pMotor"]["T_peak"]), float(pt["pVCU"]["tau_max"]))
    power = min(float(pt["pVCU"]["P_max_mot"]), float(pt["pInverter"]["P_max_mot"]), float(pt["pMotor"]["P_mech_peak"]))
    rpm_max = float(pt["pMotor"]["rpm_max_peak"])
    rows = [["rpm", "torque"]]
    for rpm in range(0, int(rpm_max) + 1, 250):
        w = rpm * 2 * math.pi / 60
        rows.append([rpm, sig(min(peak, power / w) if w > 0 else peak)])
    return rows, peak, power, rpm_max


def _powertrain(car, nodes):
    pt = car.data["powertrain"]
    if pt["implementation"] != "EVBatInvMotDiff":
        raise ValueError(f"powertrain {pt['implementation']!r} is not supported")
    dl = pt["pDriveline"]
    curve, peak, power, rpm_max = _torque_curve(car)
    rear_box = sorted((n for n in nodes if n.startswith("box")), key=lambda n: (nodes[n].pos[0], n))[:3]
    diff = {"diffType": "lsd" if dl["diff_use_lsd"] else "open", "gearRatio": dl["finalDriveRatio"],
            "uiName": "Rear Differential", "defaultVirtualInertia": 0.25, "friction": 0.5}
    if dl["diff_use_lsd"]:
        diff.update(lsdPreload=dl["diff_T_preload"], lsdLockCoef=dl["diff_lockFractionAccel"],
                    lsdRevLockCoef=dl["diff_lockFractionDecel"])
    section = {
        "powertrain": [
            ["type", "name", "inputName", "inputIndex"],
            ["electricMotor", "mainMotor", "dummy", 0],
            ["differential", "differential_R", "mainMotor", 1, clean(diff)],
            ["shaft", "wheelaxleRL", "differential_R", 1, {"connectedWheel": "RL", "uiName": "Rear Left Halfshaft",
                                                            "friction": 0.2, "dynamicFriction": 0.0002}],
            ["shaft", "wheelaxleRR", "differential_R", 2, {"connectedWheel": "RR", "uiName": "Rear Right Halfshaft",
                                                            "friction": 0.2, "dynamicFriction": 0.0002}],
        ],
        "mainMotor": clean({
            "torque": curve, "maxRPM": rpm_max,
            "maxRegenPower": power / 1000.0, "maxRegenTorque": float(pt["pVCU"]["regenTorqueLimit"]),
            "inertia": float(pt["pMotor"]["rotorJ"]), "friction": 0.5, "dynamicFriction": 0.0002,
            "electricalEfficiency": float(pt["pMotor"]["eta_mot"]),
            "torqueReactionNodes:": rear_box, "energyStorage": "mainBattery", "uiName": "Motor",
            "soundConfig": "soundConfigMotor",
        }),
        "soundConfigMotor": {"sampleName": "ElectricMotor", "mainGain": -6},
        "vehicleController": {"shiftLogicName": "electricMotor", "motorNames": ["mainMotor"],
                              "topSpeedLimitReverse": 5},
        "energyStorage": [["type", "name"], ["electricBattery", "mainBattery"]],
        "mainBattery": {"energyType": "electricEnergy", "batteryCapacity": b.BATTERY_KWH,
                        "startingCapacity": b.BATTERY_KWH},
    }
    return section, {"peak_torque": peak, "power_cap": power, "max_rpm": rpm_max}


def _flexbodies(spec_path):
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    rows = [["mesh", "[group]:", "nonFlexMaterials"]]
    rows += [[m["mesh"], m["groups"]] for m in spec["meshes"]]
    return rows


def _triangles(nodes, box_info):
    box = sorted(n for n in nodes if n.startswith("box"))
    p = {n: nodes[n].pos for n in box}
    center = box_info["box_cg"]
    rows = [["id1:", "id2:", "id3:"], {"dragCoef": 0}, {"triangleType": "NORMALTYPE"}]
    hull = []
    for axis in range(3):
        for sign in (1, -1):
            face = [n for n in box if (p[n][axis] - center[axis]) * sign > 0]
            face.sort(key=lambda n: math.atan2(*np.delete(p[n] - center, axis)[::-1]))
            for tri in ((face[0], face[1], face[2]), (face[0], face[2], face[3])):
                normal = np.cross(p[tri[1]] - p[tri[0]], p[tri[2]] - p[tri[0]])
                if normal[axis] * sign < 0:
                    tri = (tri[0], tri[2], tri[1])
                hull.append(list(tri))
    return rows + hull


def assemble(car, nodes, beams, derived, with_meshes, mesh_spec):
    pt, pt_info = _powertrain(car, nodes)
    derived["powertrain"] = pt_info
    derived["brakes"] = _brake_torques(car, derived)
    aero = derived["aero"]
    cam_mounts = b._nearest(nodes, "cam", sorted(n for n in nodes if n.startswith("box")), 6)
    part = {
        "information": {"authors": "Longhorn Racing Electric", "name": "Orion (generated from vehicle.yml)",
                        "value": 0},
        "slotType": "main",
        "refNodes": [["ref:", "back:", "left:", "up:"], ["ref", "refb", "refl", "refu"]],
        "cameraExternal": {"distance": 4.0, "distanceMin": 2.0, "offset": {"x": 0, "y": 0, "z": 0.45}, "fov": 65},
        "cameraChase": {"distance": 4.0, "distanceMin": 2.0, "defaultRotation": {"x": 0, "y": -12, "z": 0},
                        "offset": {"x": 0, "y": 0, "z": 0.8}, "fov": 65},
        "camerasInternal": [
            ["type", "x", "y", "z", "fov", "id1:", "id2:", "id3:", "id4:", "id5:", "id6:"],
            {"nodeWeight": b.CAMERA_WEIGHT}, {"selfCollision": False}, {"collision": False},
            {"beamSpring": 55000, "beamDamp": 250},
            ["driver", *pos(b.CAMERA_POSITION), 70, *cam_mounts, {"isInside": True}],
        ],
        "controller": [["fileName"], ["vehicleController", {}], ["lhr_orion/aero", {"name": "lhr_orion_aero"}]],
        "lhr_orion_aero": clean({"forceNodes:": aero["nodes"], "dragCoef": aero["drag_coef"],
                                 "dragShare": aero["drag_share"], "liftCoef": aero["lift_coef"]}),
        "lhr_orion_chassis": {"chassisNodes:": list(derived["chassis_nodes"])},
        **pt,
        "nodes": _nodes_section(nodes),
        "beams": _beams_section(beams),
        "hydros": _hydros_section(beams),
        "torsionbars": _torsionbars(derived),
        "pressureWheels": _wheels_section(car, derived),
        "triangles": _triangles(nodes, derived["box"]),
    }
    if with_meshes:
        part["flexbodies"] = _flexbodies(mesh_spec)
    return {VEHICLE: part}


def dumps(doc):
    lines = ["{"]
    items = list(doc.items())
    for i, (name, part) in enumerate(items):
        lines.append(f"{json.dumps(name)}: {{")
        keys = list(part)
        for j, key in enumerate(keys):
            value = part[key]
            end = "," if j < len(keys) - 1 else ""
            if isinstance(value, list):
                lines.append(f"  {json.dumps(key)}: [")
                for k, row in enumerate(value):
                    lines.append("    " + json.dumps(row) + ("," if k < len(value) - 1 else ""))
                lines.append("  ]" + end)
            else:
                lines.append(f"  {json.dumps(key)}: {json.dumps(value)}{end}")
        lines.append("}" + ("," if i < len(items) - 1 else ""))
    lines.append("}")
    return "\n".join(lines) + "\n"


def files(car, doc, derived):
    base = f"vehicles/{VEHICLE}"
    out = {
        f"{base}/{VEHICLE}.jbeam": dumps(doc),
        f"{base}/info.json": json.dumps({
            "Name": "Orion", "Brand": "Longhorn Racing Electric", "Type": "Car", "Body Style": "Open Wheel",
            "Country": "United States", "Author": "Longhorn Racing Electric",
            "Description": "FSAE electric car, generated from lhre vehicle/vehicle.yml.",
            "Years": {"min": 2026, "max": 2026}, "default_pc": "base",
        }, indent=2) + "\n",
        f"{base}/base.pc": json.dumps({"format": 2, "model": VEHICLE, "parts": {}, "vars": {}}, indent=2) + "\n",
        f"{base}/info_base.json": json.dumps({
            "Configuration": "Base", "Config Type": "Factory",
            "Description": f"Generated from vehicle.yml sha256 {car.sha256[:12]}.",
        }, indent=2) + "\n",
    }
    for path in sorted(LUA_DIR.rglob("*.lua")):
        out["lua/" + path.relative_to(LUA_DIR).as_posix()] = path.read_text(encoding="utf-8")
    return out
