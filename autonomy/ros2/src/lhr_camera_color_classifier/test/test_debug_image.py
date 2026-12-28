"""Check the debug image: its boxes and labels, its error messages and its recorded frames."""

from pathlib import Path
from types import SimpleNamespace

import lhr_camera_color_classifier_core as core
from lhr_cpp import parity
import lhr_perception_common_core as cone_color
import numpy as np
import pytest

# What the Python core gave on these frames before its removal (#382).
GOLDEN = Path(__file__).with_name('parity_golden.json')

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


def _encode(rgb, encoding, padding):
    pixels = rgb[:, :, ::-1] if encoding.startswith('b') else rgb
    if encoding.endswith('a8'):
        pixels = np.concatenate([pixels, np.full(rgb.shape[:2] + (1,), 255, np.uint8)], axis=2)
    rows = pixels.reshape(rgb.shape[0], -1)
    pad = np.full((rgb.shape[0], padding), 99, np.uint8)
    return np.concatenate([rows, pad], axis=1).tobytes(), rows.shape[1] + padding


def test_classified_regions_are_drawn_on_a_copy():
    """Draw the found regions, keep the image size and leave the source frame unchanged."""
    image = np.full((80, 120, 3), 120, dtype=np.uint8)
    image[10:30, 10:25] = [0, 0, 255]
    image[10:30, 40:55] = [255, 255, 0]
    image[10:30, 70:85] = [255, 100, 0]
    image[50:52, 10:12] = [0, 0, 255]
    image[50:70, 40:55] = [255, 255, 255]
    annotated = np.asarray(core.annotate_regions(image, cone_color.classify_regions(image)))
    assert annotated.shape == image.shape
    assert not np.array_equal(annotated, image)
    assert np.array_equal(image[10, 10], [0, 0, 255])


@pytest.mark.parametrize('encoding', ['rgb8', 'bgr8', 'rgba8', 'bgra8'])
@pytest.mark.parametrize('padding', [0, 1, 7])
def test_seeded_frames_give_the_recorded_bytes(encoding, padding):
    """Draw the recorded boxes and anti-aliased labels, at every edge and size."""
    rng = np.random.default_rng(374 + padding)
    outputs = []
    for _ in range(20):
        rgb = _blobs(rng, *rng.integers(1, 120, 2), rng.integers(0, 15))
        min_area = int(rng.integers(1, 40))
        data, step = _encode(rgb, encoding, padding)
        config = core.ClassifierConfig(list(cone_color.DEFAULT_THRESHOLDS.items()), min_area)
        actual = core.debug_image(data, rgb.shape[1], rgb.shape[0], step, encoding, config)
        outputs.append({'rgb': np.asarray(actual)})
    assert not parity.check_golden(GOLDEN, f'frames_{encoding}_{padding}', outputs)


def test_camera_sized_frame_gives_the_recorded_bytes():
    """Keep every byte of a large frame with many regions and labels."""
    rng = np.random.default_rng(375)
    rgb = _blobs(rng, 360, 640, 300)
    data, step = _encode(rgb, 'bgra8', 0)
    actual = np.asarray(core.debug_image(data, 640, 360, step, 'bgra8', core.ClassifierConfig()))
    assert not np.array_equal(actual, rgb)
    assert not parity.check_golden(GOLDEN, 'camera_sized_frame', [{'rgb': actual}])


def _message(function, *args):
    with pytest.raises(ValueError) as error:
        function(*args)
    return str(error.value)


SIZES = 'Invalid image dimensions or row stride'
LENGTH = 'Image data length does not match height * step'


@pytest.mark.parametrize('args, expected', [
    ((b'\x00', 1, 1, 1, 'mono8'), 'Unsupported image encoding: mono8'),
    ((b'', 1, 1, 3, 'bgra8'), SIZES),
    ((bytes(3), 2, 1, 3, 'rgb8'), SIZES),
    ((bytes(3), 1, 2, 3, 'rgb8'), LENGTH),
    ((b'', 0, 1, 0, 'rgb8'), SIZES),
    ((b'', 1, 0, 3, 'rgb8'), SIZES),
    ((bytes(3), 1, 1, -3, 'rgb8'), SIZES),
    ((bytes(4), 1, 1, 3, 'rgb8'), LENGTH),
    ((bytes(7), 1, 2, 4, 'rgba8'), LENGTH),
])
def test_malformed_frames_fail_with_their_messages(args, expected):
    """Refuse the frame with the warning that the node logs."""
    assert _message(core.debug_image, *args, core.ClassifierConfig()) == expected


@pytest.mark.parametrize('thresholds, min_area, expected', [
    ([], 0, 'min_region_area must be a positive integer'),
    ([('red', [0, 0, 0, 1, 1, 1])], 1, 'red: expected six HSV bounds'),
    ([('blue', [0, 0, 0, 1, 1])], 1, 'blue: expected six HSV bounds'),
    ([('blue', [0, 0, 0, 180, 255, 255])], 1, 'blue: invalid HSV range'),
    ([('blue', [2, 0, 0, 1, 1, 1])], 1, 'blue: invalid HSV range'),
    ([('blue', [0, 0, 0, 1, 1, 1]), ('yellow', [5, 0, 0, 1, 1, 1]), ('orange', [0])], 1,
     'yellow: invalid HSV range'),
])
def test_invalid_configuration_messages(thresholds, min_area, expected):
    """Reject bad parameters with a clear message, first bad entry first."""
    assert _message(core.ClassifierConfig, thresholds, min_area) == expected


def test_defaults():
    config = core.ClassifierConfig()
    assert config.min_region_area == 25
    assert [(color, tuple(bounds)) for color, bounds in config.thresholds] == [
        ('blue', (100, 100, 50, 130, 255, 255)),
        ('yellow', (20, 100, 50, 35, 255, 255)),
        ('orange', (5, 100, 50, 19, 255, 255)),
    ]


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
    assert not parity.check_golden(GOLDEN, 'one_region', [{'rgb': annotated}])
