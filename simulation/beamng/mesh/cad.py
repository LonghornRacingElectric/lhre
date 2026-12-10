"""SOLIDWORKS 3MF exports to part GLBs in the vehicle frame, for the cockpit parts that the render scene lacks."""
import argparse
import json
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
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


def classify(bodies, rules):
    """Group name -> material name -> bodies. The first rule that matches a body decides. Every body needs a rule."""
    compiled = [(re.compile(r["match"]), r) for r in rules]
    out = {}
    for body in bodies:
        rule = next((r for rx, r in compiled if rx.search(body.path) and _fits(r, body)), None)
        if rule is None:
            raise CadError(f"no rule matches {body.path!r}. End the rules with a catch-all.")
        if rule["group"] != DROP:
            out.setdefault(rule["group"], {}).setdefault(rule["material"], []).append(body)
    return out


def write_glb(path, by_material, materials):
    # The data stays Z-up in the vehicle frame, as the Blender build writes its part GLBs.
    doc = {"asset": {"version": "2.0", "generator": "beamng.mesh.cad"}, "scene": 0, "scenes": [{"nodes": []}],
           "nodes": [], "meshes": [], "materials": [], "accessors": [], "bufferViews": [], "buffers": []}
    blob = bytearray()

    def add(array, kind, target):
        data = np.ascontiguousarray(array).tobytes()
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob.extend(data + b"\0" * (-len(data) % 4))
        acc = {"bufferView": len(doc["bufferViews"]) - 1, "count": len(array), "type": kind,
               "componentType": 5125 if array.dtype == np.uint32 else 5126}
        if kind == "VEC3":
            acc["min"], acc["max"] = array.min(axis=0).tolist(), array.max(axis=0).tolist()
        doc["accessors"].append(acc)
        return len(doc["accessors"]) - 1

    for name, bodies in sorted(by_material.items()):
        if name not in materials:
            raise CadError(f"material {name!r} is not in the materials of the CAD spec")
        m = materials[name]
        doc["materials"].append({"name": name, "doubleSided": bool(m.get("double_sided", False)),
                                 "pbrMetallicRoughness": {"baseColorFactor": [*m["color"], 1.0],
                                                          "metallicFactor": m.get("metallic", 0.0),
                                                          "roughnessFactor": m.get("roughness", 0.6)}})
        offsets = np.cumsum([0] + [len(b.positions) for b in bodies])
        pos = np.vstack([b.positions for b in bodies]).astype(np.float32)
        idx = np.concatenate([(b.triangles + o).ravel() for b, o in zip(bodies, offsets, strict=False)])
        prim = {"attributes": {"POSITION": add(pos, "VEC3", 34962)},
                "indices": add(idx.astype(np.uint32), "SCALAR", 34963), "material": len(doc["materials"]) - 1}
        doc["meshes"].append({"name": name, "primitives": [prim]})
        doc["nodes"].append({"name": name, "mesh": len(doc["meshes"]) - 1})
        doc["scenes"][0]["nodes"].append(len(doc["nodes"]) - 1)
    doc["buffers"].append({"byteLength": len(blob)})
    text = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    body = struct.pack("<II", len(text), CHUNK_JSON) + text + struct.pack("<II", len(blob), CHUNK_BIN) + bytes(blob)
    Path(path).write_bytes(GLB_MAGIC + struct.pack("<II", 2, 12 + len(body)) + body)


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
    for group, by_material in classify(bodies, s["rules"]).items():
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
