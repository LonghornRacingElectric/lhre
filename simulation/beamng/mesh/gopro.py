"""The team's GoPro on the main hoop: a low-poly HERO10 Black, its buckle and a tube clamp (mesh/gopro.json).

The mesh is a visual part. It goes in its own DAE and the generator puts it in the Roll Hoop Camera slot, so a config
can show it or not. The lens sits at the pose of the roll hoop camera.
"""
import json
from pathlib import Path

import numpy as np

from beamng.mesh import dae, props
from beamng.mesh.vehicle import VEHICLE_TO_BEAMNG, write_vehicle

SPEC = Path(__file__).resolve().parent / "gopro.json"
MM = 0.001


def load_spec(path=SPEC):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def axes(spec):
    """Forward, left and up unit vectors of the camera, in the vehicle frame."""
    forward = np.asarray(spec["pose"]["forward"], dtype=float)
    forward /= np.linalg.norm(forward)
    up = np.asarray(spec["pose"]["up"], dtype=float)
    up -= forward * (up @ forward)
    up /= np.linalg.norm(up)
    return forward, np.cross(up, forward), up


def oriented_box(centre, size, basis):
    """A box with its edges along the basis vectors (forward, left, up), sized in metres along each."""
    points, triangles = props.box((0.0, 0.0, 0.0), size)
    return np.asarray(centre) + points @ np.asarray(basis), triangles


def parts(spec):
    """(name, points, triangles, material) of each piece, in the vehicle frame."""
    f, left, up = axes(spec)
    basis = (f, left, up)
    lens = np.asarray(spec["pose"]["lens_m"], dtype=float)
    width, height, depth = (v * MM for v in spec["body_mm"])
    k = spec["lens"]
    front = lens - f * k["protrusion_mm"] * MM
    body_depth = depth - k["protrusion_mm"] * MM
    # The body centre, from the lens on the front face.
    centre = front - f * body_depth / 2 - left * k["left_mm"] * MM - up * k["up_mm"] * MM
    face = centre + f * body_depth / 2
    out = [("body", *oriented_box(centre, (body_depth, width, height), basis), "body"),
           ("bezel", *props.cable(front, lens - f * 1.0 * MM, k["bezel_radius_mm"] * MM, sides=16), "bezel"),
           ("glass", *props.cable(lens - f * 1.0 * MM, lens - f * 0.2 * MM, k["glass_radius_mm"] * MM, sides=16),
            "glass")]
    s = spec["screen_mm"]
    out.append(("screen", *oriented_box(face + f * 0.25 * MM + left * s["left_mm"] * MM + up * s["up_mm"] * MM,
                                        (0.5 * MM, s["size"][0] * MM, s["size"][1] * MM), basis), "screen"))
    # Two folding fingers under the body, then the buckle that takes them.
    g = spec["fingers_mm"]
    bottom = centre - up * height / 2
    pitch = (g["thickness"] + g["gap"]) * MM
    for i in range(g["count"]):
        side = (i - (g["count"] - 1) / 2) * pitch
        out.append((f"finger{i}", *oriented_box(bottom + left * side - up * g["height"] * MM / 2,
                                                (g["length"] * MM, g["thickness"] * MM, g["height"] * MM), basis),
                    "mount"))
    b = [v * MM for v in spec["buckle_mm"]]
    buckle = bottom - up * (g["height"] * MM + b[2] / 2)
    out.append(("buckle", *oriented_box(buckle, (b[1], b[0], b[2]), basis), "mount"))
    # A band round the hoop tube, and an arm from its top to the buckle.
    h, c = spec["hoop"], spec["clamp_mm"]
    tube = np.asarray(h["centre_m"], dtype=float)
    band = (h["tube_od_mm"] / 2 + c["wall"]) * MM
    y = buckle[1]
    out.append(("clamp", *props.cable(tube + [0, y - c["width"] * MM / 2, 0], tube + [0, y + c["width"] * MM / 2, 0],
                                      band, sides=16), "mount"))
    out.append(("arm", *props.cable(np.array([tube[0], y, tube[2] + band * 0.6]), buckle - up * b[2] / 2,
                                    c["arm_radius"] * MM, sides=8), "mount"))
    return out


def materials(spec):
    prefix = f"{spec['mesh']}_mat"
    return [dae.DaeMaterial(f"{prefix}_{name}", (*m["color"], 1.0), m["metallic"], m["roughness"])
            for name, m in spec["materials"].items()]


def mesh(spec):
    pieces = parts(spec)
    points, triangles, names, start = [], [], [], 0
    for _, p, t, material in pieces:
        points.append(p)
        triangles.append(t + start)
        names += [f"{spec['mesh']}_mat_{material}"] * len(t)
        start += len(p)
    positions = np.vstack(points) @ VEHICLE_TO_BEAMNG.T
    return dae.build_mesh(spec["mesh"], positions, np.vstack(triangles), names, crease_deg=30.0)


def goes_with(mesh_spec_path, spec=None):
    """True for the main mesh build of the GoPro's vehicle, so the GoPro is written once and not with the cockpit."""
    spec = spec or load_spec()
    mesh_spec = json.loads(Path(mesh_spec_path).read_text(encoding="utf-8"))
    return mesh_spec["vehicle"] == spec["vehicle"] and "dae" not in mesh_spec


def build(out_root, spec=None):
    """Write the GoPro DAE and its materials into the vehicle folder of the mod."""
    spec = spec or load_spec()
    return write_vehicle(out_root, spec["vehicle"], [mesh(spec)], materials(spec), {}, spec["dae"],
                         spec["materials_file"])
