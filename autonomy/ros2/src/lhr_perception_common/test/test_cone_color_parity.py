"""Compare the C++ color segmentation and transforms with the Python helpers directly."""

from types import SimpleNamespace as NS

import cv2
from lhr_perception import cone_color
from lhr_perception.transforms import rigid_transform_matrix
import lhr_perception_common_core as cpp
import numpy as np
import pytest

CONE_COLORS = np.array([[0, 0, 255], [255, 255, 0], [255, 100, 0], [30, 60, 200],
                        [230, 200, 20], [240, 120, 10], [255, 255, 255], [0, 0, 0]],
                       dtype=np.uint8)


def _regions(regions):
    return [(r.color, r.x, r.y, r.width, r.height, r.area) for r in regions]


def _assert_same(image, thresholds=None, min_area=cone_color.DEFAULT_MIN_AREA):
    expected = _regions(cone_color.classify_regions(image, thresholds, min_area))
    assert _regions(cpp.classify_regions(image, thresholds, min_area)) == expected
    return expected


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


def test_seeded_random_images_match_python():
    """Keep every region, its bounds, area and order on seeded images."""
    rng = np.random.default_rng(373)
    found = 0
    for _ in range(300):
        image = _blobs(rng, *rng.integers(1, 64, 2), rng.integers(0, 12))
        found += len(_assert_same(image, min_area=int(rng.integers(1, 40))))
    assert found > 300


def test_seeded_random_thresholds_match_python():
    """Keep every region on seeded images with seeded HSV bounds."""
    rng = np.random.default_rng(378)
    found = 0
    for _ in range(300):
        image = _blobs(rng, *rng.integers(1, 64, 2), rng.integers(0, 12))
        found += len(_assert_same(image, _random_thresholds(rng), int(rng.integers(1, 40))))
    assert found > 300


def test_camera_sized_frames_match_python():
    """Keep label order on frames large enough for OpenCV's parallel labelling."""
    rng = np.random.default_rng(374)
    for _ in range(5):
        image = _blobs(rng, 480, 640, 400)
        assert len(_assert_same(image)) > 50
        assert _assert_same(image, {'blue': (0, 0, 0, 179, 255, 128)}, 1)


def test_edge_images_match_python():
    """Agree on single pixels, empty masks and the inclusive area cutoff."""
    for pixel in CONE_COLORS:
        _assert_same(np.array([[pixel]], dtype=np.uint8), min_area=1)
    assert _assert_same(np.zeros((9, 11, 3), dtype=np.uint8), min_area=1) == []
    image = np.zeros((10, 10, 3), dtype=np.uint8)
    image[2:7, 2:7] = [0, 0, 255]
    image[8, 0:9] = [255, 100, 0]
    assert _assert_same(image, min_area=25) == [('blue', 2, 2, 5, 5, 25)]
    assert _assert_same(image, min_area=26) == []
    assert _assert_same(image, min_area=9) == [('blue', 2, 2, 5, 5, 25),
                                               ('orange', 0, 8, 9, 1, 9)]
    assert _assert_same(image, min_area=10) == [('blue', 2, 2, 5, 5, 25)]


def test_saturation_rounding_follows_the_opencv_build():
    """Match Python on the same OpenCV, and only the known rounding across versions."""
    # Ubuntu's OpenCV 4.6 gives S = 195 for this pixel, in C++ and in apt's cv2. JetPack's
    # 4.8, which the C++ nodes link on the Orin, and pip's 4.14 give S = 194.
    saturation = {'6': 195, '8': 194, '14': 194}
    image = np.array([[[28, 28, 118]]], dtype=np.uint8)
    thresholds = {'blue': (100, 195, 50, 130, 255, 255)}
    if cv2.__version__ == cpp.OPENCV_VERSION:
        _assert_same(image, thresholds, 1)
        return
    for version, module in ((cv2.__version__, cone_color), (cpp.OPENCV_VERSION, cpp)):
        found = _regions(module.classify_regions(image, thresholds, 1))
        inside = saturation[version.split('.')[1]] >= 195
        assert found == ([('blue', 0, 0, 1, 1, 1)] if inside else [])


@pytest.mark.parametrize('encoding', ['rgb8', 'bgr8', 'rgba8', 'bgra8'])
@pytest.mark.parametrize('padding', [0, 1, 7])
def test_decode_matches_python(encoding, padding):
    """Decode padded rows of every encoding to the same RGB bytes."""
    rng = np.random.default_rng(375 + padding)
    channels = len(encoding) - 1
    for height, width in ((1, 1), (3, 5), (17, 23)):
        step = width * channels + padding
        data = rng.integers(0, 256, height * step, dtype=np.uint8).tobytes()
        expected = cone_color.decode_image(data, width, height, step, encoding)
        decoded = cpp.decode_image(data, width, height, step, encoding)
        np.testing.assert_array_equal(np.asarray(decoded), expected)
        _assert_same(np.asarray(decoded).copy(), min_area=1)


def _message(function, *args):
    with pytest.raises(ValueError) as error:
        function(*args)
    return str(error.value)


@pytest.mark.parametrize('args', [
    (b'\x00', 1, 1, 1, 'mono8'), (b'', 1, 1, 3, 'bgra8'), (bytes(3), 2, 1, 3, 'rgb8'),
    (bytes(3), 1, 2, 3, 'rgb8'), (b'', 0, 1, 0, 'rgb8'), (b'', 1, 0, 3, 'rgb8'),
    (bytes(3), 1, 1, -3, 'rgb8'), (bytes(4), 1, 1, 3, 'rgb8'), (bytes(7), 1, 2, 4, 'rgba8'),
])
def test_decode_errors_match_python(args):
    """Reject the same malformed frames with the same messages."""
    assert _message(cpp.decode_image, *args) == _message(cone_color.decode_image, *args)


@pytest.mark.parametrize('thresholds,min_area', [
    ({}, 0), ({}, True), ({}, 2.), ({}, '3'), ({}, None),
    ({'red': (0, 0, 0, 1, 1, 1)}, 1), ({1: (0, 0, 0, 1, 1, 1)}, 1),
    ({'red': (0., 0, 0, 1, 1, 1)}, 1), ({'blue': (0, 0, 0, 1, 1)}, 1),
    ({'blue': None}, 1), ({'blue': 'invalid'}, 1), ({'blue': np.zeros(6, dtype=int)}, 1),
    ({'blue': (0, 0, 0, 1, 1, 1.)}, 1), ({'blue': (0, 0, 0, 180, 255, 255)}, 1),
    ({'blue': (-1, 0, 0, 1, 1, 1)}, 1), ({'blue': (0, 0, 0, 1, 256, 1)}, 1),
    ({'blue': (2, 0, 0, 1, 1, 1)}, 1),
    ({'blue': (0, 0, 0, 1, 1, 1), 'yellow': (5, 0, 0, 1, 1, 1), 'orange': None}, 1),
    ({'blue': (0, 0, 0, 1, 1, 1), 'orange': None, 'yellow': (5, 0, 0, 1, 1, 1)}, 1),
])
def test_invalid_configuration_messages_match_python(thresholds, min_area):
    """Reject bad settings with Python's message, first bad entry first."""
    expected = _message(cone_color.validate_config, thresholds, min_area)
    assert _message(cpp.validate_config, thresholds, min_area) == expected
    image = np.zeros((2, 2, 3), dtype=np.uint8)
    assert _message(cpp.classify_regions, image, thresholds, min_area) == expected


@pytest.mark.parametrize('thresholds', [
    {'blue': [np.int64(0), np.uint8(0), 0, 179, 255, True]}, {},
    {'orange': (0, 0, 0, 179, 255, 255), 'blue': (0, 0, 0, 0, 0, 0)},
])
def test_valid_configuration_types_match_python(thresholds):
    """Accept the integer types Python accepts, in the order given."""
    cone_color.validate_config(thresholds, 1)
    cpp.validate_config(thresholds, 1)
    _assert_same(np.random.default_rng(376).integers(0, 256, (20, 20, 3), dtype=np.uint8),
                 thresholds, 1)


@pytest.mark.parametrize('image', [np.zeros((4, 4, 3), dtype=np.float32),
                                   np.zeros((4, 4, 4), dtype=np.uint8),
                                   np.zeros((4, 4), dtype=np.uint8),
                                   np.zeros((4, 8, 3), dtype=np.uint8)[:, ::2]])
def test_image_buffer_validation(image):
    """Reject buffers the core cannot view as packed RGB rows."""
    with pytest.raises(ValueError, match='uint8 RGB image'):
        cpp.classify_regions(image)


def _transform(quaternion, translation):
    return NS(rotation=NS(**dict(zip('xyzw', quaternion, strict=True))),
              translation=NS(**dict(zip('xyz', translation, strict=True))))


def test_random_transforms_match_python():
    """Agree within the stated tolerance on rotation and exactly on translation."""
    rng = np.random.default_rng(377)
    for _ in range(2000):
        transform = _transform(rng.normal(size=4) * 10. ** rng.uniform(-3., 3.),
                               rng.uniform(-5., 5., 3))
        expected = rigid_transform_matrix(transform)
        matrix = np.asarray(cpp.rigid_transform_matrix(transform))
        np.testing.assert_allclose(matrix[:3, :3], expected[:3, :3], rtol=0., atol=4.e-15)
        np.testing.assert_array_equal(matrix[:, 3], expected[:, 3])
        np.testing.assert_array_equal(matrix[3], expected[3])


@pytest.mark.parametrize('quaternion,translation', [
    ((0., 0., 0., 0.), (0., 0., 0.)), ((np.nan, 0., 0., 1.), (0., 0., 0.)),
    ((0., np.inf, 0., 1.), (0., 0., 0.)), ((0., 0., 1.e200, 1.), (0., 0., 0.)),
    ((1.e-200, 0., 0., 0.), (0., 0., 0.)), ((0., 0., 0., 1.), (np.nan, 0., 0.)),
    ((0., 0., 0., 1.), (0., -np.inf, 0.)),
])
def test_transform_errors_match_python(quaternion, translation):
    """Reject the same transforms with the same messages."""
    transform = _transform(quaternion, translation)
    assert _message(cpp.rigid_transform_matrix, transform) == _message(
        rigid_transform_matrix, transform)
