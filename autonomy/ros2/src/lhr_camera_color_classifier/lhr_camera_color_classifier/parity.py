"""Replay camera images through the Python color classifier node and the C++ core."""

from types import SimpleNamespace

import lhr_camera_color_classifier_core as core
from lhr_perception.camera_color_classifier import CameraColorClassifier
from lhr_perception.cone_color import DEFAULT_MIN_AREA, DEFAULT_THRESHOLDS, validate_config
import numpy as np
from sensor_msgs.msg import Image

# These are the Python node's declarations, independent of the C++ defaults.
DEFAULTS = dict(min_region_area=DEFAULT_MIN_AREA,
                **{f'{color}_hsv': list(bounds) for color, bounds in DEFAULT_THRESHOLDS.items()})


class CppMethods:
    """Run the node's image callback in the C++ core, keeping the Python ROS seams."""

    def __init__(self, *args, **kwargs):
        """Build the core config from the settings the Python constructor validated."""
        super().__init__(*args, **kwargs)
        self._config = core.ClassifierConfig(
            [(color, list(self._thresholds[color])) for color in DEFAULT_THRESHOLDS],
            self._min_area)

    def _image_cb(self, msg):
        try:
            rgb = core.debug_image(
                msg.data, msg.width, msg.height, msg.step, msg.encoding, self._config)
        except ValueError as error:
            self.get_logger().warning(str(error), throttle_duration_sec=5.0)
            return
        output = Image()
        output.header = msg.header
        output.height, output.width = rgb.shape[:2]
        output.encoding = 'rgb8'
        output.is_bigendian = 0
        output.step = output.width * 3
        output.data = rgb.tobytes()
        self._debug_pub.publish(output)


class _PythonClassifier(CameraColorClassifier):
    """Initialize the original node logic without DDS or an executor."""

    def __init__(self, params):
        values = {name: params.get(name, default) for name, default in DEFAULTS.items()}
        self._thresholds = {color: values[f'{color}_hsv'] for color in DEFAULT_THRESHOLDS}
        self._min_area = values['min_region_area']
        validate_config(self._thresholds, self._min_area)
        self.published, self.warnings = [], []
        self._debug_pub = SimpleNamespace(publish=self.published.append)
        self._logger = SimpleNamespace(
            warning=lambda message, **kwargs: self.warnings.append(message))

    def get_logger(self):
        """Record warnings without throttling, so both versions log the same list."""
        return self._logger


class _CppClassifier(CppMethods, _PythonClassifier):
    pass


def _image(message):
    return {
        'stamp': (message.header.stamp.sec, message.header.stamp.nanosec),
        'frame_id': message.header.frame_id,
        'height': message.height, 'width': message.width, 'step': message.step,
        'encoding': message.encoding, 'is_bigendian': message.is_bigendian,
        # Rows of bytes, so a failure names the first differing row and byte.
        'data': np.frombuffer(bytes(message.data), dtype=np.uint8).reshape(
            message.height, message.step),
    }


class _Replay:
    def __init__(self, classifier, params):
        self.node = classifier(params)

    def feed(self, name, message, stamp_ns):
        node = self.node
        node.published.clear()
        node.warnings.clear()
        node._image_cb(message)
        if not node.published and not node.warnings:
            return None
        return {'published': [_image(image) for image in node.published],
                'warnings': list(node.warnings)}


class ClassifierAdapter:
    """Compare both versions' debug images and warnings on recorded camera frames."""

    node_name = 'camera_color_classifier'
    inputs = {'image': '/lhr/sensor/zed2i/left/image_rect'}
    # The node publishes per image, not on a timer.
    tick_period_ns = None

    def __init__(self, params):
        self.params = dict(params)

    def decode(self, name, message):
        """Keep the messages: both versions read the same fields from them."""
        return message

    def python(self):
        """Return the original node callback."""
        return _Replay(_PythonClassifier, self.params)

    def cpp(self):
        """Return the C++ core behind the same callback seams."""
        return _Replay(_CppClassifier, self.params)
