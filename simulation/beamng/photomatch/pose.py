"""Solve where a photo's camera was, from known points on the car (perspective-n-point).

Frames: the car frame is x forward, y left, z up, with the origin on the ground under the front axle (the mesh
frame). The camera frame is the usual pinhole one: x right, y down, z forward. Pixels count from the top left
corner of the full photo, and the principal point is the image centre.
"""
import json
import math
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

POINTS = Path(__file__).resolve().parent / "points"
UP = np.array([0.0, 0.0, 1.0])


def load(path):
    """Read a point file. Each point is [u_px, v_px, x_m, y_m, z_m, name]."""
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("focal_mm", "sensor_w_mm", "size", "points"):
        if key not in cfg:
            raise ValueError(f"{path}: the point file has no {key!r}")
    return cfg


def focal_px(cfg):
    """The EXIF focal length in pixels of the full photo width."""
    return cfg["focal_mm"] / cfg["sensor_w_mm"] * cfg["size"][0]


def project(xyz, rvec, tvec, f_px, size, k1=0.0):
    """Car-frame points to photo pixels. k1 is one radial distortion term on normalized image coordinates."""
    cam = np.asarray(xyz, float) @ Rotation.from_rotvec(rvec).as_matrix().T + tvec
    xy = cam[:, :2] / cam[:, 2:3]
    xy = xy * (1.0 + k1 * (xy ** 2).sum(axis=1, keepdims=True))
    return np.c_[size[0] / 2 + f_px * xy[:, 0], size[1] / 2 + f_px * xy[:, 1]], cam[:, 2]


def look_at(position, target):
    """The rotation vector and translation of a camera at position that looks at target, with no roll."""
    fwd = np.asarray(target, float) - position
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, UP)
    if np.linalg.norm(right) < 1e-9:
        right = np.array([0.0, -1.0, 0.0])
    right /= np.linalg.norm(right)
    down = np.cross(fwd, right)
    rot = np.vstack([right, down, fwd])
    return Rotation.from_matrix(rot).as_rotvec(), -rot @ position


def _starts(xyz):
    """Camera positions around the points to start the fit from: directions on a sphere at three distances."""
    centre = xyz.mean(axis=0)
    n = 40
    for i in range(n):
        z = 1 - 2 * (i + 0.5) / n
        if z < -0.2:
            continue
        r, phi = math.sqrt(1 - z * z), i * math.pi * (3 - math.sqrt(5))
        for dist_m in (1.5, 4.0, 10.0):
            pos = centre + dist_m * np.array([r * math.cos(phi), r * math.sin(phi), z])
            yield look_at(pos, centre)


def solve(cfg, free=False):
    """Fit the camera pose to the points, with the EXIF focal length or, with free=True, a fitted one and k1.

    Returns a JSON-ready dict: the camera position, forward and up vectors in the car frame, the fields of view, the
    focal length, the fit and the residual of each point in pixels (projected minus observed).
    """
    pts = cfg["points"]
    if len(pts) < 4:
        raise ValueError(f"a pose needs at least 4 points, the file has {len(pts)}")
    uv = np.array([p[:2] for p in pts], float)
    xyz = np.array([p[2:5] for p in pts], float)
    size = cfg["size"]
    f0 = focal_px(cfg)

    def residuals(x, f_px, k1):
        proj, depth = project(xyz, x[:3], x[3:6], f_px, size, k1)
        # A point behind the camera costs a lot, so the fit never settles on a mirror image of the car.
        return np.r_[(proj - uv).ravel(), 1e4 * np.minimum(depth, 0.0)]

    best = None
    for rvec, tvec in _starts(xyz):
        fit = least_squares(residuals, np.r_[rvec, tvec], args=(f0, 0.0), method="lm")
        if best is None or fit.cost < best.cost:
            best = fit
    x, f_px, k1 = best.x, f0, 0.0
    if free:
        fit = least_squares(lambda p: residuals(p[:6], p[6], p[7]), np.r_[x, f0, 0.0], method="lm",
                            x_scale=np.r_[np.full(6, 0.1), 0.1 * f0, 0.1])
        x, f_px, k1 = fit.x[:6], fit.x[6], fit.x[7]
    proj, depth = project(xyz, x[:3], x[3:6], f_px, size, k1)
    if (depth <= 0).any():
        raise ValueError("no pose puts every point in front of the camera. Check the point file")
    err = proj - uv
    rot = Rotation.from_rotvec(x[:3]).as_matrix()
    return {
        "photo": cfg.get("photo"),
        "pos": (-rot.T @ x[3:6]).tolist(),
        "fwd": rot[2].tolist(),
        "up": (-rot[1]).tolist(),
        "vfov_deg": math.degrees(2 * math.atan(size[1] / 2 / f_px)),
        "hfov_deg": math.degrees(2 * math.atan(size[0] / 2 / f_px)),
        "aspect": size[0] / size[1],
        "f_px": f_px,
        "f_exif_px": f0,
        "k1": k1,
        "size": list(size),
        "rms_px": float(np.sqrt((err ** 2).sum(axis=1).mean())),
        "residuals_px": {p[5]: [round(float(e[0]), 1), round(float(e[1]), 1)] for p, e in zip(pts, err, strict=True)},
        "rvec": x[:3].tolist(),
        "tvec": x[3:6].tolist(),
    }


def project_game(xyz, pose, width_px, height_px):
    """Car-frame points to pixels of a game screenshot taken from the pose, with the game's vertical field of view.

    The game screenshot is wider than the photo. Crop its centre to the photo's aspect to compare the two.
    """
    pos, fwd, up = (np.asarray(pose[k], float) for k in ("pos", "fwd", "up"))
    right = np.cross(fwd, up)
    right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    f_px = height_px / 2 / math.tan(math.radians(pose["vfov_deg"]) / 2)
    q = np.asarray(xyz, float) - pos
    depth = q @ fwd
    return np.c_[width_px / 2 + f_px * (q @ right) / depth, height_px / 2 - f_px * (q @ up) / depth]
