import json
import math
from pathlib import Path

import numpy as np

from beamng.generator import build as b
from beamng.generator import tire
from beamng.generator import cockpit, crash, sound
from beamng.generator.model import CORNERS, to_beamng
from beamng.paths import BEAMNG, REPO, VEHICLE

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
    common = {"beamDeform": FLT_MAX, "beamStrength": FLT_MAX, **beam.crash}
    k = beam.kind
    if k in b.DESIRED_SPRING or k in ("spring", "shell", "ia_face", "ia_crush"):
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
    elif k == "steerstop":
        opts = {"beamType": "|BOUNDED", "beamLongBound": 1, "beamShortBound": 1, "beamSpring": 0, "beamDamp": 0,
                "beamLimitSpring": beam.spring, "beamLimitDamp": beam.options["limit_damp"],
                "longBoundRange": beam.options["long_range"], "shortBoundRange": beam.options["short_range"],
                "boundZone": b.STEER_STOP_ZONE, "beamLimitDampRebound": 0, "dampCutoffHz": b.DAMPER_CUTOFF_HZ, **common}
    else:
        raise ValueError(k)
    return [beam.a, beam.b, clean(opts)]


BEAMS_HEADER = [["id1:", "id2:"], {"beamType": "|NORMAL", "beamPrecompression": 1}]


def _beams_section(beams):
    # The damper beams go in the tire parts, each at the damper scale of its tire.
    return [*BEAMS_HEADER, *(_beam_row(x) for x in beams if x.kind not in ("hydro", "damper"))]


def _damper_rows(beams):
    """The damper beam rows at the tire part's damper scale. The model's beams carry b.DAMPER_SCALE.

    Each damping rate is a tuning expression on DAMPER_VARIABLE.
    """
    k = b.DAMPER_SCALE_AIR / b.DAMPER_SCALE
    rows = []
    for x in beams:
        if x.kind == "damper":
            scaled = b.Beam(x.a, x.b, x.kind, x.spring, x.damp * k,
                          {key: v * k if key in DAMPER_RATE_KEYS else v for key, v in x.options.items()})
            row = _beam_row(scaled)
            row[2] = {key: damper_expression(v) if key in ("beamDamp", *DAMPER_RATE_KEYS) else v
                      for key, v in row[2].items()}
            rows.append(row)
    return rows


DAMPER_RATE_KEYS = ("beamDampFast", "beamDampRebound", "beamDampReboundFast")


def _tire_part(car, derived, beams):
    """The tire part: the pressure wheels and the damper beams that go with that tire."""
    return {"information": {"authors": "Longhorn Racing Electric", "name": TIRE_PART_NAME, "value": 0},
            "slotType": TIRE_SLOT,
            "beams": [*BEAMS_HEADER, *_damper_rows(beams)],
            "pressureWheels": _wheels_section(car, derived)}


def car_part(jbeam, aero=None):
    """The main part with the sections of the tire part and an aero part merged in: the car as the game builds it."""
    main = dict(jbeam[VEHICLE])
    part = jbeam[TIRE_PART]
    main["beams"] = main["beams"] + part["beams"][len(BEAMS_HEADER):]
    main["pressureWheels"] = part["pressureWheels"]
    balance = jbeam[AERO_PARTS[aero or b.DEFAULT_AERO]]
    main["controller"] = main["controller"] + balance["controller"][1:]
    main["lhr_orion_aero"] = balance["lhr_orion_aero"]
    return main


def _aero_part(aero):
    """An aero balance part: the aero controller with the per-node coefficients of one centre of pressure."""
    return {"information": {"authors": "Longhorn Racing Electric", "name": AERO_PART_NAMES[aero["variant"]],
                            "value": 0},
            "slotType": AERO_SLOT,
            "controller": [["fileName"], AERO_CONTROLLER],
            "lhr_orion_aero": clean({"forceNodes:": aero["nodes"], "dragCoef": aero["drag_coef"],
                                     "dragShare": aero["drag_share"], "liftCoef": aero["lift_coef"]})}


def _hydros_section(beams):
    rows = [["id1:", "id2:"]]
    for x in beams:
        if x.kind == "hydro":
            rows.append([x.a, x.b, clean({"beamSpring": x.spring, "beamDamp": x.damp, "beamDeform": FLT_MAX,
                                          "beamStrength": FLT_MAX, **x.crash, **x.options})])
    return rows


def _torsionbars(derived):
    rows = [["id1:", "id2:", "id3:", "id4:"]]
    for axle, (left, right) in (("front", ("fl", "fr")), ("rear", ("rl", "rr"))):
        k = derived["suspension"][axle]["arb_spring"]
        # The tuning menu scales the front bar's spring. Its damping stays at the 1x value (see FRONT_ARB_VARIABLE).
        spring = f"$={float(clean(k))!r}*{FRONT_ARB_VARIABLE}" if axle == "front" else k
        breaks = crash.torsion_options("arb", k) if derived.get("crash") else {}
        if breaks and axle == "front":
            # The bar breaks at the same twist at every scale of the tuning menu.
            breaks["strength"] = f"$={float(clean(breaks['strength']))!r}*{FRONT_ARB_VARIABLE}"
        rows.append([f"lo_{left}", f"arb_{left}", f"arb_{right}", f"lo_{right}",
                     clean({"spring": spring, "damp": 0.02 * k, "deform": FLT_MAX, "strength": FLT_MAX, **breaks,
                            "name": f"arb_{axle}"})])
    for d in derived["kingpin_dampers"]:
        breaks = crash.torsion_options("kingpin", d["spring"], d["corner"]) if derived.get("crash") else {}
        rows.append([*d["ids"], clean({"spring": d["spring"], "damp": d["damp"], "deform": FLT_MAX, "strength": FLT_MAX,
                                       **breaks, "name": f"kingpin_{d['ids'][3]}"})])
    return rows


def _brake_torques(car, derived):
    return b.brake_torques(car)


WHEEL_HEADER = ["name", "hubGroup", "group", "node1:", "node2:", "nodeS", "nodeArm:", "wheelDir"]


TIRE_SLOT = f"{VEHICLE}_tires"
TIRE_PART = f"{VEHICLE}_tires_air"
TIRE_PART_NAME = "Hoosier 16x7.5-10 (pressurized, about 9 psi)"
AERO_SLOT = f"{VEHICLE}_aero_balance"
AERO_PARTS = {"cfd": f"{VEHICLE}_aero_cfd", "yml": f"{VEHICLE}_aero_yml", "cfd25": f"{VEHICLE}_aero_cfd25"}
AERO_PART_NAMES = {"cfd": "Team CFD (59% front)", "yml": "vehicle.yml as read (CoP behind rear axle)",
                   "cfd25": "25% to team CFD (10% front)"}
AERO_CONTROLLER = ["lhr_orion/aero", {"name": "lhr_orion_aero"}]


def wheel_options(derived):
    """The pressure-wheel options of the tire part."""
    t = derived["tire"]["front"]
    if derived["tire"]["front"] != derived["tire"]["rear"]:
        raise ValueError("front and rear tires differ; per-axle tire settings are not written yet")
    stock = b.TREAD_SPRING_SCALE
    options = {
        "numRays": b.NUM_RAYS, "radius": t["radius"], "tireWidth": t["tireWidth"],
        "hubRadius": t["hubRadius"], "hubWidth": t["hubWidth"], "hasTire": True,
        "nodeWeight": b.TIRE_NODE_WEIGHT, "hubNodeWeight": b.HUB_NODE_WEIGHT,
        "pressurePSI": b.AIR_TIRE_SET_PSI,
        "enableTireLbeams": True, "enableTreadReinfBeams": True, "enableTirePeripheryReinfBeams": True,
        "enableTireReinfBeams": False, "enableTireSideReinfBeams": True, "enableHubcaps": False,
        "disableMeshBreaking": True, "disableHubMeshBreaking": True, "disableTriangleBreaking": True,
        "wheelSideBeamSpring": t["wheelSideBeamSpring"], "wheelSideBeamDamp": 25,
        "wheelSideBeamSpringExpansion": 261000 * stock * b.AIR_SIDE_EXPANSION_SCALE, "wheelSideBeamDampExpansion": 30,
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
        "dragCoef": b.AIR_TIRE_DRAG_COEF, "selfCollision": False, "collision": True,
        "frictionCoef": t["frictionCoef"], "slidingFrictionCoef": t["slidingFrictionCoef"],
        "noLoadCoef": t["noLoadCoef"], "fullLoadCoef": t["fullLoadCoef"],
        "loadSensitivitySlope": t["loadSensitivitySlope"],
        "stribeckExponent": 2, "treadCoef": 0, "softnessCoef": 1,
        "axleBeams": [], "enableBrakeThermals": False, "enableABS": False,
        # The keys keep the order of the airless tire of r10. The side reinforcement rates come after them.
        **b.AIR_SIDE_REINF,
    }
    return options


# The tuning menu's grip scale. It multiplies the tire friction in the game, on top of the generator's mu_scale.
GRIP_VARIABLE = "$lhr_grip"
GRIP_KEYS = ("frictionCoef", "slidingFrictionCoef")


def grip_expression(value):
    return f"$={float(clean(value))!r}*{GRIP_VARIABLE}"


# The tuning menu's damper scale. It multiplies the damping rates of the four dampers on the air tires. 100% is
# DAMPER_SCALE_AIR, the trim for the vehicle.yml aero balance.
DAMPER_VARIABLE = "$lhr_damper"


def damper_expression(value):
    return f"$={float(clean(value))!r}*{DAMPER_VARIABLE}"


def realistic_damper():
    """The damper scale that the Realistic config sets: the CFD balance's trim over the default trim."""
    return round(b.CFD_DAMPER_SCALE_AIR / b.DAMPER_SCALE_AIR, 4)


def drive_day_1208_damper():
    """The damper scale that the Drive day 12/08 config sets: the 25% part's trim over the default trim."""
    return round(b.CFD25_DAMPER_SCALE_AIR / b.DAMPER_SCALE_AIR, 4)


# The tuning menu's front anti-roll bar scale. It multiplies the front bar's spring and not its damping. A bar at 2x
# with 2x damping made the game reset the car: the light lower ball joint is at the limit of the step for damping.
FRONT_ARB_VARIABLE = "$lhr_arb_front"


def _variables():
    return [["name", "type", "unit", "category", "default", "min", "max", "title", "description"],
            [GRIP_VARIABLE, "range", "", "Wheels", 1.0, *tire.GRIP_RANGE, "Tire grip scale",
             "Scale on the tire friction. 100% is the .tir file as it is, the grip of the BobSim comparison. "
             "The Realistic config sets the team's road friction, which is unreviewed.",
             {"minDis": tire.GRIP_RANGE[0] * 100, "maxDis": tire.GRIP_RANGE[1] * 100, "stepDis": 0.1}],
            [FRONT_ARB_VARIABLE, "range", "", "Suspension", b.FRONT_ARB_SCALE, 1.0, 3.0, "Front anti-roll bar scale",
             "Scale on the front anti-roll bar's rate. 100% is the vehicle.yml bar. The bar's damping does not change.",
             {"minDis": 100, "maxDis": 300, "stepDis": 5}],
            [DAMPER_VARIABLE, "range", "", "Suspension", 1.0, 0.8, 1.6, "Damper scale",
             f"Scale on the damping of the four dampers on the air tires. 100% is the trim for the vehicle.yml aero "
             f"balance. The Realistic config sets {realistic_damper() * 100:.1f}%, the trim for the team CFD balance.",
             {"minDis": 80, "maxDis": 160, "stepDis": 0.5}]]


def _wheels_section(car, derived):
    rows = [list(WHEEL_HEADER)]
    options = wheel_options(derived)
    rows += [{k: grip_expression(v) if k in GRIP_KEYS else clean(v)} for k, v in options.items()]
    rear = {"slidingFrictionCoef": grip_expression(options["slidingFrictionCoef"] * b.REAR_SLIDING_FRICTION_SCALE)}
    brakes = _brake_torques(car, derived)
    for c, (axle, side) in CORNERS.items():
        # The brake torque reacts on the arm node and the axle nodes. The back node lies in the wheel's centre
        # plane at axle height, so the reaction is a vertical couple. On the tie-rod end, 10 mm inboard of the
        # kingpin and 59 mm inboard of the axle centre, the same couple twisted the upright about the kingpin.
        rows.append([WHEEL_NAMES[c], f"lhr_orion_hub_{c}", f"lhr_orion_tire_{c}", f"ax1_{c}", f"ax2_{c}", 9999,
                     f"{b.WHEEL_ARM_NODE[axle]}_{c}", 1 if side < 0 else -1,
                     clean({**(rear if axle == "rear" else {}),
                            "brakeTorque": brakes[axle], "parkingTorque": b.PARKING_TORQUE if axle == "rear" else 0,
                            "brakeSpring": b.AIR_BRAKE_SPRING,
                            "steerAxisUp:": f"uo_{c}", "steerAxisDown:": f"lo_{c}",
                            # A broken axle beam frees the wheel from the powertrain and the brakes.
                            **({"axleBeams": [f"spring_{c}"]} if derived.get("crash") else {}),
                            **(_drive_reaction(derived, c) if axle == "rear" else {})})])
    return rows


def _drive_reaction(derived, corner):
    nodes = derived.get("drive_reaction", {}).get(corner)
    if not nodes:
        return {}
    coupling, arm, arm2 = nodes
    return {"torqueCoupling:": coupling, "torqueArm:": arm, "torqueArm2:": arm2}




def torque_curve():
    """The motor torque limit against rpm: the VCU torque map, the VCU power limit and the inverter speed clamp."""
    vcu = json.loads(b.VCU_FILE.read_text(encoding="utf-8"))
    tmap, clamp_ = vcu["torque_map"], vcu["inverter_speed_clamp"]
    power = float(vcu["power_limit"]["watts"])
    points = []
    for rpm in range(0, int(tmap["rpm"][-1]) + 1, 100):
        torque = float(np.interp(rpm, tmap["rpm"], tmap["torque_nm"]))
        w = rpm * 2 * math.pi / 60
        points.append((rpm, min(torque, power / w) if w > 0 else torque))
    points += [(float(r), float(t)) for r, t in zip(clamp_["rpm"][1:], clamp_["torque_nm"][1:], strict=True)]
    return points, power


def _torque_curve(car):
    points, power = torque_curve()
    rows = [["rpm", "torque"]] + [[int(rpm), sig(t)] for rpm, t in points]
    return rows, max(t for _, t in points), power, points[-1][0]


# The drive logger: a key press writes the last LOGGER_SECTION["preSeconds"] and what follows to a CSV in the user
# folder. See lua/vehicle/controller/lhr_orion/logger.lua.
LOGGER_CONTROLLER = "lhr_orion/logger"
CRASH_CONTROLLER = "lhr_orion/crash"
CRASH_NAME = "lhr_orion_crash"
LOGGER_NAME = "lhr_orion_logger"
LOGGER_SECTION = {"logHz": 250, "preSeconds": 20, "maxSeconds": 120, "folder": "lhr_orion/logs"}
# Ctrl+F5 sits next to the cockpit keys (Ctrl+F6 to Ctrl+F10). Ctrl+F11 opens the world editor in safe mode.
LOGGER_KEY = "ctrl f5"


def logger_input_files():
    """The logger's key, in files of its own: the game reads every input_actions*.json and inputmaps/keyboard*.json."""
    actions = {"lhr_logger_toggle": {
        "order": 20, "onDown": f"controller.getControllerSafe('{LOGGER_NAME}').toggle()",
        "title": "Orion: drive logger", "cat": "vehicle_specific",
        "desc": "Start a drive log that holds the last 20 s, or stop it and write it to lhr_orion/logs/."}}
    keyboard = {"devicetype": "keyboard", "guid": "{6F1D2B61-D5A0-11CF-BFC7-444553540000}", "name": "Keyboard",
                "version": 1, "vidpid": "6F1D2B61", "bindings": [{"control": LOGGER_KEY, "action": "lhr_logger_toggle"}]}
    base = f"vehicles/{VEHICLE}"
    return {f"{base}/input_actions_lhr_logger.json": json.dumps(actions, indent=2) + "\n",
            f"{base}/inputmaps/keyboard_lhr_logger.json": json.dumps(keyboard, indent=2) + "\n"}


def vcu_pedal_section():
    pedal = json.loads(b.VCU_FILE.read_text(encoding="utf-8"))["pedal"]
    return {"motorName": "mainMotor", "emaAlpha": pedal["ema_alpha"], "loopPeriod": pedal["loop_period_s"],
            "travelDeadzone": pedal["travel_deadzone"], "pedalMap": pedal["pedal_map"],
            "curveExponent": pedal["curve_exponent"]}


def vcu_torque_fraction(travel, pedal=None):
    """The VCU's pedal fraction of the available torque for a steady pedal travel. vcu_pedal.lua does the same."""
    pedal = pedal or json.loads(b.VCU_FILE.read_text(encoding="utf-8"))["pedal"]
    lo, hi = pedal["travel_deadzone"]
    x = 0.0 if travel <= lo else 1.0 if travel >= hi else (travel - lo) / (hi - lo)
    return float(np.interp(x, np.linspace(0.0, 1.0, len(pedal["pedal_map"])), pedal["pedal_map"])) ** pedal["curve_exponent"]


def _powertrain(car, nodes, derived):
    pt = car.data["powertrain"]
    if pt["implementation"] != "EVBatInvMotDiff":
        raise ValueError(f"powertrain {pt['implementation']!r} is not supported")
    dl = pt["pDriveline"]
    curve, peak, power, rpm_max = _torque_curve(car)
    regen = json.loads(b.VCU_FILE.read_text(encoding="utf-8"))["regen"]["enabled"]
    mounts = derived["frame"]["mount_nodes"]
    near = [n for kind in ("motor", "differential") for n in mounts.get(kind, [])]
    centre = np.mean([nodes[n].pos for n in near], axis=0)
    reaction = sorted(derived["carrier_nodes"], key=lambda n: (float(np.linalg.norm(nodes[n].pos - centre)), n))[:3]
    diff = {"diffType": "lsd" if dl["diff_use_lsd"] else "open", "gearRatio": dl["finalDriveRatio"],
            "uiName": "Rear Differential", "defaultVirtualInertia": 0.25, "friction": 0.5}
    if dl["diff_use_lsd"]:
        # BobLib's clutch holds preload + fraction * |input torque| / 2. The game's LSD holds
        # preload + lsdLockCoef * |input torque|, so the coefficient is half the fraction. LSD_OVERRIDE puts
        # Orion's Drexler values in place of the vehicle.yml ones.
        lsd = {**dl, **b.LSD_OVERRIDE}
        diff.update(lsdPreload=lsd["diff_T_preload"] * b.LSD_PRELOAD_SCALE, lsdLockCoef=lsd["diff_lockFractionAccel"] * b.LSD_LOCK_SCALE,
                    lsdRevLockCoef=lsd["diff_lockFractionDecel"] * b.LSD_LOCK_SCALE)
    rear_friction = round(b.HALFSHAFT_FRICTION_NM + b.HUB_DRAG_NM, 6)
    section = {
        "powertrain": [
            ["type", "name", "inputName", "inputIndex"],
            ["electricMotor", "mainMotor", "dummy", 0],
            ["differential", "differential_R", "mainMotor", 1, clean(diff)],
            ["shaft", "wheelaxleRL", "differential_R", 1, {"connectedWheel": "RL", "uiName": "Rear Left Halfshaft",
                                                            "friction": rear_friction, "dynamicFriction": 0.0002}],
            ["shaft", "wheelaxleRR", "differential_R", 2, {"connectedWheel": "RR", "uiName": "Rear Right Halfshaft",
                                                            "friction": rear_friction, "dynamicFriction": 0.0002}],
            # The front hubs have no drive. A shaft on the dummy input gives each its drag (HUB_DRAG_NM).
            ["shaft", "wheelaxleFL", "dummy", 0, {"connectedWheel": "FL", "uiName": "Front Left Hub",
                                                  "friction": b.HUB_DRAG_NM, "dynamicFriction": 0.0002}],
            ["shaft", "wheelaxleFR", "dummy", 0, {"connectedWheel": "FR", "uiName": "Front Right Hub",
                                                  "friction": b.HUB_DRAG_NM, "dynamicFriction": 0.0002}],
        ],
        "mainMotor": clean({
            "torque": curve, "maxRPM": rpm_max,
            # The VCU controller sets the torque fraction from the pedal. See lua/vehicle/controller/lhr_orion/vcu_pedal.lua.
            "electricsThrottleName": "lhr_vcu_throttle" if b.USE_VCU_PEDAL else "throttle",
            # Competition Orion had regen off. The game blends regen into the brake pedal on the rear axle,
            # which moves brake torque to the rear.
            "maxRegenPower": 0.0 if not regen else float(pt["pVCU"]["P_max_mot"]) / 1000.0,
            "maxRegenTorque": 0.0 if not regen else float(pt["pVCU"]["regenTorqueLimit"]),
            "inertia": float(pt["pMotor"]["rotorJ"]), "friction": b.MOTOR_FRICTION_NM, "dynamicFriction": 0.0002,
            "electricalEfficiency": float(pt["pMotor"]["eta_mot"]),
            "torqueReactionNodes:": reaction, "energyStorage": "mainBattery", "uiName": "Motor",
            "soundConfig": "soundConfigMotor",
        }),
        "soundConfigMotor": {"sampleName": "ElectricMotor", "mainGain": -6},
        # The game's electricMotor shift logic drives one-pedal by default (regen strength 3 of 3). With no regen torque
        # that still takes 15% off the pedal at speed: throttle = (pedal - 0.15) / 0.85. Strength 0 turns it off, so
        # vcu_pedal gets the pedal travel, as the VCU does.
        "vehicleController": {"shiftLogicName": "electricMotor", "motorNames": ["mainMotor"],
                              "topSpeedLimitReverse": 5, **({} if regen else {"defaultRegenStrength": 0})},
        "energyStorage": [["type", "name"], ["electricBattery", "mainBattery"]],
        "mainBattery": {"energyType": "electricEnergy", "batteryCapacity": b.BATTERY_KWH,
                        "startingCapacity": b.BATTERY_KWH},
    }
    return section, {"peak_torque": peak, "power_cap": power, "max_rpm": rpm_max}


# Side wings did not run at competition. They are a part of their own, off by default, that a configuration can put on.
SIDE_WINGS_SLOT = f"{VEHICLE}_side_wings"
SIDE_WINGS_MESH = f"{VEHICLE}_side_wings"
PAINT_SLOT = "paint_design"
# The default car is Orion as it ran at competition, so the competition livery skin is the default paint. Its textures
# come from team artwork that stays out of git (mesh/livery_art.py). A mod without them gets plain carbon.
COMP_SKIN = "orion_comp"
COMP_SKIN_PART = f"{VEHICLE}_skin_{COMP_SKIN}"
BASE_CONFIG_NAME = "FSAE Electric 2026"
# The team's GoPro on the main hoop (mesh/gopro.py) is a visual part in a slot of its own. The comp photos have no
# GoPro, so it is off by default. The Drive day 12/08 config puts it on.
GOPRO_SLOT = f"{VEHICLE}_rollhoop_camera"
GOPRO_PART = f"{VEHICLE}_gopro"
GOPRO_MESH = f"{VEHICLE}_gopro"
# The hoop nodes are in this group with both chassis variants.
GOPRO_GROUP = f"{VEHICLE}_body"
# The team CFD aero balance at the road friction, with the damper trim for that balance. Gray drives it to judge
# whether it slides and catches as the real car did on 12/08.
REALISTIC_CONFIG = "realistic"
REALISTIC_CONFIG_NAME = "Realistic (team CFD aero, road grip)"
# The best match of the 12/08 session 93 replay: the aero part 25% of the way to the team CFD balance, peak friction 1.08 and the
# damper trim for that part, with the team's GoPro. The 25% part may stand in for an error elsewhere in the model, not
# for the real balance. See the README, "Session 93 on 2026-12-08".
DRIVE_DAY_1208_CONFIG = "drive_day_1208"
DRIVE_DAY_1208_CONFIG_NAME = "Drive day 12/08"
# Configs that earlier builds wrote and this one does not. An old mod folder still has their files, and a .pc that
# names a removed part is an error in the game. So the generator deletes them, with their tiles.
RETIRED_CONFIGS = ("road_grip", "drive_day", "base_airless")


def retired_files():
    """The mod paths of the retired configs: the .pc, its info file and its tiles."""
    base = f"vehicles/{VEHICLE}"
    return [f"{base}/{stem}" for name in RETIRED_CONFIGS
            for stem in (f"{name}.pc", f"info_{name}.json", f"{name}.jpg", f"{name}.png")]


def skin_in_mod(mod_dir, part=COMP_SKIN_PART):
    """True when the mod folder has the skin part, its materials and both its textures, as the livery build writes."""
    folder = Path(mod_dir) / "vehicles" / VEHICLE
    names = [f"{part}.jbeam", f"{part}.materials.json", f"{part}.color.png", f"{part}_o.data.png"]
    return all((folder / name).is_file() for name in names)


def _mesh_present(spec, entry):
    """The mesh build skips an optional entry whose GLB is missing, so its flexbody must go too."""
    if not entry.get("optional"):
        return True
    parts = Path(spec["source_dir"])
    return (parts if parts.is_absolute() else REPO / parts).joinpath(entry["source"]).is_file()


def meshes_without_flexbody(mod_dir, spec_path):
    """Meshes in a DAE of the mod that get no flexbody, because the spec finds no GLB for them.

    This happens when the generator runs with the default mesh spec over the mod of a Blender build: the DAE has the
    side wings, but no part shows them.
    """
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    skipped = [m["mesh"] for m in spec["meshes"] if not _mesh_present(spec, m)]
    if not skipped:
        return []
    daes = [p.read_bytes() for p in sorted((Path(mod_dir) / "vehicles" / VEHICLE).glob("*.dae"))]
    return [name for name in skipped if any(f'<node id="{name}" '.encode() in d for d in daes)]


def _flexbodies(spec_path, meshes=None, panels=True):
    """Flexbody rows for the meshes of the spec. meshes picks some by name. None takes all but the side wings."""
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    rows = [["mesh", "[group]:", "nonFlexMaterials"]]
    rows += [[m["mesh"], _mesh_groups(m["groups"], panels)] for m in spec["meshes"]
             if (m["mesh"] != SIDE_WINGS_MESH if meshes is None else m["mesh"] in meshes) and _mesh_present(spec, m)]
    return rows


def _mesh_groups(groups, panels):
    # A model without the bodywork shell, the frame variant, carries the panel meshes on the chassis.
    if panels:
        return groups
    prefix = crash.PANEL_GROUP.format("")
    return list(dict.fromkeys(b.CHASSIS_GROUP if g.startswith(prefix) else g for g in groups))


def _slots(skin=False):
    # A default that names a missing part is an error in the game, so the skin is the default only when it is built.
    return [*cockpit.slots(), *sound.slots(), [TIRE_SLOT, TIRE_PART, "Tires"],
            [AERO_SLOT, AERO_PARTS[b.DEFAULT_AERO], "Aero Balance"],
            [PAINT_SLOT, COMP_SKIN_PART if skin else "", "Paint Design"],
            [SIDE_WINGS_SLOT, "", "Side Wings"], [GOPRO_SLOT, "", "Roll Hoop Camera"]]


def _side_wings_part(with_meshes, mesh_spec):
    """The side wings part. A build without a side wing mesh gives it no flexbody, and the wings stay in the body."""
    part = {"information": {"authors": "Longhorn Racing Electric", "name": "Side Wings", "value": 0},
            "slotType": SIDE_WINGS_SLOT}
    if with_meshes:
        rows = _flexbodies(mesh_spec, {SIDE_WINGS_MESH})
        if len(rows) > 1:
            part["flexbodies"] = rows
    return part


def _gopro_part(with_meshes):
    """The GoPro part: a flexbody on the hoop nodes, with no node and no mass. A build without meshes gives it none."""
    part = {"information": {"authors": "Longhorn Racing Electric", "name": "GoPro HERO10 on the main hoop", "value": 0},
            "slotType": GOPRO_SLOT}
    if with_meshes:
        part["flexbodies"] = [["mesh", "[group]:", "nonFlexMaterials"], [GOPRO_MESH, [GOPRO_GROUP]]]
    return part


def _triangles(nodes, frame_names, shell=()):
    from scipy.spatial import ConvexHull
    p = np.array([nodes[n].pos for n in frame_names])
    hull = ConvexHull(p)
    centre = p.mean(axis=0)
    # The aero map supplies all drag and lift. The game gives each triangle drag and lift of its own unless they are
    # zero. liftCoef defaults to dragCoef, but a bodywork shell may set dragCoef later, so all three stay explicit.
    rows = [["id1:", "id2:", "id3:"], {"dragCoef": 0, "liftCoef": 0, "skinDragCoef": 0}, {"triangleType": "NORMALTYPE"}]
    out = []
    for simplex in hull.simplices:
        i, j, k = (int(x) for x in simplex)
        normal = np.cross(p[j] - p[i], p[k] - p[i])
        if normal @ (p[i] - centre) < 0:
            j, k = k, j
        out.append([frame_names[i], frame_names[j], frame_names[k]])
    return rows + sorted(out) + [list(t) for t in shell]


# The orbit camera centres 0.3 m ahead of the ref node, near the middle of the 2.9 m car, and orbits closer than
# for a road car. The offset's y points to the rear. The chase camera looks over the rear wing at the road ahead: at
# 3.6 m and 10 deg down the car was small in the view, and at 2.8 m and 14 deg the wing hid the road.
EXTERNAL_CAMERA = {"distance": 3.2, "distanceMin": 1.6, "offset": {"x": 0, "y": -0.3, "z": 0.35}, "fov": 65}
CHASE_CAMERA = {"distance": 3.0, "distanceMin": 1.6, "defaultRotation": {"x": 0, "y": -18, "z": 0},
                "offset": {"x": 0, "y": -0.3, "z": 0.6}, "fov": 60}
# The team's GoPro on top of the main hoop, solved from the parked frame of the 12/08 COTA footage (GX010162 at
# 100 s): 35 mm left of the centreline and 112 mm above the hoop top node f21c, 21.5 deg down and straight ahead.
# A frame in a corner gives a wrong pose: HyperSmooth lags the car's turn and shifts the image, by 7 deg at 150 s.
# The Linear lens has 1409 px of focal length at 2704 x 1520 by its metadata, but HyperSmooth crops the frame by
# about 1.1 times. 1550 px puts the horizon where the frame shows it, so the vertical field of view is 52 deg.
# The camera rides on chassis nodes and adds no node. The look runs from the frame tab ufi_rl to f13l and the up
# direction comes from the tab spr_fl: the closest triple, within 1.2 deg of pitch, 1.1 deg of yaw and 0.3 deg of
# roll. The offset is along that look, left and up, in m.
# The game names it "onboard.rollhoop": it puts "onboard." before the name of each camerasInternal row.
ROLL_HOOP_CAMERA = {"name": "rollhoop", "fov": 52, "idCam:": "f21c", "idBack:": "ufi_rl", "idRef:": "f13l",
                    "idUp:": "spr_fl", "offset": {"x": -0.0486, "y": 0.0306, "z": 0.1022}, "isInside": False}


def roll_hoop_camera():
    """Rows of camerasInternal for the roll hoop camera. A row with no number for x, y and z gets no new node in the
    game: it rides on idCam. Row options must come after all the header columns, so the node links go in an
    options row before it."""
    options = {k: v for k, v in ROLL_HOOP_CAMERA.items() if k not in ("name", "fov")}
    return [options, [ROLL_HOOP_CAMERA["name"], "", "", "", ROLL_HOOP_CAMERA["fov"]]]


def assemble(car, nodes, beams, derived, with_meshes, mesh_spec, skin=False):
    pt, pt_info = _powertrain(car, nodes, derived)
    derived["powertrain"] = pt_info
    derived["brakes"] = _brake_torques(car, derived)
    cam_mounts = b.camera_mounts(nodes, beams, derived["carrier_nodes"])
    part = {
        "information": {"authors": "Longhorn Racing Electric", "name": "Orion (generated from vehicle.yml)",
                        "value": 0},
        "slotType": "main",
        "slots": _slots(skin),
        "variables": _variables(),
        "refNodes": [["ref:", "back:", "left:", "up:"], ["ref", "refb", "refl", "refu"]],
        "cameraExternal": EXTERNAL_CAMERA,
        "cameraChase": CHASE_CAMERA,
        "camerasInternal": [
            ["type", "x", "y", "z", "fov", "id1:", "id2:", "id3:", "id4:", "id5:", "id6:"],
            {"nodeWeight": b.CAMERA_WEIGHT}, {"selfCollision": False}, {"collision": False},
            {"beamSpring": b.CAMERA_BEAM_SPRING, "beamDamp": round(b.camera_beam_damp(), 3)},
            ["driver", *pos(b.CAMERA_POSITION), b.CAMERA_FOV, *cam_mounts, {"isInside": True}],
            *roll_hoop_camera(),
        ],
        # The aero controller comes from the aero balance part.
        "controller": [["fileName"], ["vehicleController", {}],
                       *([["lhr_orion/vcu_pedal", {"name": "lhr_orion_vcu"}]] if b.USE_VCU_PEDAL else []),
                       [LOGGER_CONTROLLER, {"name": LOGGER_NAME}],
                       *([[CRASH_CONTROLLER, {"name": CRASH_NAME}]] if derived.get("crash") else [])],
        **({CRASH_NAME: {"barGroups": crash.bar_groups(derived)}} if derived.get("crash") else {}),
        "lhr_orion_vcu": vcu_pedal_section(),
        LOGGER_NAME: LOGGER_SECTION,
        "lhr_orion_chassis": {"chassisNodes:": list(derived["chassis_nodes"])},
        **pt,
        "nodes": _nodes_section(nodes),
        "beams": _beams_section(beams),
        "hydros": _hydros_section(beams),
        "torsionbars": _torsionbars(derived),
        "triangles": _triangles(nodes, derived["frame_nodes"], derived["shell_triangles"]),
    }
    if with_meshes:
        part["flexbodies"] = _flexbodies(mesh_spec, panels=any(n.startswith(b.SHELL_PREFIX) for n in nodes))
    return {VEHICLE: part, SIDE_WINGS_SLOT: _side_wings_part(with_meshes, mesh_spec),
            GOPRO_PART: _gopro_part(with_meshes),
            TIRE_PART: _tire_part(car, derived, beams),
            **{AERO_PARTS[v]: _aero_part({**derived["aero_variants"][v], "variant": v}) for v in b.AERO_VARIANTS}}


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
            "Configuration": BASE_CONFIG_NAME, "Config Type": "Factory",
            "Description": "Orion as it ran at FSAE Electric 2026: the competition livery if the mod has the skin, "
                           f"no side wings and pressurized tires. Generated from vehicle.yml sha256 "
                           f"{car.sha256[:12]}.",
        }, indent=2) + "\n",
        f"{base}/{REALISTIC_CONFIG}.pc": json.dumps({
            "format": 2, "model": VEHICLE, "parts": {AERO_SLOT: AERO_PARTS["cfd"]},
            "vars": {GRIP_VARIABLE: derived["config_grip"]["road"], DAMPER_VARIABLE: realistic_damper()}}, indent=2) + "\n",
        f"{base}/info_{REALISTIC_CONFIG}.json": json.dumps({
            "Configuration": REALISTIC_CONFIG_NAME, "Config Type": "Factory",
            "Description": "The team CFD aero balance (59% front), the team's road friction and the damper trim for "
                           "that balance. The car slides under power. The friction is unreviewed, and the config is "
                           "not validated against the real car.",
        }, indent=2) + "\n",
        f"{base}/{DRIVE_DAY_1208_CONFIG}.pc": json.dumps({
            "format": 2, "model": VEHICLE, "parts": {AERO_SLOT: AERO_PARTS["cfd25"], GOPRO_SLOT: GOPRO_PART},
            "vars": {GRIP_VARIABLE: derived["config_grip"]["drive_day_1208"], DAMPER_VARIABLE: drive_day_1208_damper()}},
            indent=2) + "\n",
        f"{base}/info_{DRIVE_DAY_1208_CONFIG}.json": json.dumps({
            "Configuration": DRIVE_DAY_1208_CONFIG_NAME, "Config Type": "Factory",
            "Description": "The best match of the 12/08 drive-day replay: aero 25% of the way to the team CFD balance "
                           f"(10% front), a peak tire friction of {b.DRIVE_DAY_1208_FRICTION:g}, the damper trim for that balance "
                           "and the team's GoPro. "
                           "The 25% balance may stand in for an error elsewhere in the model, such as the tire or the "
                           "replay method, not for the real aero balance.",
        }, indent=2) + "\n",
    }
    for path in sorted(LUA_DIR.rglob("*.lua")):
        out["lua/" + path.relative_to(LUA_DIR).as_posix()] = path.read_text(encoding="utf-8")
    out.update(logger_input_files())
    return out
