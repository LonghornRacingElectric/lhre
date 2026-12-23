import io
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from beamng.mesh import chain, dae, gltf, livery
from beamng.paths import REPO

VEHICLE_TO_BEAMNG = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
Y_UP_TO_Z_UP = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]])
FRAMES = {"z": VEHICLE_TO_BEAMNG, "y": VEHICLE_TO_BEAMNG @ Y_UP_TO_Z_UP}
DEFAULT_SPEC = Path(__file__).resolve().parent / "meshes.json"
DRIVER_SPEC = Path(__file__).resolve().parent / "driver_meshes.json"
PIVOT_TOLERANCE_M = 0.002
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
            maps, stage = pbr_maps(name, m, textures)
            result.append(dae.DaeMaterial(name, m.color, m.metallic, m.roughness, m.double_sided,
                                          m.alpha_mode, m.alpha_cutoff, texture_file, stage or None, maps or None))
        return result, textures


def _channels(png):
    from PIL import Image
    image = Image.open(io.BytesIO(png))
    if image.mode.startswith("I"):
        # Pillow clips 16-bit grey to 255 when it converts to RGB, so keep the high byte instead.
        return np.repeat((np.asarray(image).astype(np.uint32) >> 8).astype(np.uint8)[..., None], 3, axis=2)
    return np.asarray(image.convert("RGB"))


def _grey_png(channel):
    from PIL import Image
    out = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(channel), "L").save(out, "PNG", optimize=True)
    return out.getvalue()


def _eight_bit(png):
    # Stock BeamNG textures are 8-bit, so 16-bit maps such as ambientCG's are cut to 8 bits.
    if png[24] != 16:
        return png
    from PIL import Image
    out = io.BytesIO()
    Image.fromarray(_channels(png)).save(out, "PNG", optimize=True)
    return out.getvalue()


def pbr_maps(name, material, textures):
    maps, stage = {}, {}
    if material.normal_texture is not None:
        # A tiling detail map, such as a fabric weave, can serve more than one material from one file.
        normal = _eight_bit(material.normal_texture)
        maps["normalMap"] = next((k for k, v in textures.items() if k.endswith(".normal.png") and v == normal),
                                 f"{name}.normal.png")
        textures[maps["normalMap"]] = normal
        if material.normal_scale != 1.0:
            stage["normalMapStrength"] = material.normal_scale
    grey = []
    if material.metallic_roughness_texture is not None:
        rgb = _channels(material.metallic_roughness_texture)
        grey += [("roughnessMap", "r", rgb[..., 1], "roughnessFactor", material.roughness),
                 ("metallicMap", "m", rgb[..., 2], "metallicFactor", material.metallic)]
    if material.occlusion_texture is not None:
        grey.append(("ambientOcclusionMap", "ao", _channels(material.occlusion_texture)[..., 0], None, 1.0))
    for key, tag, channel, factor, scale in grey:
        # BeamNG has no factor for the occlusion, so a uniform map is left out only when it is white.
        if channel.min() == channel.max() and (factor or channel.flat[0] == 255):
            if factor:
                stage[factor] = round(scale * float(channel.flat[0]) / 255.0, 4)
            continue
        maps[key] = f"{name}_{tag}.data.png"
        textures[maps[key]] = _grey_png(channel)
    if material.clearcoat is not None:
        stage["clearCoatFactor"], stage["clearCoatRoughnessFactor"] = material.clearcoat
    return maps, stage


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


def prop_basis(column):
    # A prop turns about local z of the frame of its nodes: idRef at the pivot, idX on local x, idY on local z.
    # Here local z is the axis and local x points left, or forward for an axis across the car. The mesh is written
    # in that frame.
    ez = np.asarray(column["axis"], dtype=float)
    ez /= np.linalg.norm(ez)
    ref = np.array([0.0, 1.0, 0.0]) if abs(ez[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    ex = ref - (ref @ ez) * ez
    ex /= np.linalg.norm(ex)
    return np.asarray(column["point_m"], dtype=float), np.stack([ex, np.cross(ez, ex), ez])


def prop_spec(spec, key):
    # An animated part turns about its own pivot, in the node frame that it names. The frame gives the axis.
    if key in spec.get("animations", {}):
        anim = spec["animations"][key]
        frame = spec[anim["frame"]] if anim["frame"] == "steering_column" else spec["frames"][anim["frame"]]
        return {"point_m": anim["point_m"], "axis": frame["axis"]}
    return spec[key]


def convert_glb(path, mesh_name, frame, registry, crease_deg=DEFAULT_CREASE_DEG, align_spin=False, prop=None,
                uv_map=None, nodes=None, pbr=False):
    source = gltf.read_glb(path, nodes=nodes, pbr=pbr)
    if not source.primitives:
        raise gltf.GltfError(f"{Path(path).name} has no triangle meshes in its scene.")
    blocks = source.blocks
    offsets = np.cumsum([0] + [len(block.positions) for block in blocks])
    if uv_map is not None:
        # uv_map takes positions in the vehicle frame.
        to_vehicle = VEHICLE_TO_BEAMNG.T @ frame
        blocks = [gltf.VertexBlock(b.positions, b.normals, uv_map(b.positions @ to_vehicle.T)) for b in blocks]
    shift = np.zeros(3)
    if prop is not None:
        # The prop mesh is in its node frame, with the pivot at the origin.
        point, basis = prop_basis(prop)
        frame = basis @ VEHICLE_TO_BEAMNG.T @ frame
        shift = -basis @ point
    placed = [block.positions @ frame.T + shift for block in blocks]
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


SCREEN_LIFT = 0.0005
SCREEN_MAX_LIFT = 0.015


def _ray_hits(origins, direction, positions, triangles):
    # Distances along `direction` from each origin to every triangle it crosses (Moller-Trumbore).
    a, b, c = (positions[triangles[:, i]] for i in range(3))
    e1, e2 = b - a, c - a
    q = np.cross(direction, e2)
    det = np.einsum("ij,ij->i", e1, q)
    ok = np.abs(det) > 1e-12
    e1, e2, a, q, det = e1[ok], e2[ok], a[ok], q[ok], det[ok]
    hits = []
    for o in origins:
        s = o - a
        u = np.einsum("ij,ij->i", s, q) / det
        r = np.cross(s, e1)
        v = (r @ direction) / det
        t = np.einsum("ij,ij->i", e2, r) / det
        hits.append(t[(u >= 0) & (v >= 0) & (u + v <= 1)])
    return np.concatenate(hits) if hits else np.zeros(0)


def screen_quad(path, frame, toward, material, mesh_name, clear=()):
    # A display face becomes one quad with UVs over the whole page, so an HTML texture fills it.
    source = gltf.read_glb(path)
    p = np.vstack([b.positions for b in source.blocks]) @ frame.T
    centre = (p.min(axis=0) + p.max(axis=0)) / 2
    _, _, axes = np.linalg.svd(p - centre, full_matrices=False)
    width, height, normal = axes
    toward = np.asarray(toward, dtype=float) @ frame.T
    normal = normal if normal @ toward > 0 else -normal
    up = np.array([0.0, 0.0, 1.0])
    height = height if height @ up > 0 else -height
    width = np.cross(height, normal)
    half_w = np.abs((p - centre) @ width).max()
    half_h = np.abs((p - centre) @ height).max()
    front = ((p - centre) @ normal).max()
    # The CAD puts the active area behind the glass, so the quad goes in front of the meshes in `clear`.
    # A dense grid, because the glass need not be parallel to the active area.
    samples = [centre + normal * front + a * half_w * width + c * half_h * height
               for a in np.linspace(-0.95, 0.95, 9) for c in np.linspace(-0.95, 0.95, 7)]
    for other in clear:
        glass = gltf.read_glb(other)
        for prim in glass.primitives:
            t = _ray_hits(np.array(samples), normal, glass.blocks[prim.block].positions @ frame.T, prim.triangles)
            t = t[(t > 0) & (t <= SCREEN_MAX_LIFT)]
            if len(t):
                front = max(front, float(((p - centre) @ normal).max() + t.max()))
    face = centre + normal * (front + SCREEN_LIFT)
    corners = np.array([face - half_w * width - half_h * height, face + half_w * width - half_h * height,
                        face + half_w * width + half_h * height, face - half_w * width + half_h * height])
    # COLLADA puts v = 0 at the bottom of the image.
    uvs = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]])
    triangles = np.array([[0, 1, 2], [0, 2, 3]])
    normals = np.tile(normal, (4, 1))
    mesh = dae.build_mesh(mesh_name, corners, triangles, [material, material], vertex_normals=normals, uvs=uvs)
    return mesh, {"width_m": float(2 * half_w), "height_m": float(2 * half_h)}


def write_vehicle(out_root, vehicle, meshes, materials, textures, dae_name=None, materials_file=MATERIALS_FILE,
                  screens=()):
    directory = Path(out_root) / "vehicles" / vehicle
    directory.mkdir(parents=True, exist_ok=True)
    # A screen material has no entry here: the cockpit generator writes it with the HTML texture.
    files = {f"{dae_name or vehicle}.dae": dae.write_dae(meshes, materials).encode("utf-8"),
             materials_file: dae.materials_json([m for m in materials if m.name not in screens], vehicle)
             .encode("utf-8")}
    files.update(textures)
    written = []
    for name, data in sorted(files.items()):
        path = directory / name
        path.write_bytes(data)
        written.append(path)
    triangles = sum(mesh.triangle_count for mesh in meshes)
    return Result(vehicle, directory, len(meshes), triangles, len(materials), written)


def uv_map(spec, entry):
    if "uvs" not in entry:
        return None
    if entry["uvs"] != "chain":
        raise ValueError(f"{entry['mesh']}: unknown uvs '{entry['uvs']}'. The only one is 'chain'.")
    return lambda positions: chain.uvs(positions, spec["chain"])


def check_pivots(spec, path):
    extras = gltf.read_node_extras(path)
    problems = []
    for entry in spec["meshes"]:
        if "prop" not in entry or not entry.get("nodes"):
            continue
        point = extras.get(entry["nodes"][0], {}).get("lhr_point")
        want = prop_spec(spec, entry["prop"])["point_m"]
        if point is not None and np.linalg.norm(np.subtract(point, want)) > PIVOT_TOLERANCE_M:
            problems.append(f"{entry['mesh']}: the GLB pivot {point} is not the spec pivot {want}")
    if problems:
        raise ValueError(f"{Path(path).name} does not match {spec.get('dae', spec['vehicle'])}: " + "; ".join(problems)
                         + ". Update the pivots in the spec, and the arm and head poses with them.")


def build_vehicle(spec_path, out_root, parts_dir=None, input_up="z", crease_deg=DEFAULT_CREASE_DEG, glb=None):
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    vehicle = spec["vehicle"]
    parts = Path(parts_dir) if parts_dir else REPO / spec["source_dir"]
    registry = MaterialRegistry(spec.get("material_prefix", vehicle))
    meshes, warnings, screens = [], [], []
    if glb is not None:
        if not Path(glb).is_file():
            raise FileNotFoundError(f"{glb} does not exist.")
        check_pivots(spec, glb)
    for entry in spec["meshes"]:
        source = Path(glb) if glb is not None else parts / entry["source"]
        if not source.is_file():
            if entry.get("optional"):
                # An optional part, such as the side wings, needs a Blender build that splits it out.
                warnings.append(f"{entry['mesh']}: optional, {source.name} is not in this build")
                continue
            raise FileNotFoundError(f"{source} does not exist. The spec names it for mesh {entry['mesh']}.")
        if "screen" in entry:
            screen = entry["screen"]
            mesh, size = screen_quad(source, FRAMES[input_up], screen["toward"], screen["material"], entry["mesh"],
                                     [parts / c for c in screen.get("clear", [])])
            screens.append((screen["material"], size))
            notes = [f"{entry['mesh']}: screen {size['width_m'] * 1000:.0f} x {size['height_m'] * 1000:.0f} mm"]
        else:
            mesh, notes = convert_glb(source, entry["mesh"], FRAMES[input_up], registry, crease_deg,
                                      align_spin=entry.get("spin", False),
                                      prop=prop_spec(spec, entry["prop"]) if "prop" in entry else None,
                                      uv_map=uv_map(spec, entry), nodes=entry.get("nodes"),
                                      pbr=spec.get("pbr", False))
        meshes.append(mesh)
        warnings += notes
    names = [mesh.name for mesh in meshes]
    if len(set(names)) != len(names):
        raise ValueError("The spec gives the same mesh name twice. Each mesh name must be unique.")
    # Faces with a livery material get UV1, the UV set of the skins (livery/panels.json).
    meshes = [livery.add_mesh_uvs(mesh, registry.prefix, materials=set(registry.found)) for mesh in meshes]
    materials, textures = registry.materials()
    # The game look of the materials: maps, clear coat, photo colours and the wheel markings (mesh/finish.json).
    from beamng.mesh import finish
    meshes, materials, textures = finish.apply(meshes, materials, textures, vehicle, registry.prefix,
                                                 VEHICLE_TO_BEAMNG)
    # The screen material comes from the cockpit generator, which gives it the HTML texture.
    materials += [dae.DaeMaterial(name, (0.0, 0.0, 0.0, 1.0), 0.0, 0.3) for name, _ in screens]
    result = write_vehicle(out_root, vehicle, meshes, materials, textures, spec.get("dae"),
                           spec.get("materials_file", MATERIALS_FILE), {name for name, _ in screens})
    result.warnings = warnings
    return result
