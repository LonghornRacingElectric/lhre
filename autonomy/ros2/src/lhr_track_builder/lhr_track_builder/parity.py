"""
Parity adapter for track_builder: replay cones, odometry and timer ticks through both cores.

``ros2 run lhr_cpp parity --adapter lhr_track_builder.parity:TrackBuilderAdapter
--sim-time --bag <gate bag>`` compares every published centerline (lhr_cpp.parity).
"""

from dataclasses import fields

from lhr_track_builder.track_builder_core import TrackBuilderConfig, TrackBuilderCore
from lhr_track_builder.track_builder_node import cone_observations, odom_pose
import lhr_track_builder_core

# The gate stack's planner input: LiDAR cones with camera colors.
GATE_CONE_TOPIC = '/lhr/perception/cones_classified'


class _Replay:
    """Return the centerline a node publishes on each timer tick."""

    def __init__(self, core, frame_id):
        self._core = core
        self._frame_id = frame_id

    def feed(self, name, data, stamp_ns):
        if name == 'cones':
            self._core.cones(data)
        else:
            self._core.odom(*data)

    def tick(self, stamp_ns):
        points = self._core.tick()
        if not self._core.odom_finite:
            return None  # the node publishes nothing
        sec, nanosec = divmod(stamp_ns, 1_000_000_000)
        return {'centerline': {
            'header': {'stamp': {'sec': sec, 'nanosec': nanosec}, 'frame_id': self._frame_id},
            'poses': [{'x': float(x), 'y': float(y)} for x, y in points],
        }}


class TrackBuilderAdapter:
    """Compare the Python and C++ track builder cores on recorded inputs."""

    node_name = 'track_builder'

    def __init__(self, params):
        self._config = TrackBuilderConfig()
        for field in fields(TrackBuilderConfig):
            if field.name in params:
                setattr(self._config, field.name, params[field.name])
        self.inputs = {
            'cones': params.get('cone_topic', GATE_CONE_TOPIC),
            'odom': '/lhr/vehicle/odom',
        }
        # rclpy's create_timer(1.0 / publish_hz) rounds the period this way.
        self.tick_period_ns = int(1.0 / self._config.publish_hz * 1_000_000_000)
        if self.tick_period_ns < 1:
            raise ValueError('publish_hz must give a period of at least 1 ns')

    def decode(self, name, msg):
        """Decode one bag message as the node's callbacks do."""
        if name == 'cones':
            return cone_observations(msg)
        if name == 'odom':
            return odom_pose(msg)
        raise ValueError(f'unknown input {name!r}')

    def python(self):
        """Return a fresh Python core."""
        return _Replay(TrackBuilderCore(self._config), self._config.frame_id)

    def cpp(self):
        """Return a fresh C++ core with the same parameters."""
        config = lhr_track_builder_core.TrackBuilderConfig()
        for field in fields(TrackBuilderConfig):
            setattr(config, field.name, getattr(self._config, field.name))
        return _Replay(lhr_track_builder_core.TrackBuilderCore(config), self._config.frame_id)
