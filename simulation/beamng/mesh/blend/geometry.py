import numpy as np


def orientation(positions, triangles):
    # Signed volume about the centroid, and how far the surface is from closed (0 = closed).
    v = np.asarray(positions, dtype=float)[np.asarray(triangles, dtype=np.int64).reshape(-1, 3)]
    v = v - v.reshape(-1, 3).mean(axis=0)
    cross = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    area = np.linalg.norm(cross, axis=1).sum()
    if area == 0:
        return 0.0, 1.0
    volume = float(np.einsum("ij,ij->i", v[:, 0], np.cross(v[:, 1], v[:, 2])).sum() / 6.0)
    return volume, float(np.linalg.norm(cross.sum(axis=0)) / area)


def faces_away_from_axis(positions, triangles, axis_z):
    # True when the surface faces away from the car's long axis (x) at height axis_z, area weighted.
    v = np.asarray(positions, dtype=float)[np.asarray(triangles, dtype=np.int64).reshape(-1, 3)]
    cross = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    radial = v.mean(axis=1) * [0.0, 1.0, 1.0] - [0.0, 0.0, axis_z]
    return float(np.einsum("ij,ij->i", cross, radial).sum()) >= 0.0


def box_uvs(loop_positions, loop_normals, tile_m):
    p = np.asarray(loop_positions, dtype=float) / tile_m
    axis = np.argmax(np.abs(np.asarray(loop_normals, dtype=float)), axis=1)
    pairs = np.array([[1, 2], [0, 2], [0, 1]])[axis]
    return np.take_along_axis(p, pairs, axis=1)
