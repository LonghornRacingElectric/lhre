"""Record what the stack puts out, until SIGINT.

    python3 probe.py OUT.json

Raw subscriptions, never deserialized except the small status messages, so
the probe stays cheap: for each output topic the wall-clock receive time and
header stamp of every message, plus the mission state and safety level each
time they change. The steering command has no Python subscriber in the car
stack, so this is where its timing comes from.
"""
import json
import signal
import struct
import sys
import time

from ackermann_msgs.msg import AckermannDriveStamped
from diagnostic_msgs.msg import DiagnosticStatus
from nav_msgs.msg import Odometry, Path
import rclpy
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import Bool, String, UInt32
from visualization_msgs.msg import MarkerArray

TIMED = {
    '/lhr/vehicle/cmd': (AckermannDriveStamped, 'header'),
    '/lhr/track/centerline': (Path, 'header'),
    '/lhr/vehicle/odom': (Odometry, 'header'),
    '/lhr/sensor/cones_detected': (MarkerArray, 'markers'),
    '/lhr/perception/cones_classified': (MarkerArray, 'markers'),
    '/lhr/safety/heartbeat': (UInt32, None),
}
LATCHED = {'/lhr/sensor/cones_detected', '/lhr/perception/cones_classified'}


def stamp_of(raw, layout):
    if layout == 'header':
        sec, nsec = struct.unpack_from('<iI', raw, 4)
    elif layout == 'markers':
        if struct.unpack_from('<I', raw, 4)[0] == 0:
            return 0
        sec, nsec = struct.unpack_from('<iI', raw, 8)
    else:
        return 0
    return sec * 1_000_000_000 + nsec


def main():
    out = sys.argv[1]
    rclpy.init()
    node = rclpy.create_node('headroom_probe')
    timed = {topic: [] for topic in TIMED}
    events = []
    reliable = QoSProfile(depth=50, reliability=ReliabilityPolicy.RELIABLE)
    latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)

    def on_raw(topic, layout):
        def cb(raw):
            timed[topic].append((time.time_ns(), stamp_of(raw, layout)))
        return cb

    for topic, (msg_type, layout) in TIMED.items():
        node.create_subscription(msg_type, topic, on_raw(topic, layout),
                                 latched if topic in LATCHED else reliable, raw=True)

    last = {}

    def changed(kind, value):
        if last.get(kind) != value:
            last[kind] = value
            events.append((time.time_ns(), kind, value))

    node.create_subscription(String, '/lhr/mission/status',
                             lambda m: changed('mission', m.data), 10)
    node.create_subscription(Bool, '/lhr/mission/emergency',
                             lambda m: changed('emergency', bool(m.data)), 10)
    node.create_subscription(
        DiagnosticStatus, '/lhr/safety/status',
        lambda m: changed('safety', f'{int.from_bytes(m.level, "little")} {m.message}'), 10)

    stop = []
    signal.signal(signal.SIGINT, lambda *a: stop.append(1))
    signal.signal(signal.SIGTERM, lambda *a: stop.append(1))
    while not stop:
        rclpy.spin_once(node, timeout_sec=0.05)
    with open(out, 'w') as f:
        json.dump({'timed': timed, 'events': events}, f)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
