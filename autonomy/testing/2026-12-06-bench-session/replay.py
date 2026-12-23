"""
Play a bench or 10/4 recording's sensor topics on the wall clock, restamped.

    python3 replay.py BAG [--topics T ...] [--loops N]

Stands in for livox_ros_driver2 and the ZED wrapper in bench.launch.py's
replay mode. Messages go out at the spacing of the bag's receive times,
which share one clock across topics (a sensor can stamp on its own clock, so
header stamps cannot order a LiDAR against a camera).
Each header stamp is shifted by the same offset as its send time, so the
driver's delay and an image's pairing with its camera_info survive. A topic
whose stamps are not on the host clock (more than 10 s from the receive
time) is restamped to its send time instead, with no delay. A cloud's point
times move with its header stamp: the detector deskews with them, and drops
a cloud whose point times are more than 1 s from its stamp.

Unlike ../2026-12-05-orin-headroom/player.py, which imports restamped() from
here, it never plays /tf_static:
bench.launch.py publishes the taped mount, and a second base_link to
livox_frame would race it. Only clouds are deserialized. All other messages
go out as raw bytes.
"""
import argparse
import statistics
import struct
import time

import numpy as np
import rclpy
from rclpy.qos import QoSProfile, ReliabilityPolicy
from rclpy.serialization import deserialize_message, serialize_message
from rosbag2_py import ConverterOptions, SequentialReader, StorageFilter, StorageOptions
from rosidl_runtime_py.utilities import get_message
from sensor_msgs.msg import PointCloud2, PointField

DEFAULT_TOPICS = ['/lhr/lidar/points', '/livox/imu']
CLOUD_TYPE = 'sensor_msgs/msg/PointCloud2'


def stamp_ns(raw):
    sec, nsec = struct.unpack_from('<iI', raw, 4)
    return sec * 1_000_000_000 + nsec


def restamped(raw, ns, type_name):
    """Move a message's header stamp to ns, and a cloud's point times by the same amount."""
    moved = raw[:4] + struct.pack('<iI', ns // 1_000_000_000, ns % 1_000_000_000) + raw[12:]
    if type_name != CLOUD_TYPE:
        return moved
    cloud = deserialize_message(moved, PointCloud2)
    for field in cloud.fields:
        if field.name == 'timestamp' and field.datatype == PointField.FLOAT64:
            times = np.ndarray(cloud.width * cloud.height, '<f8', cloud.data, field.offset,
                               cloud.point_step)
            times += ns - stamp_ns(raw)
            return serialize_message(cloud)
    return moved


def open_bag(path, topics):
    reader = SequentialReader()
    storage = 'mcap' if path.endswith('.mcap') else ''  # a folder has metadata.yaml
    reader.open(StorageOptions(uri=path, storage_id=storage), ConverterOptions('cdr', 'cdr'))
    reader.set_filter(StorageFilter(topics=topics))
    return reader


def load(path, topics):
    reader = open_bag(path, topics)
    types = {t.name: t.type for t in reader.get_all_topics_and_types()}
    msgs = []
    while reader.has_next():
        topic, raw, recv = reader.read_next()
        msgs.append((recv, topic, raw))
    msgs.sort(key=lambda m: m[0])
    return types, msgs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('bag')
    parser.add_argument('--topics', nargs='+', default=DEFAULT_TOPICS)
    parser.add_argument('--loops', type=int, default=1)
    args = parser.parse_args()

    types, msgs = load(args.bag, args.topics)
    if not msgs:
        raise SystemExit(f'no messages on {args.topics} in {args.bag}')
    topics = sorted({m[1] for m in msgs})
    host_clock = {}
    for topic in topics:
        offsets = [abs(recv - stamp_ns(raw)) for recv, t, raw in msgs if t == topic]
        host_clock[topic] = statistics.median(offsets) < 10e9
        print(f'replay: {topic}: {len(offsets)} messages, stamps on '
              f'{"the host clock" if host_clock[topic] else "another clock, restamped"}',
              flush=True)

    rclpy.init()
    node = rclpy.create_node('bench_replay')
    # Reliable keep-last matches best-effort subscribers too.
    qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
    pubs = {t: node.create_publisher(get_message(types[t]), t, qos) for t in topics}
    time.sleep(1.0)  # discovery

    first, span = msgs[0][0], msgs[-1][0] - msgs[0][0] + 100_000_000
    start = time.time_ns() + 200_000_000
    sent = 0
    for loop in range(args.loops):
        shift = start + loop * span - first
        for recv, topic, raw in msgs:
            due = recv + shift
            stamp = stamp_ns(raw) + shift if host_clock[topic] else due
            message = restamped(raw, stamp, types[topic])
            while (wait := due - time.time_ns()) > 0:
                time.sleep(min(wait, 2_000_000) / 1e9)
            pubs[topic].publish(message)
            sent += 1
    print(f'replay: done, {sent} messages in {args.loops} loop(s) of {span / 1e9:.1f} s',
          flush=True)
    time.sleep(0.5)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
