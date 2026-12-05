"""Play a bag's sensor topics on the wall clock, restamped to the moment they go out.

    python3 player.py BAG OUT.json [--rate R] [--topics T ...] [--seed-topic T]
                      [--seed-s S] [--static-odom] [--skip-s S] [--duration-s S]

Stands in for the car's sensor drivers, so the stack runs with use_sim_time
off and no simulator. Messages go out in header-stamp order at the spacing
the stamps give (divided by --rate), which is the capture time, not the
recorder's receive time: a gate bag recorded at 0.05x real time still plays
at 1x. Each message's header stamp is overwritten with the wall clock at
publish (bytes 4 to 12 of the CDR, the header's stamp, for every message
type here), so freshness checks and scan-time TF lookups see live data. Raw
bytes are published, never deserialized, so the player stays cheap.

--seed-topic (default /lhr/vehicle/odom_truth) is only published for the
first --seed-s seconds: the EKF seeds its pose from it, like the survey fix
it stands in for, and on the car nothing else would publish it.
--static-odom adds an identity /lhr/vehicle/odom at 50 Hz, for detector-only
replays of stationary recordings that carry no odometry.
/tf_static, when the bag has it, goes out once, transient-local.

OUT.json gets per-topic counts and the player's own lateness (publish time
minus schedule), which says whether the harness kept up.
"""
import argparse
import json
import struct
import time

import rclpy
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from rclpy.serialization import serialize_message
from rosbag2_py import ConverterOptions, SequentialReader, StorageOptions
from rosidl_runtime_py.utilities import get_message

INPUTS = ['/lhr/lidar/points', '/lhr/imu/data', '/lhr/sensor/wheel_speeds',
          '/lhr/vehicle/steering_measured', '/lhr/vehicle/odom_truth',
          '/lhr/sensor/zed2i/left/image_rect', '/lhr/sensor/zed2i/left/camera_info']


def stamp_ns(raw):
    sec, nsec = struct.unpack_from('<iI', raw, 4)
    return sec * 1_000_000_000 + nsec


def restamped(raw, now_ns):
    return raw[:4] + struct.pack('<iI', now_ns // 1_000_000_000, now_ns % 1_000_000_000) + raw[12:]


def load(bag, topics, skip_s, duration_s):
    reader = SequentialReader()
    reader.open(StorageOptions(uri=bag, storage_id=''), ConverterOptions('', ''))
    types = {t.name: t.type for t in reader.get_all_topics_and_types()}
    static, msgs = [], []
    while reader.has_next():
        topic, raw, _ = reader.read_next()
        if topic == '/tf_static':
            static.append(raw)
        elif topic in topics:
            msgs.append((stamp_ns(raw), topic, raw))
    msgs.sort(key=lambda m: m[0])
    if msgs and (skip_s or duration_s):
        t0 = msgs[0][0] + int(skip_s * 1e9)
        t1 = t0 + int(duration_s * 1e9) if duration_s else float('inf')
        msgs = [m for m in msgs if t0 <= m[0] < t1]
    return types, static, msgs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('bag')
    parser.add_argument('out')
    parser.add_argument('--rate', type=float, default=1.0)
    parser.add_argument('--topics', nargs='+', default=INPUTS)
    parser.add_argument('--seed-topic', default='/lhr/vehicle/odom_truth')
    parser.add_argument('--seed-s', type=float, default=1.0)
    parser.add_argument('--static-odom', action='store_true')
    parser.add_argument('--skip-s', type=float, default=0.0)
    parser.add_argument('--duration-s', type=float, default=0.0)
    args = parser.parse_args()

    types, static, msgs = load(args.bag, set(args.topics), args.skip_s, args.duration_s)
    if not msgs:
        raise SystemExit(f'no messages on {args.topics} in {args.bag}')
    rclpy.init()
    node = rclpy.create_node('bag_player')
    # Reliable keep-last suits every subscriber here: a best-effort one still
    # matches, and nothing blocks on a slow reader.
    qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
    pubs = {t: node.create_publisher(get_message(types[t]), t, qos)
            for t in sorted({m[1] for m in msgs})}
    keep = []
    if static:
        latched = QoSProfile(depth=len(static), reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        tf_static = node.create_publisher(get_message('tf2_msgs/msg/TFMessage'),
                                          '/tf_static', latched)
        for raw in static:
            tf_static.publish(raw)
        keep.append(tf_static)
    odom_pub, odom_raw = None, None
    if args.static_odom:
        Odometry = get_message('nav_msgs/msg/Odometry')
        odom = Odometry()
        odom.header.frame_id, odom.child_frame_id = 'map', 'base_link'
        odom.pose.pose.orientation.w = 1.0
        odom_raw = serialize_message(odom)
        odom_pub = node.create_publisher(Odometry, '/lhr/vehicle/odom', qos)
    time.sleep(1.0)  # let discovery finish before the first message

    first = msgs[0][0]
    start = time.time_ns() + 200_000_000
    late = {t: [] for t in pubs}
    sent = {t: 0 for t in pubs}
    scans = []
    next_odom = start
    for stamp, topic, raw in msgs:
        due = start + int((stamp - first) / args.rate)
        if topic == args.seed_topic and stamp - first > args.seed_s * 1e9:
            continue
        while True:
            now = time.time_ns()
            if odom_pub is not None and now >= next_odom:
                odom_pub.publish(restamped(odom_raw, now))
                next_odom += 20_000_000
                continue
            wait = min(due, next_odom if odom_pub is not None else due) - now
            if wait <= 0:
                break
            time.sleep(min(wait, 2_000_000) / 1e9)
        now = time.time_ns()
        pubs[topic].publish(restamped(raw, now))
        late[topic].append((now - due) / 1e6)
        sent[topic] += 1
        if topic == '/lhr/lidar/points':
            scans.append(now)
    end = time.time_ns()

    def q(values, f):
        values = sorted(values)
        return values[min(len(values) - 1, int(f * len(values)))] if values else None

    report = {
        'bag': args.bag, 'rate': args.rate, 'start_ns': start, 'end_ns': end,
        'bag_span_s': (msgs[-1][0] - first) / 1e9, 'sent': sent,
        'late_ms': {t: {'p50': q(v, .5), 'p99': q(v, .99), 'max': max(v, default=None)}
                    for t, v in late.items()},
        'scan_ns': scans,
    }
    with open(args.out, 'w') as f:
        json.dump(report, f)
    time.sleep(0.5)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
