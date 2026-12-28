"""
camera_lidar_fusion's parity adapter: the C++ core on recorded camera, map and TF messages.

FusionReplay gives the core what FusionShell gives it: decoded messages, the
transform at the image stamp and the time. It also builds the output messages
as the shell does (fusion_shell.cpp). It needs no node, so a test can drive
the core with ROS messages and read each output message.
"""

from copy import deepcopy
import math

from builtin_interfaces.msg import Duration, Time
from lhr_camera_lidar_fusion.defaults import FUSION_DEFAULTS
import lhr_camera_lidar_fusion_core as core
from lhr_perception_common_core import (
    DEFAULT_MIN_AREA, DEFAULT_THRESHOLDS, rigid_transform_matrix, validate_config)
from rosidl_runtime_py.convert import message_to_ordereddict
from std_msgs.msg import ColorRGBA
import tf2_py
from visualization_msgs.msg import Marker, MarkerArray

# The node's parameters and their defaults.
DEFAULTS = dict(FUSION_DEFAULTS, min_region_area=DEFAULT_MIN_AREA,
                **{f'{color}_hsv': list(bounds) for color, bounds in DEFAULT_THRESHOLDS.items()})


def _time(stamp_ns):
    sec, nanosec = divmod(stamp_ns, 1_000_000_000)
    return Time(sec=sec, nanosec=nanosec)


def _stamp(header):
    return header.stamp.sec * 1_000_000_000 + header.stamp.nanosec


def config_from_params(params):
    """
    Return the FusionConfig that the node runs with.

    ``params`` maps parameter names to values, the defaults filling any that
    are missing. Raises ValueError for a value that the node refuses.
    """
    values = {name: params.get(name, default) for name, default in DEFAULTS.items()}
    settings = {name: values[name] for name in FUSION_DEFAULTS}
    core.validate_settings(settings)
    thresholds = {color: values[f'{color}_hsv'] for color in DEFAULT_THRESHOLDS}
    validate_config(thresholds, values['min_region_area'])
    config = core.FusionConfig()
    for name, value in settings.items():
        setattr(config, name, value)
    config.min_region_area = values['min_region_area']
    config.thresholds = [(color, list(bounds)) for color, bounds in thresholds.items()]
    return config


class FusionReplay:
    """
    A FusionCore with the TF buffer, the clock and the output messages of FusionShell.

    ``now_ns`` is the time that the next call reads. ``published`` holds each
    output as ('fused' or 'classified', MarkerArray), and ``warnings`` each log
    text. The shell throttles the texts and the replay does not.
    """

    def __init__(self, params=None):
        self.core = core.FusionCore(config_from_params(params or {}), 0)
        self.tf_buffer = tf2_py.BufferCore(Duration(sec=2))
        self.now_ns = 0
        self.published, self.warnings = [], []
        # The accepted map. Output markers are copies of its markers.
        self._source = MarkerArray()

    @property
    def current_map(self):
        """Return the source marker of each cone ID in the accepted map."""
        return {cone_id: self._source.markers[index]
                for cone_id, _, index in self.core.current_map()}

    def on_map(self, msg):
        markers = [(m.id, m.ns, m.action, _stamp(m.header), m.header.frame_id,
                    m.pose.position.x, m.pose.position.y, m.pose.position.z)
                   for m in msg.markers]
        outputs = self.core.on_map(
            markers, lambda a, b: msg.markers[a] == msg.markers[b], self.now_ns)
        if outputs['accepted_map']:
            self._source = msg
        self._apply(outputs)

    def on_image(self, msg):
        self._apply(self.core.on_image(
            _stamp(msg.header), msg.header.frame_id, msg.data, msg.width, msg.height,
            msg.step, msg.encoding))

    def on_info(self, msg):
        self.core.on_info(_stamp(msg.header), msg.header.frame_id, msg)

    def process(self):
        """Do what one tick of the node's timer does."""
        self._apply(self.core.process(self.now_ns, self._lookup))

    def publish_map(self):
        self._apply(self.core.publish_map(self.now_ns))

    def output_snapshot(self, *, classified=False):
        """Return the markers that the core would publish now, without the first DELETEALL."""
        return self._message(self.core.output_snapshot(classified, self.now_ns))

    def _lookup(self, frame, stamp_ns):
        # The binding takes the matrix, or the text of a failed lookup.
        try:
            transform = self.tf_buffer.lookup_transform_core(frame, 'map', _time(stamp_ns))
            return rigid_transform_matrix(transform.transform)
        except (ValueError, tf2_py.TransformException) as error:
            return str(error)

    def _message(self, snapshot):
        adds = snapshot['adds']
        stamp = self._source.markers[adds[0][2]].header.stamp if adds else _time(self.now_ns)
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
            marker.lifetime = Duration()
            output.markers.append(marker)
        return output

    def _apply(self, outputs):
        if outputs['reset']:
            # clear() keeps the static mounts.
            self.tf_buffer.clear()
        self.warnings += outputs['warnings']
        if outputs['dropped_cones']:
            self.warnings.append(
                f"Dropped {outputs['dropped_cones']} cones with a NaN or an infinite position.")
        for classified, snapshot in outputs['publications']:
            message = self._message(snapshot)
            # Depth-one subscribers can miss a one-off namespace deletion.
            clear = Marker(action=Marker.DELETEALL)
            clear.header.frame_id = 'map'
            if message.markers:
                clear.header.stamp = message.markers[0].header.stamp
            message.markers.insert(0, clear)
            self.published.append(('classified' if classified else 'fused', message))

    def feed(self, name, message, stamp_ns):
        """Give one recorded message to the core and return its outputs, or None."""
        self._start(stamp_ns)
        if name == 'map':
            self.on_map(message)
        elif name == 'image':
            self.on_image(message)
        elif name == 'info':
            self.on_info(message)
        elif name in ('tf', 'tf_static'):
            setter = (self.tf_buffer.set_transform_static if name == 'tf_static'
                      else self.tf_buffer.set_transform)
            for transform in message.transforms:
                setter(transform, 'recording')
        else:
            raise ValueError(f'Unknown fusion input: {name}')
        return self._output()

    def tick(self, stamp_ns):
        """Do one timer tick and return its outputs, or None."""
        self._start(stamp_ns)
        self.process()
        return self._output()

    def _start(self, stamp_ns):
        self.now_ns = stamp_ns
        self.published.clear()
        self.warnings.clear()

    def _output(self):
        if not self.published and not self.warnings:
            return None
        return {
            'published': [(topic, message_to_ordereddict(message))
                          for topic, message in self.published],
            'warnings': list(self.warnings),
            'labels': dict(self.core.evidence.labels()),
            'processed_stamp': self.core.processed_stamp,
        }


class FusionAdapter:
    """Replay the node's queues, timestamped TF and timer ticks through the core."""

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
        # The shell's timer truncates the period to whole nanoseconds.
        period_ns = 1. / rate * 1_000_000_000
        if not math.isfinite(period_ns) or period_ns >= 2 ** 63:
            raise ValueError('process_hz must give a finite timer period below 2^63 ns')
        self.tick_period_ns = int(period_ns)
        if self.tick_period_ns < 1:
            raise ValueError('process_hz must give a timer period of at least 1 ns')

    def decode(self, name, message):
        """Keep the message. FusionReplay reads its fields as the shell does."""
        return message

    def core(self):
        return FusionReplay(self.params)
