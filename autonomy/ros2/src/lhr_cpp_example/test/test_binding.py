"""
Drive the example core from Python, the way a port's parity tests will.

The reference below plays the part of the Python node a port replaces: the
C++ core has to give the same answer on the same points.
"""

import lhr_cpp_example_core as core
import numpy as np
import pytest


def _reference_count(points, min_range=0.5, max_range=25.0):
    xy = points[:, :2].astype(np.float64)
    r2 = (xy ** 2).sum(axis=1)
    return int(np.count_nonzero((r2 >= min_range ** 2) & (r2 < max_range ** 2)))


def _points(n=5000, seed=7):
    return np.random.default_rng(seed).uniform(-30.0, 30.0, size=(n, 3)).astype(np.float32)


def test_matches_the_python_reference():
    points = _points()
    assert core.count_in_range(points, core.RangeConfig()) == _reference_count(points)


def test_uses_the_config():
    points = _points()
    config = core.RangeConfig()
    config.min_range = 2.0
    config.max_range = 10.0
    assert core.count_in_range(points, config) == _reference_count(points, 2.0, 10.0)


def test_applies_the_sensor_transform():
    at_sensor = np.zeros((1, 3), dtype=np.float32)
    sensor_to_vehicle = np.eye(4)
    sensor_to_vehicle[0, 3] = 1.0
    assert core.count_in_range(at_sensor, core.RangeConfig()) == 0
    assert core.count_in_range(at_sensor, core.RangeConfig(), sensor_to_vehicle) == 1


def test_rejects_float64_points():
    with pytest.raises(ValueError):
        core.count_in_range(_points().astype(np.float64), core.RangeConfig())


def test_rejects_non_contiguous_points():
    with pytest.raises(ValueError):
        core.count_in_range(_points()[:, :2], core.RangeConfig())


def test_rejects_a_wrong_sized_transform():
    with pytest.raises(ValueError):
        core.count_in_range(_points(), core.RangeConfig(), np.eye(3))
