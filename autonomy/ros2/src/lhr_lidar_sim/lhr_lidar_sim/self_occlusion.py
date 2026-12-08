#!/usr/bin/env python3
"""
Where the Mid-360's beams hit Orion's own body. No ROS.

The sensor is bolted to the sprung body, so apart from suspension travel
and steer the car never moves relative to it. Each beam of the vendor
table therefore always meets the car at the same range, or never does,
and that range is worked out once per table row and kept: a static
per-beam mask. The caster then lets the nearer of the car and the scene
win, like any other surface.

The car is the CAD parts ``lhr_vehicle`` ships for the viewer
(``meshes/parts``), at rest: the body, uprights and wheels, and later the
suspension links. The seated driver stays out unless asked for, because
whether the seat is occupied is still open (#449).

Ray casting follows the 12/7 LiDAR self-occlusion study
(lhr-test-data/2026-12-07-lidar-occlusion): every beam starts at one
point, so triangles are binned by the directions they cover on a cube map
around it, and each beam is tested only against its own cell's triangles
with Moller-Trumbore. A gnomonic projection keeps triangle edges straight
on each face, so a triangle's footprint is exactly the box of its
projected corners, clipped at the face plane, and the culling cannot drop
a real hit.
"""

import json
from pathlib import Path
import struct

import numpy as np

DRIVER_KIND = 'driver'

# Cube faces as (major axis, u axis, v axis, sign).
_FACES = ((0, 1, 2, 1.0), (0, 1, 2, -1.0), (1, 2, 0, 1.0), (1, 2, 0, -1.0),
          (2, 0, 1, 1.0), (2, 0, 1, -1.0))
_EPS = 1e-12


def read_glb_triangles(path) -> np.ndarray:
    """Return an (N, 3, 3) float64 array of one GLB's triangles, every primitive."""
    raw = Path(path).read_bytes()
    magic, version, _ = struct.unpack('<III', raw[:12])
    if magic != 0x46546C67 or version != 2:
        raise ValueError(f'{path}: not a glTF 2 binary')
    json_len, json_type = struct.unpack('<II', raw[12:20])
    if json_type != 0x4E4F534A:
        raise ValueError(f'{path}: first chunk is not JSON')
    doc = json.loads(raw[20:20 + json_len])
    bin_start = 28 + json_len
    bin_len, bin_type = struct.unpack('<II', raw[20 + json_len:bin_start])
    if bin_type != 0x004E4942:
        raise ValueError(f'{path}: second chunk is not BIN')
    blob = raw[bin_start:bin_start + bin_len]

    def accessor(index, dtype, width):
        acc = doc['accessors'][index]
        view = doc['bufferViews'][acc['bufferView']]
        start = view.get('byteOffset', 0) + acc.get('byteOffset', 0)
        count = acc['count'] * width
        return np.frombuffer(blob, dtype=dtype, count=count, offset=start)

    index_dtype = {5121: '<u1', 5123: '<u2', 5125: '<u4'}
    triangles = []
    for mesh in doc['meshes']:
        for prim in mesh['primitives']:
            if prim.get('mode', 4) != 4:
                raise ValueError(f'{path}: only triangle lists are supported')
            points = accessor(prim['attributes']['POSITION'], '<f4', 3).reshape(-1, 3)
            index_acc = doc['accessors'][prim['indices']]
            faces = accessor(prim['indices'], index_dtype[index_acc['componentType']], 1)
            triangles.append(points[faces.reshape(-1, 3)])
    if not triangles:
        return np.empty((0, 3, 3))
    return np.concatenate(triangles).astype(np.float64)


def car_triangles(parts_file=None, include_driver=False) -> np.ndarray:
    """
    Return Orion's parts at rest as (N, 3, 3) triangles in base_link.

    Every part in the manifest counts except the seated driver, which only
    counts with ``include_driver``. A manifest without one fails then,
    rather than quietly casting an empty seat.
    """
    from lhr_vehicle.articulation import parts_path
    path = Path(parts_file) if parts_file is not None else parts_path()
    manifest = json.loads(path.read_text())
    # base_link is the rear axle on the ground; the CAD origin is the front axle.
    shift = -float(manifest['rear_axle_x_m'])
    chosen = [part for part in manifest['parts']
              if include_driver or part['kind'] != DRIVER_KIND]
    if include_driver and not any(part['kind'] == DRIVER_KIND for part in chosen):
        raise ValueError(f'{path} has no {DRIVER_KIND} part to occlude with')
    triangles = np.concatenate([read_glb_triangles(path.parent / part['file'])
                                for part in chosen])
    triangles[:, :, 0] += shift
    return triangles


class TriangleCaster:
    """Nearest triangle along unit rays from the origin, culled by cube-map cell."""

    def __init__(self, triangles, cells_per_edge=256):
        tris = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
        # Moller-Trumbore with every ray starting at the origin: with s = -a,
        # det = d.(e2 x e1), u det = d.(e2 x s), v det = d.(s x e1) and
        # t det = e2.(s x e1). Only d varies per ray, so each test is three
        # dot products against vectors kept per triangle.
        a, e1, e2 = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
        q = np.cross(-a, e1)
        self._dots = np.stack((np.cross(e2, e1), np.cross(e2, -a), q), axis=1)
        self._t_det = np.einsum('ij,ij->i', e2, q)
        n = self._n = int(cells_per_edge)
        ids, cells = [], []
        for face, (k, ua, va, sign) in enumerate(_FACES):
            w, u, v = sign * tris[:, :, k], tris[:, :, ua], tris[:, :, va]
            cu, cv, ok = [], [], []
            for i in range(3):
                front = w[:, i] > _EPS
                ww = np.where(front, w[:, i], 1.0)
                cu.append(u[:, i] / ww)
                cv.append(v[:, i] / ww)
                ok.append(front)
            # An edge that crosses the face plane runs off to infinity in the
            # projection; its crossing point, pushed out, bounds that side.
            for i, j in ((0, 1), (1, 2), (2, 0)):
                cross = (w[:, i] > _EPS) != (w[:, j] > _EPS)
                den = np.where(cross, w[:, j] - w[:, i], 1.0)
                t = (_EPS - w[:, i]) / den
                cu.append(np.clip((u[:, i] + t * (u[:, j] - u[:, i])) / _EPS, -1e9, 1e9))
                cv.append(np.clip((v[:, i] + t * (v[:, j] - v[:, i])) / _EPS, -1e9, 1e9))
                ok.append(cross)
            cu, cv, ok = np.stack(cu, 1), np.stack(cv, 1), np.stack(ok, 1)
            umin = np.where(ok, cu, np.inf).min(1)
            umax = np.where(ok, cu, -np.inf).max(1)
            vmin = np.where(ok, cv, np.inf).min(1)
            vmax = np.where(ok, cv, -np.inf).max(1)
            keep = np.nonzero(ok.any(1) & (umax >= -1) & (umin <= 1)
                              & (vmax >= -1) & (vmin <= 1))[0]
            i0, i1 = self._cell(umin[keep]), self._cell(umax[keep])
            j0, j1 = self._cell(vmin[keep]), self._cell(vmax[keep])
            span = j1 - j0 + 1
            count = (i1 - i0 + 1) * span
            repeat = np.repeat(np.arange(len(keep)), count)
            local = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count)
            ids.append(keep[repeat])
            cells.append(face * n * n + (i0[repeat] + local // span[repeat]) * n
                         + j0[repeat] + local % span[repeat])
        ids = np.concatenate(ids) if ids else np.empty(0, np.int64)
        cells = np.concatenate(cells) if cells else np.empty(0, np.int64)
        order = np.argsort(cells, kind='stable')
        self._tri = ids[order].astype(np.int64)
        sorted_cells = cells[order]
        every = np.arange(6 * n * n)
        self._start = np.searchsorted(sorted_cells, every, 'left')
        self._end = np.searchsorted(sorted_cells, every, 'right')

    def _cell(self, x):
        n = self._n
        return np.clip(np.floor((np.clip(x, -1, 1) + 1) * 0.5 * n), 0, n - 1).astype(np.int64)

    def _cells_of(self, d):
        rows = np.arange(len(d))
        k = np.argmax(np.abs(d), 1)
        s = np.sign(d[rows, k])
        w = s * d[rows, k]
        u = d[rows, np.array([1, 2, 0])[k]] / w
        v = d[rows, np.array([2, 0, 1])[k]] / w
        n = self._n
        return (2 * k + (s < 0)) * n * n + self._cell(u) * n + self._cell(v)

    def cast(self, directions, max_pairs=250_000) -> np.ndarray:
        """Return the range to the nearest triangle per unit direction, inf if none."""
        d = np.asarray(directions, dtype=np.float64).reshape(-1, 3)
        best = np.full(len(d), np.inf)
        if not len(d) or not len(self._tri):
            return best
        cells = self._cells_of(d)
        start, length = self._start[cells], self._end[cells] - self._start[cells]
        total = np.cumsum(length)
        lo = 0
        while lo < len(d):
            base = total[lo - 1] if lo else 0
            hi = max(int(np.searchsorted(total, base + max_pairs, 'right')), lo + 1)
            lengths = length[lo:hi]
            pairs = int(lengths.sum())
            if pairs:
                ray = np.repeat(np.arange(lo, hi), lengths)
                offset = (np.arange(pairs) - np.repeat(np.cumsum(lengths) - lengths, lengths)
                          + np.repeat(start[lo:hi], lengths))
                tri = self._tri[offset]
                det, u, v = np.einsum('pij,pj->ip', self._dots[tri], d[ray])
                # Scaled by det's sign, so the barycentric tests need no division.
                sign = np.where(det < 0.0, -1.0, 1.0)
                u, v, t_det, size = u * sign, v * sign, self._t_det[tri] * sign, det * sign
                hit = ((size > 1e-14) & (u >= 0) & (v >= 0) & (u + v <= size)
                       & (t_det > 1e-9 * size))
                np.minimum.at(best, ray[hit], t_det[hit] / size[hit])
            lo = hi
        return best


class SelfOcclusion:
    """
    The car's range along each beam, for one mount.

    ``triangles`` are in base_link; ``rotation`` and ``translation`` place
    the sensor in base_link. ``ranges`` casts any beam set on demand.
    ``table_ranges`` serves vendor-table rows from a cache, casting a row
    the first time it is used; ``fill_table`` casts them all at once,
    which is what a run that keeps one mount does at startup, so no frame
    of it pays for the cast.
    """

    def __init__(self, triangles, rotation, translation, table_rows=0):
        rotation = np.asarray(rotation, dtype=np.float64)
        # Into the sensor frame: p_sensor = R^T (p_base - t).
        local = (np.asarray(triangles, dtype=np.float64).reshape(-1, 3)
                 - np.asarray(translation, dtype=np.float64)) @ rotation
        self._caster = TriangleCaster(local.reshape(-1, 3, 3))
        self._table = np.full(int(table_rows), np.nan)

    def ranges(self, directions) -> np.ndarray:
        """Return the car's range along each sensor-frame unit direction, inf if clear."""
        return self._caster.cast(directions)

    def fill_table(self, directions):
        """Cast every vendor-table row; ``directions`` holds one per row."""
        self.table_ranges(np.arange(len(self._table)), directions)

    def table_ranges(self, rows, directions) -> np.ndarray:
        """Return the car's range for vendor-table ``rows``, whose directions are given."""
        rows = np.asarray(rows)
        missing = np.isnan(self._table[rows])
        if np.any(missing):
            # A frame can hold a row twice only if it is longer than the table.
            fresh, first = np.unique(rows[missing], return_index=True)
            self._table[fresh] = self._caster.cast(
                np.asarray(directions)[np.nonzero(missing)[0][first]])
        return self._table[rows]
