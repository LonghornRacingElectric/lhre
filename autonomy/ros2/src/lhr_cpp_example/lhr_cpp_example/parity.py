"""
Parity adapter for range_count: the shape every node's adapter takes.

``ros2 run lhr_cpp parity --adapter lhr_cpp_example.parity:RangeCountAdapter
--bag <bag> --record <file>`` replays the bag's clouds through the core and
keeps every count. ``--reference <file>`` compares a later build with them
(lhr_cpp.parity).
"""

import lhr_cpp_example_core as core
import numpy as np
from sensor_msgs.msg import PointField


def cloud_to_xyz(cloud):
    """
    Return a cloud's x, y and z as a contiguous (N, 3) float32 array.

    Raises ValueError for the clouds the shell refuses too, so the harness
    and the node skip the same clouds: x, y or z missing, not float32 or
    outside the point, or data that doesn't match the cloud's width and
    height.
    """
    fields = {field.name: field for field in cloud.fields}
    for name in ('x', 'y', 'z'):
        field = fields.get(name)
        if field is None:
            raise ValueError(f'cloud has no {name} field')
        if field.datatype != PointField.FLOAT32 or field.offset + 4 > cloud.point_step:
            raise ValueError(f'field {name} is not a float32 inside the point')
    row_bytes = cloud.width * cloud.point_step
    if cloud.row_step != row_bytes or len(cloud.data) != row_bytes * cloud.height:
        raise ValueError("cloud data doesn't match its width and height")
    if not len(cloud.data):
        return np.zeros((0, 3), dtype=np.float32)
    # x, y and z by name at their offsets, as the shell reads them.
    # read_points_numpy can't stand in: it wants every field the type of the
    # cloud's first one, so a uint16 ring ahead of x would refuse a good cloud.
    point = np.dtype({'names': ['x', 'y', 'z'], 'formats': [np.float32] * 3,
                      'offsets': [fields[name].offset for name in ('x', 'y', 'z')],
                      'itemsize': cloud.point_step})
    points = np.frombuffer(cloud.data, dtype=point)
    return np.ascontiguousarray(np.column_stack((points['x'], points['y'], points['z'])),
                                dtype=np.float32)


class _Core:
    def __init__(self, config):
        self.config = config

    def feed(self, name, xyz, stamp_ns):
        return {'count': core.count_in_range(xyz, self.config)}


class RangeCountAdapter:
    """Feeds range_count's core from recorded clouds."""

    inputs = {'points': '/lhr/lidar/points'}
    # range_count publishes per cloud, not on a timer.
    tick_period_ns = None
    # So --params takes this node's block from a whole stack's file.
    node_name = 'range_count'

    def __init__(self, params):
        self.config = core.RangeConfig()
        self.config.min_range = float(params.get('min_range', self.config.min_range))
        self.config.max_range = float(params.get('max_range', self.config.max_range))

    def decode(self, name, msg):
        """Turn a cloud into the (N, 3) float32 array the core takes."""
        return cloud_to_xyz(msg)

    def core(self):
        """Return the core through its binding, with the node's parameters."""
        return _Core(self.config)
