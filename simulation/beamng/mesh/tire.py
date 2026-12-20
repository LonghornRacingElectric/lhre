"""Sidewall UVs and textures of the wheels: the Hoosier wordmark on the tires and the OZ print on the rim lips.

The markings come from the team's photo IMG_2858. They are unwrapped round the wheel axis (livery/orion_comp/
TIRE_RIM_MARKINGS.png): each column is an angle, clockwise as seen from outside the wheel, and each row is a
radius, the largest at the top. The tire and the rim of one wheel share this texture. The radius tells which is
which: the tire is outside the rim lip and the rim is inside it.
"""
import io
import math

import numpy as np

from beamng.mesh import livery

ART = livery.LIVERY_DIR / "orion_comp" / "TIRE_RIM_MARKINGS.png"


def srgb(colour):
    return np.asarray(colour, dtype=float) / 255.0


def radii(spec):
    """Radius in m at the top and at the bottom edge of the texture."""
    return spec["r_top_m"], spec["r_top_m"] - spec["art_rows"] * spec["mm_per_row"] / 1000.0


def textures(spec, art=ART):
    """The sidewall colour and normal maps as PNG bytes."""
    from PIL import Image
    width, height = spec["px"]
    mask = np.asarray(Image.open(art).convert("L").resize((width, height), Image.BILINEAR), dtype=float) / 255.0
    top, bottom = radii(spec)
    r = top - (np.arange(height) + 0.5) / height * (top - bottom)
    tire = (r >= spec["rim_lip_m"])[:, None, None]
    base = np.where(tire, srgb(spec["rubber_srgb"]), srgb(spec["rim_srgb"]))
    ink = np.where(tire, srgb(spec["paint_srgb"]), srgb(spec["print_srgb"]))
    colour = base + (ink - base) * mask[..., None]
    # The tire letters are moulded and stand proud of the sidewall. The rim print is flat.
    from scipy.ndimage import gaussian_filter
    height_map = gaussian_filter(mask * tire[..., 0], 1.5, mode="wrap") * spec["letter_relief_px"]
    return png(colour), png(normal_map(height_map))


def normal_map(height):
    """Tangent-space normal map (0-1 RGB) of a height map in pixels. The slopes wrap round, so a tile has no seam."""
    du = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) / 2.0
    dv = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) / 2.0
    # Rows go down the image while v goes up, so the v slope is the negative row slope.
    normal = np.stack([-du, dv, np.ones_like(du)], axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    return normal * 0.5 + 0.5


def png(rgb):
    from PIL import Image
    out = io.BytesIO()
    Image.fromarray(np.round(np.clip(rgb, 0, 1) * 255).astype(np.uint8), "RGB").save(out, "PNG", optimize=True)
    return out.getvalue()


def wheel_axis(points):
    """Centre (x, y, z) of a wheel from its tire faces in the vehicle frame. The axle is along y."""
    p = points.reshape(-1, 3)
    return (p.min(axis=0) + p.max(axis=0)) / 2.0


def angles(points, centre, side):
    """Clockwise angle round the axle as seen from the side that faces +y (side 1) or -y (side -1)."""
    dx, dz = points[..., 0] - centre[0], points[..., 2] - centre[2]
    return np.arctan2(-side * dx, dz)


def polar_uvs(points, centre, side, spec):
    """UV of each corner of faces on one side of a wheel. The angle runs once round per texture repeat."""
    top, bottom = radii(spec)
    phi = angles(points, centre, side)
    # A face across the seam behind the top of the wheel takes the angles past pi, so its UVs do not wrap back.
    wrap = (phi.max(axis=1) - phi.min(axis=1)) > math.pi
    phi = np.where(wrap[:, None] & (phi < 0), phi + 2 * math.pi, phi)
    r = np.hypot(points[..., 0] - centre[0], points[..., 2] - centre[2])
    u = (phi + math.pi) / (2 * math.pi) * spec["repeats"]
    v = (r - bottom) / (top - bottom)
    return np.stack([u, v], axis=-1)


def plain_uvs(count, radius, spec):
    """A UV on a row of the texture with no markings, at the given radius."""
    top, bottom = radii(spec)
    return np.broadcast_to([0.5, (radius - bottom) / (top - bottom)], (count, 3, 2)).copy()


def face_normals(points):
    n = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def tire_uvs(points, centre, spec):
    """Sidewall faces on both sides take the markings. Tread, shoulder and bead faces take plain rubber.

    The bead, inside the rim lip radius, would take the rim print of the texture, so it stays plain too.
    """
    n = face_normals(points)
    c = points.mean(axis=1)
    r = np.hypot(c[:, 0] - centre[0], c[:, 2] - centre[2])
    side = np.where(c[:, 1] >= centre[1], 1.0, -1.0)
    wall = (np.abs(n[:, 1]) > spec["wall_min_dot"]) & (r < spec["shoulder_m"]) & (r > spec["rim_lip_m"])
    uv = plain_uvs(len(points), spec["tread_m"], spec)
    for s in (1.0, -1.0):
        pick = wall & (side == s)
        if pick.any():
            uv[pick] = polar_uvs(points[pick], centre, s, spec)
    return uv


def rim_uvs(points, centre, spec):
    """The outer face of the rim lip takes the print. The other rim faces take plain rim colour."""
    n = face_normals(points)
    c = points.mean(axis=1)
    r = np.hypot(c[:, 0] - centre[0], c[:, 2] - centre[2])
    out = 1.0 if centre[1] > 0 else -1.0
    lo, hi = spec["lip_m"]
    lip = (n[:, 1] * out > spec["wall_min_dot"]) & ((c[:, 1] - centre[1]) * out > 0) & (r >= lo) & (r <= hi)
    uv = plain_uvs(len(points), spec["rim_plain_m"], spec)
    if lip.any():
        uv[lip] = polar_uvs(points[lip], centre, out, spec)
    return uv


def add_wheel_uvs(mesh, tire_material, rim_material, spec, to_vehicle):
    """A copy of a DaeMesh whose tire and rim corners take the sidewall UVs, or the mesh itself without a tire.

    to_vehicle maps the mesh positions to the vehicle frame (x forward, y left, z up).
    """
    from dataclasses import replace
    names = {name for name, _ in mesh.groups}
    if tire_material not in names:
        return mesh
    vehicle = mesh.positions @ to_vehicle
    tire = np.concatenate([corners[..., 0] for name, corners in mesh.groups if name == tire_material])
    centre = wheel_axis(vehicle[tire])
    uvs, uvs1, groups = [mesh.uvs], [mesh.uvs1] if mesh.uvs1 is not None else None, []
    start = len(mesh.uvs)
    for name, corners in mesh.groups:
        if name not in (tire_material, rim_material):
            groups.append((name, corners))
            continue
        points = vehicle[corners[..., 0]]
        new = tire_uvs(points, centre, spec) if name == tire_material else rim_uvs(points, centre, spec)
        fresh = corners.copy()
        fresh[..., 2] = start + np.arange(new.shape[0] * 3).reshape(-1, 3)
        uvs.append(new.reshape(-1, 2))
        if uvs1 is not None:
            uvs1.append(mesh.uvs1[corners[..., 2]].reshape(-1, 2))
        start += new.shape[0] * 3
        groups.append((name, fresh))
    return replace(mesh, uvs=np.vstack(uvs), uvs1=np.vstack(uvs1) if uvs1 is not None else None, groups=groups)
