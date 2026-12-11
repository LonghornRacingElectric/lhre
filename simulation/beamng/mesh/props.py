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


def smooth(points, steps):
    # A Catmull-Rom curve through the points, with steps segments between each pair.
    p = np.asarray(points, dtype=float)
    if len(p) < 3 or steps < 2:
        return p
    ext = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    out = []
    for i in range(1, len(ext) - 2):
        a, b, c, d = ext[i - 1:i + 3]
        for t in np.linspace(0, 1, steps, endpoint=False):
            out.append(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3))
    return np.vstack([out, p[-1]])


def _tangents(p):
    t = np.gradient(p, axis=0)
    return t / np.linalg.norm(t, axis=1, keepdims=True)


def _sweep(sections):
    # Faces between consecutive rings of k points, and a cap at each end.
    n, k = sections.shape[:2]
    pts = sections.reshape(-1, 3)
    tris = []
    for i in range(n - 1):
        for j in range(k):
            a, b = i * k + j, i * k + (j + 1) % k
            tris += [(a, b, b + k), (a, b + k, a + k)]
    ends = len(pts)
    pts = np.vstack([pts, sections[0].mean(axis=0), sections[-1].mean(axis=0)])
    tris += [(ends, (j + 1) % k, j) for j in range(k)]
    tris += [(ends + 1, (n - 1) * k + j, (n - 1) * k + (j + 1) % k) for j in range(k)]
    return pts, np.array(tris, dtype=np.int64)


def tube(points, radius, sides=8, radius_end=None, steps=4):
    """A round tube along a smooth curve through the points, such as a cable, a hose or a whip antenna."""
    p = smooth(points, steps)
    t = _tangents(p)
    u, v, _ = _frame(t[0])
    radii = np.linspace(radius, radius if radius_end is None else radius_end, len(p))
    angles = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    rings = []
    for i in range(len(p)):
        # Parallel transport keeps the rings from twisting along the curve.
        u = u - (u @ t[i]) * t[i]
        u /= np.linalg.norm(u)
        v = np.cross(t[i], u)
        rings.append([p[i] + radii[i] * (np.cos(a) * u + np.sin(a) * v) for a in angles])
    return _sweep(np.array(rings))


def strap(points, width, thickness, normal, steps=4):
    """A flat strap along a smooth curve, with its face toward normal, and UVs: u runs 0 to 1 along it."""
    p = smooth(points, steps)
    t = _tangents(p)
    n = np.asarray(normal, dtype=float)
    face = n - (t @ n)[:, None] * t
    face /= np.linalg.norm(face, axis=1, keepdims=True)
    side = np.cross(t, face)
    w, h = width / 2, thickness / 2
    sections = np.stack([p - w * side + h * face, p + w * side + h * face, p + w * side - h * face,
                         p - w * side - h * face], axis=1)
    pts, tris = _sweep(sections)
    s = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
    u = np.repeat(s / s[-1], 4)
    uvs = np.stack([u, np.tile([0.0, 1.0, 1.0, 0.0], len(p))], axis=1)
    uvs = np.vstack([uvs, [[0.0, 0.5], [1.0, 0.5]]])
    return pts, tris, uvs


def mesh(prop):
    kind = prop["kind"]
    if kind == "box":
        return box(prop["centre"], prop["size"])
    if kind == "cable":
        return cable(prop["from"], prop["to"], prop["radius_m"])
    if kind == "ring":
        return ring(prop["centre"], prop["normal"], prop["inner_m"], prop["outer_m"])
    if kind == "tube":
        return tube(prop["points"], prop["radius_m"], prop.get("sides", 8), prop.get("radius_end_m"),
                    prop.get("steps", 4))
    if kind == "strap":
        return strap(prop["points"], prop["width_m"], prop["thickness_m"], prop["normal"], prop.get("steps", 4))[:2]
    raise ValueError(f"prop {prop['id']}: unknown kind {kind!r}. Use box, cable, ring, tube or strap")


def belt_pixels(width=256, height=32):
    """Black seat belt webbing with one yellow label, as on the harness in IMG_2854. u runs along the strap."""
    u = (np.arange(width) + 0.5) / width
    v = (np.arange(height) + 0.5) / height
    weave = 0.05 + 0.012 * ((np.arange(height)[:, None] + np.arange(width)[None, :]) % 3 == 0)
    img = np.repeat(weave[..., None], 3, axis=2) * np.ones(3)
    edge = (v < 0.08) | (v > 0.92)
    img[edge] = 0.03
    label = (u > 0.55) & (u < 0.78)
    yellow = np.array([0.92, 0.78, 0.06])
    img[np.ix_(~edge, label)] = yellow
    # Black lettering across the label, as rows of short bars.
    letters = (np.sin(u * width * 0.9)[None, :] > 0.2) & (np.abs(v - 0.5)[:, None] < 0.22) & label[None, :]
    img[letters] = 0.04
    return np.round(np.clip(img, 0, 1) * 255).astype(np.uint8)


TEXTURES = {"belt": belt_pixels}


def stems(spec=None):
    """The part GLB names that write makes: props, and props_<part> for each prop part."""
    spec = spec or load_spec()
    return [Path(OUT).stem] + sorted({f"{Path(OUT).stem}_{p['part']}" for p in spec["props"] if "part" in p})


def load_spec(path=SPEC):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(out_dir, spec=None):
    """Writes props.glb and a props_<part>.glb for each part, one mesh for each material. Returns the triangle count.

    A part is a set of props on other nodes than the chassis, such as a brake hose from the frame to an upright.
    """
    spec = spec or load_spec()
    materials = {}
    for name, m in spec["materials"].items():
        materials[name] = {**m, "texture_png": cad.png(TEXTURES[m["texture"]]())} if "texture" in m else m
    files = {stem: {} for stem in stems(spec)}
    for prop in spec["props"]:
        stem = f"{Path(OUT).stem}_{prop['part']}" if "part" in prop else Path(OUT).stem
        if prop["kind"] == "strap":
            positions, triangles, uvs = strap(prop["points"], prop["width_m"], prop["thickness_m"], prop["normal"],
                                              prop.get("steps", 4))
        else:
            (positions, triangles), uvs = mesh(prop), None
        files[stem].setdefault(prop["material"], []).append(cad.Body(prop["id"], positions, triangles, uvs))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for stem, by_material in files.items():
        cad.write_glb(out / f"{stem}.glb", by_material, materials)
    return int(sum(len(b.triangles) for f in files.values() for bs in f.values() for b in bs))


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m beamng.mesh.props", description=__doc__)
    p.add_argument("--out", required=True, help="the parts folder of a mesh run")
    p.add_argument("--spec", default=SPEC)
    args = p.parse_args(argv)
    print(f"{OUT}: {write(args.out, load_spec(args.spec))} triangles")


if __name__ == "__main__":
    main()
