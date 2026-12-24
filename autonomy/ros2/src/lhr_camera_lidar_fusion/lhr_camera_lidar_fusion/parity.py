"""Replay camera, map and TF inputs through the Python fusion node and the C++ core."""

from collections import deque
from copy import deepcopy
import math
from types import SimpleNamespace

import lhr_camera_lidar_fusion_core as core
from lhr_perception.camera_lidar_fusion import _stamp, CameraLidarFusion
from lhr_perception.camera_lidar_geometry import FUSION_DEFAULTS, validate_settings
from lhr_perception.cone_color import DEFAULT_MIN_AREA, DEFAULT_THRESHOLDS, validate_config
from lhr_perception.transforms import rigid_transform_matrix
from rclpy.clock import ClockType
from rclpy.duration import Duration
from rclpy.time import Time
from rosidl_runtime_py.convert import message_to_ordereddict
from std_msgs.msg import ColorRGBA
from tf2_ros import Buffer, TransformException
from visualization_msgs.msg import Marker, MarkerArray

# These are the Python node's declarations, independent of the C++ defaults.
DEFAULTS = dict(FUSION_DEFAULTS, min_region_area=DEFAULT_MIN_AREA,
                **{f'{color}_hsv': list(bounds) for color, bounds in DEFAULT_THRESHOLDS.items()})


class CppMethods:
    """Run the node's logic in the C++ core, keeping the Python ROS seams and TF buffer."""

    def __init__(self, *args, **kwargs):
        """Build the core from the settings the Python constructor validated."""
        super().__init__(*args, **kwargs)
        config = core.FusionConfig()
        for name, value in self._settings.items():
            setattr(config, name, value)
        config.min_region_area = self._min_area
        config.thresholds = [(color, list(self._thresholds[color]))
                             for color in DEFAULT_THRESHOLDS]
        self._cpp = core.FusionCore(config, self._last_clock)
        self._source = None
        self._copy_state()

    def _copy_state(self):
        cpp = self._cpp
        self._processed_stamp = cpp.processed_stamp
        self._last_image_stamp = cpp.last_image_stamp
        self._last_map_stamp = cpp.last_map_stamp
        self._newest_stamp = cpp.newest_stamp
        self._last_clock = cpp.last_clock
        self._images = cpp.images()
        self._infos = cpp.infos()
        self._map_history = cpp.map_history()
        self._current_map = {cone_id: self._source.markers[index]
                             for cone_id, _, index in cpp.current_map()}
        self._evidence = cpp.evidence
        self._published_keys = cpp.published_keys
        self._classified_keys = cpp.classified_keys

    def _push_keys(self):
        # Tests set the published keys directly before they ask for a snapshot.
        self._cpp.published_keys = self._published_keys
        self._cpp.classified_keys = self._classified_keys

    def _now(self):
        return self.get_clock().now().nanoseconds

    def _message(self, snapshot, now_ns):
        adds = snapshot['adds']
        stamp = (self._source.markers[adds[0][2]].header.stamp if adds
                 else Time(nanoseconds=now_ns, clock_type=ClockType.ROS_TIME).to_msg())
        output = MarkerArray()
        for namespace, cone_id in snapshot['deletions']:
            marker = Marker()
            marker.header.frame_id, marker.header.stamp = 'map', stamp
            marker.ns, marker.id, marker.action = namespace, cone_id, Marker.DELETE
            output.markers.append(marker)
        for _, namespace, index in adds:
            marker = deepcopy(self._source.markers[index])
            marker.ns = namespace
            r, g, b = core.marker_color(namespace)
            marker.color = ColorRGBA(r=r, g=g, b=b, a=1.)
            marker.lifetime = Duration().to_msg()
            output.markers.append(marker)
        return output

    def _apply(self, outputs, now_ns, source=None):
        if outputs['reset']:
            self._tf_buffer.clear()
        if outputs['accepted_map']:
            self._source = source
        for warning in outputs['warnings']:
            self._warn(warning)
        if outputs['dropped_cones']:
            self.get_logger().warning(
                f"Dropped {outputs['dropped_cones']} cones with a NaN or an infinite position.",
                throttle_duration_sec=5.)
        for classified, snapshot in outputs['publications']:
            self._publish_snapshot(self._classified_pub if classified else self._pub,
                                   self._message(snapshot, now_ns))
        self._copy_state()

    def _map_cb(self, msg):
        self._push_keys()
        markers = [(m.id, m.ns, m.action, _stamp(m.header), m.header.frame_id,
                    m.pose.position.x, m.pose.position.y, m.pose.position.z)
                   for m in msg.markers]
        now = self._now()
        outputs = self._cpp.on_map(
            markers, lambda a, b: msg.markers[a] == msg.markers[b], now)
        self._apply(outputs, now, msg)

    def _image_cb(self, msg):
        self._push_keys()
        outputs = self._cpp.on_image(
            _stamp(msg.header), msg.header.frame_id, msg.data, msg.width, msg.height,
            msg.step, msg.encoding)
        self._apply(outputs, self._now())

    def _info_cb(self, msg):
        self._cpp.on_info(_stamp(msg.header), msg.header.frame_id, msg)
        self._copy_state()

    def _lookup(self, frame, stamp_ns):
        try:
            transform = self._tf_buffer.lookup_transform(
                frame, 'map', Time(nanoseconds=stamp_ns, clock_type=ClockType.ROS_TIME))
            return rigid_transform_matrix(transform.transform)
        except (ValueError, TransformException) as error:
            return str(error)

    def _process(self):
        self._push_keys()
        now = self._now()
        self._apply(self._cpp.process(now, self._lookup), now)

    def _output_snapshot(self, *, classified=False):
        self._push_keys()
        now = self._now()
        return self._message(self._cpp.output_snapshot(classified, now), now)

    def _publish_map(self):
        self._push_keys()
        now = self._now()
        self._apply(self._cpp.publish_map(now), now)

    def _publish_classified(self):
        raise AssertionError('The C++ core publishes the classified map itself')

    def _reset(self):
        raise AssertionError('The C++ core resets itself')


class _PythonFusion(CameraLidarFusion):
    """Initialize the original node logic without DDS, an executor or a wall clock."""

    def __init__(self, params):
        values = {name: params.get(name, default) for name, default in DEFAULTS.items()}
        self._settings = {name: values[name] for name in FUSION_DEFAULTS}
        validate_settings(self._settings)
        self._thresholds = {color: values[f'{color}_hsv'] for color in DEFAULT_THRESHOLDS}
        self._min_area = values['min_region_area']
        validate_config(self._thresholds, self._min_area)
        self._tf_buffer = Buffer(cache_time=Duration(seconds=2.))
        self._images = deque(maxlen=60)
        self._infos = deque(maxlen=60)
        self._map_history = deque(maxlen=30)
        self._current_map = {}
        self._published_keys = set()
        self._classified_keys = set()
        self._last_image_stamp = self._last_map_stamp = self._processed_stamp = 0
        self._newest_stamp = 0
        self.now_ns = 0
        self._last_clock = 0
        self._evidence = self._new_evidence()
        self.published, self.warnings = [], []
        self._pub = SimpleNamespace(
            publish=lambda message: self.published.append(('fused', message)))
        self._classified_pub = SimpleNamespace(
            publish=lambda message: self.published.append(('classified', message)))
        self._clock = SimpleNamespace(now=lambda: Time(
            nanoseconds=self.now_ns, clock_type=ClockType.ROS_TIME))
        self._logger = SimpleNamespace(
            warning=lambda message, **kwargs: self.warnings.append(message))

    def get_clock(self):
        """Read the replay event time."""
        return self._clock

    def get_logger(self):
        """Record warnings without throttling, so both versions log the same list."""
        return self._logger


class _CppFusion(CppMethods, _PythonFusion):
    pass


class _Replay:
    def __init__(self, fusion, params):
        self.node = fusion(params)

    def _output(self):
        node = self.node
        if not node.published and not node.warnings:
            return None
        return {
            'published': [(topic, message_to_ordereddict(message))
                          for topic, message in node.published],
            'warnings': list(node.warnings),
            'labels': dict(node._evidence.labels()),
            'processed_stamp': node._processed_stamp,
        }

    def _start(self, stamp_ns):
        self.node.now_ns = stamp_ns
        self.node.published.clear()
        self.node.warnings.clear()

    def feed(self, name, message, stamp_ns):
        self._start(stamp_ns)
        if name == 'map':
            self.node._map_cb(message)
        elif name == 'image':
            self.node._image_cb(message)
        elif name == 'info':
            self.node._info_cb(message)
        elif name in ('tf', 'tf_static'):
            setter = (self.node._tf_buffer.set_transform_static if name == 'tf_static'
                      else self.node._tf_buffer.set_transform)
            for transform in message.transforms:
                setter(transform, 'recording')
        else:
            raise ValueError(f'Unknown fusion input: {name}')
        return self._output()

    def tick(self, stamp_ns):
        self._start(stamp_ns)
        self.node._process()
        return self._output()


class FusionAdapter:
    """Compare both versions on the node's queues, timestamped TF and timer ticks."""

    node_name = 'camera_lidar_fusion'
    inputs = {'map': '/lhr/sensor/cones_detected',
              'image': '/lhr/sensor/zed2i/left/image_rect',
              'info': '/lhr/sensor/zed2i/left/camera_info',
              'tf': '/tf', 'tf_static': '/tf_static'}

    def __init__(self, params):
        self.params = dict(params)
        rate = float(params.get('process_hz', DEFAULTS['process_hz']))
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError('process_hz must be finite and positive')
        # rclpy's create_timer truncates (1 / rate) s to whole nanoseconds.
        period_ns = 1. / rate * 1_000_000_000
        if not math.isfinite(period_ns) or period_ns >= 2 ** 63:
            raise ValueError('process_hz must give a finite timer period below 2^63 ns')
        self.tick_period_ns = int(period_ns)
        if self.tick_period_ns < 1:
            raise ValueError('process_hz must give a timer period of at least 1 ns')

    def decode(self, name, message):
        """Keep the messages: both versions read the same fields from them."""
        return message

    def python(self):
        """Return the original node logic on deterministic replay state."""
        return _Replay(_PythonFusion, self.params)

    def cpp(self):
        """Return the real C++ core with the same inputs and TF buffer."""
        return _Replay(_CppFusion, self.params)
