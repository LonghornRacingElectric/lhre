"""Replay scan-time inputs through the original Python detector and the C++ core."""

from dataclasses import fields
import json
import math
from types import SimpleNamespace
import weakref

import lhr_lidar_cone_detector_core as core
from lhr_perception.lidar_cone_detector import LidarConeDetector, ScanDetections
from lhr_perception.transforms import rigid_transform_matrix
import numpy as np
import rclpy
from rclpy.clock import ClockType
from rclpy.context import Context
from rclpy.parameter import Parameter
from rclpy.time import Time
from rosidl_runtime_py.convert import message_to_ordereddict
from std_msgs.msg import Header, String

# The node attributes whose names differ from their parameters' names.
_ATTRIBUTES = {'stack_window_sec': '_stack_window', 'min_cluster_points': '_min_cluster_pts',
               'max_cluster_points': '_max_cluster_pts',
               'boundary_gap_angle_deg': '_boundary_gap_angle'}


class CppMethods:
    """Replace detector algorithms with the real core, retaining the Python ROS seams."""

    def _cpp_core(self):
        if not hasattr(self, '_cpp'):
            config = core.DetectorConfig()
            for name, parameter in self.get_parameters_by_prefix('').items():
                if not hasattr(config, name):
                    continue  # use_sim_time, and the ground fit, which follows
                # Tests set the node's attributes, so these override the parameters.
                value = getattr(self, _ATTRIBUTES.get(name, '_' + name), parameter.value)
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
        cloud, received_at, points, times, mount, pose, motion = selected
        stamp_ns = Time.from_msg(cloud.header.stamp).nanoseconds
        cpp = self._cpp_core()
        deskew = {} if motion is None else {
            'times': np.ascontiguousarray(times, dtype=float),
            'motion': (motion[0], rigid_transform_matrix(motion[1].transform),
                       motion[2], rigid_transform_matrix(motion[3].transform))}
        cpp.process(np.ascontiguousarray(points, dtype=np.float32), stamp_ns,
                    rigid_transform_matrix(mount.transform),
                    rigid_transform_matrix(pose.transform), **deskew)
        self._copy_state()
        if self._ground_model == 'plane':
            record = core.ground_record_json(
                cpp.last_ground, stamp_ns, cpp.ground_frames, cpp.ground_fallbacks)
            self._ground_record = json.loads(record)
            self._ground_pub.publish(String(data=record))
        self._publish_accumulated()
        if self._cone_map:
            self._scan_pub.publish(Header(stamp=received_at.to_msg()))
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
    """The original node, which also records whether a timer tick found a scan."""

    def _next_scan(self):
        selected = super()._next_scan()
        self.processed = selected is not None
        return selected


class _CppDetector(CppMethods, _PythonDetector):
    pass


def _close(node, context):
    node.destroy_node()
    context.try_shutdown()


class _Replay:
    """Run one node in its own context, on replay time, and capture what it publishes."""

    def __init__(self, detector, params):
        context = Context()
        rclpy.init(args=[], context=context)
        try:
            self.node = detector(context=context, enable_rosout=False, parameter_overrides=[
                Parameter(name, value=value) for name, value in params.items()])
        except Exception:
            context.try_shutdown()
            raise
        weakref.finalize(self, _close, self.node, context)
        node = self.node
        node.processed = False
        self.detections, self.debug, self.scans = [], [], []
        node._det_pub.publish = self.detections.append
        node._scan_pub.publish = self.scans.append
        node._debug_pub.publish = self.debug.append
        if node._ground_pub is not None:
            node._ground_pub.publish = lambda _message: None
        now_ns = self.now_ns = [0]
        clock = SimpleNamespace(now=lambda: Time(
            nanoseconds=now_ns[0], clock_type=ClockType.ROS_TIME))
        node.get_clock = lambda: clock
        logger = SimpleNamespace(info=lambda *args, **kwargs: None,
                                 warning=lambda *args, **kwargs: None)
        node.get_logger = lambda: logger

    def feed(self, name, message, stamp_ns):
        self.now_ns[0] = stamp_ns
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
        self.now_ns[0] = stamp_ns
        self.detections.clear()
        self.debug.clear()
        self.scans.clear()
        node._process()
        if not node.processed:
            return None
        return {
            'map': [{'x': x, 'y': y, 'count': int(count)} for x, y, count in node._cone_map],
            'sides': node._cone_sides.copy(), 'votes': node._side_votes.copy(),
            'last_scan_ns': node._last_scan_ns,
            'last_scan': None if node.last_scan is None else node.last_scan._asdict(),
            'ground': node._ground_record,
            'detections': [message_to_ordereddict(message) for message in self.detections],
            'debug': [message_to_ordereddict(message) for message in self.debug],
            'scan_received': [message_to_ordereddict(message) for message in self.scans],
        }


class DetectorAdapter:
    """Compare core outputs with the Python node's scan queue and timestamped TF buffer."""

    node_name = 'lidar_cone_detector'
    inputs = {'points': '/lhr/lidar/points', 'odom': '/lhr/vehicle/odom',
              'tf': '/tf', 'tf_static': '/tf_static'}
    # The 10/4 Mid-360 bags have no /tf: /tf_static has the mount, odometry the pose.
    optional_inputs = ('tf',)

    def __init__(self, params):
        self.params = dict(params)
        config = core.DetectorConfig()
        config.publish_hz = self.params.get('publish_hz', config.publish_hz)
        # The core checks the rate, as in the C++ shell.
        core.DetectorCore(config)
        # The period that Python's create_timer truncates to integer nanoseconds.
        self.tick_period_ns = int(1.0 / config.publish_hz * 1e9)
        if self.tick_period_ns < 1:
            # The harness takes a zero period for a node without a timer.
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
