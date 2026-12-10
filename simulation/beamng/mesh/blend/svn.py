import json
import re
import struct
from pathlib import Path

import numpy as np

from beamng.mesh.blend.rules import SVN_PREFIX
from beamng.mesh.gltf import CHUNK_BIN, CHUNK_JSON, COMPONENT_DTYPES, GLB_MAGIC, TYPE_SIZES, _node_matrix

Z_UP_TO_Y_UP = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])


class SvnError(ValueError):
    pass


def read_glb(path):
    path = Path(path)
    with path.open("rb") as f:
        magic, version, length = struct.unpack("<4sII", f.read(12))
        if magic != GLB_MAGIC or version != 2:
            raise SvnError(f"{path.name} is not a version 2 GLB file")
        size, kind = struct.unpack("<II", f.read(8))
        if kind != CHUNK_JSON:
            raise SvnError(f"{path.name}: the first chunk is not JSON")
        doc = json.loads(f.read(size))
        size, kind = struct.unpack("<II", f.read(8))
        if kind != CHUNK_BIN:
            raise SvnError(f"{path.name}: the second chunk is not binary")
        offset = f.tell()
    return doc, np.memmap(path, dtype=np.uint8, mode="r", offset=offset, shape=(size,))


def accessor(doc, buf, index):
    a = doc["accessors"][index]
    view = doc["bufferViews"][a["bufferView"]]
    dtype = np.dtype(COMPONENT_DTYPES[a["componentType"]])
    width = TYPE_SIZES[a["type"]]
    start = view.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = view.get("byteStride") or dtype.itemsize * width
    count = a["count"]
    raw = np.lib.stride_tricks.as_strided(buf[start:], shape=(count, dtype.itemsize * width), strides=(stride, 1))
    return np.ascontiguousarray(raw).view(dtype).reshape(count, width).astype(np.float64 if width > 1 else np.int64)


def mesh_nodes(doc):
    nodes = doc["nodes"]
    roots = doc["scenes"][doc.get("scene", 0)]["nodes"]
    out = []
    stack = [(i, np.eye(4)) for i in reversed(roots)]
    while stack:
        i, parent = stack.pop()
        world = parent @ _node_matrix(nodes[i])
        if "mesh" in nodes[i]:
            out.append({"node": i, "name": nodes[i].get("name", f"node {i}"), "mesh": nodes[i]["mesh"], "world": world})
        stack.extend((c, world) for c in reversed(nodes[i].get("children", [])))
    return out


def select(nodes, imports):
    picked = {}
    for imp in imports:
        if imp["group"] == "drop":
            continue
        rx = re.compile(imp["node"])
        found = [n for n in nodes if rx.search(n["name"])]
        if not found:
            raise SvnError(f"import {imp['id']}: no GLB node matches {imp['node']!r}")
        picked[imp["id"]] = found
    return picked


def to_scene(vehicle_points, rotation, translation):
    # The plan maps scene to vehicle by p = R s + t, so a vehicle point sits at R^T (p - t) in the scene.
    return (np.asarray(vehicle_points, dtype=float) - translation) @ np.asarray(rotation, dtype=float)


def node_geometry(doc, buf, node, rotation, translation):
    world = node["world"]
    linear = world[:3, :3]
    normal_matrix = np.linalg.inv(linear).T
    parts = []
    for prim in doc["meshes"][node["mesh"]]["primitives"]:
        if prim.get("mode", 4) != 4:
            raise SvnError(f"node {node['name']}: only triangle primitives are supported")
        attrs = prim["attributes"]
        pos = accessor(doc, buf, attrs["POSITION"]) @ linear.T + world[:3, 3]
        pos = to_scene(pos, rotation, translation) @ Z_UP_TO_Y_UP.T
        nrm = None
        if "NORMAL" in attrs:
            nrm = accessor(doc, buf, attrs["NORMAL"]) @ normal_matrix.T
            nrm = (nrm @ np.asarray(rotation, dtype=float)) @ Z_UP_TO_Y_UP.T
            nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
        idx = accessor(doc, buf, prim["indices"]).ravel() if "indices" in prim else np.arange(len(pos))
        if np.linalg.det(linear) < 0:
            idx = idx.reshape(-1, 3)[:, [0, 2, 1]].ravel()
        parts.append((pos, nrm, idx))
    return parts


def write_glb(path, meshes):
    doc = {"asset": {"version": "2.0", "generator": "beamng.mesh.blend.svn"}, "scene": 0, "scenes": [{"nodes": []}],
           "nodes": [], "meshes": [], "materials": [], "accessors": [], "bufferViews": [], "buffers": []}
    blob = bytearray()

    def add(array, kind, target):
        data = np.ascontiguousarray(array).tobytes()
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob.extend(data + b"\0" * (-len(data) % 4))
        acc = {"bufferView": len(doc["bufferViews"]) - 1, "count": len(array), "type": kind,
               "componentType": 5125 if array.dtype == np.uint32 else 5126}
        if kind == "VEC3" and acc["componentType"] == 5126:
            acc["min"], acc["max"] = array.min(axis=0).tolist(), array.max(axis=0).tolist()
        doc["accessors"].append(acc)
        return len(doc["accessors"]) - 1

    for name, material, parts in meshes:
        if material not in [m["name"] for m in doc["materials"]]:
            doc["materials"].append({"name": material, "pbrMetallicRoughness": {"metallicFactor": 0.0}})
        mat_index = [m["name"] for m in doc["materials"]].index(material)
        prims = []
        for pos, nrm, idx in parts:
            attrs = {"POSITION": add(pos.astype(np.float32), "VEC3", 34962)}
            if nrm is not None:
                attrs["NORMAL"] = add(nrm.astype(np.float32), "VEC3", 34962)
            prims.append({"attributes": attrs, "indices": add(idx.astype(np.uint32), "SCALAR", 34963),
                          "material": mat_index})
        doc["meshes"].append({"name": name, "primitives": prims})
        doc["nodes"].append({"name": name, "mesh": len(doc["meshes"]) - 1})
        doc["scenes"][0]["nodes"].append(len(doc["nodes"]) - 1)
    doc["buffers"].append({"byteLength": len(blob)})
    text = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    body = struct.pack("<II", len(text), CHUNK_JSON) + text + struct.pack("<II", len(blob), CHUNK_BIN) + bytes(blob)
    Path(path).write_bytes(GLB_MAGIC + struct.pack("<II", 2, 12 + len(body)) + body)


def extract(glb, imports, rotation, translation, out_path):
    doc, buf = read_glb(glb)
    picked = select(mesh_nodes(doc), imports)
    meshes, summary = [], {}
    for imp_id, nodes in picked.items():
        summary[imp_id] = []
        for k, node in enumerate(nodes):
            parts = node_geometry(doc, buf, node, rotation, translation)
            meshes.append((f"{SVN_PREFIX}:{imp_id}:{k}", f"{SVN_PREFIX}_{imp_id}", parts))
            summary[imp_id].append({"node": node["name"], "tris": int(sum(len(p[2]) for p in parts) // 3)})
    write_glb(out_path, meshes)
    return summary
