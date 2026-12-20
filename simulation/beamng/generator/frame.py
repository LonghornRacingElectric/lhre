import itertools
import json
import math

import numpy as np

from beamng.paths import BEAMNG

FRAME_FILE = BEAMNG / "generator" / "data" / "orion_frame.json"
STEEL_E = 200e9


def load(path=FRAME_FILE):
    return json.loads(path.read_text(encoding="utf-8"))


def tube_area(tube):
    od, wall = tube["size_m"], tube["wall_m"]
    if tube["profile"] == "square":
        return od * od - (od - 2 * wall) ** 2
    return math.pi * (od - wall) * wall


def merge(frame, merge_m):
    """Joins nodes closer than merge_m into one node at their mean position.

    The bend pieces of a hoop are 30 mm to 45 mm long. As nodes they only add series compliance and use the
    mass budget. Each merged node takes the name of its member nearest the mean.
    Returns the node positions, the tubes as (a, b, axial area, length) and the member names of each node.
    """
    pos = {k: np.asarray(v, float) for k, v in frame["nodes"].items()}
    names = sorted(pos)
    parent = {n: n for n in names}

    def find(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n
    for a, b in itertools.combinations(names, 2):
        if np.linalg.norm(pos[a] - pos[b]) < merge_m:
            parent[find(a)] = find(b)
    groups = {}
    for n in names:
        groups.setdefault(find(n), []).append(n)
    rep, out, members = {}, {}, {}
    for group in groups.values():
        mean = np.mean([pos[m] for m in group], axis=0)
        name = min(group, key=lambda m: (float(np.linalg.norm(pos[m] - mean)), m))
        out[name] = mean
        members[name] = sorted(group)
        for m in group:
            rep[m] = name
    tubes = {}
    for t in frame["tubes"]:
        a, b = sorted((rep[t["nodes"][0]], rep[t["nodes"][1]]))
        if a == b:
            continue
        tubes[(a, b)] = max(tubes.get((a, b), 0.0), tube_area(t))
    tube_list = [(a, b, area, float(np.linalg.norm(out[a] - out[b]))) for (a, b), area in sorted(tubes.items())]
    return out, tube_list, members


def joint_pairs(pos, tubes, max_angle_deg):
    """Beams between the far ends of two tubes that meet at a joint.

    Beams in BeamNG carry axial load only, so a frame of tubes alone folds at its welded joints. One beam
    across each joint angle stands in for the bending stiffness of the joint. Tubes that run on almost
    straight through a joint need no such beam.
    """
    adj = {n: set() for n in pos}
    for a, b, _, _ in tubes:
        adj[a].add(b)
        adj[b].add(a)
    have = {(a, b) for a, b, _, _ in tubes}
    out = set()
    for n in sorted(adj):
        for a, b in itertools.combinations(sorted(adj[n]), 2):
            u, v = pos[a] - pos[n], pos[b] - pos[n]
            cos = float(u @ v / (np.linalg.norm(u) * np.linalg.norm(v)))
            if math.degrees(math.acos(max(-1.0, min(1.0, cos)))) < max_angle_deg and (a, b) not in have:
                out.add((a, b))
    return sorted(out)


def stiffness(pos, pairs, names=None):
    names = names or sorted(pos)
    index = {n: i for i, n in enumerate(names)}
    k = np.zeros((3 * len(names), 3 * len(names)))
    for a, b in pairs:
        u = pos[b] - pos[a]
        u = u / np.linalg.norm(u)
        kk = np.outer(u, u)
        i, j = 3 * index[a], 3 * index[b]
        k[i:i + 3, i:i + 3] += kk
        k[j:j + 3, j:j + 3] += kk
        k[i:i + 3, j:j + 3] -= kk
        k[j:j + 3, i:i + 3] -= kk
    return k, names


def _rigid_modes(pos, names):
    rows = []
    for axis in range(3):
        t = np.zeros(3 * len(names))
        t[axis::3] = 1.0
        rows.append(t)
        r = np.zeros(3 * len(names))
        e = np.zeros(3)
        e[axis] = 1.0
        for i, n in enumerate(names):
            r[3 * i:3 * i + 3] = np.cross(e, pos[n])
        rows.append(r)
    return np.linalg.qr(np.array(rows).T)[0]


def brace_mechanisms(pos, pairs, tol=1e-9):
    """Adds beams until the frame has no mechanism. Returns the added pairs.

    A node whose tubes all lie in one plane, such as the top of the main hoop, can swing out of that plane.
    Each pass finds the node that moves most in a mechanism and ties it to the nearest node that resists
    that motion.
    """
    pairs = list(pairs)
    added = []
    names = sorted(pos)
    rigid = _rigid_modes(pos, names)
    while True:
        k, _ = stiffness(pos, pairs, names)
        w, v = np.linalg.eigh(k)
        modes = [v[:, i] - rigid @ (rigid.T @ v[:, i]) for i in range(len(w)) if w[i] < tol * w[-1]]
        modes = [m for m in modes if np.linalg.norm(m) > 1e-6]
        if not modes:
            return added
        mode = modes[0]
        amp = {n: mode[3 * i:3 * i + 3] for i, n in enumerate(names)}
        node = max(names, key=lambda n: (float(np.linalg.norm(amp[n])), n))
        have = {tuple(sorted(p)) for p in pairs}

        def resists(other, node=node, amp=amp):
            d = pos[other] - pos[node]
            rel = amp[node] - amp[other]
            return abs(float(d @ rel)) / (np.linalg.norm(d) * np.linalg.norm(rel) + 1e-12)
        candidates = [n for n in names if n != node and tuple(sorted((n, node))) not in have]
        best = min(candidates, key=lambda n: (resists(n) < 0.5, float(np.linalg.norm(pos[n] - pos[node])), n))
        pair = tuple(sorted((node, best)))
        pairs.append(pair)
        added.append(pair)
