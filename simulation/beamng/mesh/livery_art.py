"""Skin textures from the team's livery artwork, and the fit of each panel's artwork to its mesh faces.

Run from simulation/:

    python -m beamng.mesh.livery_art fit --glb <body.glb> --art <art folder> --out <debug folder>
    python -m beamng.mesh.livery_art build [--art <art folder>] --mod <mod root> [--skin orion_comp]

`python -m beamng.mesh vehicle` also runs `build` when it writes the livery car and the artwork is there.
The competition artwork is in livery/orion_comp/. The textures made from it stay out of git.
"""
import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont

from beamng.mesh import livery

FONT_DIRS = [Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype/dejavu"), Path("/usr/share/fonts")]
# The committed competition artwork (its own licence, see livery/orion_comp/LICENSE.md). LHR_LIVERY_ART names another.
ART_DIR = livery.LIVERY_DIR / "orion_comp"
ART_ENV = "LHR_LIVERY_ART"


def rgba(colour):
    colour = colour.lstrip("#")
    return tuple(int(colour[i:i + 2], 16) for i in (0, 2, 4)) + (255,)


def find_font(name, dirs=None):
    for folder in dirs or FONT_DIRS:
        hits = list(Path(folder).rglob(name)) if Path(folder).is_dir() else []
        if hits:
            return hits[0]
    raise FileNotFoundError(f"Font {name} is not in {', '.join(str(d) for d in dirs or FONT_DIRS)}. "
                            "Give its folder with --fonts.")


def text_image(text, font_path, height_px, fill, condense=1.0, tracking_px=0.0):
    """The text with its ink exactly height_px tall, on a clear background, cropped to the ink."""
    size = 400
    font = ImageFont.truetype(str(font_path), size)
    glyphs = []
    for ch in text:
        box = font.getbbox(ch)
        img = Image.new("L", (box[2] + 4, size * 2), 0)
        ImageDraw.Draw(img).text((2, 0), ch, font=font, fill=255)
        glyphs.append(img)
    ink = [g.getbbox() for g in glyphs]
    top = min(b[1] for b in ink if b)
    bottom = max(b[3] for b in ink if b)
    scale = height_px / (bottom - top)
    space = font.getbbox(" ")[2]
    width = sum((b[2] - b[0]) if b else space for b in ink) + tracking_px / scale * (len(text) - 1)
    canvas = Image.new("L", (int(width) + 2, bottom - top), 0)
    x = 0.0
    for g, b in zip(glyphs, ink, strict=True):
        if b:
            canvas.paste(g.crop((b[0], top, b[2], bottom)), (int(round(x)), 0))
            x += b[2] - b[0]
        else:
            x += space
        x += tracking_px / scale
    out_w = max(1, int(round(canvas.width * scale * condense)))
    mask = canvas.resize((out_w, max(1, int(round(height_px)))), Image.LANCZOS)
    img = Image.new("RGBA", mask.size, rgba(fill))
    img.putalpha(mask)
    return img


def apply_edit(art, edit, mm_per_px, fonts=None, origin=(0, 0), art_dir=None):
    """Draw one edit on a panel's canvas. Positions and sizes are in mm from the artwork's top-left corner,
    which is at `origin` px on the canvas."""
    px = 1.0 / mm_per_px
    cx, cy = (v * px + o for v, o in zip(edit["centre_mm"], origin, strict=True))
    op = edit["op"]
    layer = Image.new("RGBA", art.size, (0, 0, 0, 0))
    if op in ("ellipse", "rect"):
        w, h = (v * px for v in edit["size_mm"])
        draw = ImageDraw.Draw(layer)
        shape = draw.ellipse if op == "ellipse" else draw.rectangle
        shape([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], fill=rgba(edit["fill"]))
    elif op == "text":
        font = find_font(edit["font"], fonts)
        img = text_image(edit["text"], font, edit["height_mm"] * px, edit["fill"], edit.get("condense", 1.0),
                         edit.get("tracking_mm", 0.0) * px)
        if "max_width_mm" in edit and img.width > edit["max_width_mm"] * px:
            img = img.resize((int(edit["max_width_mm"] * px), img.height), Image.LANCZOS)
        if edit.get("angle_deg"):
            img = img.rotate(edit["angle_deg"], expand=True, resample=Image.BICUBIC)
        layer.paste(img, (int(round(cx - img.width / 2)), int(round(cy - img.height / 2))), img)
    elif op == "image":
        img = Image.open(Path(art_dir) / edit["file"]).convert("RGBA")
        if "crop_px" in edit:
            # One part of an export, such as one word, so it can be moved apart from the rest.
            img = img.crop(tuple(edit["crop_px"]))
        img = img.resize((max(1, round(img.width * edit.get("scale", 1.0))),
                          max(1, round(img.height * edit.get("scale", 1.0)))), Image.LANCZOS)
        if edit.get("angle_deg"):
            # The corners that the turn adds stay opaque for a knockout, so they cut no hole.
            fill = (255, 255, 255, 255) if edit.get("knockout") else None
            img = img.rotate(edit["angle_deg"], expand=True, resample=Image.BICUBIC, fillcolor=fill)
        corner = (int(round(cx - img.width / 2)), int(round(cy - img.height / 2)))
        if edit.get("knockout"):
            # Cut vinyl: the clear pixels of the image cut holes in the canvas, so the carbon shows through them.
            # The colour of the image is not used. TEXAS on the rear wing is cut out of white vinyl this way.
            keep = Image.new("L", art.size, 255)
            keep.paste(img.getchannel("A"), corner)
            out = art.copy()
            out.putalpha(ImageChops.multiply(art.getchannel("A"), keep))
            return out
        layer.paste(img, corner, img)
    else:
        raise ValueError(f"Unknown livery edit '{op}'.")
    if edit.get("angle_deg") and op in ("ellipse", "rect"):
        layer = layer.rotate(edit["angle_deg"], center=(cx, cy), resample=Image.BICUBIC)
    if edit.get("under"):
        # The edit shows only where the canvas has no ink yet. The side panel artwork continues the nose artwork
        # this way: the nose artwork ends where the side panel artwork must take over.
        return Image.alpha_composite(layer, art)
    return Image.alpha_composite(art, layer)


def panel_art(spec, skin, name, art_dir, fonts=None):
    panel = spec["panels"][name]
    size = tuple(panel["size_px"])
    x0, y0, x1, y1 = livery.canvas(panel)
    out = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
    if panel.get("art"):
        art = Image.open(Path(art_dir) / panel["art"]).convert("RGBA")
        if art.size != size:
            raise ValueError(f"{panel['art']} is {art.size[0]} x {art.size[1]} px. panels.json says "
                             f"{size[0]} x {size[1]} px for panel {name}. Fit the panel again.")
        out.paste(art, (-x0, -y0))
    mm = spec["art_mm_per_px"]
    for edit in spec["skins"][skin].get("edits", {}).get(name, []):
        out = apply_edit(out, edit, mm, fonts, (-x0, -y0), art_dir)
    return out


def build_atlas(spec, skin, art_dir, fonts=None):
    """The colour and opacity textures of one skin. A panel that the skin leaves out stays clear."""
    placements, k = livery.layout(spec)
    size = spec["atlas"]["size"]
    atlas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    for name in spec["skins"][skin]["panels"]:
        place = placements[name]
        art = panel_art(spec, skin, name, art_dir, fonts).resize((place.w, place.h), Image.LANCZOS)
        # Bleed the edge pixels into the padding, so mip maps do not pull in the clear border.
        padded = art.resize((place.w + 2 * livery.PAD_PX, place.h + 2 * livery.PAD_PX), Image.LANCZOS)
        atlas.paste(padded, (place.x - livery.PAD_PX, place.y - livery.PAD_PX))
        atlas.paste(art, (place.x, place.y))
    colour = Image.new("RGB", (size, size), (0, 0, 0))
    colour.paste(atlas.convert("RGB"), (0, 0))
    return colour, atlas.getchannel("A")


def write_skin(spec, skin, art_dir, mod_root, fonts=None):
    folder = Path(mod_root) / "vehicles" / spec["vehicle"]
    materials_path = folder / "main.materials.json"
    if not materials_path.is_file():
        raise FileNotFoundError(f"{materials_path} does not exist. Build the meshes first.")
    base = json.loads(materials_path.read_text(encoding="utf-8"))
    prefix = spec.get("material_prefix", spec["vehicle"])
    written = []
    for path, text in livery.skin_files(spec, skin, base, prefix).items():
        target = Path(mod_root) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
        written.append(target)
    colour, opacity = build_atlas(spec, skin, art_dir, fonts)
    names = livery.texture_names(spec, skin)
    colour.save(folder / names[0])
    opacity.save(folder / names[1])
    written += [folder / n for n in names]
    return written


def art_folder(given=None, spec=None):
    """The artwork folder: given, else $LHR_LIVERY_ART, else livery/orion_comp. None if it lacks a file the skins
    use."""
    spec = spec or livery.load_spec()
    folder = Path(given or os.environ.get(ART_ENV) or ART_DIR)
    needed = {spec["panels"][name]["art"] for skin in spec["skins"].values() for name in skin["panels"]
              if spec["panels"][name].get("art")}
    needed |= {e["file"] for skin in spec["skins"].values() for edits in skin.get("edits", {}).values()
               for e in edits if e["op"] == "image"}
    return folder if all((folder / name).is_file() for name in needed) else None


def build_with_mesh(mod_root, vehicle, prefix, art=None, fonts=None):
    """Write every skin after a mesh build of the livery car, when the artwork is there.

    Returns the skins written and the problems. Other mesh builds, such as the cockpit, write no skin.
    """
    spec = livery.load_spec()
    if (vehicle, prefix) != (spec["vehicle"], spec.get("material_prefix", spec["vehicle"])):
        return [], []
    folder = art_folder(art, spec)
    if folder is None:
        return [], [f"livery: no artwork in {art or os.environ.get(ART_ENV) or ART_DIR}, so the mod has no skin. "
                    "See Livery skins in simulation/beamng/README.md."]
    written, problems = [], []
    for skin in spec["skins"]:
        try:
            write_skin(spec, skin, folder, mod_root, fonts)
            written.append(skin)
        except (OSError, ValueError) as error:
            problems.append(f"livery: skin {skin} not written: {error}")
    return written, problems


def silhouette(points, spec, panel, shape, step):
    """Mask of the projected faces on the artwork grid, every `step` artwork pixels."""
    px = livery.art_pixels(points, spec, panel) / step
    img = Image.new("L", shape, 0)
    draw = ImageDraw.Draw(img)
    for tri in px:
        draw.polygon([tuple(p) for p in tri], fill=255)
    return np.asarray(img) > 0


def fit_panel(points, spec, name, art_dir, step=4, scales=(1.0,)):
    """Anchor that best overlays the artwork's ink on the projected faces (intersection over union).

    The exports are at true size (72 px per inch), so only the position is fitted.
    """
    panel = dict(spec["panels"][name])
    art = Image.open(Path(art_dir) / panel["art"]).convert("RGBA")
    w, h = art.size
    ink = np.asarray(art.getchannel("A").resize((w // step, h // step))) > 32
    coords = livery.face_coords(points, panel).reshape(-1, 2)
    best = None
    for scale in scales:
        panel.update(scale=scale, anchor_m=[float(coords[:, 0].min()), float(coords[:, 1].min())])
        metres = spec["art_mm_per_px"] * scale / 1000.0
        span = livery.art_pixels(points, spec, panel).reshape(-1, 2).max(axis=0) / step
        shape = (int(span[0]) + ink.shape[1] + 2, int(span[1]) + ink.shape[0] + 2)
        mask = silhouette(points, spec, panel, shape, step).astype(float)
        big = np.zeros_like(mask)
        big[:ink.shape[0], :ink.shape[1]] = ink
        corr = np.real(np.fft.ifft2(np.fft.fft2(mask) * np.conj(np.fft.fft2(big))))
        dy, dx = np.unravel_index(np.argmax(corr), corr.shape)
        # The transform is circular: a shift past the padding is the artwork starting left of or above the faces.
        dx = dx - mask.shape[1] if dx >= mask.shape[1] - ink.shape[1] else dx
        dy = dy - mask.shape[0] if dy >= mask.shape[0] - ink.shape[0] else dy
        overlap = corr[dy % mask.shape[0], dx % mask.shape[1]]
        union = mask.sum() + ink.sum() - overlap
        iou = overlap / union if union else 0.0
        if best is None or iou > best[0]:
            anchor = [panel["anchor_m"][0] + dx * step * metres, panel["anchor_m"][1] + dy * step * metres]
            best = (iou, scale, anchor)
    return {"iou": round(float(best[0]), 3), "scale": best[1], "anchor_m": [round(a, 4) for a in best[2]]}


def centre_panel(points, spec, name):
    """Anchor that puts the centre of the artwork on the area centre of the projected faces."""
    panel = spec["panels"][name]
    a, b, c = points[:, 0], points[:, 1], points[:, 2]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    centre = (livery.face_coords(points, panel).mean(axis=1) * area[:, None]).sum(0) / area.sum()
    metres = spec["art_mm_per_px"] * panel.get("scale", 1.0) / 1000.0
    offset = panel.get("offset_m", [0.0, 0.0])
    w, h = panel["size_px"]
    return {"anchor_m": [round(float(centre[0] - w * metres / 2 + offset[0]), 4),
                         round(float(centre[1] - h * metres / 2 + offset[1]), 4)]}


def canvas_of(points, spec, panel):
    """Canvas that holds the artwork and every face of the panel, in whole artwork px."""
    px = livery.art_pixels(points, spec, panel).reshape(-1, 2)
    w, h = panel["size_px"]
    return [int(min(0, np.floor(px[:, 0].min()))), int(min(0, np.floor(px[:, 1].min()))),
            int(max(w, np.ceil(px[:, 0].max()))), int(max(h, np.ceil(px[:, 1].max())))]


def bbox_panel(points, spec, name):
    """Anchor that centres the artwork on the bounding box of the projected faces. For flat panels."""
    panel = spec["panels"][name]
    coords = livery.face_coords(points, panel).reshape(-1, 2)
    metres = spec["art_mm_per_px"] * panel.get("scale", 1.0) / 1000.0
    offset = panel.get("offset_m", [0.0, 0.0])
    w, h = panel["size_px"]
    cu = (coords[:, 0].min() + coords[:, 0].max()) / 2
    cv = (coords[:, 1].min() + coords[:, 1].max()) / 2
    return {"anchor_m": [round(float(cu - w * metres / 2 + offset[0]), 4),
                         round(float(cv - h * metres / 2 + offset[1]), 4)]}


def edges_panel(points, spec, name):
    """Anchor and stretch that put the artwork's edges on the edges of the faces. For a flat part whose decal
    covers it to its edges, such as a rear wing endplate."""
    panel = spec["panels"][name]
    coords = livery.face_coords(points, panel).reshape(-1, 2)
    metres = spec["art_mm_per_px"] * panel.get("scale", 1.0) / 1000.0
    lo, hi = coords.min(axis=0), coords.max(axis=0)
    stretch = (hi - lo) / (np.asarray(panel["size_px"], dtype=float) * metres)
    return {"anchor_m": [round(float(v), 4) for v in lo], "stretch": [round(float(v), 4) for v in stretch]}


def canvas_panel(points, spec, name):
    """For a panel with no artwork of its own: the anchor at the corner of the projected faces."""
    coords = livery.face_coords(points, spec["panels"][name]).reshape(-1, 2)
    return {"anchor_m": [round(float(coords[:, 0].min()), 4), round(float(coords[:, 1].min()), 4)]}


def overlay(points, spec, name, art_dir, out):
    """Debug image: the projected faces in grey under the artwork at its anchor."""
    panel = spec["panels"][name]
    art = Image.open(Path(art_dir) / panel["art"]).convert("RGBA") if panel.get("art") else \
        Image.new("RGBA", tuple(panel["size_px"]), (0, 0, 0, 0))
    px = livery.art_pixels(points, spec, panel).reshape(-1, 2)
    lo = np.minimum(px.min(axis=0), 0) - 20
    hi = np.maximum(px.max(axis=0), art.size) + 20
    img = Image.new("RGBA", tuple((hi - lo).astype(int)), (40, 140, 60, 255))
    draw = ImageDraw.Draw(img)
    for tri in px.reshape(-1, 3, 2) - lo:
        draw.polygon([tuple(p) for p in tri], fill=(150, 150, 150, 255))
    faded = art.copy()
    faded.putalpha(art.getchannel("A").point(lambda a: a * 3 // 4))
    img.alpha_composite(faded, tuple((-lo).astype(int)))
    img.thumbnail((1600, 1600))
    img.convert("RGB").save(out)


# How `fit` places each panel's artwork ("fit" in panels.json). A panel with "manual" or no fit keeps its anchor.
FITS = {"silhouette": fit_panel,
        "centre": lambda faces, spec, name, _art: centre_panel(faces, spec, name),
        "bbox": lambda faces, spec, name, _art: bbox_panel(faces, spec, name),
        "canvas": lambda faces, spec, name, _art: canvas_panel(faces, spec, name),
        "edges": lambda faces, spec, name, _art: edges_panel(faces, spec, name)}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m beamng.mesh.livery_art", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    fit = sub.add_parser("fit", help="fit each panel's artwork to its faces in a part GLB and print the anchors")
    fit.add_argument("--glb", type=Path, required=True, help="part GLB in the vehicle frame, e.g. parts/body.glb")
    fit.add_argument("--art", type=Path, default=ART_DIR, help="folder of the panel artwork PNGs (default: "
                     "simulation/beamng/livery/orion_comp)")
    fit.add_argument("--out", type=Path, help="folder for debug overlays")
    fit.add_argument("--panels", nargs="*", help="panels to fit (default: all)")
    fit.add_argument("--write", action="store_true", help="write the anchors into panels.json")
    build = sub.add_parser("build", help="write a skin's textures, materials, jbeam part and configs into a mod")
    build.add_argument("--art", type=Path, help=f"folder of the panel artwork PNGs (default: ${ART_ENV}, "
                                                "else simulation/beamng/livery/orion_comp)")
    build.add_argument("--mod", type=Path, required=True, help="mod root that already holds the built meshes")
    build.add_argument("--skin", default=None, help="skin name (default: every skin in panels.json)")
    build.add_argument("--fonts", type=Path, nargs="*", help="folders to look in for the fonts of the edits")
    args = parser.parse_args(argv)
    spec = livery.load_spec()
    if args.command == "build":
        art = art_folder(args.art, spec)
        if art is None:
            print(f"error: {args.art or os.environ.get(ART_ENV) or ART_DIR} lacks artwork that the skins use",
                  file=sys.stderr)
            return 1
        for skin in [args.skin] if args.skin else spec["skins"]:
            for path in write_skin(spec, skin, art, args.mod, args.fonts):
                print(path)
        return 0
    points, names = livery.glb_faces(args.glb)
    for name in args.panels or spec["panels"]:
        faces = livery.panel_faces(points, names, spec, name)
        panel = spec["panels"][name]
        if not len(faces):
            print(f"{name}: no faces", file=sys.stderr)
            continue
        fit = FITS.get(panel.get("fit"))
        result = fit(faces, spec, name, args.art) if fit else {}
        if args.write and result:
            panel.update({k: v for k, v in result.items() if k != "iou"})
        result["canvas_px"] = canvas_of(faces, spec, panel)
        if args.write:
            panel["canvas_px"] = result["canvas_px"]
        print(f"{name}: {len(faces)} faces {json.dumps(result)}")
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            overlay(faces, spec, name, args.art, args.out / f"{name}.jpg")
    if args.write:
        livery.SPEC.write_bytes((json.dumps(spec, indent=2) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
