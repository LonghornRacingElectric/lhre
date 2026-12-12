"""The rate split of a rear upright's beams that makes its toe stiffer within the stability budget.

Every rear upright node uses 90% to 100% of its budget, so no beam there can get stiffer alone. This moves rate
between the corner's own upright and link beams, the links to the chassis included. Each end node may use its whole
budget: the inner pickups and the rear back node have headroom, so their links can get stiffer. An adjoint gives the
effect of each beam's rate on each response in one solve per response. The
objective is the sum of squares of the rear toe under a side force at the contact patch and at the wheel centre, under
a drive force and under a pure aligning moment, and of the wheel centre's fore-aft and side compliance, each over its
start value. The last two keep the wheel from moving more while its toe gets stiffer. The wishbone pivot links keep
their rates, so the ball joints stay as stiff fore and aft.

Run `python -m beamng.generator.toe_alloc` to print the table for build.REAR_UPRIGHT_RATE_SCALE. Run it again when
the rear corner's geometry, masses or budget change. See the README, "Rear toe compliance".
"""
import math

import numpy as np

from beamng.generator import statics

UPRIGHT_NODES = ("uo", "lo", "to", "ub", "ax1", "ax2")
# The wishbone pivot links hold each ball joint fore and aft (see build.PIVOT_SPAN). They keep their rates.
PIVOT_NODES = ("uav", "ufv", "lav", "lfv")
FREE_KINDS = ("upright", "link")
# The tire radius on which a side force at the contact patch acts.
PATCH_RADIUS = 0.2
FLOOR = 0.3
TEST_FORCE = 1000.0
# The share of each node's budget that the free beams may fill, with the rest of its load. The frequency cap of the
# build trims the result afterwards.
HEADROOM = 0.999


def side_loads(nodes, corner, patch=True, force=TEST_FORCE):
    """A side force on the axle nodes. At the contact patch it adds its overturning moment as a vertical couple."""
    a1, a2 = nodes[f"ax1_{corner}"].pos, nodes[f"ax2_{corner}"].pos
    up = np.zeros(3)
    if patch:
        up[2] = -force * PATCH_RADIUS / (a1[1] - a2[1])
    return {f"ax1_{corner}": np.array([0.0, force / 2, 0.0]) + up, f"ax2_{corner}": np.array([0.0, force / 2, 0.0]) - up}


def drive_loads(nodes, corner, force=TEST_FORCE):
    return {f"ax1_{corner}": np.array([force / 2, 0.0, 0.0]), f"ax2_{corner}": np.array([force / 2, 0.0, 0.0])}


def moment_loads(nodes, corner, moment=TEST_FORCE * PATCH_RADIUS):
    """A pure aligning moment about the vertical, as statics.steer_compliance applies it."""
    a = nodes[f"ax1_{corner}"].pos - nodes[f"ax2_{corner}"].pos
    span = np.linalg.norm(a[:2])
    side = np.array([-a[1], a[0], 0.0]) / span * moment / span
    return {f"ax1_{corner}": side, f"ax2_{corner}": -side}


def _toe_functional(nodes, corner):
    a = nodes[f"ax1_{corner}"].pos - nodes[f"ax2_{corner}"].pos
    g = np.array([-a[1], a[0], 0.0]) / (a[0] ** 2 + a[1] ** 2)
    return {f"ax1_{corner}": g, f"ax2_{corner}": -g}


def _centre_functional(corner, axis):
    e = np.zeros(3)
    e[axis] = 0.5
    return {f"ax1_{corner}": e, f"ax2_{corner}": e}


def responses(nodes, corner):
    """(name, loads, functional): toe in rad and wheel centre motion in m, for a 1 kN load or a 200 N m moment."""
    toe, x, y = _toe_functional(nodes, corner), _centre_functional(corner, 0), _centre_functional(corner, 1)
    return [("toe, side force at the contact patch", side_loads(nodes, corner), toe),
            ("toe, side force at the wheel centre", side_loads(nodes, corner, patch=False), toe),
            ("toe, drive force", drive_loads(nodes, corner), toe),
            ("toe, aligning moment", moment_loads(nodes, corner), toe),
            ("fore-aft, drive force", drive_loads(nodes, corner), x),
            ("side, side force at the wheel centre", side_loads(nodes, corner, patch=False), y)]


def free_beams(beams, corner):
    names = {f"{k}_{corner}" for k in UPRIGHT_NODES}
    pivots = {f"{k}_{corner}" for k in PIVOT_NODES}
    return [x for x in beams if x.kind in FREE_KINDS and (x.a in names or x.b in names)
            and x.a not in pivots and x.b not in pivots]


def _elongation(nodes, beams, u):
    out = np.zeros(len(beams))
    for j, x in enumerate(beams):
        d = nodes[x.b].pos - nodes[x.a].pos
        out[j] = float(np.dot(u[x.b] - u[x.a], d / np.linalg.norm(d)))
    return out


def evaluate(nodes, beams, held, corner):
    """Each response's value, and its derivative by each free beam's rate."""
    free = free_beams(beams, corner)
    out = []
    for name, loads, g in responses(nodes, corner):
        u = statics.solve(nodes, beams, loads, held)
        adjoint = statics.solve(nodes, beams, g, held)
        value = sum(float(np.dot(g[n], u[n])) for n in g)
        out.append((name, value, -_elongation(nodes, free, u) * _elongation(nodes, free, adjoint)))
    return out


def budget_caps(nodes, beams, corner, load, omega):
    """Each free end node's largest rate sum on the free beams: its budget less the load of its other beams.

    load is each node's spring load, as build.node_spring_load gives it. A node never gets less than it has.
    """
    free = free_beams(beams, corner)
    caps = {}
    for n in sorted({n for x in free for n in (x.a, x.b)}):
        own = sum(x.spring for x in free if n in (x.a, x.b))
        caps[n] = max(own, HEADROOM * nodes[n].mass * omega ** 2 - (load[n] - own))
    return caps


def reallocate(nodes, beams, held, corner, iterations=60, step=0.1, caps=None):
    """Moves rate between the corner's free beams in place. Returns the response values before and after.

    caps gives each end node's largest rate sum on the free beams. Without it a node keeps the sum it has.
    """
    free = free_beams(beams, corner)
    start = np.array([x.spring for x in free])
    ends = sorted({n for x in free for n in (x.a, x.b)})
    cap = caps or {n: sum(x.spring for x in free if n in (x.a, x.b)) for n in ends}
    before = evaluate(nodes, beams, held, corner)
    ref = {name: abs(v) for name, v, _ in before}
    k = start.copy()
    for _ in range(iterations):
        grad = sum(v / ref[name] ** 2 * dv for name, v, dv in evaluate(nodes, beams, held, corner))
        benefit = np.maximum(-grad, 0.0) + 1e-9 * np.max(np.abs(grad))
        k = np.maximum(k * (benefit / np.median(benefit)) ** step, FLOOR * start)
        for _ in range(300):
            # The check comes after the floor, because the floor can lift a node's sum back over its cap.
            fit = {n: cap[n] / sum(k[j] for j, x in enumerate(free) if n in (x.a, x.b)) for n in ends}
            if all(v >= 1 - 1e-6 for v in fit.values()):
                break
            for j, x in enumerate(free):
                k[j] *= min(fit[x.a], fit[x.b])
            k = np.maximum(k, FLOOR * start)
        for j, x in enumerate(free):
            x.spring = float(k[j])
    return before, evaluate(nodes, beams, held, corner)


def scale_table(beams, start, corner):
    """{(node kind, node kind): factor} for the free beams whose rate changed by more than 1%."""
    table = {}
    for x, k0 in zip(free_beams(beams, corner), start, strict=True):
        f = x.spring / k0
        if abs(f - 1.0) > 0.01:
            table[tuple(sorted((x.a.rsplit("_", 1)[0], x.b.rsplit("_", 1)[0])))] = round(f, 2)
    return dict(sorted(table.items()))


def main():
    from beamng.generator import build as b
    keep = b.REAR_UPRIGHT_RATE_SCALE
    b.REAR_UPRIGHT_RATE_SCALE = {}
    try:
        m = b.build(with_meshes=False)
    finally:
        b.REAR_UPRIGHT_RATE_SCALE = keep
    held = set(m.derived["chassis_nodes"])
    start = [x.spring for x in free_beams(m.beams, "rl")]
    load = b.node_spring_load(m.nodes, [x for x in m.beams if x.kind != "steerstop"])
    caps = budget_caps(m.nodes, m.beams, "rl", load, b.OMEGA_MAX)
    before, after = reallocate(m.nodes, m.beams, held, "rl", caps=caps)
    for (name, v0, _), (_, v1, _) in zip(before, after, strict=True):
        if "moment" in name:
            unit, scale = "mdeg/(N m)", math.degrees(1.0) * 1000 / (TEST_FORCE * PATCH_RADIUS)
        elif name.startswith("toe"):
            unit, scale = "deg/kN", math.degrees(1.0)
        else:
            unit, scale = "mm/kN", 1000.0
        print(f"{name}: {v0 * scale:+.3f} -> {v1 * scale:+.3f} {unit}")
    print("REAR_UPRIGHT_RATE_SCALE = {")
    for pair, f in scale_table(m.beams, start, "rl").items():
        print(f"    {pair!r}: {f},")
    print("}")


if __name__ == "__main__":
    main()
