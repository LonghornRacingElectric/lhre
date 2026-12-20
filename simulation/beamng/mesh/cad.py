"""SOLIDWORKS 3MF exports to part GLBs in the vehicle frame, for the cockpit parts that the render scene lacks."""
import argparse
import json
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from beamng.mesh.gltf import CHUNK_BIN, CHUNK_JSON, GLB_MAGIC

HERE = Path(__file__).resolve().parent
SPEC = HERE / "cad_parts.json"
CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
UNITS = {"micron": 1e-6, "millimeter": 1e-3, "centimeter": 1e-2, "inch": 0.0254, "foot": 0.3048, "meter": 1.0}
DROP = "drop"


class CadError(ValueError):
    pass


@dataclass
class Body:
    path: str
    positions: np.ndarray
    triangles: np.ndarray
    uvs: np.ndarray | None = None


def png(pixels):
    """An 8-bit RGB PNG of an array of shape (height, width, 3)."""
    height, width, _ = pixels.shape
    raw = b"".join(b"\x00" + row.tobytes() for row in np.ascontiguousarray(pixels, dtype=np.uint8))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def _matrix(text):
    # 3MF writes a 3 x 4 affine matrix for row vectors: p' = [x y z 1] M.
    m = np.eye(4)
    if text:
        v = [float(x) for x in text.split()]
        if len(v) != 12:
            raise CadError(f"a 3MF transform has {len(v)} numbers, not 12")
        m[:3, :3] = np.reshape(v[:9], (3, 3))
        m[3, :3] = v[9:]
    return m


def read_3mf(path):
    """Every body of a 3MF file in its build position, in metres. A body's path names its components from the root."""
    path = Path(path)
    with zipfile.ZipFile(path) as z:
        model = next((n for n in z.namelist() if n.endswith(".model")), None)
        if model is None:
            raise CadError(f"{path.name} has no 3D model part")
        root = ET.fromstring(z.read(model))
    scale = UNITS.get(root.get("unit", "millimeter"))
    if scale is None:
        raise CadError(f"{path.name}: unknown unit {root.get('unit')!r}")
    objects = {}
    for obj in root.find(f"{CORE}resources").iter(f"{CORE}object"):
        mesh = obj.find(f"{CORE}mesh")
        if mesh is not None:
            v = np.array([[float(x.get(k)) for k in "xyz"] for x in mesh.find(f"{CORE}vertices")])
            t = np.array([[int(x.get(k)) for k in ("v1", "v2", "v3")] for x in mesh.find(f"{CORE}triangles")],
                         dtype=np.int64).reshape(-1, 3)
            objects[obj.get("id")] = (obj.get("name", ""), v, t)
        else:
            comps = obj.find(f"{CORE}components")
            parts = [] if comps is None else [(c.get("objectid"), _matrix(c.get("transform"))) for c in comps]
            objects[obj.get("id")] = (obj.get("name", ""), parts, None)
    bodies = []
    stack = [(i.get("objectid"), _matrix(i.get("transform")), ()) for i in root.find(f"{CORE}build")]
    while stack:
        oid, m, chain = stack.pop()
        name, a, b = objects[oid]
        if b is not None:
            p = (np.c_[a, np.ones(len(a))] @ m)[:, :3] * scale
            if np.linalg.det(m[:3, :3]) < 0:
                b = b[:, [0, 2, 1]]
            bodies.append(Body(" / ".join((*chain, name)), p, b))
        else:
            stack.extend((cid, cm @ m, (*chain, name)) for cid, cm in reversed(a))
    return bodies


def to_vehicle(bodies, rotation, translation):
    # v = R p + t takes a point of the export to the vehicle frame (x forward from the front axle, y left, z up).
    r, t = np.asarray(rotation, dtype=float), np.asarray(translation, dtype=float)
    if not np.allclose(r @ r.T, np.eye(3), atol=1e-6) or np.linalg.det(r) < 0:
        raise CadError("the rotation to the vehicle frame is not a proper rotation")
    return [Body(b.path, b.positions @ r.T + t, b.triangles) for b in bodies]


AXES = {"x": 0, "y": 1, "z": 2}


def _fits(rule, body):
    # Optional place tests on the centre of the body in the vehicle frame: "side" (left is +y), "above" and "below".
    centre = (body.positions.min(axis=0) + body.positions.max(axis=0)) / 2
    if "side" in rule and (centre[1] > 0) != (rule["side"] == "left"):
        return False
    if any(centre[AXES[a]] < v for a, v in rule.get("above", {}).items()):
        return False
    return not any(centre[AXES[a]] > v for a, v in rule.get("below", {}).items())


def _edge_uses(triangles):
    edges = np.sort(np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]]), axis=1)
    keys, counts = np.unique(edges, axis=0, return_counts=True)
    return {tuple(k): int(c) for k, c in zip(keys.tolist(), counts, strict=True)}


def _close(positions, triangles, inner):
    # Fills each hole that the cut opened with a fan from the centre of its rim, wound against the rim, so that the
    # piece stays closed and a culled material shows no hole.
    piece = _edge_uses(triangles)
    rim = [(a, b) for t in triangles.tolist() for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0]))
           if piece[tuple(sorted((a, b)))] == 1 and inner.get(tuple(sorted((a, b)))) == 2]
    parent = {}

    def root(v):
        while parent.setdefault(v, v) != v:
            v = parent[v]
        return v
    for a, b in rim:
        parent[root(a)] = root(b)
    loops = {}
    for a, b in rim:
        loops.setdefault(root(a), []).append((a, b))
    positions, extra = list(positions), []
    for edges in loops.values():
        ring = sorted({v for e in edges for v in e})
        positions.append(np.mean([positions[v] for v in ring], axis=0))
        extra += [(b, a, len(positions) - 1) for a, b in edges]
    triangles = np.concatenate([triangles, np.asarray(extra, dtype=triangles.dtype).reshape(-1, 3)])
    used, triangles = np.unique(triangles, return_inverse=True)
    return np.asarray(positions)[used], triangles.reshape(-1, 3)


def _cut(body, cut):
    # The triangles in front of the plane, and the rest of the body. Each piece is closed again over the cut.
    n = np.asarray(cut["normal"], dtype=float)
    n /= np.linalg.norm(n)
    front = body.positions[body.triangles].mean(axis=1) @ n > cut["offset_m"]
    inner = _edge_uses(body.triangles)
    return (Body(f"{body.path} / front", *_close(body.positions, body.triangles[front], inner)),
            Body(body.path, *_close(body.positions, body.triangles[~front], inner)))


def classify(bodies, rules):
    """Group name -> material name -> bodies. The first rule that matches a body decides. Every body needs a rule.

    A rule with a "cut" takes only the triangles in front of its plane. The later rules get the rest of the body.
    """
    compiled = [(re.compile(r["match"]), r) for r in rules]
    out = {}
    for body in bodies:
        rest = body
        for rx, rule in compiled:
            if not (rx.search(rest.path) and _fits(rule, rest)):
                continue
            if "cut" in rule:
                taken, rest = _cut(rest, rule["cut"])
                if rule["group"] != DROP:
                    out.setdefault(rule["group"], {}).setdefault(rule["material"], []).append(taken)
                continue
            if rule["group"] != DROP:
                out.setdefault(rule["group"], {}).setdefault(rule["material"], []).append(rest)
            break
        else:
            raise CadError(f"no rule matches {body.path!r}. End the rules with a catch-all.")
    return out


def write_glb(path, by_material, materials):
    # The data stays Z-up in the vehicle frame, as the Blender build writes its part GLBs.
    doc = {"asset": {"version": "2.0", "generator": "beamng.mesh.cad"}, "scene": 0, "scenes": [{"nodes": []}],
           "nodes": [], "meshes": [], "materials": [], "accessors": [], "bufferViews": [], "buffers": []}
    blob = bytearray()

    def view(data, target=None):
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data),
                                   **({"target": target} if target else {})})
        blob.extend(data + b"\0" * (-len(data) % 4))
        return len(doc["bufferViews"]) - 1

    def add(array, kind, target):
        acc = {"bufferView": view(np.ascontiguousarray(array).tobytes(), target), "count": len(array), "type": kind,
               "componentType": 5125 if array.dtype == np.uint32 else 5126}
        if kind == "VEC3":
            acc["min"], acc["max"] = array.min(axis=0).tolist(), array.max(axis=0).tolist()
        doc["accessors"].append(acc)
        return len(doc["accessors"]) - 1

    for name, bodies in sorted(by_material.items()):
        if name not in materials:
            raise CadError(f"material {name!r} is not in the materials of the CAD spec")
        m = materials[name]
        pbr = {"baseColorFactor": [*m["color"], 1.0], "metallicFactor": m.get("metallic", 0.0),
               "roughnessFactor": m.get("roughness", 0.6)}
        if m.get("texture_png"):
            # A texture needs UVs: bodies without them get (0, 0).
            doc.setdefault("images", []).append({"bufferView": view(m["texture_png"]), "mimeType": "image/png"})
            doc.setdefault("textures", []).append({"source": len(doc["images"]) - 1})
            pbr["baseColorTexture"] = {"index": len(doc["textures"]) - 1}
        doc["materials"].append({"name": name, "doubleSided": bool(m.get("double_sided", False)),
                                 "pbrMetallicRoughness": pbr})
        offsets = np.cumsum([0] + [len(b.positions) for b in bodies])
        pos = np.vstack([b.positions for b in bodies]).astype(np.float32)
        idx = np.concatenate([(b.triangles + o).ravel() for b, o in zip(bodies, offsets, strict=False)])
        attributes = {"POSITION": add(pos, "VEC3", 34962)}
        if m.get("texture_png"):
            uv = np.vstack([np.zeros((len(b.positions), 2)) if b.uvs is None else b.uvs for b in bodies])
            attributes["TEXCOORD_0"] = add(uv.astype(np.float32), "VEC2", 34962)
        prim = {"attributes": attributes,
                "indices": add(idx.astype(np.uint32), "SCALAR", 34963), "material": len(doc["materials"]) - 1}
        doc["meshes"].append({"name": name, "primitives": [prim]})
        doc["nodes"].append({"name": name, "mesh": len(doc["meshes"]) - 1})
        doc["scenes"][0]["nodes"].append(len(doc["nodes"]) - 1)
    doc["buffers"].append({"byteLength": len(blob)})
    text = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    body = struct.pack("<II", len(text), CHUNK_JSON) + text + struct.pack("<II", len(blob), CHUNK_BIN) + bytes(blob)
    Path(path).write_bytes(GLB_MAGIC + struct.pack("<II", 2, 12 + len(body)) + body)


def _rounded_rect(lo, hi, radius, segments=6):
    r = min(radius, (hi[0] - lo[0]) / 2, (hi[1] - lo[1]) / 2)
    corners = ((hi[0] - r, hi[1] - r, 0.0), (lo[0] + r, hi[1] - r, 0.5), (lo[0] + r, lo[1] + r, 1.0),
               (hi[0] - r, lo[1] + r, 1.5))
    return np.array([(cx + r * np.cos(np.pi * (q + k / (2 * segments))), cy + r * np.sin(np.pi * (q + k / (2 * segments))))
                     for cx, cy, q in corners for k in range(segments + 1)])


def cover(bodies, rule):
    """A solid that closes an open housing whose lid is not in the export.

    Its front face is in the plane of a reference body, just behind the front of a second one. Its back follows the
    front rim of the housing at each height, so it fills the gap between the rim and the front face.
    """
    def pick(pattern):
        found = [b.positions for b in bodies if re.search(pattern, b.path)]
        if not found:
            raise CadError(f"cover {rule['id']}: no body matches {pattern!r}")
        return np.vstack(found)
    ref = pick(rule["plane_of"])
    normal = np.linalg.svd(ref - ref.mean(axis=0), full_matrices=False)[2][2]
    if normal @ np.asarray(rule["toward"], dtype=float) < 0:
        normal = -normal
    u = np.array([0.0, 1.0, 0.0]) - normal[1] * normal
    u /= np.linalg.norm(u)
    v = np.cross(normal, u)
    front = float((pick(rule.get("front_of", rule["plane_of"])) @ normal).max()) - rule["inset_m"]
    rim = pick(rule["rim_of"])
    a, c, d = rim @ u, rim @ v, rim @ normal
    edges = np.linspace(c.min(), c.max(), rule.get("bins", 12) + 1)
    centres, depths = [], []
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        m = (c >= lo) & (c <= hi)
        if m.any():
            centres.append((lo + hi) / 2)
            depths.append(d[m].max())
    outline = _rounded_rect((a.min(), c.min()), (a.max(), c.max()), rule["corner_m"])
    back = np.minimum(np.interp(outline[:, 1], centres, depths), front - rule["min_depth_m"])
    n = len(outline)
    positions = np.array([dd * normal + x * u + y * v for dd, (x, y) in
                          [(bd, pt) for bd, pt in zip(back, outline, strict=True)] + [(front, pt) for pt in outline]])
    back_fan = [(0, i + 1, i) for i in range(1, n - 1)]
    face = [(n, n + i, n + i + 1) for i in range(1, n - 1)]
    sides = [t for i in range(n) for t in ((i, (i + 1) % n, n + (i + 1) % n), (i, n + (i + 1) % n, n + i))]
    return Body(f"cover / {rule['id']}", positions, np.array(back_fan + face + sides, dtype=np.int64))


def load_spec(path=SPEC):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def convert(source_dir, key, out_dir, spec=None):
    """Writes one GLB for each group of a source. Returns group -> triangle count."""
    spec = spec or load_spec()
    if key not in spec["sources"]:
        raise CadError(f"no CAD source {key!r}. The sources are {sorted(spec['sources'])}")
    s = spec["sources"][key]
    path = Path(source_dir) / s["file"]
    if not path.exists():
        raise CadError(f"{path} does not exist. Ask for a SOLIDWORKS export (see the README).")
    bodies = to_vehicle(read_3mf(path), s["rotation"], s["translation_m"])
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    groups = classify(bodies, s["rules"])
    for rule in s.get("covers", []):
        groups.setdefault(rule["group"], {}).setdefault(rule["material"], []).append(cover(bodies, rule))
    for group, by_material in groups.items():
        write_glb(out_dir / f"{group}.glb", by_material, spec["materials"])
        counts[group] = int(sum(len(b.triangles) for bs in by_material.values() for b in bs))
    return counts


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m beamng.mesh.cad",
                                description="SOLIDWORKS 3MF exports to part GLBs in the vehicle frame")
    p.add_argument("--source-dir", required=True, help="the folder of the SOLIDWORKS exports")
    p.add_argument("--out", required=True, help="folder for the part GLBs, for example the parts folder of a run")
    p.add_argument("--source", action="append", required=True, help="a source of cad_parts.json. Repeat for more")
    p.add_argument("--spec", default=SPEC)
    args = p.parse_args(argv)
    spec = load_spec(args.spec)
    for key in args.source:
        counts = convert(args.source_dir, key, args.out, spec)
        print(f"{key}: " + ", ".join(f"{g}.glb {n} triangles" for g, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
