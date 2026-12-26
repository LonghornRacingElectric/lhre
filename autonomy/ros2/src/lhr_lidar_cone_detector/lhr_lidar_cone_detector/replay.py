"""
Run the detector core on ROS messages without a node, for tools and tests.

The node (``detector_shell.cpp``) holds each cloud until the transforms at its
scan time arrive. ``DetectorReplay`` has the same queue on a plain tf2 buffer.
The caller gives the time, so a replay does not depend on a clock, on a ROS
graph or on discovery. ``test_detector_shell.cpp`` tests the node's own queue.
"""

from collections import deque
import json
import math

from builtin_interfaces.msg import Time
from geometry_msgs.msg import TransformStamped
from lhr_lidar_cone_detector.config import configured_mount, detector_config
import lhr_lidar_cone_detector_core as core
from lhr_perception_common_core import rigid_transform_matrix
from lhr_vehicle import load_vehicle
import numpy as np
from sensor_msgs_py import point_cloud2
import tf2_py

# The same limits as detector_shell.cpp.
PENDING_SCANS = 5
MAX_POINT_TIME_OFFSET_NS = 10**9

# The Mid-360 driver's per-point time: float64 ns on the clock of the stamp.
POINT_TIME_FIELD = 'timestamp'


def read_cloud(cloud):
    """
    Return a cloud's finite points as (N, 3) float32, and their times in ns.

    The times are None for a cloud without a time field. A point with a
    non-finite coordinate or time is dropped.
    """
    if all(field.name != POINT_TIME_FIELD for field in cloud.fields):
        points = point_cloud2.read_points_numpy(
            cloud, field_names=('x', 'y', 'z'), skip_nans=True).reshape(-1, 3)
        return points[np.isfinite(points).all(axis=1)], None
    data = point_cloud2.read_points(cloud, field_names=('x', 'y', 'z', POINT_TIME_FIELD))
    points = np.column_stack([data['x'], data['y'], data['z']]).astype(np.float32)
    times = data[POINT_TIME_FIELD].astype(np.float64)
    keep = np.isfinite(points).all(axis=1) & np.isfinite(times)
    return points[keep], times[keep]


class DetectorReplay:
    """
    A detector core behind the node's scan queue and transform buffer.

    ``params`` maps the node's parameter names to values. ``core`` has the
    cone map and the other results. ``map_received_ns`` is the receive time of
    the scan behind the newest map, and ``ground_record`` the record that the
    node publishes for the newest scan. Each is None until there is one.
    """

    def __init__(self, params=None):
        vehicle = load_vehicle()
        config = detector_config(params, vehicle)
        self.core = core.DetectorCore(config)
        self.transform_wait_sec = config.transform_wait_sec
        self.pending = deque(maxlen=PENDING_SCANS)
        self.tf_buffer = tf2_py.BufferCore()
        self.map_received_ns = None
        self.ground_record = None
        self._fits_ground = config.ground_model == 'plane'
        self._mount = (configured_mount(vehicle)
                       if config.sensor_transform_source == 'vehicle_config' else None)

    def on_cloud(self, cloud, received_ns=0):
        """Queue one point cloud that arrived at ``received_ns``."""
        self.pending.append((cloud, received_ns))

    def on_mission(self, status):
        """Clear the map on a mission reset. Return whether it did."""
        cleared = self.core.observe_mission(status.data)
        if cleared:
            self.pending.clear()
        return cleared

    def on_odom(self, odom):
        """
        Put one odometry pose in the transform buffer.

        A jump of the odometry first clears the map, the queue and the buffer.
        Return whether there was one.
        """
        pose, twist = odom.pose.pose, odom.twist.twist
        q = pose.orientation
        jumped = self.core.observe_odometry(
            odom.header.stamp.sec * 10**9 + odom.header.stamp.nanosec,
            pose.position.x, pose.position.y,
            math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z)),
            math.hypot(twist.linear.x, twist.linear.y), twist.angular.z)
        if jumped:
            self.pending.clear()
            self.tf_buffer.clear()
        transform = TransformStamped(header=odom.header, child_frame_id=odom.child_frame_id)
        translation = transform.transform.translation
        translation.x, translation.y, translation.z = (
            pose.position.x, pose.position.y, pose.position.z)
        transform.transform.rotation = pose.orientation
        self.tf_buffer.set_transform(transform, 'vehicle_odometry')
        return jumped

    def process(self, now_ns=0):
        """
        Run one timer tick at ``now_ns``. Return whether it processed a scan.

        The newest scan whose transforms have arrived is processed. It and
        every older one then leave the queue. A scan whose transforms do not
        arrive leaves after ``transform_wait_sec``.
        """
        for index in reversed(range(len(self.pending))):
            cloud, received_ns = self.pending[index]
            stamp_ns = cloud.header.stamp.sec * 10**9 + cloud.header.stamp.nanosec
            if not cloud.header.frame_id or stamp_ns == 0:
                del self.pending[index]
                continue
            try:
                sensor_to_base = (self._lookup('base_link', cloud.header.frame_id, stamp_ns)
                                  if self._mount is None else self._mount)
                base_to_map = self._lookup('map', 'base_link', stamp_ns)
            except (tf2_py.TransformException, ValueError):
                continue
            points, times = read_cloud(cloud)
            deskew = {}
            if times is not None and len(times):
                first_ns, last_ns = math.floor(times.min()), math.ceil(times.max())
                if first_ns < 0 or max(
                        stamp_ns - first_ns, last_ns - stamp_ns) > MAX_POINT_TIME_OFFSET_NS:
                    del self.pending[index]
                    continue
                try:
                    deskew = {'times': times, 'motion': (
                        first_ns, self._lookup('map', 'base_link', first_ns),
                        last_ns, self._lookup('map', 'base_link', last_ns))}
                except (tf2_py.TransformException, ValueError):
                    continue
            for _ in range(index + 1):
                self.pending.popleft()
            self.core.process(np.ascontiguousarray(points, dtype=np.float32), stamp_ns,
                              sensor_to_base, base_to_map, **deskew)
            if self._fits_ground:
                self.ground_record = json.loads(core.ground_record_json(
                    self.core.last_ground, self.core.last_relief, stamp_ns,
                    self.core.ground_frames, self.core.ground_fallbacks))
            if self.core.cone_map:
                self.map_received_ns = received_ns
            return True
        while self.pending and (now_ns - self.pending[0][1]) * 1e-9 > self.transform_wait_sec:
            self.pending.popleft()
        return False

    def _lookup(self, target, source, stamp_ns):
        """Return the 4x4 target from source transform. An infinite one raises ValueError."""
        sec, nanosec = divmod(stamp_ns, 10**9)
        found = self.tf_buffer.lookup_transform_core(
            target, source, Time(sec=sec, nanosec=nanosec))
        return np.array(rigid_transform_matrix(found.transform))
