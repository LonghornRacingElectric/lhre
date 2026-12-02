"""Normative reference for the bake-off: the lidar_cone_detector core, ROS removed.

Mirrors lhr_perception/lidar_cone_detector.py (_process, _stack_scan, _cluster,
_is_cone) and cone_map.update_cone_map on origin/main as of 12/1/26, with the
node defaults (sensor_transform_source=tf, height_filter_frame=base_link,
classify_sides ignored). Inputs come as matrices instead of TF lookups.

CLI (same contract every implementation follows):
    python3 reference.py DATASET_DIR PARAMS_TXT OUT_TXT
Writes OUT_TXT and prints "PROCESS_NS <n>" (processing time only, I/O excluded)
to stderr.
"""
from collections import deque
import os
import sys
import time

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree


def load_params(path):
    params = {}
    for line in open(path):
        if line.strip():
            key, value = line.split()
            params[key] = float(value)
    return params


def load_dataset(path):
    scans = []
    blob = np.fromfile(os.path.join(path, 'points.bin'), dtype='<f4').reshape(-1, 3)
    offset = 0
    for line in open(os.path.join(path, 'scans.txt')):
        fields = line.split()
        stamp, n = int(fields[0]), int(fields[1])
        vals = np.array([float(v) for v in fields[2:34]])
        scans.append((stamp, blob[offset:offset + n], vals[:16].reshape(4, 4),
                      vals[16:].reshape(4, 4)))
        offset += n
    assert offset == len(blob)
    return scans


def update_cone_map(detections, cone_map, association_radius):
    radius_sq = association_radius ** 2
    candidates = []
    for di, (mx, my) in enumerate(detections):
        for ci, entry in enumerate(cone_map):
            d2 = (mx - entry[0]) ** 2 + (my - entry[1]) ** 2
            if d2 < radius_sq:
                candidates.append((d2, di, ci))
    matched_d, matched_c = set(), set()
    for _, di, ci in sorted(candidates):
        if di in matched_d or ci in matched_c:
            continue
        mx, my = detections[di]
        entry = cone_map[ci]
        count = entry[2]
        entry[0] = (entry[0] * count + mx) / (count + 1)
        entry[1] = (entry[1] * count + my) / (count + 1)
        entry[2] = count + 1
        matched_d.add(di)
        matched_c.add(ci)
    for di, (mx, my) in enumerate(detections):
        if di not in matched_d:
            cone_map.append([mx, my, 1.0])


class DetectorCore:

    def __init__(self, p):
        self.p = p
        self.history = deque(maxlen=int(p['stack_max_frames']))
        self.last_ns = None
        self.cone_map = []

    def process(self, stamp_ns, points, s2b, b2m):
        p = self.p
        # Height band in base_link (float32 input promoted to float64 here).
        pts = points @ s2b[:3, :3].T + s2b[:3, 3]
        z = pts[:, 2]
        pts = pts[(z > p['ground_z_min']) & (z < p['ground_z_max'])]
        car = ((pts[:, 0] > p['car_x_min']) & (pts[:, 0] < p['car_x_max'])
               & (pts[:, 1] > -p['car_half_width']) & (pts[:, 1] < p['car_half_width']))
        pts = pts[~car]
        ranges = np.linalg.norm(pts[:, :2] - [s2b[0, 3], s2b[1, 3]], axis=1)
        pts = pts[(ranges > p['min_range']) & (ranges < p['max_range'])]
        mapped = pts @ b2m[:3, :3].T + b2m[:3, 3]

        # Bounded scan-time stack.
        if self.last_ns is not None and stamp_ns < self.last_ns:
            self.history.clear()
            self.cone_map.clear()
        if self.last_ns == stamp_ns:
            self.history.pop()
        self.last_ns = stamp_ns
        self.history.append((stamp_ns, mapped))
        oldest = stamp_ns - int(p['stack_window_sec'] * 1e9)
        while len(self.history) > 1 and self.history[0][0] <= oldest:
            self.history.popleft()
        stacked = np.concatenate([s for _, s in self.history], axis=0)

        detections = []
        for cluster in self._cluster(stacked):
            xy = cluster[:, :2]
            if len(xy) > p['max_cluster_points']:
                continue
            extent = xy.max(axis=0) - xy.min(axis=0)
            if extent[0] > p['max_cluster_extent'] or extent[1] > p['max_cluster_extent']:
                continue
            c = cluster.mean(axis=0)
            detections.append((float(c[0]), float(c[1])))
        update_cone_map(detections, self.cone_map, p['dedup_radius'])
        return detections, [list(e) for e in self.cone_map]

    def _cluster(self, points):
        xy = points[:, :2]
        min_pts = int(self.p['min_cluster_points'])
        if len(xy) < min_pts:
            return []
        pairs = cKDTree(xy).query_pairs(self.p['cluster_radius'], output_type='ndarray')
        graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])),
                           shape=(len(xy), len(xy)))
        _, labels = connected_components(graph, directed=False)
        order = np.argsort(labels, kind='stable')
        groups = np.split(order, np.flatnonzero(np.diff(labels[order])) + 1)
        # Spec: clusters come out ordered by their smallest member index.
        firsts = [g[0] for g in groups]
        assert firsts == sorted(firsts), 'component labels not in min-index order'
        return [points[g] for g in groups if len(g) >= min_pts]


def write_output(path, results):
    with open(path, 'w') as f:
        for i, (dets, cmap) in enumerate(results):
            f.write(f'scan {i} {len(dets)} {len(cmap)}\n')
            for x, y in dets:
                f.write(f'd {x!r} {y!r}\n')
            for x, y, c in cmap:
                f.write(f'm {x!r} {y!r} {int(c)}\n')


def main():
    dataset, params_path, out = sys.argv[1:4]
    scans = load_dataset(dataset)
    core = DetectorCore(load_params(params_path))
    results = []
    t0 = time.perf_counter_ns()
    for stamp, pts, s2b, b2m in scans:
        results.append(core.process(stamp, pts, s2b, b2m))
    elapsed = time.perf_counter_ns() - t0
    write_output(out, results)
    print(f'PROCESS_NS {elapsed}', file=sys.stderr)


if __name__ == '__main__':
    main()
