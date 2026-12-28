import numpy as np

from beamng.mesh.cones import load_cone_geometry

# The scene depth at a pixel of a cone is the depth of the cone itself. The tolerance covers the 32 sides of the mesh
# and the rounding of the ground height.
TOLERANCE_M = 0.03


def cone_size(kind):
    spec = load_cone_geometry().CONE_SPECS[kind]
    return spec.height_m, spec.base_width_m, spec.base_height_m


def cone_depth(kind, camera, eye, cols, rows):
    """The depth along the optical axis of a lone upright cone at each pixel, or infinity. `eye` is the camera pose in
    the cone's frame, whose origin is the centre of the base on the ground."""
    height, width, slab = cone_size(kind)
    radius = width / 2
    rays = np.stack([(cols - camera.cx) / camera.focal, (rows - camera.cy) / camera.focal, np.ones(cols.shape)], axis=-1)
    d = rays @ eye.rotation.T
    o = eye.position
    best = np.full(cols.shape, np.inf)
    k = radius / height
    top = height - o[2]
    a = d[..., 0] ** 2 + d[..., 1] ** 2 - (k * d[..., 2]) ** 2
    b = d[..., 0] * o[0] + d[..., 1] * o[1] + k * k * top * d[..., 2]
    c = o[0] ** 2 + o[1] ** 2 - (k * top) ** 2
    with np.errstate(divide="ignore", invalid="ignore"):
        root = np.sqrt(b * b - a * c)
        for t in ((-b - root) / a, (-b + root) / a):
            z = o[2] + t * d[..., 2]
            ok = (t > 0) & (z >= slab) & (z <= height)
            best = np.where(ok & (t < best), t, best)
        lo, hi = np.array([-radius, -radius, 0.0]), np.array([radius, radius, slab])
        t0, t1 = (lo - o) / d, (hi - o) / d
        enter, leave = np.minimum(t0, t1).max(axis=-1), np.maximum(t0, t1).min(axis=-1)
    ok = (enter > 0) & (enter <= leave)
    return np.where(ok & (enter < best), enter, best)


def label(cone, camera, eye, depth):
    """The label of one cone in one image, or None when no pixel shows it.

    `eye` is the camera pose in the map frame and `depth` the depth image of the scene in m."""
    height, width, _ = cone_size(cone["class"])
    base = np.array([cone["x"], cone["y"], cone["z"]])
    half = width / 2
    corners = np.array([[x, y, z] for x in (-half, half) for y in (-half, half) for z in (0.0, height)]) + base
    seen = (corners - eye.position) @ eye.rotation
    if seen[:, 2].min() < 0.1:
        return None
    u, v = camera.focal * seen[:, :2].T / seen[:, 2] + np.array([[camera.cx], [camera.cy]])
    edges = [int(np.floor(u.min())), int(np.floor(v.min())), int(np.ceil(u.max())), int(np.ceil(v.max()))]
    x0, y0 = max(edges[0], 0), max(edges[1], 0)
    x1, y1 = min(edges[2], camera.width - 1), min(edges[3], camera.height - 1)
    if x0 > x1 or y0 > y1:
        return None
    rows, cols = np.mgrid[y0:y1 + 1, x0:x1 + 1]
    local = type(eye)(eye.rotation, eye.position - base)
    want = cone_depth(cone["class"], camera, local, cols, rows)
    have = depth[y0:y1 + 1, x0:x1 + 1]
    visible = np.abs(have - want) < TOLERANCE_M
    hidden = np.isfinite(want) & (have <= want - TOLERANCE_M)
    count = int(visible.sum())
    if not count:
        return None
    ys, xs = np.nonzero(visible)
    middle = base + [0.0, 0.0, height / 2]
    return {"id": cone["id"], "class": cone["class"],
            "box": [int(x0 + xs.min()), int(y0 + ys.min()), int(np.ptp(xs)) + 1, int(np.ptp(ys)) + 1],
            "visible_px": count, "distance_m": round(float(np.linalg.norm(middle - eye.position)), 3),
            "occlusion": round(float(hidden.sum() / (hidden.sum() + count)), 3),
            "truncated": edges[0] < 0 or edges[1] < 0 or edges[2] > camera.width - 1 or edges[3] > camera.height - 1}


def label_image(cones, camera, eye, depth, max_range_m=40.0):
    out = []
    for cone in cones:
        if np.hypot(cone["x"] - eye.position[0], cone["y"] - eye.position[1]) > max_range_m:
            continue
        found = label(cone, camera, eye, depth)
        if found:
            out.append(found)
    return sorted(out, key=lambda c: c["distance_m"])
