"""
The core's logic through its binding: the cases a tool or a study relies on.

A node whose cases are easier to write in Python keeps them here, on the
binding. The core gtests hold the ones that need no Python.
"""

import lhr_cpp_example_core as core
import numpy as np


def count(xyz, config, sensor_to_vehicle=None):
    return core.count_in_range(np.ascontiguousarray(xyz, dtype=np.float32).ravel(),
                               config, sensor_to_vehicle)


CONFIG = core.RangeConfig()


def test_counts_only_points_inside_the_band():
    xyz = [[0.1, 0.0, 0.0], [3.0, 4.0, 0.0], [30.0, 0.0, 0.0]]
    assert count(xyz, CONFIG) == 1


def test_min_is_inclusive_and_max_is_exclusive():
    assert count([[0.5, 0.0, 0.0], [25.0, 0.0, 0.0]], CONFIG) == 1


def test_ignores_height():
    assert count([[2.0, 0.0, 40.0]], CONFIG) == 1


def test_counts_nothing_in_an_empty_cloud():
    assert count(np.zeros((0, 3), dtype=np.float32), CONFIG) == 0


def test_moves_points_into_the_vehicle_frame_first():
    sensor_to_vehicle = np.eye(4)
    sensor_to_vehicle[0, 3] = 1.0
    assert count([[0.0, 0.0, 0.0]], CONFIG) == 0
    assert count([[0.0, 0.0, 0.0]], CONFIG, sensor_to_vehicle) == 1


def test_uses_the_config():
    xyz = [[1.5, 0.0, 0.0], [5.0, 0.0, 0.0], [12.0, 0.0, 0.0]]
    config = core.RangeConfig()
    config.min_range, config.max_range = 2.0, 10.0
    assert count(xyz, config) == 1


def test_parameter_defaults():
    assert (CONFIG.min_range, CONFIG.max_range) == (0.5, 25.0)
