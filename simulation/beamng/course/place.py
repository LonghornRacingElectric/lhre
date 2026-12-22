"""Puts a course into the game: cones from a Placement, and Orion at the start pose. Everything runs as game engine
Lua through a drive backend, so it works on BeamNG.drive (MCP) and on BeamNG.tech (BeamNGpy)."""
import json
import math
from functools import lru_cache

from beamng.course import score
from beamng.course.layout import FRONT_WING, KINDS, REAR_AXLE, is_gate
from beamng.drive.backend import DriveError
from beamng.drive.mcp import lua_string
from beamng.generator.model import corner_point, load_car
from beamng.paths import BEAMNG

# The game engine extension that keeps the course's cones and measures frames. "__" in a name is "_" in its path.
EXTENSION_PATH = "lhr_orion/course"
EXTENSION_NAME = "lhr__orion_course"
# The cone props: ours from mesh/cones.py, or the game's stock cones. Each maps a course cone kind to a config.
CONE_MODELS = {
    "lhr_fsae_cone": {kind: kind for kind in KINDS},
    "cones": {"blue": "small_blue_white_single", "yellow": "small_yellow_black_single",
              "orange_small": "small_orange_white_single", "orange_large": "large_orange_double"},
}
BATCH = 25
# The scene group of the visual-only cones.
STATIC_GROUP = "lhr_course_cones"
# The car's ref node is 0.15 m above the ground in the generator. Spawn it a little higher and let it settle.
REF_HEIGHT_M = 0.15
DROP_M = 0.05
# Half the width of the start gate when the course has no big orange cones to mark it, in m.
GATE_HALF_WIDTH_M = 3.0
# A cone more than this above or below the area's height stands on something else, for example a kerb or a prop.
HEIGHT_TOLERANCE_M = 0.3


@lru_cache(maxsize=1)
def orion_offsets():
    """Distances along the car from its rear-axle centre, in m: to the ref node, which the game moves when it
    teleports the car, and to the front of the nose, which fssim's start pose gives."""
    car = load_car()
    rear_x = float(corner_point(car, "rl", "wc")[0])
    ref_x = float(car.sprung.cg[0])
    shell = json.loads((BEAMNG / "generator" / "data" / "orion_shell.json").read_text(encoding="utf-8"))
    nose_x = max(float(box["max"][0]) for box in shell["boxes"].values())
    return {"ref": ref_x - rear_x, "nose": nose_x - rear_x}


def rear_axle_pose(start):
    """The start pose as the rear-axle centre, for either reference point."""
    if start.point == REAR_AXLE:
        return start.x, start.y, start.yaw
    if start.point == FRONT_WING:
        back = orion_offsets()["nose"]
        return start.x - back * math.cos(start.yaw), start.y - back * math.sin(start.yaw), start.yaw
    raise ValueError(f"unknown start point {start.point}")


def start_points(start):
    """The rear axle and nose of the car at the start, in the course frame, so the fit keeps the car on the area."""
    x, y, yaw = rear_axle_pose(start)
    nose = orion_offsets()["nose"]
    return [(x, y), (x + nose * math.cos(yaw), y + nose * math.sin(yaw))]


def world_cones(course, placement):
    return [(c.kind, *placement.apply(c.x, c.y)) for c in course.cones]


def static_items(course, placement):
    """One entry for each visual-only cone: x and y of its base centre in level coordinates, its shape file, the
    height of its base centre over the ground, the level vectors of its z and y axes, and the circles of its plan
    footprint (geometry.cone_circles) in level coordinates."""
    from beamng.course.geometry import cone_circles, lying_cone
    from beamng.mesh.cones import static_shape

    cs, sn = math.cos(placement.yaw), math.sin(placement.yaw)

    def turn(v):
        return [round(a, 6) for a in (cs * v[0] - sn * v[1], sn * v[0] + cs * v[1], v[2])]

    items = []
    for c in course.cones:
        circles = [[round(v, 4) for v in (*placement.apply(x, y), r)] for x, y, r in cone_circles(c)]
        if c.lying:
            cone = lying_cone(c)
            z_axis, y_axis = cone.axes()
            base, lift = placement.apply(*cone.base), round(cone.base_height, 4)
        else:
            z_axis, y_axis, base, lift = (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), placement.apply(c.x, c.y), 0.0
        items.append([round(base[0], 4), round(base[1], 4), static_shape(c.kind), lift, *turn(z_axis), *turn(y_axis),
                      circles])
    return items


def static_code(batch, probe_z):
    """Places one batch of visual-only cones: static shapes with no collision, so the car drives through them and
    nothing pushes them. The extension counts a hit when the car's footprint touches one. Returns 'id|height' for
    each, or '-1|' on a miss."""
    from beamng.mesh.cones import STATIC_DIR

    payload = json.dumps(batch)
    return (
        f"local list = jsonDecode({lua_string(payload)}) local out = {{}} "
        f"extensions.load({lua_string(EXTENSION_PATH)}) local e = extensions.{EXTENSION_NAME} "
        f"loadJsonMaterialsFile({lua_string(f'/{STATIC_DIR}/main.materials.json')}) "
        f"local g = scenetree.findObject({lua_string(STATIC_GROUP)}) "
        f"if not g then g = createObject('SimGroup') g:registerObject({lua_string(STATIC_GROUP)}) g.canSave = false "
        "scenetree.MissionGroup:addObject(g.obj) end "
        "for _, c in ipairs(list) do "
        f"local h = be:getSurfaceHeightBelow(vec3(c[1], c[2], {probe_z!r})) "
        "if not h or h < -1e6 then out[#out + 1] = '-1|' else "
        "local q = quatFromDir(vec3(c[8], c[9], c[10]), vec3(c[5], c[6], c[7])) "
        "local o = createObject('TSStatic') o:setField('shapeName', 0, c[3]) "
        "o:setField('collisionType', 0, 'None') o:setField('decalType', 0, 'None') o.canSave = false "
        "o:registerObject(Sim.getUniqueName('lhr_cone')) "
        "local t = QuatF(q.x, q.y, q.z, q.w):getMatrix() t:setPosition(vec3(c[1], c[2], h + c[4])) o:setTransform(t) "
        "g:addObject(o.obj) e.addStatic(o:getID(), c[11]) "
        "out[#out + 1] = tostring(o:getID()) .. '|' .. string.format('%.3f', h) end end "
        "return table.concat(out, ',')"
    )


def spawn_items(course, placement, configs):
    """One spawn entry for each cone: x, y and config in level coordinates. A lying cone also gets the height of its
    base centre over the ground and its rotation as the level vectors of its z and y axes (geometry.LyingCone), and
    its x and y are those of its base centre."""
    from beamng.course.geometry import lying_cone

    cs, sn = math.cos(placement.yaw), math.sin(placement.yaw)

    def turn(v):
        return tuple(round(a, 6) for a in (cs * v[0] - sn * v[1], sn * v[0] + cs * v[1], v[2]))

    items = []
    for c in course.cones:
        if not c.lying:
            items.append((configs[c.kind], *placement.apply(c.x, c.y)))
            continue
        cone = lying_cone(c)
        z_axis, y_axis = cone.axes()
        items.append((configs[c.kind], *placement.apply(*cone.base), round(cone.base_height, 4), *turn(z_axis),
                      *turn(y_axis)))
    return items


def world_start(course, placement):
    """Level position of the car's ref node and the heading, for the teleport."""
    x, y, yaw = rear_axle_pose(course.start)
    ahead = orion_offsets()["ref"]
    rx, ry = placement.apply(x + ahead * math.cos(yaw), y + ahead * math.sin(yaw))
    return rx, ry, yaw + placement.yaw


def course_gate(course):
    """The start and finish gate in the course frame: its centre, its half width and the driving direction. The
    centre is the middle of the big orange cones when the course has them. Otherwise it is the nose at the start."""
    x, y, yaw = rear_axle_pose(course.start)
    fx, fy = math.cos(yaw), math.sin(yaw)
    big = [c for c in course.cones if is_gate(c) and not c.lying]
    if big:
        cx = sum(c.x for c in big) / len(big)
        cy = sum(c.y for c in big) / len(big)
        half = max(abs(-(c.x - cx) * fy + (c.y - cy) * fx) for c in big) + 0.5
        return cx, cy, half, yaw
    nose = orion_offsets()["nose"]
    return x + nose * fx, y + nose * fy, GATE_HALF_WIDTH_M, yaw


def world_gate(course, placement):
    """The gate's two ends and the driving direction in level coordinates."""
    cx, cy, half, yaw = course_gate(course)
    lx, ly = -math.sin(yaw) * half, math.cos(yaw) * half
    ax, ay = placement.apply(cx - lx, cy - ly)
    bx, by = placement.apply(cx + lx, cy + ly)
    heading = yaw + placement.yaw
    return ax, ay, bx, by, math.cos(heading), math.sin(heading)


def gate_code(gate):
    args = ", ".join(repr(round(v, 4)) for v in gate)
    return (f"extensions.load({lua_string(EXTENSION_PATH)}) "
            f"extensions.{EXTENSION_NAME}.setGate({args}) return 'ok'")


def footprint_code(geometry=None):
    """Sends the car's footprint to the extension for the hits on visual-only cones: how far it reaches ahead of and
    behind the ref node, and half its width, in m. ghost.footprint_space() is the reference model."""
    from beamng.course.geometry import car_geometry

    g = geometry or car_geometry()
    args = ", ".join(repr(round(v, 4)) for v in (g.nose - g.ref_ahead, g.tail + g.ref_ahead, g.half_width))
    return (f"extensions.load({lua_string(EXTENSION_PATH)}) extensions.{EXTENSION_NAME}.setFootprint({args}) "
            "return 'ok'")


def rules_code():
    """Sends the hit rules of course/score.py to the extension, so the game and the model use the same numbers."""
    return (f"extensions.load({lua_string(EXTENSION_PATH)}) extensions.{EXTENSION_NAME}.setRules("
            f"{score.HIT_MOVE_M!r}, {score.HIT_TILT_DEG!r}, {score.SETTLE_S!r}) return 'ok'")


def reset_code():
    """Puts every cone back where it was placed and starts the hit count and the lap times again."""
    return (f"extensions.load({lua_string(EXTENSION_PATH)}) "
            f"return tostring(extensions.{EXTENSION_NAME}.reset())")


def clear_code():
    return (f"extensions.load({lua_string(EXTENSION_PATH)}) "
            f"return tostring(extensions.{EXTENSION_NAME}.clear())")


def spawn_code(batch, model, probe_z):
    """Spawns one batch of cones on the ground below probe_z. Returns 'id|height' for each, or '-1|' on a miss. x and
    y are the centre of the cone's base. An entry of spawn_items() with more than x, y and config is a lying cone: it
    goes up by its base height and turns so that its z axis and its y axis point along the given vectors. The
    extension keeps the pose that the spawn gave, so reset() puts the cone back in it."""
    payload = json.dumps([[round(item[1], 4), round(item[2], 4), item[0], *item[3:]] for item in batch])
    return (
        f"local list = jsonDecode({lua_string(payload)}) local v = be:getPlayerVehicle(0) local out = {{}} "
        f"extensions.load({lua_string(EXTENSION_PATH)}) local e = extensions.{EXTENSION_NAME} "
        "for _, c in ipairs(list) do "
        f"local h = be:getSurfaceHeightBelow(vec3(c[1], c[2], {probe_z!r})) "
        "if not h or h < -1e6 then out[#out + 1] = '-1|' else "
        "local z, q = h + 0.02, quatFromDir(vec3(0, 1, 0), vec3(0, 0, 1)) "
        "if c[4] then z = z + c[4] q = quatFromDir(vec3(c[8], c[9], c[10]), vec3(c[5], c[6], c[7])) end "
        # The game turns a new vehicle by 180 deg about z, and it would set a lying cone upright (cling) and move it
        # clear of the cone next to it (safeSpawn). It puts the ref node, a base corner, at pos.
        f"local o = core_vehicles.spawnNewVehicle({lua_string(model)}, {{pos = vec3(c[1], c[2], z), "
        "rot = quat(0, 0, 1, 0) * q, cling = false, safeSpawn = false, autoEnterVehicle = false, "
        f"config = 'vehicles/' .. {lua_string(model)} .. '/' .. c[3] .. '.pc'}}) "
        "if o then local p = vec3(c[1], c[2], z) + q * o:getInitialNodePosition(o:getRefNodeId()) "
        "o:setPosRot(p.x, p.y, p.z, q.x, q.y, q.z, q.w) e.add(o:getID(), p.x, p.y, p.z, q) end "
        "out[#out + 1] = (o and tostring(o:getID()) or '-1') .. '|' .. string.format('%.3f', h) end end "
        "if v then be:enterVehicle(0, v) end "
        "return table.concat(out, ',')"
    )


def teleport_code(x, y, yaw, probe_z):
    return (
        "local v = be:getPlayerVehicle(0) if not v then return 'no vehicle' end "
        f"local h = be:getSurfaceHeightBelow(vec3({x!r}, {y!r}, {probe_z!r})) "
        "if not h or h < -1e6 then return 'no ground' end "
        f"spawn.safeTeleport(v, vec3({x!r}, {y!r}, h + {REF_HEIGHT_M + DROP_M!r}), "
        f"quatFromDir(vec3({math.cos(yaw)!r}, {math.sin(yaw)!r}, 0), vec3(0, 0, 1)), "
        "nil, nil, nil, false, true, nil, true) "
        "return string.format('ok|%.3f', h)"
    )


def settle_code():
    """Takes the cones' present positions as their rest positions for the drift in stats_code."""
    return (f"extensions.load({lua_string(EXTENSION_PATH)}) "
            f"return tostring(extensions.{EXTENSION_NAME}.settle())")


def stats_code(reset):
    return (f"extensions.load({lua_string(EXTENSION_PATH)}) "
            f"return extensions.{EXTENSION_NAME}.stats({'true' if reset else 'false'})")


def parse_spawned(text):
    """Pairs of (id or None, ground height or None) from spawn_code's answer."""
    out = []
    for item in text.split(","):
        cid, _, h = item.partition("|")
        out.append((int(cid) if cid.strip().lstrip("-").isdigit() and int(cid) >= 0 else None,
                    float(h) if h.strip() else None))
    return out


def place(backend, course, placement, area_z, model="lhr_fsae_cone", cones=True, probe_m=3.0, visual=False,
          teleport=True):
    """Clears the last course, spawns the cones and puts the car at the start. Returns a summary dict. With visual,
    the cones are visual-only static shapes of our own cone (model does not count): the car drives through them,
    and the extension counts the hits from the car's footprint. With teleport false, the car stays where it is, so
    a paused run can get its cones on the way."""
    configs = CONE_MODELS[model]
    probe_z = area_z + probe_m
    backend._ge(clear_code())
    backend._ge(rules_code())
    backend._ge(footprint_code())
    spawned, misses, off_height = 0, [], []
    if cones:
        items = static_items(course, placement) if visual else spawn_items(course, placement, configs)
        for i in range(0, len(items), BATCH):
            batch = items[i:i + BATCH]
            text = backend._ge(static_code(batch, probe_z) if visual else spawn_code(batch, model, probe_z))
            answers = parse_spawned(text)
            if len(answers) != len(batch):
                raise DriveError(f"the game answered {len(answers)} cones for a batch of {len(batch)}: {text[:200]}")
            for item, (cid, h) in zip(batch, answers, strict=True):
                x, y = item[:2] if visual else item[1:3]
                if cid is None:
                    misses.append((round(x, 2), round(y, 2)))
                    continue
                spawned += 1
                if h is not None and abs(h - area_z) > HEIGHT_TOLERANCE_M:
                    off_height.append((round(x, 2), round(y, 2), round(h, 2)))
    x, y, yaw = world_start(course, placement)
    answer = backend._ge(teleport_code(x, y, yaw, probe_z)) if teleport else None
    if teleport and not answer.startswith("ok|"):
        raise DriveError(f"could not put the car at the start ({x:.2f}, {y:.2f}): the game answered {answer!r}")
    gate = world_gate(course, placement)
    backend._ge(gate_code(gate))
    return {"cones": spawned, "missed": misses, "off_height": off_height,
            "start": [round(x, 3), round(y, 3)] if teleport else None,
            "heading_deg": round(math.degrees(yaw) % 360, 2) if teleport else None, "teleport": answer,
            "gate": [round(v, 3) for v in gate[:4]]}
