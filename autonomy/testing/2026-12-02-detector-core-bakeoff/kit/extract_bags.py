"""Turn the 10/4 Mid-360 bags into language-neutral bake-off datasets.

Run on a machine with ROS 2 Jazzy and the lhre workspace sourced:
    python3 extract_bags.py BAG_DIR OUT_DIR

Each dataset directory gets:
    scans.txt   one line per scan: stamp_ns n_points s2b[16] b2m[16]
                (row-major 4x4 sensor->base_link and base_link->map, float64)
    points.bin  all scans' points back to back, float32 x y z
params.txt (in OUT_DIR) holds the detector parameters, including the
vehicle-derived exclusion box, exactly as the ROS node computes them.
"""
import math
import os
import sys

import numpy as np
import rosbag2_py
from rclpy.serialization import deserialize_message
from rosidl_runtime_py.utilities import get_message
from sensor_msgs_py import point_cloud2


def quat_matrix(x, y, z, w):
    n = math.sqrt(x * x + y * y + z * z + w * w)
    x, y, z, w = x / n, y / n, z / n, w / n
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def pose_matrix(t, q):
    m = np.eye(4)
    m[:3, :3] = quat_matrix(*q)
    m[:3, 3] = t
    return m


def slerp(q0, q1, a):
    q0, q1 = np.asarray(q0, float), np.asarray(q1, float)
    d = float(np.dot(q0, q1))
    if d < 0:
        q1, d = -q1, -d
    if d > 0.9995:
        q = q0 + a * (q1 - q0)
        return q / np.linalg.norm(q)
    th = math.acos(d)
    return (math.sin((1 - a) * th) * q0 + math.sin(a * th) * q1) / math.sin(th)


def read_bag(path):
    reader = rosbag2_py.SequentialReader()
    reader.open(rosbag2_py.StorageOptions(uri=path, storage_id='mcap'),
                rosbag2_py.ConverterOptions('cdr', 'cdr'))
    types = {t.name: t.type for t in reader.get_all_topics_and_types()}
    clouds, odom, static = [], [], []
    while reader.has_next():
        topic, data, _ = reader.read_next()
        if topic not in ('/lhr/lidar/points', '/lhr/vehicle/odom', '/tf_static'):
            continue
        msg = deserialize_message(data, get_message(types[topic]))
        if topic == '/lhr/lidar/points':
            clouds.append(msg)
        elif topic == '/lhr/vehicle/odom':
            s = msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec
            p, o = msg.pose.pose.position, msg.pose.pose.orientation
            odom.append((s, (p.x, p.y, p.z), (o.x, o.y, o.z, o.w)))
        else:
            static.extend(msg.transforms)
    odom.sort()
    return clouds, odom, static


def sensor_to_base(static, frame):
    for tr in static:
        if tr.header.frame_id == 'base_link' and tr.child_frame_id == frame:
            t, q = tr.transform.translation, tr.transform.rotation
            return pose_matrix((t.x, t.y, t.z), (q.x, q.y, q.z, q.w))
    raise SystemExit(f'no base_link->{frame} in /tf_static')


def base_to_map(odom, stamp):
    """tf2-style lookup: interpolate between bracketing odometry samples."""
    stamps = [o[0] for o in odom]
    if not odom or stamp < stamps[0] or stamp > stamps[-1]:
        return None
    i = int(np.searchsorted(stamps, stamp))
    if stamps[i] == stamp:
        return pose_matrix(odom[i][1], odom[i][2])
    (s0, t0, q0), (s1, t1, q1) = odom[i - 1], odom[i]
    a = (stamp - s0) / (s1 - s0)
    t = tuple(t0[k] + a * (t1[k] - t0[k]) for k in range(3))
    return pose_matrix(t, slerp(q0, q1, a))


def cloud_points(msg):
    pts = point_cloud2.read_points_numpy(
        msg, field_names=('x', 'y', 'z'), skip_nans=True).reshape(-1, 3)
    pts = pts[np.isfinite(pts).all(axis=1)]
    return np.ascontiguousarray(pts, dtype=np.float32)


def write_dataset(out, scans):
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, 'scans.txt'), 'w') as meta, \
            open(os.path.join(out, 'points.bin'), 'wb') as blob:
        for stamp, pts, s2b, b2m in scans:
            vals = ' '.join(repr(float(v)) for v in (*s2b.ravel(), *b2m.ravel()))
            meta.write(f'{stamp} {len(pts)} {vals}\n')
            blob.write(np.ascontiguousarray(pts, dtype='<f4').tobytes())
    print(out, len(scans), 'scans', sum(len(s[1]) for s in scans), 'points')


def synthetic_pose(t):
    yaw = 0.1 * t
    q = (0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2))
    return pose_matrix((2.0 * t, 0.5 * math.sin(0.5 * t), 0.0), q)


def main():
    bag_dir, out_dir = sys.argv[1], sys.argv[2]
    bags = sorted(os.path.join(bag_dir, f) for f in os.listdir(bag_dir) if f.endswith('.mcap'))
    real, dropped = [], 0
    per_bag = {}
    for bag in bags:
        clouds, odom, static = read_bag(bag)
        scans = []
        for msg in clouds:
            stamp = msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec
            b2m = base_to_map(odom, stamp)
            if b2m is None:
                dropped += 1
                continue
            scans.append((stamp, cloud_points(msg),
                          sensor_to_base(static, msg.header.frame_id), b2m))
        per_bag[os.path.basename(bag)] = scans
        real.extend(scans)
    print('dropped (no scan-time odometry):', dropped)
    write_dataset(os.path.join(out_dir, 'd1_real'), real)

    # d2: one real recording driven along a synthetic path, plus edge cases.
    base = per_bag['large_out_15p16m_level.mcap']
    t0 = base[0][0]
    moving = [(s, p, s2b, synthetic_pose((s - t0) * 1e-9)) for s, p, s2b, _ in base]
    s, p, s2b, b2m = moving[100]
    edge = moving[:101] + [(s, p, s2b, b2m)]                  # same stamp twice
    gap = s + 50_000_000
    edge.append((gap, np.zeros((0, 3), np.float32), s2b, synthetic_pose((gap - t0) * 1e-9)))
    two = moving[101][1][:2]
    edge.append((gap + 1_000_000, two, s2b, synthetic_pose((gap + 1_000_000 - t0) * 1e-9)))
    edge += moving[101:]
    edge += moving[20:60]                                      # time goes backwards: reset
    write_dataset(os.path.join(out_dir, 'd2_moving_edges'), edge)

    from lhr_vehicle import load_vehicle
    veh = load_vehicle()
    body_front_x = veh.chassis_center_x_m + veh.body_length_m / 2.0
    params = {
        'car_x_min': -(veh.wheel_radius_m + 0.3),
        'car_x_max': body_front_x + 0.25,
        'car_half_width': veh.half_track_m + veh.wheel_width_m / 2.0 + 0.12,
        'ground_z_min': 0.05, 'ground_z_max': 0.55,
        'min_range': 0.9, 'max_range': 20.0,
        'stack_window_sec': 0.5, 'stack_max_frames': 10,
        'cluster_radius': 0.35, 'min_cluster_points': 3,
        'max_cluster_points': 500, 'max_cluster_extent': 0.5,
        'dedup_radius': 0.6,
    }
    with open(os.path.join(out_dir, 'params.txt'), 'w') as f:
        for k, v in params.items():
            f.write(f'{k} {v!r}\n')
    print(params)


if __name__ == '__main__':
    main()
