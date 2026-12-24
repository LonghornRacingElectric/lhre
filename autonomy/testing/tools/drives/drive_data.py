"""Read a drive folder: its bag, its labels and the geometry between them."""
import importlib.util
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
CONE_GEOMETRY = HERE.parents[2] / 'ros2/src/lhr_trackgen/lhr_trackgen/cone_geometry.py'


def load(name, path):
    """Load a module by its file, so no install and no ROS is needed."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


ros_bag = load('lhr_ros_bag', HERE / 'ros_bag.py')
labels = load('lhr_drive_labels', HERE / 'labels.py')


def matrix(q):
    """Return the rotation matrix of a quaternion dict."""
    x, y, z, w = (q[k] for k in 'xyzw')
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def homogeneous(transform):
    """Return the 4 by 4 matrix of a geometry_msgs/Transform dict."""
    out = np.eye(4)
    out[:3, :3] = matrix(transform['rotation'])
    out[:3, 3] = [transform['translation'][k] for k in 'xyz']
    return out


class Frames:
    """The transforms of a bag. The sensors sit on the body, which rolls and pitches on base_link."""

    def __init__(self, bag):
        """Read /tf and /tf_static."""
        self.static, moving = {}, {'base_link': [], 'body': []}
        for topic, _, message in bag.messages(['/tf', '/tf_static']):
            for t in message['transforms']:
                if topic == '/tf_static':
                    self.static[t['child_frame_id']] = (t['header']['frame_id'], homogeneous(t['transform']))
                else:
                    moving[t['child_frame_id']].append((ros_bag.stamp_ns(t), homogeneous(t['transform'])))
        self.times = np.array([ns for ns, _ in moving['base_link']], np.int64)
        base = np.array([m for _, m in moving['base_link']])
        self.poses = {'base_link': base, 'body': base @ np.array([m for _, m in moving['body']])}

    def mount(self, frame):
        """Return a sensor frame in base_link."""
        out = np.eye(4)
        while frame != 'base_link':
            frame, step = self.static[frame]
            out = step @ out
        return out

    def body(self, stamps_ns, on='body'):
        """Return the pose of the body (or base_link) in the map at each time, between two transforms."""
        stamps = np.asarray(stamps_ns, np.int64)
        if stamps.min() < self.times[0] or stamps.max() > self.times[-1]:
            raise ValueError('the bag has no transform at these times')
        i = np.clip(np.searchsorted(self.times, stamps, side='right') - 1, 0, len(self.times) - 2)
        f = ((stamps - self.times[i]) / (self.times[i + 1] - self.times[i]))[:, None, None]
        mixed = self.poses[on][i] * (1 - f) + self.poses[on][i + 1] * f
        # The car turns less than 0.1 rad in 20 ms, so the mean matrix is a rotation after this step.
        u, _, vt = np.linalg.svd(mixed[:, :3, :3])
        mixed[:, :3, :3] = u @ vt
        return mixed


def cloud_points(message):
    """Return (xyz, absolute time in ns) of the returns of a livox_ros_driver2 PointCloud2."""
    kinds = {2: 'u1', 7: '<f4', 8: '<f8'}
    names = [f['name'] for f in message['fields']]
    dtype = np.dtype({'names': names, 'formats': [kinds[f['datatype']] for f in message['fields']],
                      'offsets': [f['offset'] for f in message['fields']], 'itemsize': message['point_step']})
    raw = np.frombuffer(message['data'], dtype)
    xyz = np.stack([raw[k] for k in 'xyz'], axis=1).astype(float)
    hit = np.any(xyz != 0, axis=1)
    return xyz[hit], raw['timestamp'][hit].astype(np.int64)


def place(poses, mount, points):
    """Move sensor points into the map, each with its own body pose."""
    chain = poses @ mount
    return np.einsum('nij,nj->ni', chain[:, :3, :3], points) + chain[:, :3, 3]


def project(points, camera_in_map, info):
    """Return (pixels, depth) of map points in a camera."""
    r, t = camera_in_map[:3, :3], camera_in_map[:3, 3]
    seen = (points - t) @ r
    k = info['k']
    with np.errstate(divide='ignore', invalid='ignore'):
        pixels = seen[:, :2] / seen[:, 2:] * [k[0], k[4]] + [k[2], k[5]]
    return pixels, seen[:, 2]


def image(message):
    """Return the BGR pixels of an Image."""
    channels = {'bgra8': 4, 'bgr8': 3}[message['encoding']]
    return np.frombuffer(message['data'], np.uint8).reshape(message['height'], message['width'], channels)[:, :, :3]


def cone_shape(kind):
    """Return points on the surface outline of a cone: the base slab and the rings of the body."""
    spec = load('lhr_trackgen_cone_geometry', CONE_GEOMETRY).CONE_SPECS[kind]
    half, slab, height = spec.base_width_m / 2, spec.base_height_m, spec.height_m
    square = [(x, y, z) for x in (-half, half) for y in (-half, half) for z in (0, slab)]
    angle = np.linspace(0, 2 * np.pi, 32, endpoint=False)
    radius = half * (1 - slab / height)
    ring = np.stack([radius * np.cos(angle), radius * np.sin(angle), np.full(32, slab)], axis=1)
    return np.vstack([square, ring, [[0, 0, height]]])
