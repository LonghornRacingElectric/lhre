"""
Parity adapter for range_count: the shape every port's adapter takes.

``ros2 run lhr_cpp parity --adapter lhr_cpp_example.parity:RangeCountAdapter
--bag <bag>`` replays the bag's clouds through the Python core and the C++
core and compares every count (lhr_cpp.parity).
"""

from lhr_cpp_example import range_count
import lhr_cpp_example_core as core


class _Python:
    def __init__(self, config):
        self.config = config

    def feed(self, name, xyz, stamp_ns):
        return {'count': range_count.count_in_range(xyz, self.config)}


class _Cpp:
    def __init__(self, config):
        self.config = config

    def feed(self, name, xyz, stamp_ns):
        return {'count': core.count_in_range(xyz, self.config)}


class RangeCountAdapter:
    """Feeds range_count's core from recorded clouds, in Python and in C++."""

    inputs = {'points': '/lhr/lidar/points'}
    # range_count publishes per cloud, not on a timer.
    tick_period_ns = None
    # So --params takes this node's block from a whole stack's file.
    node_name = 'range_count'

    def __init__(self, params):
        defaults = range_count.RangeConfig()
        self.config = range_count.RangeConfig(
            min_range=float(params.get('min_range', defaults.min_range)),
            max_range=float(params.get('max_range', defaults.max_range)))

    def decode(self, name, msg):
        """Turn a cloud into the (N, 3) float32 array both cores take."""
        return range_count.cloud_to_xyz(msg)

    def python(self):
        """Return the Python core, as the Python node runs it."""
        return _Python(self.config)

    def cpp(self):
        """Return the C++ core through its binding, with the same parameters."""
        config = core.RangeConfig()
        config.min_range = self.config.min_range
        config.max_range = self.config.max_range
        return _Cpp(config)
