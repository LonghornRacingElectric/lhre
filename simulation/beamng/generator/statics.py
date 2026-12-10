import numpy as np

# Beam kinds that carry load in the linear statics. Dampers, bump stops and torsion bars do not.
LOAD_PATH = ("tube", "joint", "tab", "section", "mount", "core", "link", "upright", "hydro", "spring", "shell")
CHASSIS_PATH = ("tube", "joint", "tab", "section", "mount", "core", "shell")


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


def solve(nodes, beams, loads, fixed, kinds=LOAD_PATH, names=None):
    """Displacements under nodal loads, with the fixed nodes held. A mechanism raises LinAlgError."""
    names = names or sorted(n for n in nodes if n != "cam")
    k_global, index = _assemble(nodes, beams, names, kinds)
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
    u = solve(nodes, model.beams, loads, held)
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
