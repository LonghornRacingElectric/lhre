import base64
import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import numpy as np

GLB_MAGIC = b"glTF"
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
TRIANGLES = 4

COMPONENT_DTYPES = {5120: "<i1", 5121: "<u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
NORMALIZED_SCALE = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}
TYPE_SIZES = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
MODE_NAMES = {0: "POINTS", 1: "LINES", 2: "LINE_LOOP", 3: "LINE_STRIP",
              5: "TRIANGLE_STRIP", 6: "TRIANGLE_FAN"}
COMPRESSION = ("KHR_draco_mesh_compression", "EXT_meshopt_compression")
HANDLED_REQUIRED = {"KHR_mesh_quantization"}
IGNORED_TEXTURES = ("normalTexture", "occlusionTexture", "emissiveTexture")


class GltfError(ValueError):
    pass


@dataclass(frozen=True)
class Material:
    name: str
    color: tuple = (1.0, 1.0, 1.0, 1.0)
    metallic: float = 1.0
    roughness: float = 1.0
    double_sided: bool = False
    alpha_mode: str = "OPAQUE"
    alpha_cutoff: float = 0.5
    texture: bytes | None = None
    # Read only with pbr. The metallic-roughness map has roughness in G and metallic in B, occlusion is in R.
    normal_texture: bytes | None = None
    normal_scale: float = 1.0
    metallic_roughness_texture: bytes | None = None
    occlusion_texture: bytes | None = None
    clearcoat: tuple | None = None


@dataclass
class VertexBlock:
    positions: np.ndarray
    normals: np.ndarray | None
    uvs: np.ndarray | None


@dataclass
class Primitive:
    block: int
    material: int
    triangles: np.ndarray


@dataclass
class Gltf:
    path: Path
    materials: list = field(default_factory=list)
    blocks: list = field(default_factory=list)
    primitives: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def read_glb(path, nodes=None, pbr=False):
    path = Path(path)
    data = path.read_bytes()
    doc, binary = _split_glb(path, data)
    _check_extensions(path, doc)
    reader = _Reader(path, doc, _load_buffers(path, doc, binary), nodes, pbr)
    return reader.read()


def read_node_extras(path):
    path = Path(path)
    doc, _ = _split_glb(path, path.read_bytes())
    return {n["name"]: n.get("extras", {}) for n in doc.get("nodes", []) if "name" in n}


def _split_glb(path, data):
    if len(data) < 20 or data[:4] != GLB_MAGIC:
        raise GltfError(f"{path.name} is not a binary glTF (GLB) file.")
    version, length = struct.unpack_from("<II", data, 4)
    if version != 2:
        raise GltfError(f"{path.name} is glTF version {version}. Only version 2 is supported.")
    if length > len(data):
        raise GltfError(f"{path.name} is truncated: the header says {length} bytes, the file has {len(data)}.")
    offset, doc, binary = 12, None, None
    while offset + 8 <= length:
        size, kind = struct.unpack_from("<II", data, offset)
        chunk = data[offset + 8:offset + 8 + size]
        if kind == CHUNK_JSON and doc is None:
            doc = json.loads(chunk.decode("utf-8"))
        elif kind == CHUNK_BIN and binary is None:
            binary = chunk
        offset += 8 + size
    if doc is None:
        raise GltfError(f"{path.name} has no JSON chunk.")
    return doc, binary


def _check_extensions(path, doc):
    used = set(doc.get("extensionsUsed", [])) | set(doc.get("extensionsRequired", []))
    for name in COMPRESSION:
        if name in used:
            raise GltfError(f"{path.name} uses {name}. This tool cannot read compressed meshes. "
                            "Export the GLB again without mesh compression.")
    unknown = sorted(set(doc.get("extensionsRequired", [])) - HANDLED_REQUIRED)
    if unknown:
        raise GltfError(f"{path.name} requires glTF extensions that this tool does not support: "
                        f"{', '.join(unknown)}.")


def _load_buffers(path, doc, binary):
    buffers = []
    for index, buffer in enumerate(doc.get("buffers", [])):
        uri = buffer.get("uri")
        if uri is None:
            if index != 0 or binary is None:
                raise GltfError(f"{path.name}: buffer {index} has no URI and no GLB binary chunk.")
            buffers.append(binary)
        else:
            buffers.append(_read_uri(path, uri))
    return buffers


def _read_uri(path, uri):
    if uri.startswith("data:"):
        header, _, payload = uri.partition(",")
        if not header.endswith(";base64"):
            raise GltfError(f"{path.name}: a data URI is not base64.")
        return base64.b64decode(payload)
    return (path.parent / unquote(uri)).read_bytes()


def _node_matrix(node):
    if "matrix" in node:
        return np.array(node["matrix"], dtype=float).reshape(4, 4).T
    x, y, z, w = (float(v) for v in node.get("rotation", (0.0, 0.0, 0.0, 1.0)))
    norm = np.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / norm, y / norm, z / norm, w / norm
    rotation = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])
    matrix = np.eye(4)
    matrix[:3, :3] = rotation * np.array(node.get("scale", (1.0, 1.0, 1.0)), dtype=float)
    matrix[:3, 3] = node.get("translation", (0.0, 0.0, 0.0))
    return matrix


class _Reader:
    def __init__(self, path, doc, buffers, names=None, pbr=False):
        self.path = path
        self.doc = doc
        self.buffers = buffers
        self.names = None if names is None else set(names)
        self.pbr = pbr
        self.result = Gltf(path)
        self.material_slots = {}

    def read(self):
        for mesh_index, world in self._instances():
            self._read_mesh(mesh_index, world)
        return self.result

    def _instances(self):
        nodes = self.doc.get("nodes", [])
        scenes = self.doc.get("scenes")
        if scenes:
            roots = scenes[self.doc.get("scene", 0)].get("nodes", [])
        else:
            children = {c for node in nodes for c in node.get("children", [])}
            roots = [i for i in range(len(nodes)) if i not in children]
        found, seen, named = [], set(), set()
        stack = [(index, np.eye(4), self.names is None) for index in reversed(roots)]
        while stack:
            index, parent, wanted = stack.pop()
            if index in seen:
                raise GltfError(f"{self.path.name}: node {index} appears twice in the scene graph.")
            seen.add(index)
            node = nodes[index]
            world = parent @ _node_matrix(node)
            if self.names is not None and node.get("name") in self.names:
                wanted = True
                named.add(node["name"])
            if "mesh" in node and wanted:
                found.append((node["mesh"], world))
            stack.extend((child, world, wanted) for child in reversed(node.get("children", [])))
        if self.names is not None and named != self.names:
            raise GltfError(f"{self.path.name} has no scene node named {', '.join(sorted(self.names - named))}.")
        return found



    def _read_mesh(self, mesh_index, world):
        mesh = self.doc["meshes"][mesh_index]
        linear = world[:3, :3]
        mirrored = np.linalg.det(linear) < 0
        blocks = {}
        for number, primitive in enumerate(mesh.get("primitives", [])):
            label = f"{self.path.name}: mesh '{mesh.get('name', mesh_index)}' primitive {number}"
            mode = primitive.get("mode", TRIANGLES)
            if mode != TRIANGLES:
                raise GltfError(f"{label} uses mode {MODE_NAMES.get(mode, mode)}. "
                                "Only TRIANGLES is supported. Export the mesh as triangles.")
            attributes = primitive.get("attributes", {})
            if "POSITION" not in attributes:
                raise GltfError(f"{label} has no POSITION attribute.")
            key = (attributes["POSITION"], attributes.get("NORMAL"), attributes.get("TEXCOORD_0"))
            if key not in blocks:
                blocks[key] = len(self.result.blocks)
                self.result.blocks.append(self._read_block(attributes, world, linear))
            count = len(self.result.blocks[blocks[key]].positions)
            if "indices" in primitive:
                indices = self._accessor(primitive["indices"]).ravel().astype(np.int64)
            else:
                indices = np.arange(count, dtype=np.int64)
            if len(indices) % 3:
                raise GltfError(f"{label} has {len(indices)} indices, which is not a multiple of 3.")
            if len(indices) and (indices.min() < 0 or indices.max() >= count):
                raise GltfError(f"{label} has an index outside its {count} vertices.")
            triangles = indices.reshape(-1, 3)
            if mirrored:
                triangles = triangles[:, [0, 2, 1]]
            material = self._material_slot(primitive.get("material"))
            self.result.primitives.append(Primitive(blocks[key], material, triangles))

    def _read_block(self, attributes, world, linear):
        positions = self._accessor(attributes["POSITION"]).astype(float)
        positions = positions @ linear.T + world[:3, 3]
        normals = None
        if "NORMAL" in attributes:
            normals = self._accessor(attributes["NORMAL"]).astype(float) @ np.linalg.inv(linear)
            length = np.linalg.norm(normals, axis=1, keepdims=True)
            normals = np.divide(normals, length, out=np.zeros_like(normals), where=length > 0)
        uvs = None
        if "TEXCOORD_0" in attributes:
            uvs = self._accessor(attributes["TEXCOORD_0"]).astype(float)
        return VertexBlock(positions, normals, uvs)

    def _accessor(self, index):
        accessor = self.doc["accessors"][index]
        if "sparse" in accessor:
            raise GltfError(f"{self.path.name}: accessor {index} is sparse. Sparse accessors are not "
                            "supported. Export the GLB again without them.")
        kind = accessor["componentType"]
        dtype = np.dtype(COMPONENT_DTYPES[kind])
        width = TYPE_SIZES[accessor["type"]]
        count = accessor["count"]
        if count == 0 or "bufferView" not in accessor:
            return np.zeros((count, width), dtype=dtype)
        view = self.doc["bufferViews"][accessor["bufferView"]]
        data = self.buffers[view["buffer"]]
        start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
        stride = view.get("byteStride") or dtype.itemsize * width
        end = start + stride * (count - 1) + dtype.itemsize * width
        if end > view.get("byteOffset", 0) + view["byteLength"] or end > len(data):
            raise GltfError(f"{self.path.name}: accessor {index} reads past the end of its buffer.")
        values = np.ndarray((count, width), dtype=dtype, buffer=data, offset=start,
                            strides=(stride, dtype.itemsize)).copy()
        if accessor.get("normalized") and kind in NORMALIZED_SCALE:
            values = np.maximum(values / NORMALIZED_SCALE[kind], -1.0)
        return values

    def _material_slot(self, index):
        if index not in self.material_slots:
            self.material_slots[index] = len(self.result.materials)
            self.result.materials.append(self._material(index))
        return self.material_slots[index]

    def _material(self, index):
        if index is None:
            return Material("default")
        source = self.doc["materials"][index]
        name = source.get("name") or f"unnamed_{index}"
        pbr = source.get("pbrMetallicRoughness", {})
        read = ("normalTexture", "occlusionTexture") if self.pbr else ()
        for key in IGNORED_TEXTURES:
            if key in source and key not in read:
                self.result.warnings.append(f"{self.path.name}: material '{name}' {key} is ignored.")
        if "metallicRoughnessTexture" in pbr and not self.pbr:
            self.result.warnings.append(
                f"{self.path.name}: material '{name}' metallicRoughnessTexture is ignored.")
        texture = None
        if "baseColorTexture" in pbr:
            texture = self._texture(name, pbr["baseColorTexture"], "base colour")
        extra = {}
        if self.pbr:
            normal = source.get("normalTexture")
            coat = source.get("extensions", {}).get("KHR_materials_clearcoat")
            extra = {
                "normal_texture": self._texture(name, normal, "normal") if normal else None,
                "normal_scale": float(normal.get("scale", 1.0)) if normal else 1.0,
                "metallic_roughness_texture": (self._texture(name, pbr["metallicRoughnessTexture"], "metallic-roughness")
                                               if "metallicRoughnessTexture" in pbr else None),
                "occlusion_texture": (self._texture(name, source["occlusionTexture"], "occlusion")
                                      if "occlusionTexture" in source else None),
                "clearcoat": ((float(coat.get("clearcoatFactor", 0.0)), float(coat.get("clearcoatRoughnessFactor", 0.0)))
                              if coat else None),
            }
        return Material(
            name=name,
            color=tuple(float(v) for v in pbr.get("baseColorFactor", (1.0, 1.0, 1.0, 1.0))),
            metallic=float(pbr.get("metallicFactor", 1.0)),
            roughness=float(pbr.get("roughnessFactor", 1.0)),
            double_sided=bool(source.get("doubleSided", False)),
            alpha_mode=source.get("alphaMode", "OPAQUE"),
            alpha_cutoff=float(source.get("alphaCutoff", 0.5)),
            texture=texture,
            **extra,
        )

    def _texture(self, name, info, kind):
        if info.get("texCoord", 0) != 0 or "extensions" in info:
            self.result.warnings.append(f"{self.path.name}: material '{name}' {kind} texture "
                                        "uses a second UV set or a transform. The tool ignores the texture.")
            return None
        image = self.doc["images"][self.doc["textures"][info["index"]]["source"]]
        if "bufferView" in image:
            view = self.doc["bufferViews"][image["bufferView"]]
            start = view.get("byteOffset", 0)
            data = bytes(self.buffers[view["buffer"]][start:start + view["byteLength"]])
        else:
            data = _read_uri(self.path, image["uri"])
        if not data.startswith(PNG_MAGIC):
            mime = image.get("mimeType", "non-PNG")
            raise GltfError(f"{self.path.name}: material '{name}' has a {mime} {kind} texture. "
                            "Only PNG textures are supported. Export the textures as PNG.")
        return data
