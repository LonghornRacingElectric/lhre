"""
camera_color_classifier's parity adapter: the C++ core on recorded camera images.

ClassifierReplay builds each debug image message as ClassifierShell does
(classifier_shell.cpp). It needs no node, so a test can give it an Image.
"""

import hashlib

import lhr_camera_color_classifier_core as core
from lhr_perception_common_core import DEFAULT_MIN_AREA, DEFAULT_THRESHOLDS, validate_config
from sensor_msgs.msg import Image

# The node's parameters and their defaults.
DEFAULTS = dict(min_region_area=DEFAULT_MIN_AREA,
                **{f'{color}_hsv': list(bounds) for color, bounds in DEFAULT_THRESHOLDS.items()})


def config_from_params(params):
    """
    Return the ClassifierConfig that the node runs with.

    ``params`` maps parameter names to values, the defaults filling any that
    are missing. Raises ValueError for a value that the node refuses.
    """
    values = {name: params.get(name, default) for name, default in DEFAULTS.items()}
    thresholds = {color: values[f'{color}_hsv'] for color in DEFAULT_THRESHOLDS}
    validate_config(thresholds, values['min_region_area'])
    return core.ClassifierConfig(
        [(color, list(bounds)) for color, bounds in thresholds.items()],
        values['min_region_area'])


def row_digests(data, step):
    """
    Return one digest for each image row of ``step`` bytes.

    A recording of a whole bag then stays small, and a failure still names the
    first row that differs.
    """
    view = memoryview(bytes(data))
    return [hashlib.blake2b(view[start:start + step], digest_size=8).hexdigest()
            for start in range(0, len(view), step)]


def _fields(message):
    return {
        'stamp': (message.header.stamp.sec, message.header.stamp.nanosec),
        'frame_id': message.header.frame_id,
        'height': message.height, 'width': message.width, 'step': message.step,
        'encoding': message.encoding, 'is_bigendian': message.is_bigendian,
        'data': row_digests(message.data, message.step),
    }


class ClassifierReplay:
    """The classifier core with the image messages that the shell reads and publishes."""

    def __init__(self, params=None):
        self.config = config_from_params(params or {})

    def debug_message(self, msg):
        """Return the debug image, or raise ValueError for a frame that the node drops."""
        rgb = core.debug_image(
            msg.data, msg.width, msg.height, msg.step, msg.encoding, self.config)
        output = Image()
        output.header = msg.header
        output.height, output.width = rgb.shape[:2]
        output.encoding = 'rgb8'
        output.is_bigendian = 0
        output.step = output.width * 3
        output.data = rgb.tobytes()
        return output

    def feed(self, name, message, stamp_ns):
        """Return the debug image, or the text that the node logs for a dropped frame."""
        try:
            return {'published': [_fields(self.debug_message(message))], 'warnings': []}
        except ValueError as error:
            return {'published': [], 'warnings': [str(error)]}


class ClassifierAdapter:
    """Replay recorded camera frames through the core."""

    node_name = 'camera_color_classifier'
    inputs = {'image': '/lhr/sensor/zed2i/left/image_rect'}
    # The node publishes per image, not on a timer.
    tick_period_ns = None

    def __init__(self, params):
        self.params = dict(params)

    def decode(self, name, message):
        """Keep the message. ClassifierReplay reads its fields as the shell does."""
        return message

    def core(self):
        return ClassifierReplay(self.params)
