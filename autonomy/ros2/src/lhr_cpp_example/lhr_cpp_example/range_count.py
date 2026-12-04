"""
The example node's logic in Python: what a port starts from.

It plays the part of the Python node a real port replaces, so the template
shows the whole path: this core, the C++ core that must match it, and the
parity adapter that proves it on recorded clouds.
"""

import dataclasses

import numpy as np
from sensor_msgs.msg import PointField


@dataclasses.dataclass
class RangeConfig:
    """Range band for counting points around the car."""

    # Closer returns are the car's own body.
    min_range: float = 0.5
    # Farther out the LiDAR is too sparse to trust.
    max_range: float = 25.0


def count_in_range(xyz, config, sensor_to_vehicle=None):
    """
    Count points whose horizontal range from the vehicle is in the band.

    ``xyz`` is packed x, y, z, as an (N, 3) or flat array; a trailing partial
    point is ignored. ``sensor_to_vehicle`` is a 4x4 transform applied first.
    The band is [min_range, max_range).
    """
    flat = np.asarray(xyz, dtype=np.float64).ravel()
    points = flat[:flat.size // 3 * 3].reshape(-1, 3)
    if sensor_to_vehicle is not None:
        transform = np.asarray(sensor_to_vehicle, dtype=np.float64)
        points = points @ transform[:3, :3].T + transform[:3, 3]
    r2 = points[:, 0] ** 2 + points[:, 1] ** 2
    inside = (r2 >= config.min_range ** 2) & (r2 < config.max_range ** 2)
    return int(np.count_nonzero(inside))


def cloud_to_xyz(cloud):
    """
    Return a cloud's x, y and z as a contiguous (N, 3) float32 array.

    Raises ValueError for the clouds the C++ shell refuses too, so the two
    nodes the launch switch swaps skip the same clouds: x, y or z missing,
    not float32 or outside the point, or data that doesn't match the cloud's
    width and height.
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
