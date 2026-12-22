"""Count the detector's processed ticks and the scans played, until SIGINT.

    python3 replay_probe.py OUT.json
The detector publishes /lhr/perception/debug once per 10 Hz sim-time tick it
manages to run; scans arrive on /lhr/lidar/points (read raw, never
deserialized, so the probe stays cheap). Writes counts, the sim-time span and
the wall-time gaps between processed ticks.
"""
import json
import signal
import struct
import sys
import time

import rclpy
from rclpy.qos import qos_profile_sensor_data
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import PointCloud2
from visualization_msgs.msg import MarkerArray


def main():
    out = sys.argv[1]
    rclpy.init()
    node = rclpy.create_node('replay_probe', parameter_overrides=[])
    ticks, scans, clock = [], [], []

    def on_scan(raw):
        sec, nsec = struct.unpack_from('<iI', raw, 4)
        scans.append((time.time(), sec + nsec * 1e-9))

    node.create_subscription(PointCloud2, '/lhr/lidar/points', on_scan,
                             qos_profile_sensor_data, raw=True)
    node.create_subscription(MarkerArray, '/lhr/perception/debug',
                             lambda m: ticks.append(time.time()), 10)
    node.create_subscription(Clock, '/clock',
                             lambda m: clock.append(m.clock.sec + m.clock.nanosec * 1e-9),
                             qos_profile_sensor_data)
    stop = []
    signal.signal(signal.SIGINT, lambda *a: stop.append(1))
    while not stop:
        rclpy.spin_once(node, timeout_sec=0.05)
    gaps = sorted(1000 * (b - a) for a, b in zip(ticks, ticks[1:]))
    sim_span = (scans[-1][1] - scans[0][1]) if len(scans) > 1 else 0.
    json.dump({'processed': len(ticks), 'scans': len(scans), 'sim_span_s': sim_span,
               'clock_msgs': len(clock), 'lag_ms': gaps}, open(out, 'w'))
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
