"""
lidar_cone_detector's parity adapter: the core on recorded clouds and poses.

``ros2 run lhr_cpp parity --adapter lhr_lidar_cone_detector.parity:DetectorAdapter``
replays bags through ``DetectorReplay``, which holds each scan for its
transforms as the node does. It compares every processed scan with an earlier
build's: the cone map, the sides and their votes, the scan's own detections
and the ground record (lhr_cpp's README, "Parity harness").
"""

from lhr_lidar_cone_detector.config import detector_config
from lhr_lidar_cone_detector.replay import DetectorReplay
import lhr_lidar_cone_detector_core as core


class _Node(DetectorReplay):
    """A DetectorReplay fed by the harness."""

    def feed(self, name, message, stamp_ns):
        if name == 'points':
            self.on_cloud(message, stamp_ns)
        elif name == 'odom':
            self.on_odom(message)
        elif name == 'mission':
            self.on_mission(message)
        elif name in ('tf', 'tf_static'):
            setter = (self.tf_buffer.set_transform_static if name == 'tf_static'
                      else self.tf_buffer.set_transform)
            for transform in message.transforms:
                setter(transform, 'recording')
        else:
            raise ValueError(f'Unknown detector input: {name}')
        return None

    def tick(self, stamp_ns):
        if not self.process(stamp_ns):
            return None
        result = self.core
        scan = result.last_scan
        received = []
        if result.cone_map:
            sec, nanosec = divmod(self.map_received_ns, 10**9)
            received.append({'stamp': {'sec': sec, 'nanosec': nanosec}, 'frame_id': ''})
        return {
            'map': [{'x': x, 'y': y, 'count': int(count)} for x, y, count in result.cone_map],
            'sides': result.cone_sides, 'votes': result.side_votes,
            'last_scan_ns': result.last_scan_ns,
            'last_scan': None if scan is None else {'stamp_ns': scan[0], 'positions': scan[1]},
            'ground': self.ground_record,
            'scan_received': received,
        }


class DetectorAdapter:
    """Feeds the detector core what the node receives and returns each processed scan."""

    node_name = 'lidar_cone_detector'
    inputs = {'points': '/lhr/lidar/points', 'odom': '/lhr/vehicle/odom',
              'mission': '/lhr/mission/status', 'tf': '/tf', 'tf_static': '/tf_static'}
    # The 10/4 Mid-360 bags have no /tf: /tf_static has the mount, odometry the pose.
    # They have no mission either.
    optional_inputs = ('mission', 'tf')

    def __init__(self, params):
        self.params = dict(params)
        # The core checks every value, the rate too, so the period is finite.
        config = core.DetectorCore(detector_config(self.params)).config
        # The shell's timer truncates the period to whole nanoseconds.
        self.tick_period_ns = int(1.0 / config.publish_hz * 1e9)
        if self.tick_period_ns < 1:
            # The harness takes a zero period for a node without a timer.
            raise ValueError('publish_hz must give a timer period of at least 1 ns')

    def decode(self, name, message):
        """Keep the message: the scan queue needs its header."""
        return message

    def core(self):
        return _Node(self.params)
