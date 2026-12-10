import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from beamng.mesh import dae, gltf
from beamng.paths import REPO

VEHICLE_TO_BEAMNG = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
Y_UP_TO_Z_UP = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]])
FRAMES = {"z": VEHICLE_TO_BEAMNG, "y": VEHICLE_TO_BEAMNG @ Y_UP_TO_Z_UP}
DEFAULT_SPEC = Path(__file__).resolve().parent / "meshes.json"
DEFAULT_CREASE_DEG = 30.0
MATERIALS_FILE = "main.materials.json"


@dataclass
class Result:
    vehicle: str
    directory: Path
    meshes: int
    triangles: int
    materials: int
    files: list
    warnings: list = field(default_factory=list)

    @property
    def size(self):
        return sum(path.stat().st_size for path in self.files)

    def summary(self):
        return (f"{self.vehicle}: {self.meshes} meshes, {self.triangles} triangles, "
                f"{self.materials} materials, {self.size} bytes in {len(self.files)} files at {self.directory}")


class MaterialRegistry:
    def __init__(self, prefix):
        self.prefix = prefix
        self.found = {}

    def name_for(self, material, stem):
        base = f"{self.prefix}_mat_{dae.sanitize(material.name)}"
        for name in (base, f"{base}_{dae.sanitize(stem)}"):
            if self.found.setdefault(name, material) == material:
                return name
        raise ValueError(f"Two materials named '{material.name}' in {stem} differ. Rename one of them.")

    def materials(self):
        result, textures = [], {}
        for name, m in sorted(self.found.items()):
            texture_file = None
            if m.texture is not None:
                texture_file = f"{name}.color.png"
                textures[texture_file] = m.texture
            result.append(dae.DaeMaterial(name, m.color, m.metallic, m.roughness, m.double_sided,
                                          m.alpha_mode, m.alpha_cutoff, texture_file))
        return result, textures


def _rotation_between(a, b):
    v, c = np.cross(a, b), float(np.dot(a, b))
    k = np.array([[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]])
    return np.eye(3) + k + k @ k / (1.0 + c)


def spin_alignment(positions, triangles):
    # A wheel is rotationally symmetric, so the axis of its area inertia is the spin axis.
    a, b, c = (positions[triangles[:, i]] for i in range(3))
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    if area.sum() <= 0:
        raise ValueError("the wheel mesh has no area")
    centres = (a + b + c) / 3.0
    centroid = (centres * area[:, None]).sum(0) / area.sum()
    rel = centres - centroid
    values, vectors = np.linalg.eigh((rel * area[:, None]).T @ rel / area.sum())
    if values[1] - values[0] < 0.1 * values[1]:
        raise ValueError("the wheel mesh has no clear spin axis")
    axis = vectors[:, 0] * np.sign(vectors[0, 0])
    rotation = _rotation_between(axis, np.array([1.0, 0.0, 0.0]))
    return centroid, rotation, float(np.degrees(np.arccos(min(1.0, axis[0]))))


def convert_glb(path, mesh_name, frame, registry, crease_deg=DEFAULT_CREASE_DEG, align_spin=False):
    source = gltf.read_glb(path)
    if not source.primitives:
        raise gltf.GltfError(f"{Path(path).name} has no triangle meshes in its scene.")
    blocks = source.blocks
    offsets = np.cumsum([0] + [len(block.positions) for block in blocks])
    placed = [block.positions @ frame.T for block in blocks]
    positions = np.vstack(placed)
    normals = None
    if any(block.normals is not None for block in blocks):
        normals = np.vstack([np.full((len(b.positions), 3), np.nan) if b.normals is None else b.normals
                             for b in blocks]) @ frame.T
    uvs = None
    if any(block.uvs is not None for block in blocks):
        uvs = np.vstack([dae.projected_uvs(p) if b.uvs is None else b.uvs * [1.0, -1.0] + [0.0, 1.0]
                         for b, p in zip(blocks, placed, strict=True)])
    stem = Path(path).stem
    triangles = np.vstack([p.triangles + offsets[p.block] for p in source.primitives])
    notes = list(source.warnings)
    if align_spin:
        # A wheel mesh that is tilted from its axle wobbles when it spins with the hub nodes.
        centre, rotation, tilt = spin_alignment(positions, triangles)
        positions = (positions - centre) @ rotation.T + centre
        if normals is not None:
            normals = normals @ rotation.T
        if tilt > 0.01:
            notes.append(f"{Path(path).name}: turned the wheel {tilt:.2f} deg onto its axle")
    names = [registry.name_for(source.materials[p.material], stem) for p in source.primitives]
    face_names = np.repeat(names, [len(p.triangles) for p in source.primitives])
    mesh = dae.build_mesh(mesh_name, positions, triangles, face_names, vertex_normals=normals,
                          uvs=uvs, crease_deg=crease_deg)
    return mesh, notes


def write_vehicle(out_root, vehicle, meshes, materials, textures):
    directory = Path(out_root) / "vehicles" / vehicle
    directory.mkdir(parents=True, exist_ok=True)
    files = {f"{vehicle}.dae": dae.write_dae(meshes, materials).encode("utf-8"),
             MATERIALS_FILE: dae.materials_json(materials, vehicle).encode("utf-8")}
    files.update(textures)
    written = []
    for name, data in sorted(files.items()):
        path = directory / name
        path.write_bytes(data)
        written.append(path)
    triangles = sum(mesh.triangle_count for mesh in meshes)
    return Result(vehicle, directory, len(meshes), triangles, len(materials), written)


def build_vehicle(spec_path, out_root, parts_dir=None, input_up="z", crease_deg=DEFAULT_CREASE_DEG):
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    vehicle = spec["vehicle"]
    parts = Path(parts_dir) if parts_dir else REPO / spec["source_dir"]
    registry = MaterialRegistry(vehicle)
    meshes, warnings = [], []
    for entry in spec["meshes"]:
        source = parts / entry["source"]
        if not source.is_file():
            raise FileNotFoundError(f"{source} does not exist. The spec names it for mesh {entry['mesh']}.")
        mesh, notes = convert_glb(source, entry["mesh"], FRAMES[input_up], registry, crease_deg,
                                  align_spin=entry.get("spin", False))
        meshes.append(mesh)
        warnings += notes
    names = [mesh.name for mesh in meshes]
    if len(set(names)) != len(names):
        raise ValueError("The spec gives the same mesh name twice. Each mesh name must be unique.")
    materials, textures = registry.materials()
    result = write_vehicle(out_root, vehicle, meshes, materials, textures)
    result.warnings = warnings
    return result
