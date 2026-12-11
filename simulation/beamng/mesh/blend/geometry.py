import numpy as np

# The build puts an object of this group in the group of the kept part that it touches, or drops it.
ATTACHED = "@attached"
TOUCH_M = 0.003  # two parts closer than this touch
FAR_M = 0.05     # how far the build looks for the part nearest to a group that touches nothing


def orientation(positions, triangles):
    # Signed volume about the centroid, and how far the surface is from closed (0 = closed).
    v = np.asarray(positions, dtype=float)[np.asarray(triangles, dtype=np.int64).reshape(-1, 3)]
    v = v - v.reshape(-1, 3).mean(axis=0)
    cross = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    area = np.linalg.norm(cross, axis=1).sum()
    if area == 0:
        return 0.0, 1.0
    volume = float(np.einsum("ij,ij->i", v[:, 0], np.cross(v[:, 1], v[:, 2])).sum() / 6.0)
    return volume, float(np.linalg.norm(cross.sum(axis=0)) / area)


def faces_away_from_axis(positions, triangles, axis_z):
    # True when the surface faces away from the car's long axis (x) at height axis_z, area weighted.
    v = np.asarray(positions, dtype=float)[np.asarray(triangles, dtype=np.int64).reshape(-1, 3)]
    cross = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    radial = v.mean(axis=1) * [0.0, 1.0, 1.0] - [0.0, 0.0, axis_z]
    return float(np.einsum("ij,ij->i", cross, radial).sum()) >= 0.0


def box_uvs(loop_positions, loop_normals, tile_m):
    p = np.asarray(loop_positions, dtype=float) / tile_m
    axis = np.argmax(np.abs(np.asarray(loop_normals, dtype=float)), axis=1)
    pairs = np.array([[1, 2], [0, 2], [0, 1]])[axis]
    return np.take_along_axis(p, pairs, axis=1)


def topology(positions, triangles, weld_m=1e-5):
    # Open edges (one triangle) and winding conflicts (two triangles that run an edge the same way). The vertex
    # copies that the exporter makes at sharp edges and UV seams are welded first. Edges of more than two
    # triangles, where two parts touch, are neither.
    p = np.asarray(positions, dtype=float)
    _, weld = np.unique(np.round(p / weld_m).astype(np.int64), axis=0, return_inverse=True)
    t = weld.reshape(-1)[np.asarray(triangles, dtype=np.int64).reshape(-1, 3)]
    t = t[(t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 2] != t[:, 0])]
    directed = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    _, edge, uses = np.unique(np.sort(directed, axis=1), axis=0, return_inverse=True, return_counts=True)
    _, run, same_way = np.unique(directed, axis=0, return_inverse=True, return_counts=True)
    edge, run = edge.reshape(-1), run.reshape(-1)
    conflicts = np.unique(edge[(same_way[run] > 1) & (uses[edge] == 2)])
    return {"edges": int(len(uses)), "open": int((uses == 1).sum()), "conflicts": int(len(conflicts))}


def near_boxes(boxes, i, pad, mask=None):
    # The other boxes that come within pad of box i. boxes is (n, 2, 3): the low and high corners.
    b = np.asarray(boxes, dtype=float)
    hit = np.all(b[:, 0] <= b[i, 1] + pad, axis=1) & np.all(b[:, 1] >= b[i, 0] - pad, axis=1)
    hit[i] = False
    if mask is not None:
        hit &= mask
    return np.flatnonzero(hit)


def clusters(boxes, touching, pad):
    # Groups of parts that touch, largest first. touching(a, b) runs only for boxes within pad of each other, and
    # not for two parts that a chain of other contacts already joins.
    parent = list(range(len(boxes)))

    def root(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for a in range(len(boxes)):
        for b in near_boxes(boxes, a, pad):
            if b > a and root(a) != root(b) and touching(a, int(b)):
                parent[root(int(b))] = root(a)
    found = {}
    for a in range(len(boxes)):
        found.setdefault(root(a), []).append(a)
    return sorted(found.values(), key=lambda c: (-len(c), c[0]))


def attach(boxes, fixed, distance, limit, rank=lambda j: 0):
    # Each loose part (fixed is False) attaches to the part it lies within limit of: a fixed part, or a loose part
    # that attached in an earlier pass, so that a nut on a bolt on a bracket attaches too. Of several, the lowest
    # (rank, distance) wins. distance(i, j, limit) returns the gap, or infinity when it is larger than limit.
    settled = np.asarray(fixed, dtype=bool).copy()
    out = {}
    while True:
        found = {}
        for i in np.flatnonzero(~settled):
            best = None
            for j in near_boxes(boxes, i, limit, settled):
                d = distance(int(i), int(j), limit)
                if d <= limit and (best is None or (rank(int(j)), d) < best[:2]):
                    best = (rank(int(j)), d, int(j))
            if best:
                found[int(i)] = best[2]
        if not found:
            return out
        out.update(found)
        settled[list(found)] = True
