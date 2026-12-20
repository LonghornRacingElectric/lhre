"""The look of each material in the game: maps, clear coat and the photo-matched colours (mesh/finish.json).

The part GLBs carry the colours of the Orion render scene (mesh/blend/part_rules.json). This layer runs in the
converter, after the meshes, so a change needs no Blender build. It can:

- move a material of some meshes to a material of its own, for example the rims of the wheels;
- set stage 0 fields of a material, such as the clear coat or the colour that the comp photos show;
- give a material generated maps: the carbon twill, or the tire and rim sidewall markings.
"""
import json
import re
from dataclasses import replace
from pathlib import Path

import numpy as np

from beamng.mesh import tire

SPEC = Path(__file__).resolve().parent / "finish.json"


def load_spec(path=SPEC):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def target(name, prefix):
    """The part_rules target of a material name, for example carbon_2s for lhr_orion_mat_carbon_2s."""
    head = f"{prefix}_mat_"
    return name[len(head):] if name.startswith(head) else None


def entry(spec, name):
    """The finish of a part_rules target. A double-sided twin ("<name>_2s") takes the finish of its target."""
    if name is None:
        return None
    return spec["materials"].get(name, spec["materials"].get(name.removesuffix("_2s")))


def remap(meshes, materials, spec, prefix):
    """Give a material of some meshes a new name, and add the new material as a copy of the old one."""
    by_name = {m.name: m for m in materials}
    added = {}
    out = []
    for mesh in meshes:
        groups = mesh.groups
        for rule in spec.get("remap", []):
            if not re.search(rule["meshes"], mesh.name):
                continue
            old, new = f"{prefix}_mat_{rule['from']}", f"{prefix}_mat_{rule['to']}"
            if old not in by_name or not any(name == old for name, _ in groups):
                continue
            groups = [(new if name == old else name, corners) for name, corners in groups]
            added.setdefault(new, replace(by_name[old], name=new, texture_file=None))
        out.append(replace(mesh, groups=groups) if groups is not mesh.groups else mesh)
    return out, list(materials) + sorted(added.values(), key=lambda m: m.name)


def twill(spec):
    """Colour and normal maps of one box-projection tile of 2x2 twill carbon, as PNG bytes.

    Each tow is a raised band across its width. In a 2x2 twill a warp tow goes over two weft tows, then under two,
    and the next warp tow starts one weft tow later. So the over-under blocks step diagonally.
    """
    px, tows = spec["px"], spec["tows_per_tile"]
    if tows % 4:
        raise ValueError(f"twill tows_per_tile is {tows}. A 2x2 twill repeats every 4 tows, so the tile needs a "
                         "multiple of 4.")
    per = px / tows
    y, x = np.mgrid[0:px, 0:px] + 0.5
    i, j = np.floor(x / per).astype(int), np.floor(y / per).astype(int)
    fx, fy = (x / per) % 1.0, (y / per) % 1.0
    warp_up = ((i - j) % 4) < 2
    across = np.where(warp_up, fx, fy)
    along = np.where(warp_up, fy, fx)
    # A raised band across each tow, and lower where it dives under the crossing tow at each end.
    height = np.sin(np.pi * across) * (0.75 + 0.25 * np.sin(np.pi * along))
    tone = np.where(warp_up, spec["warp_srgb"], spec["weft_srgb"]) / 255.0
    rng = np.random.default_rng(spec["seed"])
    streak = rng.normal(0.0, 1.0, (px, px))
    from scipy.ndimage import gaussian_filter1d
    # Fibre streaks run along each tow.
    streak = np.where(warp_up, gaussian_filter1d(streak, per, axis=0, mode="wrap"),
                      gaussian_filter1d(streak, per, axis=1, mode="wrap"))
    shade = tone * (0.8 + 0.2 * height) + spec["streak"] * streak / max(np.abs(streak).max(), 1e-9)
    colour = np.repeat(np.clip(shade, 0, 1)[..., None], 3, axis=-1)
    return tire.png(colour), tire.png(tire.normal_map(height * spec["relief_px"]))


def maps(kind, spec):
    if kind == "twill":
        return twill(spec["twill"])
    if kind == "sidewall":
        return tire.textures(spec["sidewall"])
    raise ValueError(f"unknown maps '{kind}'. They are 'twill' and 'sidewall'.")


def apply(meshes, materials, textures, vehicle, prefix, to_vehicle, spec=None):
    """The meshes, materials and textures of a build with the finish. Other vehicles' builds come back unchanged.

    to_vehicle maps mesh positions (row vectors) to the vehicle frame, as livery.add_mesh_uvs does.
    """
    spec = spec or load_spec()
    if vehicle != spec["vehicle"]:
        return meshes, materials, textures
    meshes, materials = remap(meshes, materials, spec, prefix)
    side = spec["sidewall"]
    tire_name, rim_name = f"{prefix}_mat_{side['tire']}", f"{prefix}_mat_{side['rim']}"
    meshes = [tire.add_wheel_uvs(m, tire_name, rim_name, side, to_vehicle) for m in meshes]
    textures = dict(textures)
    made, out = {}, []
    for m in materials:
        finish = entry(spec, target(m.name, prefix))
        if finish is None:
            out.append(m)
            continue
        files = {}
        if "maps" in finish:
            kind = finish["maps"]
            if kind not in made:
                colour, normal = maps(kind, spec)
                made[kind] = (f"{prefix}_{kind}.color.png", f"{prefix}_{kind}.normal.png")
                textures[made[kind][0]], textures[made[kind][1]] = colour, normal
            files = {"normalMap": made[kind][1]}
            if m.texture_file:
                textures.pop(m.texture_file, None)
            m = replace(m, texture_file=made[kind][0])
        out.append(replace(m, stage={**(m.stage or {}), **finish.get("stage", {})}, maps=files or m.maps))
    return meshes, out, textures
