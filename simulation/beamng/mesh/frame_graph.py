import argparse
import datetime
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from beamng.mesh.blend import svn
from beamng.paths import BEAMNG, REPO

FRAME_PART = "26-BDY-2100-01-R01 (Frame)"
OUT = BEAMNG / "generator" / "data" / "orion_frame.json"
VEHICLE_YML = REPO / "vehicle" / "vehicle.yml"
DENSITY = 7850.0
ROUND_R = (0.0094, 0.0128)
CORNER_R = (0.0015, 0.0035)
FIT_RES = 2e-4
MERGE_GAP = 0.06
MIN_TUBE = 0.04
JOINT_LINE = 0.02
JOINT_MARGIN = 0.06
NODE_MERGE = 0.010
MIRROR = 0.004
PICKUP_TOL = 0.015
ARC_STEP = np.radians(45.0)
PICKUPS = [
    ("upper_fore_i_m", "suspension"), ("upper_aft_i_m", "suspension"), ("lower_fore_i_m", "suspension"),
    ("lower_aft_i_m", "suspension"), ("rack_pickup_m", "steering"), ("mount_m", "actuation.shock"),
    ("pivot_m", "actuation.bellcrank"), ("bar_end_m", "actuation.stabar"),
]
# Parts that touch the frame, and how close a vertex must come to count as contact (m).
ASSEMBLIES = {
    "front_wing": (r"\(Front Wing Assembly\)", 0.003),
    "rear_wing": (r"\(Rear Wing Assembly With Airfoils\)", 0.003),
    "side_wing": (r"\(Side Wing Assem\)", 0.003),
    "accumulator": (r"\(Chasses Side Mounts\)", 0.006),
    "differential": (r"26-PTN-3200 \(Differential Assembly\)", 0.003),
    "motor": (r"\((Lower|Upper) Motor Mount Tab\)", 0.04),
    "headrest": (r"26-BDY-1600-R2 \(Headrest Assembly\)", 0.003),
}
HOOPS = {"main_hoop_top": (-1.2, -0.8), "front_hoop_top": (-0.3, 0.3)}


def canon(a):
    k = int(np.argmax(np.abs(a)))
    return a if a[k] > 0 else -a


def load_part(doc, buf, name):
    nodes = [n for n in svn.mesh_nodes(doc) if n["name"].split("/")[-1].startswith(name)]
    if not nodes:
        raise SystemExit(f"no GLB node named {name}")
    pos, nrm, tri = [], [], []
    for node in nodes:
        world = node["world"]
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            a = prim["attributes"]
            tri.append(svn.accessor(doc, buf, prim["indices"]).reshape(-1, 3) + sum(len(p) for p in pos))
            pos.append(svn.accessor(doc, buf, a["POSITION"]) @ world[:3, :3].T + world[:3, 3])
            n = svn.accessor(doc, buf, a["NORMAL"]) @ np.linalg.inv(world[:3, :3])
            nrm.append(n / np.linalg.norm(n, axis=1, keepdims=True))
    return np.vstack(pos), np.vstack(nrm), np.vstack(tri)


def face_patches(tri, n_vertices):
    # The exporter keeps each CAD face's vertices apart, so vertex-connected triangles form one face.
    from scipy import sparse
    from scipy.sparse.csgraph import connected_components
    rows = np.concatenate([tri[:, 0], tri[:, 1]])
    cols = np.concatenate([tri[:, 1], tri[:, 2]])
    graph = sparse.coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(n_vertices, n_vertices))
    return connected_components(graph, directed=False)[1][tri[:, 0]]


def fit_cylinder(points, normals):
    # Normals of a cylinder are normal to its axis, and p = c + R n in the plane normal to the axis.
    w, e = np.linalg.eigh(normals.T @ normals / len(normals))
    if w[1] < 1e-4:
        return None
    a = e[:, 0]
    if np.abs(normals @ a).max() > 0.03:
        return None
    u1 = np.cross(a, [0.0, 0.0, 1.0]) if abs(a[2]) < 0.9 else np.cross(a, [1.0, 0.0, 0.0])
    u1 /= np.linalg.norm(u1)
    u2 = np.cross(a, u1)
    p2 = np.column_stack([points @ u1, points @ u2])
    n2 = np.column_stack([normals @ u1, normals @ u2])
    m = np.zeros((2 * len(points), 3))
    m[0::2, 0] = 1.0
    m[1::2, 1] = 1.0
    m[0::2, 2] = n2[:, 0]
    m[1::2, 2] = n2[:, 1]
    (c1, c2, radius), *_ = np.linalg.lstsq(m, p2.ravel(), rcond=None)
    res = np.abs(np.linalg.norm(p2 - [c1, c2], axis=1) - abs(radius)).max()
    axis = canon(a)
    t = points @ axis
    return {"axis": axis, "point": c1 * u1 + c2 * u2, "radius": float(radius), "res": float(res),
            "t0": float(t.min()), "t1": float(t.max())}


def cylinders(pos, nrm, tri):
    labels = face_patches(tri, len(pos))
    order = np.argsort(labels, kind="stable")
    bounds = np.searchsorted(labels[order], np.arange(labels.max() + 2))
    out = []
    for k in range(labels.max() + 1):
        vid = np.unique(tri[order[bounds[k]:bounds[k + 1]]])
        fit = fit_cylinder(pos[vid], nrm[vid])
        if fit is not None and fit["res"] < FIT_RES:
            out.append(fit)
    return out


def line_groups(cyls, lo, hi, gap=MERGE_GAP):
    # Patches on one axis line with one radius are one tube, even where a joint splits its surface.
    groups = []
    for c in (c for c in cyls if lo < c["radius"] < hi):
        for g in groups:
            if abs(g["axis"] @ c["axis"]) > np.cos(np.radians(0.5)) and \
                    np.linalg.norm(g["point"] - c["point"]) < 5e-4 and abs(g["radius"] - c["radius"]) < 3e-4:
                g["spans"].append((c["t0"], c["t1"]))
                break
        else:
            groups.append({"axis": c["axis"], "point": c["point"], "radius": c["radius"], "spans": [(c["t0"], c["t1"])]})
    segs = []
    for g in groups:
        spans = sorted(g["spans"])
        cur = list(spans[0])
        for s, e in spans[1:]:
            if s <= cur[1] + gap:
                cur[1] = max(cur[1], e)
            else:
                segs.append({**g, "t0": cur[0], "t1": cur[1]})
                cur = [s, e]
        segs.append({**g, "t0": cur[0], "t1": cur[1]})
    for s in segs:
        s.pop("spans")
    return segs


def coaxial(a, b, tol=5e-4):
    if abs(a["axis"] @ b["axis"]) < np.cos(np.radians(0.5)):
        return False
    d = b["point"] - a["point"]
    return np.linalg.norm(d - (d @ a["axis"]) * a["axis"]) < tol and min(a["t1"], b["t1"]) > max(a["t0"], b["t0"])


def round_tubes(cyls):
    outer = line_groups(cyls, *ROUND_R)
    inner = line_groups(cyls, -ROUND_R[1], -0.007)
    tubes = []
    for s in outer:
        if s["t1"] - s["t0"] < MIN_TUBE:
            continue
        # A concave face with the tube's own radius is the cope of a tube welded on, not a bore.
        bores = [-i["radius"] for i in inner if coaxial(s, i) and -i["radius"] < s["radius"] - 3e-4]
        od = 2 * s["radius"]
        tubes.append({"axis": s["axis"], "point": s["point"], "t0": s["t0"], "t1": s["t1"], "profile": "round",
                      "size_m": od, "wall_m": (od - 2 * float(np.median(bores))) / 2 if bores else None})
    return tubes


def square_tubes(cyls):
    corners = [c for c in line_groups(cyls, *CORNER_R) if c["t1"] - c["t0"] > 0.03]
    inner = line_groups(cyls, -CORNER_R[1], -0.0004)
    parent = list(range(len(corners)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(corners):
        for j in range(i + 1, len(corners)):
            b = corners[j]
            if abs(a["axis"] @ b["axis"]) < np.cos(np.radians(1.0)):
                continue
            d = b["point"] - a["point"]
            perp = np.linalg.norm(d - (d @ a["axis"]) * a["axis"])
            if 0.008 < perp < 0.06 and min(a["t1"], b["t1"]) - max(a["t0"], b["t0"]) > 0.02:
                parent[find(i)] = find(j)
    clusters = defaultdict(list)
    for i, c in enumerate(corners):
        clusters[find(i)].append(c)
    tubes = []
    for members in clusters.values():
        if len(members) != 4:
            continue
        axis = members[0]["axis"]
        pts = np.array([m["point"] - (m["point"] @ axis) * axis for m in members])
        centre = pts.mean(axis=0)
        rc = float(np.mean([m["radius"] for m in members]))
        side = float(min(np.linalg.norm(pts[i] - pts[j]) for i in range(4) for j in range(i + 1, 4))) + 2 * rc
        walls = [rc + i["radius"] for m in members for i in inner if coaxial(m, i, tol=3e-4)]
        t0 = float(np.median([m["t0"] for m in members]))
        t1 = float(np.median([m["t1"] for m in members]))
        tubes.append({"axis": axis, "point": centre, "t0": t0, "t1": t1, "profile": "square", "size_m": side,
                      "wall_m": float(np.median(walls)) if walls else None, "corner_m": rc})
    return merge_collinear(tubes)


def merge_collinear(tubes):
    out = []
    for t in sorted(tubes, key=lambda t: t["t0"]):
        for o in out:
            if abs(o["axis"] @ t["axis"]) > np.cos(np.radians(0.5)) and o["profile"] == t["profile"]:
                d = t["point"] - o["point"]
                if np.linalg.norm(d - (d @ o["axis"]) * o["axis"]) < 1e-3 and t["t0"] - o["t1"] < MERGE_GAP:
                    o["t1"] = max(o["t1"], t["t1"])
                    break
        else:
            out.append(dict(t))
    return out


def end(t, k):
    return t["point"] + (t["t0"] if k == 0 else t["t1"]) * t["axis"]


def closest(a, b):
    # Parameters along each axis of the closest points of two lines, and their distance.
    w = a["point"] - b["point"]
    aa, bb, ab = a["axis"] @ a["axis"], b["axis"] @ b["axis"], a["axis"] @ b["axis"]
    den = aa * bb - ab * ab
    if den < 1e-9:
        return None
    sa = (ab * (b["axis"] @ w) - bb * (a["axis"] @ w)) / den
    sb = (aa * (b["axis"] @ w) - ab * (a["axis"] @ w)) / den
    pa, pb = a["point"] + sa * a["axis"], b["point"] + sb * b["axis"]
    return sa, sb, float(np.linalg.norm(pa - pb)), (pa + pb) / 2


def bends(tubes):
    # Two straight pieces of one bent tube: their axes cross beyond both ends, at equal distances.
    found = []
    for i, a in enumerate(tubes):
        for j in range(i + 1, len(tubes)):
            b = tubes[j]
            if a["profile"] != b["profile"] or abs(a["size_m"] - b["size_m"]) > 5e-4:
                continue
            c = closest(a, b)
            if c is None or c[2] > 1.5e-3:
                continue
            sa, sb, _, v = c
            da = sa - a["t1"] if sa > a["t1"] else a["t0"] - sa
            db = sb - b["t1"] if sb > b["t1"] else b["t0"] - sb
            if da < 0.003 or db < 0.003 or abs(da - db) > 0.005 or da > 0.3:
                continue
            ka = 1 if sa > a["t1"] else 0
            kb = 1 if sb > b["t1"] else 0
            ua = a["axis"] * (1 if ka else -1)
            ub = b["axis"] * (1 if kb else -1)
            theta = np.pi - np.arccos(np.clip(ua @ ub, -1, 1))
            radius = (da + db) / 2 / np.tan(theta / 2)
            # Tubes coped onto a third tube also have axes that meet beyond their ends. A bend die is wider.
            if radius < 2 * a["size_m"]:
                continue
            found.append({"tubes": (i, j), "ends": (ka, kb), "vertex": v, "angle": float(theta), "radius": float(radius)})
    return found


def arc_points(p0, p1, vertex, radius, angle):
    bis = (p0 + p1) / 2 - vertex
    centre = vertex + bis / np.linalg.norm(bis) * radius / np.cos(angle / 2)
    r0, r1 = p0 - centre, p1 - centre
    n = max(1, int(np.ceil(angle / ARC_STEP)))
    pts = []
    for k in range(1, n):
        f = k / n
        r = np.sin((1 - f) * angle) / np.sin(angle) * r0 + np.sin(f * angle) / np.sin(angle) * r1
        pts.append(centre + r / np.linalg.norm(r) * radius)
    return pts


def joints(tubes, bend_pairs):
    paired = {frozenset(b["tubes"]) for b in bend_pairs}
    out = []
    for i, a in enumerate(tubes):
        for j in range(i + 1, len(tubes)):
            b = tubes[j]
            if frozenset((i, j)) in paired:
                continue
            c = closest(a, b)
            if c is None:
                continue
            sa, sb, dist, p = c
            if dist < JOINT_LINE and a["t0"] - JOINT_MARGIN < sa < a["t1"] + JOINT_MARGIN and \
                    b["t0"] - JOINT_MARGIN < sb < b["t1"] + JOINT_MARGIN:
                out.append((p, i, j))
    return out


def cluster(points, tol):
    # Single linkage: points closer than tol to any member join one node.
    points = np.asarray(points, dtype=float)
    parent = list(range(len(points)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    d = np.linalg.norm(points[:, None] - points[None], axis=2)
    for i, j in zip(*np.nonzero(np.triu(d < tol, 1)), strict=True):
        parent[find(i)] = find(j)
    roots = sorted({find(i) for i in range(len(points))})
    labels = np.array([roots.index(find(i)) for i in range(len(points))])
    return labels, np.array([points[labels == k].mean(axis=0) for k in range(len(roots))])


def mirror_cluster(points, tol):
    # Cluster both sides together, so that a joint and its mirror image merge the same way.
    points = np.asarray(points, dtype=float)
    labels, centres = cluster(points * [1, 0, 1] + np.abs(points * [0, 1, 0]), tol)
    out, nodes = np.zeros(len(points), dtype=int), []
    for k, c in enumerate(centres):
        members = np.flatnonzero(labels == k)
        if c[1] < MIRROR:
            nodes.append(c * [1, 0, 1])
            out[members] = len(nodes) - 1
            continue
        for sign in (1, -1):
            side = members[np.sign(points[members, 1]) == sign]
            if len(side):
                nodes.append(c * [1, sign, 1])
                out[side] = len(nodes) - 1
    return out, np.array(nodes)


def symmetrize(points):
    # The frame is symmetric about y = 0. Pair each node with its mirror image and name it by side.
    pts = points.copy()
    side = np.array(["c"] * len(pts), dtype=object)
    pair = -np.ones(len(pts), dtype=int)
    for i in range(len(pts)):
        if abs(pts[i, 1]) < MIRROR:
            pts[i, 1] = 0.0
            continue
        if pair[i] >= 0 or pts[i, 1] < 0:
            continue
        mirror = pts[i] * [1, -1, 1]
        d = np.linalg.norm(pts - mirror, axis=1)
        d[pts[:, 1] >= 0] = np.inf
        j = int(np.argmin(d))
        if d[j] < MIRROR:
            avg = (pts[i] + pts[j] * [1, -1, 1]) / 2
            pts[i], pts[j] = avg, avg * [1, -1, 1]
            pair[i], pair[j] = j, i
            side[i], side[j] = "l", "r"
    for i in range(len(pts)):
        if side[i] == "c" and abs(pts[i, 1]) >= MIRROR:
            side[i] = "l" if pts[i, 1] > 0 else "r"
    return pts, side, pair


def build_graph(tubes):
    bend_pairs = bends(tubes)
    points, on_tube = [], defaultdict(list)
    for p, i, j in joints(tubes, bend_pairs):
        on_tube[i].append(len(points))
        on_tube[j].append(len(points))
        points.append(p)
    chains = []
    for b in bend_pairs:
        (i, j), (ka, kb) = b["tubes"], b["ends"]
        pa, pb = end(tubes[i], ka), end(tubes[j], kb)
        chain = [len(points)]
        on_tube[i].append(len(points))
        points.append(pa)
        for p in arc_points(pa, pb, b["vertex"], b["radius"], b["angle"]):
            chain.append(len(points))
            points.append(p)
        chain.append(len(points))
        on_tube[j].append(len(points))
        points.append(pb)
        chains.append((chain, i))
    for ti, t in enumerate(tubes):
        for k in (0, 1):
            e = end(t, k)
            if not any(np.linalg.norm(points[n] - e) < JOINT_MARGIN for n in on_tube[ti]):
                on_tube[ti].append(len(points))
                points.append(e)
    labels, nodes = mirror_cluster(points, NODE_MERGE)
    edges, seen = [], set()

    def add(a, b, ti, kind):
        if a != b and frozenset((a, b)) not in seen:
            seen.add(frozenset((a, b)))
            edges.append((a, b, ti, kind))

    for ti, t in enumerate(tubes):
        ids = [int(labels[n]) for n in sorted(on_tube[ti], key=lambda n: (points[n] - t["point"]) @ t["axis"])]
        for a, b in zip(ids, ids[1:], strict=False):
            add(a, b, ti, "straight")
    for chain, ti in chains:
        ids = [int(labels[n]) for n in chain]
        for a, b in zip(ids, ids[1:], strict=False):
            add(a, b, ti, "bend")
    return nodes, edges, bend_pairs


def prune(nodes, edges):
    used = sorted({n for a, b, *_ in edges for n in (a, b)})
    remap = {n: k for k, n in enumerate(used)}
    return nodes[used], [(remap[a], remap[b], *rest) for a, b, *rest in edges]


def split_hoop_tops(nodes, edges):
    # The LiDAR sits on the main hoop top, so each hoop gets a node on the centreline at its top.
    nodes = list(nodes)
    for lo, hi in HOOPS.values():
        top = max((n[2] for n in nodes if lo < n[0] < hi), default=None)
        if top is not None and any(lo < n[0] < hi and n[1] == 0.0 and n[2] > top - 0.005 for n in nodes):
            continue
        best = None
        for k, (a, b, _, _) in enumerate(edges):
            pa, pb = nodes[a], nodes[b]
            if lo < pa[0] < hi and pa[1] * pb[1] < 0 and (best is None or pa[2] + pb[2] > best[1]):
                best = (k, pa[2] + pb[2])
        if best is None:
            continue
        a, b, ti, kind = edges[best[0]]
        mid = (nodes[a] + nodes[b]) / 2
        mid[1] = 0.0
        nodes.append(mid)
        edges[best[0]] = (a, len(nodes) - 1, ti, kind)
        edges.append((len(nodes) - 1, b, ti, kind))
    return np.array(nodes), edges


def section_area(t):
    s, w = t["size_m"], t["wall_m"]
    if w is None:
        return None
    if t["profile"] == "round":
        return np.pi / 4 * (s ** 2 - (s - 2 * w) ** 2)
    ro, ri = t["corner_m"], max(t["corner_m"] - w, 0.0)
    return s ** 2 - (4 - np.pi) * ro ** 2 - ((s - 2 * w) ** 2 - (4 - np.pi) * ri ** 2)


def segment_distance(p, a, b):
    ab = b - a
    t = np.clip((p - a) @ ab / max(ab @ ab, 1e-12), 0.0, 1.0)
    return float(np.linalg.norm(p - (a + t * ab)))


def mesh_volume(pos, tri):
    v = pos[tri]
    return float(np.einsum("ij,ij->i", v[:, 0], np.cross(v[:, 1], v[:, 2])).sum() / 6.0)


def pickups(vehicle_yml):
    import yaml
    data = yaml.safe_load(Path(vehicle_yml).read_text(encoding="utf-8"))
    out = []
    for axle in ("front", "rear"):
        for key, group in PICKUPS:
            node = data[axle]
            for part in group.split("."):
                node = node[part]
            p = np.array(node[key], dtype=float)
            name = f"{axle}.{group}.{key}"
            out.append((f"{name}.left", name, p))
            out.append((f"{name}.right", name + " mirrored", p * [1, -1, 1]))
    return out


def contact_points(doc, buf, frame_pos, pattern, tol, merge=0.06):
    import re

    from scipy.spatial import cKDTree
    tree = cKDTree(frame_pos)
    rx = re.compile(pattern)
    hits = []
    for node in svn.mesh_nodes(doc):
        if FRAME_PART in node["name"] or not rx.search(node["name"]):
            continue
        world = node["world"]
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            p = svn.accessor(doc, buf, prim["attributes"]["POSITION"]) @ world[:3, :3].T + world[:3, 3]
            d, _ = tree.query(p, distance_upper_bound=tol)
            hits.append(p[np.isfinite(d)])
    hits = np.vstack(hits) if hits else np.zeros((0, 3))
    if not len(hits):
        return []
    _, centres = mirror_cluster(hits[:: max(1, len(hits) // 4000)], merge)
    return list(centres)


def name_nodes(pts, side):
    order = sorted(range(len(pts)), key=lambda i: (-round(pts[i, 0], 3), round(pts[i, 2], 3), -pts[i, 1]))
    names, k, seen = {}, 0, {}
    for i in order:
        key = (round(pts[i, 0], 3), round(pts[i, 2], 3), round(abs(pts[i, 1]), 3))
        if side[i] in "lr" and key in seen:
            names[i] = f"f{seen[key]:02d}{side[i]}"
            continue
        names[i] = f"f{k:02d}{side[i]}"
        seen[key] = k
        k += 1
    return names


def extract(glb, vehicle_yml, revision):
    doc, buf = svn.read_glb(glb)
    pos, nrm, tri = load_part(doc, buf, FRAME_PART)
    cyls = cylinders(pos, nrm, tri)
    tubes = round_tubes(cyls) + square_tubes(cyls)
    nodes, edges, bend_pairs = build_graph(tubes)
    nodes, edges = prune(nodes, edges)
    nodes, edges = split_hoop_tops(nodes, edges)
    pts, side, _ = symmetrize(nodes)
    # Work from the rounded coordinates that the file stores, so that its distances agree with its nodes.
    pts = np.round(pts, 4) + 0.0
    names = name_nodes(pts, side)
    tube_rows, total_len, total_mass = [], 0.0, 0.0
    for k, (a, b, ti, kind) in enumerate(edges):
        t = tubes[ti]
        length = float(np.linalg.norm(pts[a] - pts[b]))
        area = section_area(t)
        total_len += length
        total_mass += (area or 0.0) * length * DENSITY
        row = {"id": f"t{k:03d}", "nodes": [names[a], names[b]], "kind": kind, "length_m": round(length, 4),
               "profile": t["profile"], "size_m": round(t["size_m"], 4),
               "wall_m": None if t["wall_m"] is None else round(t["wall_m"], 5)}
        tube_rows.append(row)
    node_rows = {names[i]: [round(float(v), 4) for v in pts[i]] for i in sorted(names, key=lambda i: names[i])}
    from scipy.spatial import cKDTree
    surface = cKDTree(pos)
    segs = [(row["id"], pts[a], pts[b]) for row, (a, b, _, _) in zip(tube_rows, edges, strict=True)]

    def mount(mid, kind, source, p, **extra):
        d = np.linalg.norm(pts - p, axis=1)
        i = int(np.argmin(d))
        tube, tube_d = min(((tid, segment_distance(p, a, b)) for tid, a, b in segs), key=lambda x: x[1])
        return {"id": mid, "kind": kind, "source": source, "pos": [round(float(v), 4) for v in p],
                "node": names[i], "distance_m": round(float(d[i]), 4), "tube": tube,
                "tube_distance_m": round(float(tube_d), 4), "surface_m": round(float(surface.query(p)[0]), 4), **extra}

    mounts = [mount(mid, "suspension", f"vehicle.yml {source}", p, flag=bool(np.linalg.norm(pts - p, axis=1).min() > PICKUP_TOL))
              for mid, source, p in pickups(vehicle_yml)]
    for label, (pattern, tol) in ASSEMBLIES.items():
        for k, c in enumerate(contact_points(doc, buf, pos, pattern, tol)):
            mounts.append(mount(f"{label}_{k}", label, f"GLB vertices of {pattern} within {tol * 1000:g} mm of the frame", c))
    for label, (lo, hi) in HOOPS.items():
        m = (pts[:, 0] > lo) & (pts[:, 0] < hi) & (np.abs(pts[:, 1]) < 1e-6)
        i = int(np.flatnonzero(m)[np.argmax(pts[m, 2])])
        mounts.append(mount(label, "hoop_top", "top of the hoop centreline", pts[i]))
    volume = mesh_volume(pos, tri)
    return {
        "schema": 1,
        "provenance": {
            "source": "Orion_BeamNG.glb, computa's SOLIDWORKS export of the SVN car on 2026-12-09. It stays outside the repo.",
            "part": FRAME_PART,
            "svn": revision,
            "extracted": datetime.date.today().isoformat(),
            "script": "simulation/beamng/mesh/frame_graph.py",
        },
        "frame": "vehicle.yml frame: x forward from the front axle, y left, z up from the ground. Metres.",
        "material": {"cad": "Alloy Steel", "density_kg_m3": DENSITY},
        "nodes": node_rows,
        "tubes": tube_rows,
        "mounts": mounts,
        "summary": {
            "nodes": len(node_rows), "tubes": len(tube_rows), "bends": len(bend_pairs),
            "straight_pieces": len(tubes), "total_length_m": round(total_len, 3),
            "tube_mass_kg": round(total_mass, 2),
            "frame_part_mass_kg": round(volume * DENSITY, 2),
            "pickup_tolerance_m": PICKUP_TOL,
            "node_merge_m": NODE_MERGE,
            "notes": [
                "Tube lengths run node to node, so tube_mass_kg counts the coped ends at each joint.",
                "frame_part_mass_kg is the volume of the whole CAD part, tabs included, times the density.",
                "Suspension pickups sit between frame tabs, about 30 mm from the tube centrelines. "
                "Each mount gives its nearest node, its nearest tube and its distance to the frame surface.",
                "Bends are pieces of at most 45 deg between the tangent points of the straight tube pieces.",
            ],
        },
    }, pos, tri


def dumps(obj, level=0, width=110):
    # One node, tube or mount on each line, so that a diff shows what changed.
    pad = "  " * level
    one = json.dumps(obj)
    if len(one) + len(pad) <= width or not isinstance(obj, (dict, list)):
        return one
    inner = "  " * (level + 1)
    if isinstance(obj, dict):
        body = ",\n".join(f"{inner}{json.dumps(k)}: {dumps(v, level + 1, width)}" for k, v in obj.items())
        return "{\n" + body + "\n" + pad + "}"
    return "[\n" + ",\n".join(inner + dumps(v, level + 1, width) for v in obj) + "\n" + pad + "]"


def svn_revision(folder):
    import csv
    prov = json.loads((Path(folder) / "source_provenance.json").read_text(encoding="utf-8"))
    rev = {"repository_head": prov.get("repository_HEAD_checked")}
    with open(Path(folder) / "source_svn_revisions.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if FRAME_PART in row["local_path"]:
                rev["part_working_copy"] = int(row["working_copy_revision"])
                rev["part_last_changed"] = int(row["last_changed_revision"])
    return rev


def render(data, pos, tri, folder):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import PolyCollection
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    nodes = data["nodes"]
    views = {"side": (0, 2), "top": (0, 1), "front": (1, 2)}
    paths = []
    for view, (i, j) in views.items():
        fig, ax = plt.subplots(figsize=(16, 9) if view != "front" else (10, 9))
        v = pos[tri][:, :, [i, j]]
        ax.add_collection(PolyCollection(v, facecolors="0.82", edgecolors="none"))
        for t in data["tubes"]:
            a, b = nodes[t["nodes"][0]], nodes[t["nodes"][1]]
            ax.plot([a[i], b[i]], [a[j], b[j]], "-", color="tab:red" if t["kind"] == "straight" else "tab:orange", lw=1.6)
        xy = np.array(list(nodes.values()))
        ax.plot(xy[:, i], xy[:, j], "o", ms=3.5, color="tab:blue")
        for m in data["mounts"]:
            colour = "tab:purple" if m.get("flag") else "tab:green"
            ax.plot(m["pos"][i], m["pos"][j], "x", ms=7, mew=2, color=colour)
        ax.set_aspect("equal")
        ax.autoscale_view()
        ax.grid(True, lw=0.3)
        ax.set_title(f"Orion frame graph, {view} view: {data['summary']['nodes']} nodes, {data['summary']['tubes']} tubes. "
                     "Red straight, orange bend, blue nodes, green mounts, purple mounts over the tolerance")
        path = folder / f"frame_graph_{view}.png"
        fig.savefig(path, dpi=110, bbox_inches="tight")
        plt.close(fig)
        paths.append(path)
    return paths


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m beamng.mesh.frame_graph")
    p.add_argument("--glb", required=True, help="computa's Orion_BeamNG.glb. Its folder must hold source_provenance.json")
    p.add_argument("--out", default=OUT)
    p.add_argument("--vehicle", default=VEHICLE_YML)
    p.add_argument("--renders", help="folder for the frame_graph_*.png check renders")
    args = p.parse_args(argv)
    data, pos, tri = extract(args.glb, args.vehicle, svn_revision(Path(args.glb).parent))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(dumps(data) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(data["summary"], indent=1))
    if args.renders:
        for path in render(data, pos, tri, args.renders):
            print(f"wrote {path}")


if __name__ == "__main__":
    main()
