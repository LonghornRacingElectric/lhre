"""Compare the color segmentation with its recorded outputs and its error messages."""

from pathlib import Path

from lhr_cpp import parity
import lhr_perception_common_core as cone_color
import numpy as np
import pytest

# What the Python core gave on these images before its removal (#382).
GOLDEN = Path(__file__).with_name('parity_golden.json')

CONE_COLORS = np.array([[0, 0, 255], [255, 255, 0], [255, 100, 0], [30, 60, 200],
                        [230, 200, 20], [240, 120, 10], [255, 255, 255], [0, 0, 0]],
                       dtype=np.uint8)


def _regions(image, thresholds=None, min_area=cone_color.DEFAULT_MIN_AREA):
    return [(r.color, r.x, r.y, r.width, r.height, r.area)
            for r in cone_color.classify_regions(image, thresholds, min_area)]


def _output(regions):
    fields = ('color', 'x', 'y', 'width', 'height', 'area')
    return {'regions': [dict(zip(fields, region)) for region in regions]}


def _random_thresholds(rng):
    result = {}
    for color in rng.permutation(list(cone_color.DEFAULT_THRESHOLDS))[:rng.integers(1, 4)]:
        bounds = [sorted(rng.integers(0, maximum + 1, 2)) for maximum in (179, 255, 255)]
        result[str(color)] = tuple(int(b[0]) for b in bounds) + tuple(int(b[1]) for b in bounds)
    return result


def _blobs(rng, height, width, count):
    image = rng.integers(0, 256, (height, width, 3), dtype=np.uint8)
    for _ in range(count):
        y, x = rng.integers(0, height), rng.integers(0, width)
        h, w = rng.integers(1, 15, 2)
        image[y:y + h, x:x + w] = CONE_COLORS[rng.integers(len(CONE_COLORS))]
    return image


def test_seeded_random_images_give_the_recorded_regions():
    """Keep every region, its bounds, area and order on seeded images."""
    rng = np.random.default_rng(373)
    found = 0
    for block in range(10):
        outputs = []
        for _ in range(30):
            image = _blobs(rng, *rng.integers(1, 64, 2), rng.integers(0, 12))
            regions = _regions(image, min_area=int(rng.integers(1, 40)))
            found += len(regions)
            outputs.append(_output(regions))
        assert not parity.check_golden(GOLDEN, f'random_images_{block}', outputs)
    assert found > 300


def test_seeded_random_thresholds_give_the_recorded_regions():
    """Keep every region on seeded images with seeded HSV bounds."""
    rng = np.random.default_rng(378)
    found = 0
    for block in range(10):
        outputs = []
        for _ in range(30):
            image = _blobs(rng, *rng.integers(1, 64, 2), rng.integers(0, 12))
            regions = _regions(image, _random_thresholds(rng), int(rng.integers(1, 40)))
            found += len(regions)
            outputs.append(_output(regions))
        assert not parity.check_golden(GOLDEN, f'random_thresholds_{block}', outputs)
    assert found > 300


def test_camera_sized_frames_give_the_recorded_regions():
    """Keep label order on frames large enough for OpenCV's parallel labelling."""
    rng = np.random.default_rng(374)
    outputs = []
    for _ in range(5):
        image = _blobs(rng, 480, 640, 400)
        regions = _regions(image)
        assert len(regions) > 50
        outputs.append(_output(regions))
        regions = _regions(image, {'blue': (0, 0, 0, 179, 255, 128)}, 1)
        assert regions
        outputs.append(_output(regions))
    assert not parity.check_golden(GOLDEN, 'camera_sized_frames', outputs)


def test_edge_images():
    """Classify single pixels, empty masks and the inclusive area cutoff."""
    colors = ['blue', 'yellow', 'orange', 'blue', 'yellow', 'orange', None, None]
    for pixel, color in zip(CONE_COLORS, colors, strict=True):
        assert _regions(np.array([[pixel]], dtype=np.uint8), min_area=1) == (
            [(color, 0, 0, 1, 1, 1)] if color else [])
    assert _regions(np.zeros((9, 11, 3), dtype=np.uint8), min_area=1) == []
    image = np.zeros((10, 10, 3), dtype=np.uint8)
    image[2:7, 2:7] = [0, 0, 255]
    image[8, 0:9] = [255, 100, 0]
    assert _regions(image, min_area=25) == [('blue', 2, 2, 5, 5, 25)]
    assert _regions(image, min_area=26) == []
    assert _regions(image, min_area=9) == [('blue', 2, 2, 5, 5, 25), ('orange', 0, 8, 9, 1, 9)]
    assert _regions(image, min_area=10) == [('blue', 2, 2, 5, 5, 25)]


def test_saturation_rounding_follows_the_opencv_build():
    """Give only the rounding that is known for the linked OpenCV build."""
    # Ubuntu's OpenCV 4.6 gives S = 195 for this pixel. JetPack's 4.8, which the
    # nodes link on the Orin, and pip's 4.14 give S = 194.
    saturation = {'6': 195, '8': 194, '14': 194}
    image = np.array([[[28, 28, 118]]], dtype=np.uint8)
    thresholds = {'blue': (100, 195, 50, 130, 255, 255)}
    inside = saturation[cone_color.OPENCV_VERSION.split('.')[1]] >= 195
    assert _regions(image, thresholds, 1) == ([('blue', 0, 0, 1, 1, 1)] if inside else [])


@pytest.mark.parametrize('encoding', ['rgb8', 'bgr8', 'rgba8', 'bgra8'])
@pytest.mark.parametrize('padding', [0, 1, 7])
def test_decode_gives_the_recorded_pixels(encoding, padding):
    """Decode padded rows of every encoding to the recorded RGB bytes."""
    rng = np.random.default_rng(375 + padding)
    channels = len(encoding) - 1
    outputs = []
    for height, width in ((1, 1), (3, 5), (17, 23)):
        step = width * channels + padding
        data = rng.integers(0, 256, height * step, dtype=np.uint8).tobytes()
        rgb = np.asarray(cone_color.decode_image(data, width, height, step, encoding)).copy()
        outputs.append({'rgb': rgb, **_output(_regions(rgb, min_area=1))})
    assert not parity.check_golden(GOLDEN, f'decode_{encoding}_{padding}', outputs)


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
def test_decode_error_messages(args, expected):
    """Reject malformed frames with a message that names the problem."""
    assert _message(cone_color.decode_image, *args) == expected


AREA = 'min_region_area must be a positive integer'
SIX = 'expected six HSV bounds'
INTEGERS = 'HSV bounds must be integers'
RANGE = 'invalid HSV range'


@pytest.mark.parametrize('thresholds, min_area, expected', [
    ({}, 0, AREA), ({}, True, AREA), ({}, 2., AREA), ({}, '3', AREA), ({}, None, AREA),
    ({'red': (0, 0, 0, 1, 1, 1)}, 1, f'red: {SIX}'),
    ({1: (0, 0, 0, 1, 1, 1)}, 1, f'1: {SIX}'),
    ({'red': (0., 0, 0, 1, 1, 1)}, 1, f'red: {SIX}'),
    ({'blue': (0, 0, 0, 1, 1)}, 1, f'blue: {SIX}'),
    ({'blue': None}, 1, f'blue: {SIX}'),
    ({'blue': 'invalid'}, 1, f'blue: {SIX}'),
    ({'blue': np.zeros(6, dtype=int)}, 1, f'blue: {SIX}'),
    ({'blue': (0, 0, 0, 1, 1, 1.)}, 1, f'blue: {INTEGERS}'),
    ({'blue': (0, 0, 0, 180, 255, 255)}, 1, f'blue: {RANGE}'),
    ({'blue': (-1, 0, 0, 1, 1, 1)}, 1, f'blue: {RANGE}'),
    ({'blue': (0, 0, 0, 1, 256, 1)}, 1, f'blue: {RANGE}'),
    ({'blue': (2, 0, 0, 1, 1, 1)}, 1, f'blue: {RANGE}'),
    ({'blue': (0, 0, 0, 1, 1, 1), 'yellow': (5, 0, 0, 1, 1, 1), 'orange': None}, 1,
     f'yellow: {RANGE}'),
    ({'blue': (0, 0, 0, 1, 1, 1), 'orange': None, 'yellow': (5, 0, 0, 1, 1, 1)}, 1,
     f'orange: {SIX}'),
])
def test_invalid_configuration_messages(thresholds, min_area, expected):
    """Reject bad settings with a message about the first bad entry."""
    assert _message(cone_color.validate_config, thresholds, min_area) == expected
    image = np.zeros((2, 2, 3), dtype=np.uint8)
    assert _message(cone_color.classify_regions, image, thresholds, min_area) == expected


@pytest.mark.parametrize('name, thresholds', [
    ('mixed_integers', {'blue': [np.int64(0), np.uint8(0), 0, 179, 255, True]}),
    ('empty', {}),
    ('reordered', {'orange': (0, 0, 0, 179, 255, 255), 'blue': (0, 0, 0, 0, 0, 0)}),
])
def test_valid_configuration_types_give_the_recorded_regions(name, thresholds):
    """Accept every integer type, in the order given."""
    cone_color.validate_config(thresholds, 1)
    image = np.random.default_rng(376).integers(0, 256, (20, 20, 3), dtype=np.uint8)
    outputs = [_output(_regions(image, thresholds, 1))]
    assert not parity.check_golden(GOLDEN, f'thresholds_{name}', outputs)


@pytest.mark.parametrize('image', [np.zeros((4, 4, 3), dtype=np.float32),
                                   np.zeros((4, 4, 4), dtype=np.uint8),
                                   np.zeros((4, 4), dtype=np.uint8),
                                   np.zeros((4, 8, 3), dtype=np.uint8)[:, ::2]])
def test_image_buffer_validation(image):
    """Reject buffers the core cannot view as packed RGB rows."""
    with pytest.raises(ValueError, match='uint8 RGB image'):
        cone_color.classify_regions(image)
