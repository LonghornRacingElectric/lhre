"""
The node's Python tests, run again on the C++ core through its binding.

test_cone_color.py and test_camera_color_classifier.py in lhr_perception stay
the one copy of the cases. The color file is loaded a second time with its
_module() helper returning the C++ functions: lhr_perception_common_core's
segmentation and this package's annotate_regions. The node file is loaded a
second time with CameraColorClassifier replaced by the original node with
CppMethods in front, so the image callback runs in the C++ core. A case added
to those files later runs on both.
"""

import functools
import importlib.util
from pathlib import Path
from types import SimpleNamespace

from lhr_camera_color_classifier.parity import CppMethods
import lhr_camera_color_classifier_core as core
from lhr_perception import camera_color_classifier
from lhr_perception import cone_color
import lhr_perception_common_core as common
import numpy as np
import pytest

HERE = Path(__file__).parents[2] / 'lhr_perception' / 'test'


class CppClassifier(CppMethods, camera_color_classifier.CameraColorClassifier):
    """Use the C++ core with the original node's ROS seams."""


def _load(name):
    spec = importlib.util.spec_from_file_location(f'{name}_on_cpp', HERE / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_colors = _load('test_cone_color')
_cpp_colors = SimpleNamespace(
    validate_config=common.validate_config, decode_image=common.decode_image,
    classify_regions=common.classify_regions, annotate_regions=core.annotate_regions)
_colors._module = lambda: _cpp_colors
_node = _load('test_camera_color_classifier')


def _on_cpp_node(case):
    @functools.wraps(case)
    def run(*args, **kwargs):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(camera_color_classifier, 'CameraColorClassifier', CppClassifier)
            case(*args, **kwargs)
    return run


for _attr, _value in vars(_colors).items():
    if _attr.startswith('test_') and callable(_value):
        globals()[f'{_attr}_on_cpp'] = _value
for _attr, _value in vars(_node).items():
    if _attr.startswith('test_') and callable(_value):
        globals()[f'{_attr}_on_cpp'] = _on_cpp_node(_value)


def test_every_case_also_runs_on_cpp():
    # A file left out of the loops above, or a load that found no tests,
    # would quietly test the C++ core on nothing.
    on_cpp = [name for name in globals()
              if name.endswith('_on_cpp') and name != 'test_every_case_also_runs_on_cpp']
    # 5 color and 2 node cases.
    assert len(on_cpp) == 7
    assert _colors._module().annotate_regions is core.annotate_regions
    assert CppClassifier._image_cb is CppMethods._image_cb


CONE_COLORS = np.array([[0, 0, 255], [255, 255, 0], [255, 100, 0], [30, 60, 200],
                        [230, 200, 20], [240, 120, 10], [255, 255, 255], [0, 0, 0]],
                       dtype=np.uint8)


def _blobs(rng, height, width, count):
    image = rng.integers(0, 256, (height, width, 3), dtype=np.uint8)
    for _ in range(count):
        y, x = rng.integers(0, height), rng.integers(0, width)
        h, w = rng.integers(1, 30, 2)
        image[y:y + h, x:x + w] = CONE_COLORS[rng.integers(len(CONE_COLORS))]
    return image


def _python_debug_image(data, width, height, step, encoding, thresholds, min_area):
    rgb = cone_color.decode_image(data, width, height, step, encoding)
    regions = cone_color.classify_regions(rgb, thresholds, min_area)
    return cone_color.annotate_regions(rgb, regions)


def _encode(rgb, encoding, padding):
    pixels = rgb[:, :, ::-1] if encoding.startswith('b') else rgb
    if encoding.endswith('a8'):
        pixels = np.concatenate([pixels, np.full(rgb.shape[:2] + (1,), 255, np.uint8)], axis=2)
    rows = pixels.reshape(rgb.shape[0], -1)
    pad = np.full((rgb.shape[0], padding), 99, np.uint8)
    return np.concatenate([rows, pad], axis=1).tobytes(), rows.shape[1] + padding


@pytest.mark.parametrize('encoding', ['rgb8', 'bgr8', 'rgba8', 'bgra8'])
@pytest.mark.parametrize('padding', [0, 1, 7])
def test_seeded_frames_match_python_byte_for_byte(encoding, padding):
    """Draw the same boxes and anti-aliased labels as Python, at every edge and size."""
    rng = np.random.default_rng(374 + padding)
    for _ in range(20):
        rgb = _blobs(rng, *rng.integers(1, 120, 2), rng.integers(0, 15))
        min_area = int(rng.integers(1, 40))
        data, step = _encode(rgb, encoding, padding)
        config = core.ClassifierConfig(list(cone_color.DEFAULT_THRESHOLDS.items()), min_area)
        expected = _python_debug_image(data, rgb.shape[1], rgb.shape[0], step, encoding,
                                       None, min_area)
        actual = core.debug_image(data, rgb.shape[1], rgb.shape[0], step, encoding, config)
        np.testing.assert_array_equal(np.asarray(actual), expected)


def test_camera_sized_frame_matches_python():
    """Match on a ZED-sized frame with many regions and labels."""
    rng = np.random.default_rng(375)
    rgb = _blobs(rng, 360, 640, 300)
    data, step = _encode(rgb, 'bgra8', 0)
    expected = _python_debug_image(data, 640, 360, step, 'bgra8', None, 25)
    assert not np.array_equal(expected, rgb)
    actual = core.debug_image(data, 640, 360, step, 'bgra8', core.ClassifierConfig())
    np.testing.assert_array_equal(np.asarray(actual), expected)


def _message(function, *args):
    with pytest.raises(ValueError) as error:
        function(*args)
    return str(error.value)


@pytest.mark.parametrize('args', [
    (b'\x00', 1, 1, 1, 'mono8'), (b'', 1, 1, 3, 'bgra8'), (bytes(3), 2, 1, 3, 'rgb8'),
    (bytes(3), 1, 2, 3, 'rgb8'), (b'', 0, 1, 0, 'rgb8'), (b'', 1, 0, 3, 'rgb8'),
    (bytes(3), 1, 1, -3, 'rgb8'), (bytes(4), 1, 1, 3, 'rgb8'), (bytes(7), 1, 2, 4, 'rgba8'),
])
def test_malformed_frames_fail_with_python_messages(args):
    """Drop the same frames as the Python node, with the same warning."""
    assert _message(core.debug_image, *args, core.ClassifierConfig()) == _message(
        cone_color.decode_image, *args)


@pytest.mark.parametrize('thresholds,min_area', [
    ([], 0), ([('red', [0, 0, 0, 1, 1, 1])], 1), ([('blue', [0, 0, 0, 1, 1])], 1),
    ([('blue', [0, 0, 0, 180, 255, 255])], 1), ([('blue', [2, 0, 0, 1, 1, 1])], 1),
    ([('blue', [0, 0, 0, 1, 1, 1]), ('yellow', [5, 0, 0, 1, 1, 1]), ('orange', [0])], 1),
])
def test_invalid_configuration_messages_match_python(thresholds, min_area):
    """Reject the node's parameters with validate_config's message, first bad entry first."""
    expected = _message(cone_color.validate_config, dict(thresholds), min_area)
    assert _message(core.ClassifierConfig, thresholds, min_area) == expected


def test_defaults_match_python():
    config = core.ClassifierConfig()
    assert config.min_region_area == cone_color.DEFAULT_MIN_AREA
    assert [(color, tuple(bounds)) for color, bounds in config.thresholds] == list(
        cone_color.DEFAULT_THRESHOLDS.items())


@pytest.mark.parametrize('image', [np.zeros((4, 4, 3), dtype=np.float32),
                                   np.zeros((4, 4, 4), dtype=np.uint8),
                                   np.zeros((4, 4), dtype=np.uint8),
                                   np.zeros((4, 8, 3), dtype=np.uint8)[:, ::2]])
def test_annotate_buffer_validation(image):
    """Reject buffers the core cannot view as packed RGB rows."""
    with pytest.raises(ValueError, match='uint8 RGB image'):
        core.annotate_regions(image, [])


def test_annotate_leaves_its_input_unchanged():
    image = np.zeros((20, 20, 3), dtype=np.uint8)
    region = SimpleNamespace(color='blue', x=2, y=2, width=10, height=10, area=100)
    annotated = np.asarray(core.annotate_regions(image, [region]))
    assert not image.any()
    np.testing.assert_array_equal(annotated, cone_color.annotate_regions(image, [region]))
