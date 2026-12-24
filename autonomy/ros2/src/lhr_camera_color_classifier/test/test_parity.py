"""Recorded camera frames exercise both classifier versions and expose deliberate drift."""

from pathlib import Path

from lhr_camera_color_classifier.parity import ClassifierAdapter, DEFAULTS
from lhr_cpp import bags, parity
from lhr_perception.cone_color import decode_image
import numpy as np
import pytest
from sensor_msgs.msg import Image

TOLERANCES = parity.Tolerances.from_yaml(
    Path(__file__).parents[1] / 'parity_tolerances.yaml')
TOPIC = '/lhr/sensor/zed2i/left/image_rect'
SEC = 1_000_000_000
WIDTH, HEIGHT = 160, 90
RGB = [(0, 0, 255), (255, 255, 0), (255, 100, 0), (30, 60, 200), (240, 120, 10)]


def _frame(rng, stamp_ns, encoding='bgra8', padding=0):
    """Paint cones of every color, with sensor noise, on a grey track."""
    rgb = np.clip(rng.normal(110., 20., (HEIGHT, WIDTH, 3)), 0, 255).astype(np.uint8)
    for _ in range(8):
        x, y = rng.integers(0, WIDTH), rng.integers(0, HEIGHT)
        w, h = rng.integers(2, 20), rng.integers(4, 30)
        rgb[y:y + h, x:x + w] = RGB[rng.integers(len(RGB))]
    pixels = rgb[:, :, ::-1] if encoding.startswith('b') else rgb
    if encoding.endswith('a8'):
        pixels = np.concatenate([pixels, np.full((HEIGHT, WIDTH, 1), 255, np.uint8)], axis=2)
    rows = pixels.reshape(HEIGHT, -1)
    rows = np.concatenate([rows, np.zeros((HEIGHT, padding), np.uint8)], axis=1)
    image = Image(width=WIDTH, height=HEIGHT, step=rows.shape[1], encoding=encoding)
    image.header.frame_id = 'zed2i_left_camera_optical_frame'
    image.header.stamp.sec, image.header.stamp.nanosec = divmod(stamp_ns, SEC)
    image.data = rows.tobytes()
    return image


@pytest.fixture
def bag(tmp_path):
    """Write thirty frames in every encoding, with padding and two bad frames."""
    rng = np.random.default_rng(374)
    messages = []
    for frame in range(30):
        stamp = 10 * SEC + frame * 66_000_000
        encoding = ('rgb8', 'bgr8', 'rgba8', 'bgra8')[frame % 4]
        image = _frame(rng, stamp, encoding, padding=frame % 3)
        if frame == 7:
            image.encoding = 'mono8'
        if frame == 19:
            image.data = bytes(image.data)[:-1]
        messages.append((TOPIC, image, stamp))
    path = tmp_path / 'classifier'
    bags.write_messages(path, messages)
    return path


def test_bag_parity_matches_debug_images_and_warnings(bag):
    adapter = ClassifierAdapter({})
    report = parity.run(adapter, [bag], TOLERANCES)
    assert report.passed, report.summary()
    assert report.outputs == 30
    # The bag has labelled regions, so the test compares more than copied frames.
    python = adapter.python()
    drawn = 0
    for _, name, message, stamp in parity.replay_events(adapter, bag):
        for image in python.feed(name, message, stamp)['published']:
            rgb = decode_image(message.data, message.width, message.height, message.step,
                               message.encoding)
            drawn += not np.array_equal(image['data'].reshape(rgb.shape), rgb)
    assert drawn > 20


def test_overrides_reach_both_versions(bag):
    params = {'min_region_area': 4, 'orange_hsv': [0, 80, 40, 25, 255, 255]}
    report = parity.run(ClassifierAdapter(params), [bag], TOLERANCES)
    assert report.passed, report.summary()


def test_drift_in_real_cpp_core_fails_parity(bag):
    import lhr_camera_color_classifier_core as core

    class Drifted(ClassifierAdapter):
        def cpp(self):
            implementation = super().cpp()
            implementation.node._config = core.ClassifierConfig(
                [('blue', [100, 100, 50, 130, 255, 255])], 1)
            return implementation

    report = parity.run(Drifted({}), [bag], TOLERANCES)
    assert not report.passed
    assert report.mismatched > 0


def test_replay_defaults_match_original_node_and_binding():
    import lhr_camera_color_classifier_core as core
    from lhr_perception.camera_color_classifier import CameraColorClassifier
    import rclpy

    rclpy.init(args=[])
    node = CameraColorClassifier()
    try:
        config = core.ClassifierConfig()
        assert node.get_parameter('min_region_area').value == DEFAULTS['min_region_area']
        assert config.min_region_area == DEFAULTS['min_region_area']
        for color, bounds in config.thresholds:
            assert list(node.get_parameter(f'{color}_hsv').value) == DEFAULTS[f'{color}_hsv']
            assert list(bounds) == DEFAULTS[f'{color}_hsv']
    finally:
        node.destroy_node()
        rclpy.shutdown()


@pytest.mark.parametrize('name, value', [
    ('min_region_area', 0), ('blue_hsv', [1, 2, 3]), ('yellow_hsv', [40, 0, 0, 30, 255, 255]),
])
def test_replay_rejects_invalid_parameters(name, value):
    with pytest.raises(ValueError):
        ClassifierAdapter({name: value}).python()
