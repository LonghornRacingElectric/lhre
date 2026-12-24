"""
The track builder's parity adapter: the TrackBuilderCore on the node's recorded inputs.

``ros2 run lhr_cpp parity --adapter lhr_track_builder.parity:TrackBuilderAdapter
--sim-time`` replays gate bags through the core. It compares every published
centerline with an earlier build's (lhr_cpp's README, "Parity harness").
"""

import math

from lhr_track_builder_core import (
    LEFT, RIGHT, TrackBuilderConfig, TrackBuilderCore, UNKNOWN,
)
from visualization_msgs.msg import Marker

# The gate stack's planner input: LiDAR cones with camera colors.
GATE_CONE_TOPIC = '/lhr/perception/cones_classified'
CONE_SIDES = {'left_cones': LEFT, 'right_cones': RIGHT, 'cones': UNKNOWN}
PARAMETERS = [name for name in dir(TrackBuilderConfig) if not name.startswith('_')]


def cone_observations(msg):
    """Return (side, id, x, y) for each added marker in a cone namespace."""
    return [
        (CONE_SIDES[marker.ns], marker.id, marker.pose.position.x, marker.pose.position.y)
        for marker in msg.markers
        if marker.action == Marker.ADD and marker.ns in CONE_SIDES
    ]


def odom_pose(msg):
    """Return the planar (x, y, yaw) of an odometry message."""
    q = msg.pose.pose.orientation
    yaw = math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))
    if not all(map(math.isfinite, (q.x, q.y, q.z, q.w))):
        yaw = math.nan  # atan2 of an infinity can be finite
    return msg.pose.pose.position.x, msg.pose.pose.position.y, yaw


class _Node:
    """A TrackBuilderCore fed the way the track builder node feeds it."""

    def __init__(self, config):
        self.core = TrackBuilderCore(config)
        self._frame_id = config.frame_id

    def feed(self, name, data, stamp_ns):
        """Feed one decoded input."""
        if name == 'cones':
            self.core.cones(data)
        else:
            self.core.odom(*data)

    def tick(self, stamp_ns):
        """Return the centerline that the timer publishes, or None for no centerline."""
        points = self.core.tick()
        if not self.core.odom_finite:
            return None
        sec, nanosec = divmod(stamp_ns, 1_000_000_000)
        return {'centerline': {
            'header': {'stamp': {'sec': sec, 'nanosec': nanosec}, 'frame_id': self._frame_id},
            'poses': [{'x': x, 'y': y} for x, y in points],
        }}


class TrackBuilderAdapter:
    """Feeds a TrackBuilderCore what the node would receive and returns its centerlines."""

    node_name = 'track_builder'

    def __init__(self, params):
        self.config = TrackBuilderConfig()
        for name in PARAMETERS:
            if name in params:
                setattr(self.config, name, params[name])
        self.inputs = {
            'cones': params.get('cone_topic', GATE_CONE_TOPIC),
            'odom': '/lhr/vehicle/odom',
        }
        # The node's timer period, cut to whole nanoseconds.
        self.tick_period_ns = int(1.0 / self.config.publish_hz * 1_000_000_000)
        if self.tick_period_ns < 1:
            raise ValueError('publish_hz must give a period of at least 1 ns')

    def decode(self, name, msg):
        """Decode one bag message as the node's callbacks do."""
        if name == 'cones':
            return cone_observations(msg)
        if name == 'odom':
            return odom_pose(msg)
        raise ValueError(f'unknown input {name!r}')

    def core(self):
        """Return a fresh C++ core with the node's parameters."""
        return _Node(self.config)
