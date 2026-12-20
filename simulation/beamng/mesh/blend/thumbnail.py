"""Vehicle selector tiles from Blender, made to look like the stock BeamNG tiles.

A stock tile, for example vehicles/pickup/default.jpg in the game content, is an 800 x 448 px JPEG. It shows the
car from the front right and a little above. The car is 50 px from the left and the right edge. It stands on a dark
blue-grey studio floor with a soft shadow, in front of a backdrop with a light band at the horizon.

This module finds the look of each config (its skin and the meshes of its parts), gives Blender the UV1 of the
livery faces and the skin atlas, and fits the camera to the car. Blender renders each look with a transparent
background and a shadow catcher floor. Then this module puts each render on the backdrop and writes the JPEG tiles.
"""
import json
from pathlib import Path

import numpy as np

from beamng.mesh import livery
from beamng.thumbnails import tiles, vehicle_folder

# Blender's default sensor width. A landscape frame fits it to the image width.
SENSOR_MM = 36.0


def jbeam_parts(folder):
    """All parts of the jbeam files in a vehicle folder. The generator writes them as plain JSON."""
    parts = {}
    for path in sorted(Path(folder).glob("*.jbeam")):
        try:
            parts.update(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError as e:
            raise SystemExit(f"{path} is not plain JSON: {e}") from e
    return parts


def chosen_parts(parts, picks):
    """The parts of a config: the main part, then the part in each of its slots, and so on.

    picks is the "parts" object of a .pc file. An empty pick leaves its slot empty. A slot that the config does not
    name takes its default.
    """
    main = [name for name, part in parts.items() if part.get("slotType") == "main"]
    if len(main) != 1:
        raise SystemExit(f"the jbeam files must have one main part, not {main}")
    chosen, todo = set(main), list(main)
    while todo:
        for row in parts[todo.pop()].get("slots", [])[1:]:
            pick = picks.get(row[0], row[1])
            if pick in parts and pick not in chosen:
                chosen.add(pick)
                todo.append(pick)
    return chosen


def flexbody_meshes(part):
    return {row[0] for row in part.get("flexbodies", []) if isinstance(row, list) and row[0] != "mesh"}


def looks(mod, only=None):
    """{config: {"skin": its globalSkin or None, "hidden": the meshes that it does not show, "tiles": file stems}}.

    A mesh is hidden when only parts outside the config have it, for example the side wings.
    """
    folder = vehicle_folder(mod)
    parts = jbeam_parts(folder)
    out = {}
    for config, files in tiles(mod, only).items():
        pc = json.loads((folder / f"{config}.pc").read_text(encoding="utf-8"))
        chosen = chosen_parts(parts, pc.get("parts", {}))
        skins = sorted({parts[p]["globalSkin"] for p in chosen if parts[p].get("globalSkin")})
        if len(skins) > 1:
            raise SystemExit(f"config {config} has more than one skin: {skins}")
        shown = set().union(*(flexbody_meshes(parts[p]) for p in chosen))
        hidden = set().union(*(flexbody_meshes(parts[p]) for p in parts if p not in chosen)) - shown
        out[config] = {"skin": skins[0] if skins else None, "hidden": sorted(hidden),
                       "tiles": [Path(f).stem for f in files]}
    return out


def mesh_sources(out, meshes):
    """The part GLB names (without .glb) of the named meshes of a run."""
    stems = set()
    for name in ("meshes.json", "cockpit_meshes.json"):
        spec = json.loads((Path(out) / name).read_text(encoding="utf-8"))
        stems |= {Path(m["source"]).stem for m in spec["meshes"] if m["mesh"] in meshes}
    return sorted(stems)


def skin_atlas(folder, skin, path, spec=None):
    """The skin's colour and opacity textures from the mod, as one RGBA PNG for Blender."""
    from PIL import Image
    spec = spec or livery.load_spec()
    colour, opacity = (Path(folder) / name for name in livery.texture_names(spec, skin))
    missing = [str(p) for p in (colour, opacity) if not p.is_file()]
    if missing:
        raise SystemExit(f"skin {skin} has no textures {missing}. Build the mod with the livery art first.")
    rgba = Image.open(colour).convert("RGBA")
    rgba.putalpha(Image.open(opacity).convert("L"))
    rgba.save(path)
    return Path(path)


def livery_faces(faces, spec=None):
    """UV1 of the livery faces, as the mesh build gives it.

    faces is {GLB name: (corners (n, 3, 3), material names (n,))}, as livery.glb_faces reads them. Returns
    {GLB name: (corners (m, 3, 3), UV1 (m, 3, 2))} of the faces with a livery material.
    """
    spec = spec or livery.load_spec()
    placements, k = livery.layout(spec)
    out = {}
    for stem, (points, names) in faces.items():
        corners, uvs = [], []
        for material in spec["materials"]:
            these = points[names == material]
            if len(these):
                uv, _ = livery.livery_uvs(these, spec, material, placements, k)
                corners.append(these)
                uvs.append(uv)
        if corners:
            out[stem] = (np.vstack(corners).astype(np.float32), np.vstack(uvs).astype(np.float32))
    return out


def write_livery(path, faces, spec=None):
    # Blender matches its faces to these corners (extract.py livery_layers), so each GLB name must be unique.
    spec = spec or livery.load_spec()
    arrays = {"materials": np.array(spec["materials"]), "clear": livery.clear_uv(spec).astype(np.float32)}
    for stem, (corners, uv) in faces.items():
        arrays[f"corners__{stem}"] = corners
        arrays[f"uv__{stem}"] = uv
    np.savez(path, **arrays)
    return Path(path)


def camera_basis(eye, target):
    """Image right, image up and backward unit vectors of a level camera at eye that looks at target."""
    back = np.asarray(eye, dtype=float) - np.asarray(target, dtype=float)
    back /= np.linalg.norm(back)
    up = np.array([0.0, 0.0, 1.0]) - back * back[2]
    up /= np.linalg.norm(up)
    return np.cross(up, back), up, back


def focal_px(lens, size):
    return lens / SENSOR_MM * size[0]


def project(points, eye, target, lens, size):
    """Pixel x and y (down) of points, as Blender's camera of extract.py closeup sees them."""
    right, up, back = camera_basis(eye, target)
    q = np.asarray(points, dtype=float) - eye
    depth = -(q @ back)
    f = focal_px(lens, size)
    return np.column_stack([size[0] / 2 + f * (q @ right) / depth, size[1] / 2 - f * (q @ up) / depth])


def fit_view(points, view, size, margin_px, steps=20, tol_px=0.5):
    """The view moved, with its direction kept, so the points span the image width less margin_px each side.

    The points are centred in the image too. The stock tiles frame each car this way.
    """
    eye, target = np.asarray(view["eye"], dtype=float), np.asarray(view["target"], dtype=float)
    points = np.asarray(points, dtype=float)
    f = focal_px(view["lens"], size)
    for _ in range(steps):
        right, up, back = camera_basis(eye, target)
        px = project(points, eye, target, view["lens"], size)
        lo, hi = px.min(axis=0), px.max(axis=0)
        error = np.array([lo[0] - margin_px, size[0] - margin_px - hi[0], (lo[1] + hi[1] - size[1]) / 2])
        if np.abs(error).max() < tol_px:
            return {**view, "eye": eye.round(4).tolist(), "target": target.round(4).tolist()}
        depth = float(np.median(-(points - eye) @ back))
        centre = ((lo + hi) / 2 - np.asarray(size) / 2) / f * depth
        move = right * centre[0] - up * centre[1]
        eye, target = eye + move, target + move
        eye = eye + back * depth * ((hi[0] - lo[0]) / (size[0] - 2 * margin_px) - 1)
    raise SystemExit(f"the camera fit did not converge: error {error.round(1).tolist()} px")


def horizon_row(view, size):
    """Image row of the horizon: where the level floor meets the sky, far away."""
    right, up, back = camera_basis(view["eye"], view["target"])
    level = np.array([-back[0], -back[1], 0.0])
    level /= np.linalg.norm(level)
    return size[1] / 2 - focal_px(view["lens"], size) * (level @ up) / -(level @ back)


def backdrop(size, horizon, spec):
    """The stock studio backdrop as an (h, w, 3) array of 0-255 values.

    knots_px and knots_rgb give the colour against the distance below the horizon row. Above the first knot, the
    colour goes to top_rgb at the top edge. vignette darkens the sides: by vignette times the squared distance
    from vignette_centre, both as fractions of the width.
    """
    w, h = size
    rows = np.arange(h, dtype=float)
    knots = np.asarray(spec["knots_px"], dtype=float)
    rgb = np.asarray(spec["knots_rgb"], dtype=float)
    top = np.asarray(spec["top_rgb"], dtype=float)
    column = np.stack([np.interp(rows - horizon, knots, rgb[:, c]) for c in range(3)], axis=1)
    sky = rows - horizon < knots[0]
    if sky.any():
        t = np.clip(rows[sky] / max(horizon + knots[0], 1.0), 0.0, 1.0)[:, None]
        column[sky] = top + (rgb[0] - top) * t
    image = np.repeat(column[:, None, :], w, axis=1)
    image -= spec["vignette"] * ((np.arange(w) / w - spec["vignette_centre"]) ** 2)[None, :, None]
    return np.clip(image, 0.0, 255.0)


def composite(render, background):
    """A render with straight alpha put on the backdrop. The shadow catcher gives the floor shadow as alpha."""
    from PIL import Image
    rgba = np.asarray(Image.open(render).convert("RGBA"), dtype=float)
    if rgba.shape[:2] != background.shape[:2]:
        raise SystemExit(f"{render} is {rgba.shape[1]} x {rgba.shape[0]} px, not the tile size")
    alpha = rgba[..., 3:] / 255.0
    out = rgba[..., :3] * alpha + background * (1.0 - alpha)
    return Image.fromarray(np.round(out).astype(np.uint8), "RGB")


def prepare(out, mod, files, views, only=None):
    """The Blender camera spec of the tiles, and the tile names of each render.

    Configs that look the same share one render. Writes the skin atlases and the livery UV1 file in out.
    """
    out = Path(out)
    folder = vehicle_folder(mod)
    stems = [Path(f).stem for f in files]
    if len(set(stems)) != len(stems):
        raise SystemExit(f"two part GLBs have the same name: {sorted({s for s in stems if stems.count(s) > 1})}")
    configs = looks(mod, only)
    renders, names = {}, {}
    for config, look in configs.items():
        key = (look["skin"], tuple(mesh_sources(out, set(look["hidden"]))))
        names.setdefault(key, config)
        renders.setdefault(names[key], []).extend(look["tiles"])
    spec = livery.load_spec()
    faces = {Path(f).stem: livery.glb_faces(f) for f in files}
    cameras = {k: v for k, v in views.items() if k in ("size", "world", "world_strength", "sun", "view_transform")}
    cameras.update(scene_offset=[0.0, 0.0, 0.0], transparent=True, views={})
    for (skin, hidden), name in names.items():
        shown = np.vstack([p.reshape(-1, 3) for stem, (p, _) in faces.items() if stem not in hidden])
        view = fit_view(shown, views["camera"], views["size"], views["margin_px"])
        atlas = skin_atlas(folder, skin, out / f"thumbnail_skin_{skin}.png", spec) if skin else None
        cameras["views"][name] = {**view, "skin": str(atlas) if atlas else None, "hide_sources": list(hidden)}
    uv1 = None
    if any(skin for skin, _ in names):
        uv1 = write_livery(out / "thumbnail_livery.npz", livery_faces(faces, spec), spec)
    return cameras, renders, uv1


def finish(cameras, renders, folder, views, mod):
    """Put each render on the backdrop, write the JPEG tiles in the run and in the mod. Returns the tile names.

    The game shows <name>.png in place of <name>.jpg when both exist, so a PNG tile of the same name goes.
    """
    size = views["size"]
    target = vehicle_folder(mod)
    written = []
    for name, stems in renders.items():
        view = cameras["views"][name]
        tile = composite(Path(folder) / f"{name}.png", backdrop(size, horizon_row(view, size), views["backdrop"]))
        for stem in stems:
            tile.save(Path(folder) / f"{stem}.jpg", "JPEG", quality=views["jpeg_quality"])
            tile.save(target / f"{stem}.jpg", "JPEG", quality=views["jpeg_quality"])
            (target / f"{stem}.png").unlink(missing_ok=True)
            written.append(f"{stem}.jpg")
    return sorted(written)
