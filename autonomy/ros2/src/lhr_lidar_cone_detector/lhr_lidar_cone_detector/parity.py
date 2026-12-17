"""Replay scan-time inputs through the original Python detector and the C++ core."""

from collections import deque
from dataclasses import fields
import json
import math
from types import SimpleNamespace

from geometry_msgs.msg import TransformStamped
import lhr_lidar_cone_detector_core as core
from lhr_perception.cone_side_classifier import StableSideLabels
from lhr_perception.ground_plane import (
    DEFAULT_GROUND_MODEL,
    GROUND_FIT_DEFAULTS,
    GROUND_MODELS,
    GroundFitConfig,
)
from lhr_perception.lidar_cone_detector import (
    car_box,
    LidarConeDetector,
    PENDING_SCANS,
    ScanDetections,
)
from lhr_perception.transforms import rigid_transform_matrix, rpy_quaternion
from lhr_vehicle import load_vehicle
import numpy as np
from rclpy.clock import ClockType
from rclpy.time import Time
from rosidl_runtime_py.convert import message_to_ordereddict
from sensor_msgs_py import point_cloud2
from std_msgs.msg import String
from tf2_ros import Buffer

# These are the Python node's declarations, independent of the C++ defaults.
_SCALARS = {
    'sensor_transform_source': 'tf', 'height_filter_frame': 'base_link',
    'max_range': 20.0, 'min_range': 0.9, 'ground_z_min': 0.05, 'ground_z_max': 0.55,
    'stack_window_sec': 0.5, 'stack_max_frames': 10, 'transform_wait_sec': 0.5,
    'cluster_radius': 0.35, 'min_cluster_points': 3, 'max_cluster_extent': 0.5,
    'max_cluster_points': 500, 'dedup_radius': 0.6, 'publish_hz': 10.0,
    'classify_sides': True, 'side_vote_max_range': 7.0, 'side_vote_max_forward': 3.0,
    'side_vote_max_lateral': 5.0, 'side_vote_deadband': 0.5, 'side_update_distance': 1.0,
    'side_confirmations': 2, 'boundary_link_distance': 3.0,
    'boundary_gap_distance': 3.3, 'boundary_gap_angle_deg': 40.0,
    'ground_model': DEFAULT_GROUND_MODEL,
}
DEFAULTS = {**_SCALARS, **GROUND_FIT_DEFAULTS}
ATTRIBUTES = {
    name: '_' + {'stack_window_sec': 'stack_window',
                 'min_cluster_points': 'min_cluster_pts',
                 'max_cluster_points': 'max_cluster_pts',
                 'boundary_gap_angle_deg': 'boundary_gap_angle'}.get(name, name)
    for name in _SCALARS
}


class CppMethods:
    """Replace detector algorithms with the real core, retaining the Python ROS seams."""

    def _cpp_core(self):
        if not hasattr(self, '_cpp'):
            config = core.DetectorConfig()
            for name, attribute in ATTRIBUTES.items():
                value = (self.get_parameter(name).value if name == 'publish_hz'
                         and not hasattr(self, attribute) else getattr(self, attribute))
                if name == 'boundary_gap_angle_deg':
                    value = math.degrees(value)
                setattr(config, name, value)
            for name in ('car_x_min', 'car_x_max', 'car_half_width'):
                setattr(config, name, getattr(self, '_' + name))
            for item in fields(self._ground_fit):
                setattr(config.ground_fit, item.name, getattr(self._ground_fit, item.name))
            self._cpp = core.DetectorCore(config)
        # Tests seed the Python lists directly before they call a core method.
        self._cpp.cone_map = self._cone_map
        self._cpp.cone_sides = self._cone_sides
        self._cpp.side_votes = self._side_votes
        return self._cpp

    def _copy_state(self):
        self._cone_map = self._cpp.cone_map
        self._cone_sides = self._cpp.cone_sides
        self._side_votes = self._cpp.side_votes
        self._last_scan_ns = self._cpp.last_scan_ns
        self._scan_history = [None] * self._cpp.history_size()
        scan = self._cpp.last_scan
        self.last_scan = None if scan is None else ScanDetections(
            scan[0], [tuple(position) for position in scan[1]])

    def _process(self):
        selected = self._next_scan()
        if selected is None:
            return
        cloud, mount, pose = selected
        points = point_cloud2.read_points_numpy(
            cloud, field_names=('x', 'y', 'z'), skip_nans=True).reshape(-1, 3)
        stamp_ns = Time.from_msg(cloud.header.stamp).nanoseconds
        cpp = self._cpp_core()
        cpp.process(np.ascontiguousarray(points, dtype=np.float32), stamp_ns,
                    rigid_transform_matrix(mount.transform), rigid_transform_matrix(pose.transform))
        self._copy_state()
        if self._ground_model == 'plane':
            record = core.ground_record_json(
                cpp.last_ground, stamp_ns, cpp.ground_frames, cpp.ground_fallbacks)
            self._ground_record = json.loads(record)
            self._ground_pub.publish(String(data=record))
        self._publish_accumulated()
        self._publish_debug()

    def _stack_scan(self, stamp_ns, points):
        stacked = self._cpp_core().stack_scan(stamp_ns, np.ascontiguousarray(points, dtype=float))
        self._copy_state()
        return np.asarray(stacked, dtype=float).reshape(-1, 3)

    def _cluster(self, points):
        return [np.asarray(group) for group in self._cpp_core().cluster(
            np.ascontiguousarray(points, dtype=float))]

    def _is_cone(self, points):
        return self._cpp_core().is_cone(np.ascontiguousarray(points, dtype=float))

    def _update_side_classification(self, pose):
        self._cpp_core().update_side_classification(pose)
        self._copy_state()


class _PythonDetector(LidarConeDetector):
    """Initialize the original algorithms without DDS, an executor or a wall clock."""

    def __init__(self, params):
        values = dict(DEFAULTS)
        values.update({name: params[name] for name in DEFAULTS if name in params})
        for name, attribute in ATTRIBUTES.items():
            value = values[name]
            setattr(self, attribute, math.radians(value) if name == 'boundary_gap_angle_deg'
                    else value)
        if self._sensor_transform_source not in ('tf', 'vehicle_config'):
            raise ValueError('sensor_transform_source must be tf or vehicle_config')
        if self._height_filter_frame not in ('base_link', 'sensor'):
            raise ValueError('height_filter_frame must be base_link or sensor')
        if self._stack_window < 0 or self._stack_max_frames < 1:
            raise ValueError('Stack window must be nonnegative and frame limit positive')
        if self._ground_model not in GROUND_MODELS:
            raise ValueError('ground_model must be band or plane')
        if self._ground_model == 'plane' and self._height_filter_frame != 'base_link':
            raise ValueError('ground_model plane needs height_filter_frame base_link')
        self._ground_fit = GroundFitConfig.from_parameters(values)
        self._ground_frames = 0
        self._ground_fallbacks = 0
        self._ground_record = None
        self._ground_log_due = {True: 0.0, False: 0.0}
        self._ground_pub = (SimpleNamespace(publish=lambda _message: None)
                            if self._ground_model == 'plane' else None)
        self.last_scan = None
        vehicle = load_vehicle()
        self._car_x_min, self._car_x_max, self._car_half_width = car_box(vehicle)
        self._configured_mount = TransformStamped()
        translation = self._configured_mount.transform.translation
        translation.x, translation.y, translation.z = vehicle.lidar_position_m
        rotation = self._configured_mount.transform.rotation
        rotation.x, rotation.y, rotation.z, rotation.w = rpy_quaternion(*vehicle.lidar_rpy_rad)
        self._dedup_radius_sq = self._dedup_radius ** 2
        self._scan_history = deque(maxlen=self._stack_max_frames)
        self._last_scan_ns = None
        self._pending = deque(maxlen=PENDING_SCANS)
        self._tf_buffer = Buffer()
        self._cone_map, self._cone_sides, self._side_votes = [], [], []
        self._stable_sides = StableSideLabels(self._side_confirmations)
        self._last_side_pose = None
        self._published_namespaces = []
        self.now_ns = 0
        self.detections, self.debug = [], []
        self._det_pub = SimpleNamespace(publish=self.detections.append)
        self._debug_pub = SimpleNamespace(publish=self.debug.append)
        self._clock = SimpleNamespace(now=lambda: Time(
            nanoseconds=self.now_ns, clock_type=ClockType.ROS_TIME))
        self._logger = SimpleNamespace(info=lambda *args, **kwargs: None,
                                       warning=lambda *args, **kwargs: None)
        self.processed = False

    def get_clock(self):
        """Read the replay event time."""
        return self._clock

    def get_logger(self):
        """Discard logs without altering the detector algorithms."""
        return self._logger

    def _next_scan(self):
        selected = super()._next_scan()
        self.processed = selected is not None
        return selected


class _CppDetector(CppMethods, _PythonDetector):
    pass


class _Replay:
    def __init__(self, detector, params):
        self.node = detector(params)

    def feed(self, name, message, stamp_ns):
        self.node.now_ns = stamp_ns
        if name == 'points':
            self.node._cloud_cb(message)
        elif name == 'odom':
            self.node._odom_cb(message)
        elif name in ('tf', 'tf_static'):
            setter = (self.node._tf_buffer.set_transform_static if name == 'tf_static'
                      else self.node._tf_buffer.set_transform)
            for transform in message.transforms:
                setter(transform, 'recording')
        else:
            raise ValueError(f'Unknown detector input: {name}')
        return None

    def tick(self, stamp_ns):
        node = self.node
        node.now_ns = stamp_ns
        node.detections.clear()
        node.debug.clear()
        node._process()
        if not node.processed:
            return None
        return {
            'map': [{'x': x, 'y': y, 'count': int(count)} for x, y, count in node._cone_map],
            'sides': node._cone_sides.copy(), 'votes': node._side_votes.copy(),
            'last_scan_ns': node._last_scan_ns,
            'last_scan': None if node.last_scan is None else node.last_scan._asdict(),
            'ground': node._ground_record,
            'detections': [message_to_ordereddict(message) for message in node.detections],
            'debug': [message_to_ordereddict(message) for message in node.debug],
        }


class DetectorAdapter:
    """Compare core outputs with the Python node's scan queue and timestamped TF buffer."""

    node_name = 'lidar_cone_detector'
    inputs = {'points': '/lhr/lidar/points', 'odom': '/lhr/vehicle/odom',
              'tf': '/tf', 'tf_static': '/tf_static'}

    def __init__(self, params):
        self.params = dict(params)
        rate = float(params.get('publish_hz', DEFAULTS['publish_hz']))
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError('publish_hz must be finite and positive')
        self.tick_period_ns = int(1e9 / rate)
        if self.tick_period_ns < 1:
            raise ValueError('publish_hz must give a timer period of at least 1 ns')

    def decode(self, name, message):
        """Retain headers and TF messages for the original scan-time lookup."""
        return message

    def python(self):
        """Return the original detector algorithms on deterministic replay state."""
        return _Replay(_PythonDetector, self.params)

    def cpp(self):
        """Return the real C++ core with the same queue and transform inputs."""
        return _Replay(_CppDetector, self.params)
