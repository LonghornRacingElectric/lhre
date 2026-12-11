import itertools
import json
import struct
import zlib

import numpy as np

from beamng.generator import cockpit_logic as L
from beamng.mesh.vehicle import prop_basis
from beamng.paths import BEAMNG, VEHICLE

SPEC = BEAMNG / "mesh" / "cockpit_meshes.json"
DASH_DIR = BEAMNG / "dash"
PART = "lhr_orion_cockpit"
FLT_MAX = "FLT_MAX"
NODE_WEIGHT = 0.05
NODE_SPAN = 0.1
CARRIERS = 3
BEAM_SPRING = 20000
BEAM_DAMP = 5
# The comp brake pedal has no pressure data in vehicle.yml. Full pedal stands for 1000 psi, so the 30 psi RTD and
# brake light threshold is 3 % pedal and the firmware's 300 psi hard-braking check is 30 %.
BRAKE_FULL_PSI = 1000.0
MPH_PER_RPM = 0.014233265        # apps/BEVO/dashd/main.rs, the speed that the car's dash shows
CELL_V = (2.8, 4.2)              # HVC cell limits. The pack voltage is a straight line between them on SOC.
EVENT_MODE_ENDURANCE = 4         # the VCU boots with the endurance parameter set
DASH_SIZE = (800, 480)           # the BEVO kiosk screen, apps/BEVO/dashd/deploy/launch_kiosk.sh
DASH_FPS = 30                    # dashd sends 30 frames per second
DASH_URL = "ws://localhost:8001/"
LAP_GATE_HALF_WIDTH = 6.0
LAP_MIN_S = 10.0
BUZZER_FILE = f"vehicles/{VEHICLE}/sounds/lhr_orion_rtd_buzzer.wav"
GLOW_MAP = f"vehicles/{VEHICLE}/lhr_orion_glow.data.png"
SCREEN = "lhr_orion_dash_screen"
DOUBLE_SIDED = {"": {}, "_2s": {"doubleSided": True}}
# Lamp target, the electrics value that lights it, and its colour when lit.
LAMPS = (
    ("lamp_tssi_green", "lhr_tssi_green", (0.1, 1.0, 0.2)),
    ("lamp_tssi_red", "lhr_tssi_red", (1.0, 0.05, 0.02)),
    ("lamp_brake_strip", "lhr_brake_light", (1.0, 0.02, 0.01)),
    ("lamp_bms", "lhr_lamp_bms", (1.0, 0.8, 0.05)),
    ("lamp_imd", "lhr_lamp_imd", (1.0, 0.35, 0.02)),
)
# At 60 frames per second a moving chain looks still or runs backward above about 0.9 m/s of car speed (its links
# are 15.9 mm apart), so above 1 m/s the cockpit swaps the chain materials for one blurred material. It swaps back
# below 0.8 m/s, so that the chain does not flicker at the limit.
CHAIN_MATERIALS = ("chain_inner", "chain_outer")
CHAIN_BLUR = "chain_blur"
CHAIN_BLUR_ON_MPS = 1.0
CHAIN_BLUR_OFF_MPS = 0.8
CHAIN_BLUR_MAP = f"vehicles/{VEHICLE}/lhr_orion_chain_blur.color.png"
CHAIN_BLUR_SIZE = (256, 64)        # pixels along and across the chain
# The outside lamps glow far past a real LED, so that they show in full sun. The dash lamps keep 20000 nits.
LAMP_NITS = {"lamp_tssi_green": 200000, "lamp_tssi_red": 200000, "lamp_brake_strip": 200000}
# Light props that draw a lens flare round the outside lamps: electrics value, vehicle frame point, colour, the
# nodes that carry it, the way it shines and the flare scale. The stock brake light flare is 0.06. The TSSI must
# show from all sides, so it is a point light. A short range keeps the light on the lamp and off the bodywork:
# at 2.5 m the green TSSI painted the whole car green.
FLARE = "vehicleBrakeLightFlare"
LIGHT_RANGE_M = {"all": 0.4, "rearward": 1.0}
LIGHTS = (
    ("lhr_tssi_green", (-0.985, 0.0, 1.057), (40, 255, 60), ("f21c", "f19l", "f19r"), "all", 0.6),
    ("lhr_tssi_red", (-1.023, 0.0, 1.057), (255, 25, 10), ("f21c", "f19l", "f19r"), "all", 0.6),
    *(("lhr_brake_light", (-1.52, y, 0.402), (255, 15, 5), ("f27l", "f27r", "f26l"), "rearward", 0.35)
      for y in (-0.07, 0.0, 0.07)),
)
KEYS = (
    ("lhr_ts_toggle", "ctrl f6", "toggleTS()", "Orion: TS on or off",
     "The tractive system master switch. TS on closes the shutdown circuit, then precharge takes 5 s."),
    ("lhr_rtd_toggle", "ctrl f7", "toggleRTD()", "Orion: RTD switch",
     "The ready-to-drive switch. Turn it on with the brake pressed and the throttle released."),
    ("lhr_estop", "ctrl f8", "toggleEstop()", "Orion: e-stop",
     "Push or release an e-stop. It opens the shutdown circuit."),
    ("lhr_fault_imd", "ctrl f9", "injectFault('imd')", "Orion: IMD fault",
     "Latch an IMD fault until LV is cycled, as an insulation fault does on the car."),
    ("lhr_fault_bms", "ctrl f10", "injectFault('bms')", "Orion: BMS fault",
     "Latch a BMS fault until LV is cycled."),
)
# The keys that dashd sends in each frame, from apps/BEVO/dashd/main.rs. The shim sends null for those the game has none of.
DASH_KEYS = {
    "can": ["speed", "power", "odometer", "soc", "temperature", "signalStrength", "shutdown", "prndl",
            "posContactor", "negContactor", "prechargeContactor", "brakeBias", "apps", "bpps",
            "brakePressureFront", "brakePressureRear", "motorTemp", "inverterTemp", "coolantTemp",
            "cellTempMax", "cellTempAvg", "cellTempMin", "hvVoltage", "hvCurrent", "lvVoltage", "lvCurrent",
            "wheelSpeedFL", "wheelSpeedFR", "wheelSpeedRL", "wheelSpeedRR", "regenEnabled", "eventMode",
            "cellVMax", "cellVMin", "cellVSpread", "vcuNetEnergyWh", "vcuRegenEnergyWh"],
    "mqtt": ["lapDelta", "energyDelta", "energyDeltaStatic", "lapsRemaining", "targetPower", "targetPowerStale",
             "lapTrigger", "lapCardMs"],
    "pacing": ["lapEnergyWh", "budgetDeltaWh", "lapElapsedS", "lapNumber", "lastLapNumber", "lastLapTimeS",
               "lastLapEnergyWh", "lapBudgetWh"],
}


def spec():
    return json.loads(SPEC.read_text(encoding="utf-8"))


def slots():
    return [["type", "default", "description"], [PART, PART, "Cockpit"]]


def material(name, prefix=None):
    return f"{prefix or spec()['material_prefix']}_mat_{name}"


def wheel_frame(column, prefix="lhr_sw"):
    point, basis = prop_basis(column)
    return {f"{prefix}_ref": point, f"{prefix}_x": point + NODE_SPAN * basis[0],
            f"{prefix}_y": point + NODE_SPAN * basis[2]}


def node_frames(s=None):
    # Each node frame turns its props about its local z. The steering wheel has its own. The animated parts share
    # a frame when their axes are the same.
    s = s or spec()
    return {"steering_column": ("lhr_sw", s["steering_column"]),
            **{name: (f"lhr_{name}", f) for name, f in s.get("frames", {}).items()}}


def physics(nodes, beams, derived, column, prefix="lhr_sw"):
    # The prop needs its own frame nodes on the column. They hang on the nearest carrier nodes with soft beams.
    from beamng.generator.build import OMEGA_MAX, Beam, Node, node_spring_load
    own = {n: Node(n, p, NODE_WEIGHT, [PART], collision=False, role="cockpit")
           for n, p in wheel_frame(column, prefix).items()}
    names = list(own)
    out = [Beam(a, b, "cockpit", BEAM_SPRING, BEAM_DAMP) for i, a in enumerate(names) for b in names[i + 1:]]
    load = node_spring_load(nodes, [x for x in beams if x.kind != "steerstop"])
    room = {c: nodes[c].mass * OMEGA_MAX ** 2 - load[c] for c in derived["carrier_nodes"]}
    for name, node in own.items():
        # A carrier at its stability budget takes no more springs, so the frame nodes skip it.
        free = [c for c in room if room[c] >= BEAM_SPRING]
        near = sorted(free, key=lambda c: (float(np.linalg.norm(nodes[c].pos - node.pos)), c))[:CARRIERS]
        if len(near) < CARRIERS:
            raise ValueError(f"{name}: fewer than {CARRIERS} carrier nodes have room for a {BEAM_SPRING} N/m beam")
        for c in near:
            room[c] -= BEAM_SPRING
        out += [Beam(name, c, "cockpit", BEAM_SPRING, BEAM_DAMP) for c in near]
    return own, out


def all_physics(nodes, beams, derived, s=None):
    # One frame after the other, so that each one sees the carrier springs of the frames before it.
    own, added = {}, []
    for prefix, column in node_frames(s).values():
        more, extra = physics({**nodes, **own}, beams + added, derived, column, prefix)
        own.update(more)
        added += extra
    return own, added


def _nodes_and_beams(nodes, beams, derived, s):
    from beamng.generator.jbeam_doc import pos
    own, beams = all_physics(nodes, beams, derived, s)
    rows = [["id", "posX", "posY", "posZ"], {"nodeWeight": NODE_WEIGHT}, {"collision": False},
            {"selfCollision": False}, {"group": PART}]
    rows += [[n.name, *pos(n.pos)] for n in own.values()]
    rows.append({"group": ""})
    beam_rows = [["id1:", "id2:"], {"beamSpring": BEAM_SPRING, "beamDamp": BEAM_DAMP},
                 {"beamDeform": FLT_MAX, "beamStrength": FLT_MAX}]
    beam_rows += [[x.a, x.b] for x in beams]
    return rows, beam_rows


def _glow_map(prefix):
    # The Blender build adds _2s to a material that is double-sided in the CAD, so both names switch.
    glow = {f"{material(t, prefix)}{s}": {"simpleFunction": {e: 1}, "off": f"{material(t, prefix)}{s}",
                                           "on": f"{material(t, prefix)}{s}_on"}
            for t, e, _ in LAMPS for s in DOUBLE_SIDED}
    glow[SCREEN] = {"simpleFunction": {"lhr_lv": 1}, "off": f"{SCREEN}_off", "on": SCREEN}
    glow.update({f"{material(t, prefix)}{s}": {"simpleFunction": {"lhr_chain_blur": 1}, "off": f"{material(t, prefix)}{s}",
                                               "on": f"{material(CHAIN_BLUR, prefix)}{s}"}
                 for t in CHAIN_MATERIALS for s in DOUBLE_SIDED})
    return glow


def light_props():
    from beamng.generator.jbeam_doc import pos
    rows = []
    for func, point, colour, (ref, x, y), facing, scale in LIGHTS:
        # In game, an unrotated spot light shines along +y of BeamNG's frame, which is the car's rearward direction.
        rotation = {"x": 0, "y": 0, "z": 0 if facing == "rearward" else 180}
        place = dict(zip("xyz", pos(np.asarray(point, dtype=float)), strict=True))
        rows.append([func, "POINTLIGHT" if facing == "all" else "SPOTLIGHT", ref, x, y, {"x": 0, "y": 0, "z": 0},
                     {"x": 0, "y": 0, "z": 0}, {"x": 0, "y": 0, "z": 0}, 0, 0, 0, 1,
                     {"baseTranslationGlobal": place, "baseRotationGlobal": rotation, "lightInnerAngle": 60,
                      "lightOuterAngle": 170, "lightBrightness": 1.0, "lightRange": LIGHT_RANGE_M[facing],
                      "lightColor": {"r": colour[0], "g": colour[1], "b": colour[2], "a": 255},
                      "lightAttenuation": {"x": 0, "y": 1, "z": 1}, "lightCastShadows": False,
                      "flareName": FLARE, "flareScale": scale}])
    return rows


def animation_props(s=None):
    # Parts that move with an electrics value. They turn about the axis of their node frame by turn_deg per unit,
    # as the steering wheel does, or slide by move_m per unit. BeamNG puts move_m, given here in the vehicle frame,
    # into the axes of the frame nodes (translationGlobal).
    from beamng.generator.jbeam_doc import pos
    s = s or spec()
    frames = node_frames(s)
    meshes = {m["prop"]: m["mesh"] for m in s["meshes"] if "prop" in m}
    rows = []
    for name, a in s.get("animations", {}).items():
        if name not in meshes:
            continue
        prefix = frames[a["frame"]][0]
        options = {"baseTranslationGlobal": dict(zip("xyz", pos(a["point_m"]), strict=True))}
        if "move_m" in a:
            options["translationGlobal"] = dict(zip("xyz", pos(a["move_m"]), strict=True))
        rows.append([a["func"], meshes[name], f"{prefix}_ref", f"{prefix}_x", f"{prefix}_y", {"x": 0, "y": 0, "z": 0},
                     {"x": 0, "y": 0, "z": a.get("turn_deg", 0)}, {"x": 0, "y": 0, "z": 0},
                     a.get("min", 0), a.get("max", 1), 0, 1, options])
    return rows


def rtd_config(skip="$lhr_rtd_skip"):
    return {
        "firmware": L.FIRMWARE,
        "states": list(L.STATES),
        "transitions": [{"from": a, "to": b, "when": dict(c)} for a, b, c in L.TRANSITIONS],
        "torqueStates": list(L.TORQUE_STATES),
        "buzzerS": L.BUZZER_S,
        "tssiFlashHz": L.TSSI_FLASH_HZ,
        "brakeLightPsi": L.BRAKE_LIGHT_PSI,
        "brakeFullPsi": BRAKE_FULL_PSI,
        "buzzerFile": BUZZER_FILE,
        "skipSequence": skip,
    }


def dash_config(car, derived):
    from beamng.generator import build as b
    pt = car.data["powertrain"]
    regen = json.loads(b.VCU_FILE.read_text(encoding="utf-8"))["regen"]["enabled"]
    return {
        "htmlPath": f"local://local/vehicles/{VEHICLE}/dash/index.html",
        "materialName": f"@{SCREEN}",
        "width": DASH_SIZE[0], "height": DASH_SIZE[1], "fps": DASH_FPS,
        "mphPerRpm": MPH_PER_RPM,
        "cellsSeries": int(pt["pBattery"]["Ns"]),
        "cellVolts": list(CELL_V),
        "motorEfficiency": float(pt["pMotor"]["eta_mot"]),
        "regenEfficiency": float(pt["pMotor"]["eta_reg"]),
        "brakeBiasPct": round(100 * car.brake_front_bias, 3),
        "brakeFullPsi": BRAKE_FULL_PSI,
        "regenEnabled": bool(regen),
        "eventMode": EVENT_MODE_ENDURANCE,
        "lapGateHalfWidth": LAP_GATE_HALF_WIDTH,
        "lapMinS": LAP_MIN_S,
    }


def part(car, nodes, beams, derived, with_meshes=True):
    from beamng.generator.jbeam_doc import clean
    s = spec()
    rows, beam_rows = _nodes_and_beams(nodes, beams, derived, s)
    lock = float(derived["steering"]["steering_wheel_lock_deg"])
    doc = {
        "information": {"authors": "Longhorn Racing Electric", "name": "Orion cockpit", "value": 0},
        "slotType": PART,
        "variables": [["name", "type", "unit", "category", "default", "min", "max", "title", "description"],
                      ["$lhr_rtd_skip", "range", "", "Cockpit", 0, 0, 1, "Skip the RTD sequence",
                       "1 arms the car at spawn, for scripted runs. 0 needs LV, TS and RTD, as on the car."]],
        "nodes": rows,
        "beams": beam_rows,
        "controller": [["fileName"], ["lhr_orion_cockpit/rtd", {"name": "lhr_orion_rtd"}],
                       ["lhr_orion_cockpit/dash", {"name": "lhr_orion_dash"}],
                       ["lhr_orion_cockpit/spin", {"name": "lhr_orion_spin"}]],
        "lhr_orion_rtd": rtd_config(),
        "lhr_orion_spin": {"motorName": "mainMotor", "leftWheel": "RL", "rightWheel": "RR",
                           "chainBlurOnMps": CHAIN_BLUR_ON_MPS, "chainBlurOffMps": CHAIN_BLUR_OFF_MPS},
        "lhr_orion_dash": clean(dash_config(car, derived)),
        "glowMap": _glow_map(s["material_prefix"]),
    }
    if with_meshes:
        from beamng.generator.jbeam_doc import pos
        # electrics.values.steering is the handwheel angle in degrees, the rack travel over the travel per turn.
        # The node frame sets only the prop's axes. Without baseTranslationGlobal the mesh sits at the vehicle origin.
        pivot = dict(zip("xyz", pos(np.asarray(s["steering_column"]["point_m"], dtype=float)), strict=True))
        doc["props"] = [["func", "mesh", "idRef:", "idX:", "idY:", "baseRotation", "rotation", "translation",
                         "min", "max", "offset", "multiplier"],
                        ["steering", "lhr_orion_steering_wheel", "lhr_sw_ref", "lhr_sw_x", "lhr_sw_y",
                         {"x": 0, "y": 0, "z": 0}, {"x": 0, "y": 0, "z": 1}, {"x": 0, "y": 0, "z": 0},
                         -lock, lock, 0, 1, {"baseTranslationGlobal": pivot}], *light_props(), *animation_props(s)]
        doc["flexbodies"] = [["mesh", "[group]:", "nonFlexMaterials"]] + [
            [m["mesh"], m["groups"]] for m in s["meshes"] if "groups" in m]
    return clean(doc)


def png(width, height, rgb):
    return png_pixels(np.tile(np.asarray(rgb, dtype=np.uint8), (height, width, 1)))


def png_pixels(pixels):
    height, width, _ = pixels.shape
    raw = b"".join(b"\x00" + row.tobytes() for row in np.ascontiguousarray(pixels, dtype=np.uint8))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def chain_blur_pixels():
    # Rows run across the chain (v) and columns along it (u). The image tiles along u, so the chain has no seam.
    width, height = CHAIN_BLUR_SIZE
    v = (np.arange(height) + 0.5) / height
    u = np.arange(width) / width
    rng = np.random.default_rng(2210)
    # The waisted link plates cover the centre of the chain all the time and its edges only part of the time.
    cover = np.clip(1.0 - (np.abs(v - 0.5) / 0.5) ** 3, 0.0, 1.0)
    base = np.array([0.30, 0.27, 0.19]) * (0.25 + 0.75 * cover[:, None])
    # Pin heads and plate edges catch the light and draw bright lines along the chain.
    lines = sum(a * np.exp(-((v - c) / 0.025) ** 2) for c, a in ((0.5, 0.55), (0.3, 0.25), (0.7, 0.25)))
    streak = np.zeros((height, width))
    for k in range(1, 9):
        phase = rng.uniform(0, 2 * np.pi, height)
        streak += rng.uniform(0.3, 1.0) / k ** 0.6 * np.cos(2 * np.pi * k * u[None, :] + phase[:, None])
    streak = (streak + np.roll(streak, 1, axis=0) + np.roll(streak, -1, axis=0)) / 3
    streak /= np.abs(streak).max()
    light = (base[:, None, :] + lines[:, None, None] * np.array([0.55, 0.52, 0.42])) * (1 + 0.45 * streak[..., None])
    return np.round(np.clip(light, 0.0, 1.0) * 255).astype(np.uint8)


def materials_json():
    prefix = spec()["material_prefix"]
    out = {}

    def entry(name, stage, **extra):
        out[name] = {"name": name, "mapTo": name, "class": "Material", "Stages": [stage, {}, {}, {}],
                     "dynamicCubemap": True, "materialTag0": "beamng", "materialTag1": "vehicle", "version": 1.5,
                     **extra}
    for (target, _, colour), suffix in itertools.product(LAMPS, DOUBLE_SIDED):
        entry(f"{material(target, prefix)}{suffix}_on", {"baseColorFactor": [*colour, 1.0], "emissive": True,
                                                          "emissiveFactor": list(colour),
                                                          "emissiveIntensityNits": LAMP_NITS.get(target, 20000),
                                                          "emissiveMap": f"/{GLOW_MAP}", "metallicFactor": 0.0,
                                                          "roughnessFactor": 0.3}, **DOUBLE_SIDED[suffix])
    for suffix in DOUBLE_SIDED:
        # A moving chain smears its steel inner links and brass outer links into streaks along the chain.
        entry(f"{material(CHAIN_BLUR, prefix)}{suffix}", {"baseColorFactor": [1.0, 1.0, 1.0, 1.0],
                                                          "baseColorMap": f"/{CHAIN_BLUR_MAP}",
                                                          "metallicFactor": 0.6, "roughnessFactor": 0.6},
              **DOUBLE_SIDED[suffix])
    entry(SCREEN, {"baseColorFactor": [0.09, 0.09, 0.09, 1.0], "emissive": True, "emissiveFactor": [1, 1, 1],
                   "emissiveIntensityNits": 750, "emissiveMap": f"@{SCREEN}", "metallicFactor": 0.5,
                   "roughnessFactor": 0.1}, castShadows=False)
    entry(f"{SCREEN}_off", {"baseColorFactor": [0.01, 0.01, 0.012, 1.0], "metallicFactor": 0.5,
                            "roughnessFactor": 0.1}, castShadows=False)
    return json.dumps(out, indent=2, sort_keys=True) + "\n"


def input_files():
    actions = {name: {"order": i + 1, "onDown": f"controller.getControllerSafe('lhr_orion_rtd').{call}",
                      "title": title, "desc": desc, "cat": "vehicle_specific"}
               for i, (name, _, call, title, desc) in enumerate(KEYS)}
    keyboard = {"devicetype": "keyboard", "guid": "{6F1D2B61-D5A0-11CF-BFC7-444553540000}", "name": "Keyboard",
                "version": 1, "vidpid": "6F1D2B61",
                "bindings": [{"control": key, "action": name} for name, key, *_ in KEYS]}
    return {f"vehicles/{VEHICLE}/input_actions.json": json.dumps(actions, indent=2) + "\n",
            f"vehicles/{VEHICLE}/inputmaps/keyboard.json": json.dumps(keyboard, indent=2) + "\n"}


def dash_files():
    base = f"vehicles/{VEHICLE}/dash"
    return {f"{base}/lhr_dash_config.js": "window.LHR_DASH = " + json.dumps({"url": DASH_URL, "keys": DASH_KEYS},
                                                                           indent=1) + ";\n",
            f"{base}/lhr_dash_shim.js": (DASH_DIR / "lhr_dash_shim.js").read_text(encoding="utf-8")}


def quick_config():
    base = f"vehicles/{VEHICLE}"
    return {f"{base}/quick.pc": json.dumps({"format": 2, "model": VEHICLE, "parts": {},
                                             "vars": {"$lhr_rtd_skip": 1}}, indent=2) + "\n",
            f"{base}/info_quick.json": json.dumps({"Configuration": "Quick test", "Config Type": "Factory",
                                                   "Description": "The base car armed at spawn, with no RTD sequence."},
                                                  indent=2) + "\n"}


def files(car, nodes, beams, derived, with_meshes=True):
    from beamng.generator.jbeam_doc import dumps
    base = f"vehicles/{VEHICLE}"
    out = {
        f"{base}/{PART}.jbeam": dumps({PART: part(car, nodes, beams, derived, with_meshes)}),
        f"{base}/lhr_orion_cockpit_glow.materials.json": materials_json(),
        BUZZER_FILE: L.buzzer_wav(),
        **dash_files(),
        **input_files(),
        **quick_config(),
    }
    out[GLOW_MAP] = png(16, 16, (255, 255, 255))
    out[CHAIN_BLUR_MAP] = png_pixels(chain_blur_pixels())
    return out
