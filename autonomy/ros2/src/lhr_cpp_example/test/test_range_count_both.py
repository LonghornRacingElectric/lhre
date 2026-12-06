"""
The node's Python tests, run against the Python core and the C++ core.

This is the pattern for a port's step 6: the cases the Python node already
had, parametrized over both implementations, so the C++ core passes the same
tests through its binding.
"""

from lhr_cpp_example import range_count
import lhr_cpp_example_core as core
import numpy as np
import pytest


def _cpp_count(xyz, config, sensor_to_vehicle=None):
    cpp_config = core.RangeConfig()
    cpp_config.min_range = config.min_range
    cpp_config.max_range = config.max_range
    return core.count_in_range(np.ascontiguousarray(xyz, dtype=np.float32).ravel(),
                               cpp_config, sensor_to_vehicle)


IMPLEMENTATIONS = {'python': range_count.count_in_range, 'cpp': _cpp_count}


@pytest.fixture(params=sorted(IMPLEMENTATIONS))
def count(request):
    return IMPLEMENTATIONS[request.param]


CONFIG = range_count.RangeConfig()


def test_counts_only_points_inside_the_band(count):
    xyz = [[0.1, 0.0, 0.0], [3.0, 4.0, 0.0], [30.0, 0.0, 0.0]]
    assert count(xyz, CONFIG) == 1


def test_min_is_inclusive_and_max_is_exclusive(count):
    assert count([[0.5, 0.0, 0.0], [25.0, 0.0, 0.0]], CONFIG) == 1


def test_ignores_height(count):
    assert count([[2.0, 0.0, 40.0]], CONFIG) == 1


def test_python_ignores_a_trailing_partial_point():
    # Python only: the binding refuses a flat array that isn't whole points,
    # and the C++ core's handling of one is in its gtest.
    xyz = np.array([2.0, 0.0, 0.0, 2.0, 0.0], dtype=np.float32)
    assert range_count.count_in_range(xyz, CONFIG) == 1


def test_counts_nothing_in_an_empty_cloud(count):
    assert count(np.zeros((0, 3), dtype=np.float32), CONFIG) == 0


def test_moves_points_into_the_vehicle_frame_first(count):
    sensor_to_vehicle = np.eye(4)
    sensor_to_vehicle[0, 3] = 1.0
    assert count([[0.0, 0.0, 0.0]], CONFIG) == 0
    assert count([[0.0, 0.0, 0.0]], CONFIG, sensor_to_vehicle) == 1


def test_uses_the_config(count):
    xyz = [[1.5, 0.0, 0.0], [5.0, 0.0, 0.0], [12.0, 0.0, 0.0]]
    assert count(xyz, range_count.RangeConfig(min_range=2.0, max_range=10.0)) == 1


def test_python_and_cpp_share_parameter_defaults():
    cpp = core.RangeConfig()
    assert (cpp.min_range, cpp.max_range) == (CONFIG.min_range, CONFIG.max_range)
