"""Part GLBs for car parts that are in no CAD source, modelled from the comp photos (mesh/props.json)."""
import argparse
import json
from pathlib import Path

import numpy as np

from beamng.mesh import cad

SPEC = Path(__file__).resolve().parent / "props.json"
OUT = "props.glb"


def _frame(normal):
    n = np.asarray(normal, dtype=float)
    n /= np.linalg.norm(n)
    helper = np.array([0.0, 0.0, 1.0]) if abs(n[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = np.cross(helper, n)
    u /= np.linalg.norm(u)
    return u, np.cross(n, u), n


def box(centre, size):
    c, h = np.asarray(centre, dtype=float), np.asarray(size, dtype=float) / 2
    corners = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], dtype=float)
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    tris = [t for a, b, c2, d in faces for t in ((a, b, c2), (a, c2, d))]
    return c + corners * h, np.array(tris, dtype=np.int64)


def cable(start, end, radius, sides=8):
    a, b = np.asarray(start, dtype=float), np.asarray(end, dtype=float)
    u, v, _ = _frame(b - a)
    ring = [radius * (np.cos(t) * u + np.sin(t) * v) for t in np.linspace(0, 2 * np.pi, sides, endpoint=False)]
    pts = np.array([a + r for r in ring] + [b + r for r in ring] + [a, b])
    s = sides
    tris = [t for i in range(s) for t in ((i, (i + 1) % s, s + (i + 1) % s), (i, s + (i + 1) % s, s + i))]
    tris += [(2 * s, (i + 1) % s, i) for i in range(s)] + [(2 * s + 1, s + i, s + (i + 1) % s) for i in range(s)]
    return pts, np.array(tris, dtype=np.int64)


def ring(centre, normal, inner, outer, segments=32, thickness=0.0005):
    c = np.asarray(centre, dtype=float)
    u, v, n = _frame(normal)
    angles = np.linspace(0, 2 * np.pi, segments, endpoint=False)
    rim = [np.cos(t) * u + np.sin(t) * v for t in angles]
    pts = [c + r * d + k * thickness * n for k in (0, 1) for r in (inner, outer) for d in rim]
    s = segments

    def at(layer, radius, i):
        return layer * 2 * s + radius * s + i % s
    tris = []
    for i in range(s):
        for layer, flip in ((1, False), (0, True)):
            q = (at(layer, 0, i), at(layer, 1, i), at(layer, 1, i + 1), at(layer, 0, i + 1))
            tris += [(q[0], q[1], q[2]), (q[0], q[2], q[3])] if not flip else [(q[0], q[2], q[1]), (q[0], q[3], q[2])]
        for radius, flip in ((1, False), (0, True)):
            q = (at(0, radius, i), at(0, radius, i + 1), at(1, radius, i + 1), at(1, radius, i))
            tris += [(q[0], q[1], q[2]), (q[0], q[2], q[3])] if not flip else [(q[0], q[2], q[1]), (q[0], q[3], q[2])]
    return np.array(pts), np.array(tris, dtype=np.int64)


def mesh(prop):
    kind = prop["kind"]
    if kind == "box":
        return box(prop["centre"], prop["size"])
    if kind == "cable":
        return cable(prop["from"], prop["to"], prop["radius_m"])
    if kind == "ring":
        return ring(prop["centre"], prop["normal"], prop["inner_m"], prop["outer_m"])
    raise ValueError(f"prop {prop['id']}: unknown kind {kind!r}. Use box, cable or ring")


def load_spec(path=SPEC):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(out_dir, spec=None):
    """Writes props.glb, one mesh for each material. Returns the triangle count."""
    spec = spec or load_spec()
    by_material = {}
    for prop in spec["props"]:
        positions, triangles = mesh(prop)
        by_material.setdefault(prop["material"], []).append(cad.Body(prop["id"], positions, triangles))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cad.write_glb(out / OUT, by_material, spec["materials"])
    return int(sum(len(b.triangles) for bs in by_material.values() for b in bs))


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m beamng.mesh.props", description=__doc__)
    p.add_argument("--out", required=True, help="the parts folder of a mesh run")
    p.add_argument("--spec", default=SPEC)
    args = p.parse_args(argv)
    print(f"{OUT}: {write(args.out, load_spec(args.spec))} triangles")


if __name__ == "__main__":
    main()
