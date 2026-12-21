import json
import math

import numpy as np

from beamng.paths import BEAMNG

# Every threshold stays NORMAL_MARGIN times above the normal-driving peak of its beam kind in PEAKS_FILE.
PEAKS_FILE = BEAMNG / "generator" / "data" / "orion_crash.json"
NORMAL_MARGIN = 2.0
LINK_STRENGTH = {"front": 32000.0, "rear": 20000.0}
CORNER_GROUP = "lhr_orion_corner_{}"
FRAME_YIELD = 6000.0
SHELL_STRENGTH = 500.0
SHELL_GROUP = "lhr_orion_shell_{}"
# The boxes that carry a visible part's mesh (mesh/meshes.json). See the README for their weight and limits.
PANELS = ("front_wing_left", "front_wing_right", "nose", "rear_wing")
PANEL_GROUP = "lhr_orion_panel_{}"
PANEL_NODE_WEIGHT = 0.01
PANEL_STRENGTH = 400.0
PANEL_YIELD = 160.0
# Walls and cars must tear the panels off, cones must not (see the README). So only the top front corners of the nose
# touch, above the tip of a large cone, and only the outer front corner of each front wing half.
SHELL_COLLIDING = {"nose": ("max_x", "max_z"), "front_wing_left": ("max_x", "max_z", "outer_y"),
                   "front_wing_right": ("max_x", "max_z", "outer_y"), "rear_wing": ("max_z",)}
# Boxes with no collision faces. A cone that tumbled onto a wing half's faces broke it off at 15 m/s.
SHELL_NO_FACES = ("front_wing_left", "front_wing_right")
KINGPIN_BAR_STRENGTH = 2000.0
ARB_BREAK_RAD = 0.5
# The team has no IA test data, so IA_CRUSH is set from the FSAE IA test. See the README.
IA_PREFIX = "ia"
IA_LENGTH = 0.20
IA_SIZE = (0.20, 0.20)
IA_NODE_WEIGHT = 0.08
IA_CRUSH = 45000.0
IA_ANCHORS = 4
IA_OMEGA = 2400.0
IA_ZETA = 0.05
IA_CRUSH_SHARE = 0.7
CRASH_CHASSIS = ("core",)


def normal_peaks():
    return json.loads(PEAKS_FILE.read_text(encoding="utf-8"))


def ia_nodes(nodes, frame_names):
    from beamng.generator.build import _add
    front = sorted(frame_names, key=lambda n: (-nodes[n].pos[0], n))[:4]
    p = np.array([nodes[n].pos for n in front])
    x = float(p[:, 0].max()) + IA_LENGTH
    y0, z0 = float(p[:, 1].mean()), float(p[:, 2].mean())
    names = []
    for i, (dy, dz) in enumerate([(sy, sz) for sy in (1, -1) for sz in (1, -1)]):
        name = f"{IA_PREFIX}{i}"
        _add(nodes, name, [x, y0 + dy * IA_SIZE[0] / 2, z0 + dz * IA_SIZE[1] / 2], IA_NODE_WEIGHT, [])
        names.append(name)
    return names


def is_ia(name):
    return name.startswith(IA_PREFIX) and name[len(IA_PREFIX):].isdigit()


def ia_beams(nodes, beams, carriers):
    from beamng.generator.build import Beam
    face = sorted(n for n in nodes if is_ia(n))
    anchors = sorted(carriers, key=lambda n: (-nodes[n].pos[0], n))[:IA_ANCHORS]
    budget = IA_NODE_WEIGHT * IA_OMEGA ** 2
    k_crush = IA_CRUSH_SHARE * budget / len(anchors)
    k_face = (1 - IA_CRUSH_SHARE) * budget / (len(face) - 1)
    cosines = [abs(nodes[a].pos[0] - nodes[n].pos[0]) / float(np.linalg.norm(nodes[a].pos - nodes[n].pos))
               for n in face for a in anchors]
    yield_force = IA_CRUSH / sum(cosines)
    for i, a in enumerate(face):
        for b in face[i + 1:]:
            damp = 2 * IA_ZETA * math.sqrt(k_face * IA_NODE_WEIGHT / 2)
            beams.append(Beam(a, b, "ia_face", k_face, damp))
        for c in anchors:
            damp = 2 * IA_ZETA * math.sqrt(k_crush * IA_NODE_WEIGHT)
            beams.append(Beam(a, c, "ia_crush", k_crush, damp, crash={"beamDeform": yield_force}))
    return yield_force


def shell_collides(box, corner, lo, hi):
    rules = SHELL_COLLIDING.get(box)
    outer = abs(corner[1]) >= max(abs(lo[1]), abs(hi[1]))
    return bool(rules) and all({"max_x": corner[0] >= hi[0], "max_z": corner[2] >= hi[2], "outer_y": outer}[r]
                               for r in rules)


def box_of(name, shell_prefix):
    return name[len(shell_prefix):].rpartition("_")[0]


def shell_node_weight(box, light):
    return PANEL_NODE_WEIGHT if box in PANELS else light


def _corner_of(name):
    tag = name.rpartition("_")[2]
    return tag if tag in ("fl", "fr", "rl", "rr") else None


def mark(nodes, beams, frame_names, shell_prefix):
    frame = set(frame_names)
    for x in beams:
        ca, cb = _corner_of(x.a), _corner_of(x.b)
        corner = ca if ca and ca == cb else None
        if x.kind in ("tube", "joint") or (x.kind == "mount" and (x.a in frame or x.b in frame)):
            x.crash["beamDeform"] = FRAME_YIELD
        elif x.kind == "link" and corner:
            x.crash.update(beamStrength=LINK_STRENGTH["front" if corner[0] == "f" else "rear"],
                           breakGroup=CORNER_GROUP.format(corner))
        elif x.kind in ("spring", "damper", "bumpstop", "hydro", "steerstop") and corner:
            x.crash["breakGroup"] = CORNER_GROUP.format(corner)
        elif x.kind == "shell" and x.a.startswith(shell_prefix) != x.b.startswith(shell_prefix):
            box = box_of(x.a if x.a.startswith(shell_prefix) else x.b, shell_prefix)
            x.crash.update(beamStrength=PANEL_STRENGTH if box in PANELS else SHELL_STRENGTH,
                           breakGroup=SHELL_GROUP.format(box))
        elif x.kind == "shell" and box_of(x.a, shell_prefix) in PANELS:
            x.crash["beamDeform"] = PANEL_YIELD


def torsion_options(kind, spring, corner=None):
    if kind == "arb":
        return {"strength": spring * ARB_BREAK_RAD}
    return {"strength": KINGPIN_BAR_STRENGTH, "breakGroup": CORNER_GROUP.format(corner)}


def bar_groups(derived):
    out = {f"arb_{axle}": [CORNER_GROUP.format(f"{axle[0]}{side}") for side in "lr"] for axle in ("front", "rear")}
    out.update({f"kingpin_{d['ids'][3]}": [CORNER_GROUP.format(d["corner"])] for d in derived["kingpin_dampers"]})
    return out
