"""Play a bag's sensor topics on the wall clock, restamped as they go out.

    python3 player.py BAG OUT.json [--rate R] [--topics T ...] [--camera-hz HZ]
                      [--seed-topic T] [--seed-s S] [--skip-s S] [--duration-s S]

Stands in for the car's sensor drivers, so the stack runs with use_sim_time
off and no simulator. Messages go out in header-stamp order at the spacing
the stamps give (divided by --rate), which is the capture time, not the
recorder's receive time: a gate bag recorded at 0.3x real time still plays
at 1x. Each message's header stamp (bytes 4 to 12 of the CDR, for every
message type here) is overwritten with its scheduled wall-clock time, so
freshness checks and scan-time TF lookups see live data, and an image and
its camera_info still share a stamp. A cloud's point times move by the same
amount, because the detector drops a cloud whose point times are more than
1 s from its stamp. --rate does not change the spacing of the points in a
cloud. Only clouds are deserialized. All other messages go out as raw bytes,
so the player stays cheap.

--camera-hz (default 30, 0 to play the camera as recorded) sends the left
ZED image and its camera_info at a steady rate, each time the newest
recorded frame: the recorder kept only about a quarter of the 30 Hz frames
under rendering load, and a held frame costs the fusion node as much as a
new one.

--seed-topic (default /lhr/vehicle/odom_truth) is only published for the
first --seed-s seconds: the EKF seeds its pose from it, like the survey fix
it stands in for, and on the car nothing else would publish it.
/tf_static, when the bag has it, goes out once, transient-local.

OUT.json gets per-topic counts and the player's own lateness (publish time
minus schedule), which says whether the harness kept up.
"""
import argparse
import bisect
import json
from pathlib import Path
import sys
import time

import rclpy
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from rosbag2_py import ConverterOptions, SequentialReader, StorageOptions
from rosidl_runtime_py.utilities import get_message

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '2026-12-06-bench-session'))
from replay import restamped, stamp_ns

IMAGE = '/lhr/sensor/zed2i/left/image_rect'
INFO = '/lhr/sensor/zed2i/left/camera_info'
INPUTS = ['/lhr/lidar/points', '/lhr/imu/data', '/lhr/sensor/wheel_speeds',
          '/lhr/vehicle/steering_measured', '/lhr/vehicle/odom_truth', IMAGE, INFO]


def load(bag, topics, skip_s, duration_s):
    reader = SequentialReader()
    storage = 'mcap' if bag.endswith('.mcap') else ''  # a bare file has no metadata.yaml
    reader.open(StorageOptions(uri=bag, storage_id=storage), ConverterOptions('cdr', 'cdr'))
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


def held_camera(msgs, hz):
    """Swap the recorded camera frames for a steady stream of the newest one."""
    images = [(s, raw) for s, t, raw in msgs if t == IMAGE]
    infos = {s: raw for s, t, raw in msgs if t == INFO}
    rest = [m for m in msgs if m[1] not in (IMAGE, INFO)]
    if not images or not infos or not rest:
        return msgs
    stamps = [s for s, _ in images]
    any_info = next(iter(infos.values()))
    events = []
    t, step = rest[0][0], int(1e9 / hz)
    while t <= rest[-1][0]:
        i = bisect.bisect_right(stamps, t) - 1
        if i >= 0:
            stamp, raw = images[i]
            events.append((t, 'camera', (raw, infos.get(stamp, any_info))))
        t += step
    return sorted(rest + events, key=lambda m: m[0])


def outgoing(topic, raw, due, types):
    """Return an event's (topic, message) pairs, each message restamped to due."""
    out = [(IMAGE, raw[0]), (INFO, raw[1])] if topic == 'camera' else [(topic, raw)]
    return [(name, restamped(data, due, types[name])) for name, data in out]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('bag')
    parser.add_argument('out')
    parser.add_argument('--rate', type=float, default=1.0)
    parser.add_argument('--topics', nargs='+', default=INPUTS)
    parser.add_argument('--camera-hz', type=float, default=30.0)
    parser.add_argument('--seed-topic', default='/lhr/vehicle/odom_truth')
    parser.add_argument('--seed-s', type=float, default=1.0)
    parser.add_argument('--skip-s', type=float, default=0.0)
    parser.add_argument('--duration-s', type=float, default=0.0)
    args = parser.parse_args()

    types, static, msgs = load(args.bag, set(args.topics), args.skip_s, args.duration_s)
    if not msgs:
        raise SystemExit(f'no messages on {args.topics} in {args.bag}')
    topics = sorted({m[1] for m in msgs})
    if args.camera_hz > 0:
        msgs = held_camera(msgs, args.camera_hz)
    rclpy.init()
    node = rclpy.create_node('bag_player')
    # Reliable keep-last suits every subscriber here: a best-effort one still
    # matches, and nothing blocks on a slow reader.
    qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
    pubs = {t: node.create_publisher(get_message(types[t]), t, qos) for t in topics}
    if static:
        latched = QoSProfile(depth=len(static), reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        tf_static = node.create_publisher(get_message('tf2_msgs/msg/TFMessage'),
                                          '/tf_static', latched)
        for raw in static:
            tf_static.publish(raw)
    time.sleep(1.0)  # let discovery finish before the first message

    first = msgs[0][0]
    start = time.time_ns() + 200_000_000
    late = {t: [] for t in pubs}
    sent = {t: 0 for t in pubs}
    scans = []
    for stamp, topic, raw in msgs:
        if topic == args.seed_topic and stamp - first > args.seed_s * 1e9:
            continue
        due = start + int((stamp - first) / args.rate)
        # Before the wait, so that the work on a cloud does not make it late.
        out = outgoing(topic, raw, due, types)
        while (wait := due - time.time_ns()) > 0:
            time.sleep(min(wait, 2_000_000) / 1e9)
        for name, data in out:
            pubs[name].publish(data)
            late[name].append((time.time_ns() - due) / 1e6)
            sent[name] += 1
        if topic == '/lhr/lidar/points':
            scans.append(due)
    end = time.time_ns()

    def q(values, f):
        values = sorted(values)
        return values[min(len(values) - 1, int(f * len(values)))] if values else None

    report = {
        'bag': args.bag, 'rate': args.rate, 'camera_hz': args.camera_hz,
        'start_ns': start, 'end_ns': end, 'bag_span_s': (msgs[-1][0] - first) / 1e9,
        'sent': sent,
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
