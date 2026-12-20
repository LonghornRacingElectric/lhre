"""Livery skins for the Orion mod.

The team's livery artwork goes on the body panels through a second UV set (UV1). Each panel takes one planar
projection from the view that its artwork was drawn in. The artwork of all panels shares one atlas layout, so
every skin uses the same UV1. The skin uses BeamNG's own mechanism: a paint_design part with a globalSkin, and a
material named `<material>.skin.<skin>` that the game uses in place of `<material>` when that skin is on.
"""
import json
import math
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

LIVERY_DIR = Path(__file__).resolve().parent.parent / "livery"
SPEC = LIVERY_DIR / "panels.json"
FRAME_COLOUR = LIVERY_DIR / "frame_colour.json"
# Same as vehicle.VEHICLE_TO_BEAMNG. vehicle.py imports this module, so it is repeated here.
VEHICLE_TO_BEAMNG = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
# Image x and image y (down) of each view, in the vehicle frame (x forward, y left, z up).
VIEWS = {
    "left": ((-1, 0, 0), (0, 0, -1)), "right": ((1, 0, 0), (0, 0, -1)),
    "top": ((0, -1, 0), (-1, 0, 0)), "bottom": ((0, 1, 0), (-1, 0, 0)),
    # From above, read by someone in front of the car: the car number on the nose, the front wing.
    "top_front": ((0, 1, 0), (1, 0, 0)),
    "front": ((0, 1, 0), (0, 0, -1)), "rear": ((0, -1, 0), (0, 0, -1)),
}
# The top-left square of the atlas stays clear. Faces off every panel take UV1 there.
CLEAR_PX = 16
PAD_PX = 8


@dataclass(frozen=True)
class Placement:
    panel: str
    x: int
    y: int
    w: int
    h: int


def load_spec(path=SPEC):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def srgb_to_linear(c):
    c = np.asarray(c, dtype=float) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def frame_colour(path=FRAME_COLOUR):
    """The frame target of part_rules.json from its source: linear base colour, metallic and roughness."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    linear = [round(float(v), 4) for v in srgb_to_linear(data["srgb"])]
    return {"base_color": [*linear, 1.0], "metallic": data["metallic"], "roughness": data["roughness"]}


def view_axes(panel):
    """Image x and image y (down) of a panel: its named view, or its own "axes" for a sloped panel."""
    u, v = panel["axes"] if "axes" in panel else VIEWS[panel["view"]]
    u, v = np.array(u, dtype=float), np.array(v, dtype=float)
    return u / np.linalg.norm(u), v / np.linalg.norm(v)


def select_faces(centres, normals, panel):
    """Faces of one panel: the centre is inside the box and the normal is near the panel normal."""
    box = np.asarray(panel["box"], dtype=float)
    inside = np.all((centres >= box[:, 0]) & (centres <= box[:, 1]), axis=1)
    facing = normals @ np.asarray(panel["normal"], dtype=float) >= panel.get("min_dot", 0.5)
    return inside & facing


def yielded(centres, normals, spec, panel, material):
    """Faces that a panel leaves to later panels: inside its "yield" box, and selected by a panel that it names.

    The nose side vinyl wraps over the shoulder onto the top face of the nose cone. So the top panel leaves the
    shoulder to the side panels, but only near the rear, where the top artwork has no ink at the edges.
    """
    rule = panel.get("yield")
    if not rule:
        return np.zeros(len(centres), dtype=bool)
    box = np.asarray(rule["box"], dtype=float)
    inside = np.all((centres >= box[:, 0]) & (centres <= box[:, 1]), axis=1)
    others = np.zeros(len(centres), dtype=bool)
    for name in rule["to"]:
        other = spec["panels"][name]
        if material in other.get("materials", spec["materials"]):
            others |= select_faces(centres, normals, other)
    return inside & others


def _lscm(verts, faces):
    """Least squares conformal map (Levy et al. 2002) of one connected surface. Returns 2D vertex coordinates."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import lsqr
    p0, p1, p2 = verts[faces[:, 0]], verts[faces[:, 1]], verts[faces[:, 2]]
    e1, e2 = p1 - p0, p2 - p0
    normal = np.cross(e1, e2)
    double_area = np.linalg.norm(normal, axis=1)
    keep = double_area > 1e-12
    faces, e1, e2, normal, double_area = faces[keep], e1[keep], e2[keep], normal[keep], double_area[keep]
    x_axis = e1 / np.linalg.norm(e1, axis=1, keepdims=True)
    y_axis = np.cross(normal / double_area[:, None], x_axis)
    # Local 2D coordinates of the three corners, then W_j = q_k - q_i for each corner j, as in the paper.
    q = np.stack([np.zeros((len(faces), 2)), np.stack([np.linalg.norm(e1, axis=1), np.zeros(len(faces))], 1),
                  np.stack([(e2 * x_axis).sum(1), (e2 * y_axis).sum(1)], 1)], axis=1)
    w = np.stack([q[:, 2] - q[:, 1], q[:, 0] - q[:, 2], q[:, 1] - q[:, 0]], axis=1) / np.sqrt(double_area)[:, None, None]
    n = len(verts)
    # Pin the two vertices farthest apart along the main axis, at their true distance.
    centred = verts - verts.mean(0)
    axis = np.linalg.svd(centred, full_matrices=False)[2][0]
    a, b = int(np.argmin(centred @ axis)), int(np.argmax(centred @ axis))
    pinned = {a: (0.0, 0.0), b: (float(np.linalg.norm(verts[b] - verts[a])), 0.0)}
    free = np.array([i for i in range(n) if i not in pinned])
    column = np.full(n, -1)
    column[free] = np.arange(len(free))
    rows, cols, vals = [], [], []
    rhs = np.zeros(2 * len(faces))
    for corner in range(3):
        vid = faces[:, corner]
        wr, wi = w[:, corner, 0], w[:, corner, 1]
        r = np.arange(len(faces))
        for index, (ur, ui) in pinned.items():
            hit = vid == index
            # Real part: wr*u - wi*v, imaginary part: wi*u + wr*v.
            rhs[r[hit]] -= wr[hit] * ur - wi[hit] * ui
            rhs[len(faces) + r[hit]] -= wi[hit] * ur + wr[hit] * ui
        ok = column[vid] >= 0
        c = column[vid[ok]]
        m = len(free)
        rows += [r[ok], r[ok], len(faces) + r[ok], len(faces) + r[ok]]
        cols += [c, m + c, c, m + c]
        vals += [wr[ok], -wi[ok], wi[ok], wr[ok]]
    matrix = coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                        shape=(2 * len(faces), 2 * len(free))).tocsr()
    solution = lsqr(matrix, rhs, atol=1e-12, btol=1e-12, iter_lim=20000)[0]
    out = np.zeros((n, 2))
    out[free, 0], out[free, 1] = solution[:len(free)], solution[len(free):]
    for index, uv in pinned.items():
        out[index] = uv
    return out


def unwrap(points, panel):
    """True-size flattening of a panel's faces (n, 3, 3), as a vinyl decal lies on the part.

    Each connected surface gets a conformal map, scaled to its true area, then turned and moved to lie best on the
    planar projection of the panel's view. So the artwork keeps the orientation of the view, without the
    foreshortening of a planar projection on a curved panel.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    u, v = view_axes(panel)
    verts, inverse = np.unique(np.round(points.reshape(-1, 3), 6), axis=0, return_inverse=True)
    faces = inverse.reshape(-1, 3)
    planar = np.stack([verts @ u, verts @ v], axis=1)
    # Faces are connected when they share an edge. A face that hangs on one vertex is free to turn and scale in a
    # conformal map, so it gets a surface of its own.
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    owner = np.tile(np.arange(len(faces)), 3)
    _, edge_id = np.unique(edges, axis=0, return_inverse=True)
    order = np.argsort(edge_id, kind="stable")
    same = edge_id[order][1:] == edge_id[order][:-1]
    a_face, b_face = owner[order][1:][same], owner[order][:-1][same]
    graph = coo_matrix((np.ones(len(a_face)), (a_face, b_face)), shape=(len(faces),) * 2)
    count, label = connected_components(graph, directed=False)
    out = np.stack([planar[faces[:, k]] for k in range(3)], axis=1)
    for component in range(count):
        mask = label == component
        if mask.sum() < 2:
            continue
        ids, local = np.unique(faces[mask], return_inverse=True)
        sub = local.reshape(-1, 3)
        flat = _lscm(verts[ids], sub)
        area_3d = np.linalg.norm(np.cross(verts[ids][sub[:, 1]] - verts[ids][sub[:, 0]],
                                          verts[ids][sub[:, 2]] - verts[ids][sub[:, 0]]), axis=1)
        d1, d2 = flat[sub[:, 1]] - flat[sub[:, 0]], flat[sub[:, 2]] - flat[sub[:, 0]]
        area_2d = np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0])
        good = (area_3d > 1e-9) & (area_2d > 1e-12)
        flat *= np.sqrt(np.median(area_3d[good] / area_2d[good])) if good.any() else 1.0
        # Orthogonal Procrustes onto the planar projection. A reflection is allowed: the face winding decides
        # the side of the conformal map, and the view decides the side that the artwork reads from.
        a, b = flat - flat.mean(0), planar[ids] - planar[ids].mean(0)
        left, _, right = np.linalg.svd(a.T @ b)
        placed = a @ (left @ right) + planar[ids].mean(0)
        out[mask] = placed[sub]
    return out


def face_coords(points, panel):
    """Metres along the panel's image x and image y (down) of each corner. points is (n, 3, 3), or any (..., 3)
    for a planar panel."""
    if panel.get("unwrap"):
        return unwrap(np.asarray(points, dtype=float).reshape(-1, 3, 3), panel)
    u, v = view_axes(panel)
    return np.stack([points @ u, points @ v], axis=-1)


def art_pixels(points, spec, panel):
    """Artwork pixel coordinates (x right, y down) of points in the vehicle frame."""
    metres_per_px = spec["art_mm_per_px"] * panel.get("scale", 1.0) / 1000.0
    stretch = np.asarray(panel.get("stretch", [1.0, 1.0]), dtype=float)
    return (face_coords(points, panel) - np.asarray(panel["anchor_m"], dtype=float)) / (metres_per_px * stretch)


def canvas(panel):
    """The panel's texture area in artwork px, relative to the artwork's top-left corner: x0, y0, x1, y1.

    It covers the artwork and every face of the panel, so no face samples a neighbour in the atlas.
    """
    w, h = panel["size_px"]
    return panel.get("canvas_px", [0, 0, w, h])


def pack(sizes, atlas, pad=PAD_PX):
    """Shelf packing of (name, w, h) into a square atlas below the clear square. None when they do not fit."""
    x, y, shelf, out = CLEAR_PX, 0, 0, []
    for name, w, h in sorted(sizes, key=lambda s: (-s[2], s[0])):
        if x + w + 2 * pad > atlas:
            x, y, shelf = 0, y + shelf, 0
        if x + w + 2 * pad > atlas or y + h + 2 * pad > atlas:
            return None
        out.append(Placement(name, x + pad, y + pad, w, h))
        x += w + 2 * pad
        shelf = max(shelf, h + 2 * pad)
    return out


def layout(spec):
    """Atlas placements of every panel, and atlas px per artwork px. The same for every skin."""
    atlas = spec["atlas"]["size"]
    k = spec["atlas"]["max_px_per_art_px"]
    while k >= 0.05:
        sizes = []
        for name, p in spec["panels"].items():
            x0, y0, x1, y1 = canvas(p)
            sizes.append((name, max(1, math.ceil((x1 - x0) * k)), max(1, math.ceil((y1 - y0) * k))))
        placed = pack(sizes, atlas)
        if placed is not None:
            return {p.panel: p for p in placed}, k
        k = round(k - 0.01, 4)
    raise ValueError(f"The panel artwork does not fit a {atlas} px atlas.")


def clear_uv(spec):
    size = spec["atlas"]["size"]
    return np.array([CLEAR_PX / 2.0 / size, 1.0 - CLEAR_PX / 2.0 / size])


def livery_uvs(points, spec, material, placements=None, k=None):
    """UV1 of each triangle corner, and which panel took each face (-1 for none).

    points is (n, 3, 3) in the vehicle frame, all with the material target `material`. The first panel in spec
    order that selects a face takes it. A panel with "materials" takes only faces of those targets. A panel with
    "yield" leaves some faces to the later panels that it names (see `yielded`).
    """
    if placements is None:
        placements, k = layout(spec)
    size = spec["atlas"]["size"]
    normals = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    centres = points.mean(axis=1)
    uv = np.broadcast_to(clear_uv(spec), (len(points), 3, 2)).copy()
    owner = np.full(len(points), -1)
    for index, (name, panel) in enumerate(spec["panels"].items()):
        if material not in panel.get("materials", spec["materials"]):
            continue
        chosen = select_faces(centres, normals, panel) & (owner < 0) & ~yielded(centres, normals, spec, panel, material)
        if not chosen.any():
            continue
        place = placements[name]
        px = (art_pixels(points[chosen], spec, panel) - canvas(panel)[:2]) * k + [place.x, place.y]
        uv[chosen] = np.stack([px[..., 0] / size, 1.0 - px[..., 1] / size], axis=-1)
        owner[chosen] = index
    return uv, owner


def livery_materials(spec, prefix):
    return {f"{prefix}_mat_{t}" for t in spec["materials"]}


def add_mesh_uvs(mesh, prefix, spec=None, materials=None):
    """A copy of a DaeMesh with UV1, or the mesh itself when no face has a livery material.

    The UV index of each corner becomes an index into unique (UV0, UV1) pairs, so a vertex on a seam between
    two panels gets the UV1 of each panel.

    A double-sided material shows the livery on both sides of a thin body panel, so the driver sees it from the
    cockpit. So a face that a panel takes in a double-sided livery material ("<name>_2s") moves to the
    single-sided twin "<name>", when `materials` (the names in the DAE) has it. A reversed copy of the face, with
    the clear square of UV1, keeps the inside of the panel plain carbon.
    """
    spec = spec or load_spec()
    names = livery_materials(spec, prefix)
    if not any(name in names for name, _ in mesh.groups):
        return mesh
    placements, k = layout(spec)
    vehicle = mesh.positions @ VEHICLE_TO_BEAMNG
    twins = {name: name.removesuffix("_2s") for name in names
             if name.endswith("_2s") and materials is not None and name.removesuffix("_2s") in materials}
    clear = clear_uv(spec)
    pieces, inside_normals = {}, []

    def add(name, corners, uv0, uv1):
        pieces.setdefault(name, []).append((corners, uv0, uv1))

    for name, corners in mesh.groups:
        uv0 = mesh.uvs[corners[..., 2]]
        if name not in names:
            add(name, corners, uv0, np.broadcast_to(clear, (len(corners), 3, 2)))
            continue
        second, owner = livery_uvs(vehicle[corners[..., 0]], spec, name.removeprefix(f"{prefix}_mat_"),
                                   placements, k)
        outside = owner >= 0
        if name not in twins or not outside.any():
            add(name, corners, uv0, second)
            continue
        add(name, corners[~outside], uv0[~outside], second[~outside])
        add(twins[name], corners[outside], uv0[outside], second[outside])
        # The same triangle with the other winding faces into the panel. Its normals point inward too.
        offset = len(mesh.normals) + sum(len(n) for n in inside_normals)
        flipped = corners[outside][:, ::-1]
        inside_normals.append(-mesh.normals[flipped[..., 1]].reshape(-1, 3))
        back = flipped.copy()
        back[..., 1] = offset + np.arange(back.shape[0] * 3).reshape(-1, 3)
        add(twins[name], back, uv0[outside][:, ::-1], np.broadcast_to(clear, back.shape[:2] + (2,)))
    order = list(dict.fromkeys([name for name, _ in mesh.groups] + list(pieces)))
    merged = []
    for name in order:
        parts = [part for part in pieces.get(name, []) if len(part[0])]
        if parts:
            merged.append((name, np.concatenate([part[0] for part in parts]),
                           np.concatenate([part[1] for part in parts]), np.concatenate([part[2] for part in parts])))
    pairs = np.round(np.hstack([np.vstack([m[2].reshape(-1, 2) for m in merged]),
                                np.vstack([np.asarray(m[3]).reshape(-1, 2) for m in merged])]), 6) + 0.0
    unique, index = np.unique(pairs, axis=0, return_inverse=True)
    index = index.reshape(-1)
    groups, start = [], 0
    for name, corners, _, _ in merged:
        fresh = corners.copy()
        fresh[..., 2] = index[start:start + corners.shape[0] * 3].reshape(-1, 3)
        groups.append((name, fresh))
        start += corners.shape[0] * 3
    normals = np.vstack([mesh.normals] + inside_normals) if inside_normals else mesh.normals
    return replace(mesh, normals=normals, uvs=unique[:, :2], uvs1=unique[:, 2:], groups=groups)


def skin_part(spec, skin):
    return f"{spec['vehicle']}_skin_{skin}"


def texture_names(spec, skin):
    base = skin_part(spec, skin)
    return f"{base}.color.png", f"{base}_o.data.png"


def skin_files(spec, skin, base_materials, prefix):
    """Material, jbeam and config files of one skin, as {path in the mod: text}. The textures are separate."""
    vehicle = spec["vehicle"]
    folder = f"vehicles/{vehicle}"
    color, opacity = texture_names(spec, skin)
    materials = {}
    for name in sorted(livery_materials(spec, prefix)):
        if name not in base_materials:
            continue
        source = base_materials[name]
        skin_name = f"{name}.skin.{skin}"
        # Layer 1 is the vinyl over the carbon of layer 0. Its opacity map is the artwork's alpha.
        vinyl = {"baseColorFactor": [1.0, 1.0, 1.0, 1.0], "baseColorMap": f"/{folder}/{color}",
                 "diffuseMapUseUV": 1, "opacityMap": f"/{folder}/{opacity}", "opacityMapUseUV": 1,
                 "metallicFactor": 0.0, "roughnessFactor": spec["vinyl_roughness"]}
        materials[skin_name] = {**{k: v for k, v in source.items() if k not in ("Stages", "name", "mapTo")},
                                "name": skin_name, "mapTo": skin_name, "activeLayers": 2,
                                "Stages": [source["Stages"][0], vinyl, {}, {}]}
    meta = spec["skins"][skin]
    part = {skin_part(spec, skin): {
        "information": {"authors": "Longhorn Racing Electric", "name": meta["name"], "value": 0},
        "slotType": "paint_design", "globalSkin": skin}}
    files = {f"{folder}/{skin_part(spec, skin)}.materials.json": json.dumps(materials, indent=2, sort_keys=True)
             + "\n",
             f"{folder}/{skin_part(spec, skin)}.jbeam": json.dumps(part, indent=2) + "\n"}
    # The default config is the generator's base.pc. These are the other looks of the car.
    for config in meta.get("configs", []):
        files[f"{folder}/{config['file']}.pc"] = json.dumps(
            {"format": 2, "model": vehicle, "parts": config["parts"]}, indent=2) + "\n"
        files[f"{folder}/info_{config['file']}.json"] = json.dumps(
            {"Configuration": config["name"], "Config Type": "Factory", "Description": config["description"]},
            indent=2) + "\n"
    return files


def glb_faces(path):
    """Triangle corners (n, 3, 3) and the material name of each face, from a part GLB in the vehicle frame."""
    from beamng.mesh import gltf
    source = gltf.read_glb(path)
    offsets = np.cumsum([0] + [len(b.positions) for b in source.blocks])
    positions = np.vstack([b.positions for b in source.blocks])
    points, names = [], []
    for p in source.primitives:
        points.append(positions[p.triangles + offsets[p.block]])
        names += [source.materials[p.material].name] * len(p.triangles)
    return np.vstack(points), np.array(names)


def panel_faces(points, names, spec, name):
    """The faces that panel `name` takes, with the panel order of livery_uvs."""
    placements = {n: Placement(n, 0, 0, 1, 1) for n in spec["panels"]}
    index = list(spec["panels"]).index(name)
    out = []
    for material in spec["materials"]:
        faces = points[names == material]
        _, owner = livery_uvs(faces, spec, material, placements, 1.0)
        out.append(faces[owner == index])
    return np.vstack(out)


def skins_after_mesh(spec_path, out, art, warnings):
    """Write the skins after a mesh build, and return their names. Problems go to warnings.

    The skins need the materials of this build, and the generator makes the default skin the paint, so the skin
    build runs here, before the generator. It needs Pillow, which the converter itself does not.
    """
    mesh_spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    try:
        from beamng.mesh import livery_art
    except ImportError as error:
        warnings.append(f"livery: no skin, because {error}")
        return []
    written, problems = livery_art.build_with_mesh(
        out, mesh_spec["vehicle"], mesh_spec.get("material_prefix", mesh_spec["vehicle"]), art)
    warnings += problems
    return written
