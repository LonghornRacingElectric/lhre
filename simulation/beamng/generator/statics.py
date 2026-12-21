import math

import numpy as np

# Beam kinds that carry load in the linear statics. Dampers and bump stops do not. A torsion bar with a spring
# enters through the bars argument of solve.
LOAD_PATH = ("tube", "joint", "tab", "section", "mount", "core", "link", "upright", "hydro", "spring", "shell", "ia_face",
             "ia_crush")
CHASSIS_PATH = ("tube", "joint", "tab", "section", "mount", "core", "shell", "ia_face", "ia_crush")


def _assemble(nodes, beams, names, kinds):
    index = {n: i for i, n in enumerate(names)}
    k_global = np.zeros((3 * len(names), 3 * len(names)))
    for beam in beams:
        if beam.kind not in kinds or beam.spring <= 0 or beam.a not in index or beam.b not in index:
            continue
        d = nodes[beam.b].pos - nodes[beam.a].pos
        u = d / np.linalg.norm(d)
        k = beam.spring * np.outer(u, u)
        i, j = 3 * index[beam.a], 3 * index[beam.b]
        k_global[i:i + 3, i:i + 3] += k
        k_global[j:j + 3, j:j + 3] += k
        k_global[i:i + 3, j:j + 3] -= k
        k_global[j:j + 3, i:i + 3] -= k
    return k_global, index


def dihedral(p1, p2, p3, p4):
    """The angle in rad between the planes (p1, p2, p3) and (p2, p3, p4) about the axis p2-p3, as a torsion bar
    measures it."""
    b1, b2, b3 = p2 - p1, p3 - p2, p4 - p3
    n1, n2 = np.cross(b1, b2), np.cross(b2, b3)
    m1 = np.cross(n1, b2 / np.linalg.norm(b2))
    return math.atan2(float(m1 @ n2), float(n1 @ n2))


def torsion_gradient(nodes, ids, h=1e-7):
    """The gradient of a torsion bar's angle by the positions of its four nodes, in rad/m, as a 4 x 3 array."""
    pos = [np.asarray(nodes[n].pos, float) for n in ids]
    g = np.zeros((4, 3))
    for i in range(4):
        for k in range(3):
            plus, minus = [p.copy() for p in pos], [p.copy() for p in pos]
            plus[i][k] += h
            minus[i][k] -= h
            g[i, k] = (dihedral(*plus) - dihedral(*minus)) / (2 * h)
    return g


def add_torsion(k_global, index, nodes, bars):
    """Adds the linear stiffness of each (ids, spring) torsion bar whose four nodes are in the index."""
    for ids, spring in bars:
        if spring <= 0 or any(n not in index for n in ids):
            continue
        g = torsion_gradient(nodes, ids).reshape(-1)
        idx = [3 * index[n] + c for n in ids for c in range(3)]
        k_global[np.ix_(idx, idx)] += spring * np.outer(g, g)


def torsion_bars(model):
    """The kingpin bars with a spring, as (ids, spring) pairs for solve."""
    return [(d["ids"], d["spring"]) for d in model.derived["kingpin_dampers"] if d.get("spring", 0) > 0]


def solve(nodes, beams, loads, fixed, kinds=LOAD_PATH, names=None, bars=()):
    """Displacements under nodal loads, with the fixed nodes held. A mechanism raises LinAlgError."""
    names = names or sorted(n for n in nodes if n != "cam")
    k_global, index = _assemble(nodes, beams, names, kinds)
    add_torsion(k_global, index, nodes, bars)
    force = np.zeros(3 * len(names))
    for name, f in loads.items():
        force[3 * index[name]:3 * index[name] + 3] += f
    free = [i for i in range(3 * len(names)) if names[i // 3] not in fixed]
    u = np.zeros(3 * len(names))
    u[free] = np.linalg.solve(k_global[np.ix_(free, free)], force[free])
    return {n: u[3 * i:3 * i + 3] for n, i in index.items()}


def torsional_stiffness(model, couple=1000.0):
    """Chassis torsion between the front and rear pickups, in N m/rad. The suspension is not in the path."""
    nodes = model.nodes
    chassis = sorted(n for n, node in nodes.items() if node.role == "chassis" and n != "cam")
    fixed = {f"{p}_{c}" for c in ("rl", "rr") for p in ("lfi", "lai", "ufi", "uai")}
    half_track = abs(nodes["lfi_fl"].pos[1])
    force = couple / (2 * half_track) / 2
    loads = {f"{p}_{c}": np.array([0.0, 0.0, s * force]) for c, s in (("fl", 1.0), ("fr", -1.0)) for p in ("lfi", "lai")}
    u = solve(nodes, model.beams, loads, fixed, kinds=CHASSIS_PATH, names=chassis)
    zl = np.mean([u[f"{p}_fl"][2] for p in ("lfi", "lai")])
    zr = np.mean([u[f"{p}_fr"][2] for p in ("lfi", "lai")])
    return couple / ((zl - zr) / (2 * half_track))


def _axle_yaw(nodes, u, corner):
    a = nodes[f"ax1_{corner}"].pos - nodes[f"ax2_{corner}"].pos
    da = u[f"ax1_{corner}"] - u[f"ax2_{corner}"]
    return (a[0] * da[1] - a[1] * da[0]) / (a[0] ** 2 + a[1] ** 2)


def steer_compliance(model, corner="fl", moment=10.0):
    """Wheel yaw per N m of aligning moment at the wheel, in rad/(N m), with the chassis nodes held."""
    nodes = model.nodes
    held = set(model.derived["chassis_nodes"])
    a = nodes[f"ax1_{corner}"].pos - nodes[f"ax2_{corner}"].pos
    span = np.linalg.norm(a[:2])
    side = np.array([-a[1], a[0], 0.0]) / span
    f = moment / span
    loads = {f"ax1_{corner}": f * side, f"ax2_{corner}": -f * side}
    u = solve(nodes, model.beams, loads, held, bars=torsion_bars(model))
    return _axle_yaw(nodes, u, corner) / moment


def steer_per_tie_rod_length(model, corner="fl", stretch=1e-4):
    """Wheel yaw per metre of tie-rod length change with no other load, in rad/m."""
    nodes = model.nodes
    held = set(model.derived["chassis_nodes"])
    tie = next(b for b in model.beams if {b.a, b.b} == {f"tri_{corner}", f"to_{corner}"})
    d = nodes[tie.b].pos - nodes[tie.a].pos
    pull = tie.spring * stretch * d / np.linalg.norm(d)
    u = solve(nodes, model.beams, {tie.b: pull, tie.a: -pull}, held)
    return _axle_yaw(nodes, u, corner) / stretch
