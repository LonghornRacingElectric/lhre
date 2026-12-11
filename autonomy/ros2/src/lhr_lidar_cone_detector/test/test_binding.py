"""The detector binding checks buffer layouts and exposes the complete core."""

import lhr_lidar_cone_detector_core as core
import numpy as np
import pytest


def test_process_updates_map_with_transforms_and_preserves_scan_state():
    config = core.DetectorConfig()
    config.min_cluster_points = 1
    config.classify_sides = False
    detector = core.DetectorCore(config)
    sensor, vehicle = np.eye(4), np.eye(4)
    sensor[0, 3], vehicle[1, 3] = 1., 3.
    points = np.array([[4., 2., .25]], dtype=np.float32)
    assert detector.process(points, 10**9, sensor, vehicle) == 1
    assert detector.cone_map == [[5., 5., 1.]]
    assert detector.cone_sides == [0]
    assert detector.last_scan_ns == 10**9
    assert detector.history_size() == 1
    with pytest.raises(AttributeError):
        detector.last_scan_ns = 4


@pytest.mark.parametrize('points', [
    np.zeros((3, 3), dtype=np.float64),
    np.zeros((3, 2), dtype=np.float32),
    np.zeros(7, dtype=np.float32),
    np.zeros((6, 3), dtype=np.float32)[::2],
    np.zeros((3, 4), dtype=np.float32)[:, :3],
    np.asfortranarray(np.zeros((3, 3), dtype=np.float32)),
])
def test_process_refuses_invalid_buffers(points):
    with pytest.raises(ValueError):
        core.DetectorCore(core.DetectorConfig()).process(points, 1)


@pytest.mark.parametrize('matrix', [
    np.eye(3), np.eye(4, dtype=np.float32), np.eye(4).T,
    np.eye(4).reshape(2, 8), np.full((4, 4), np.nan),
])
def test_process_refuses_invalid_transforms(matrix):
    with pytest.raises(ValueError):
        core.DetectorCore(core.DetectorConfig()).process(
            np.zeros((0, 3), dtype=np.float32), 1, matrix)


def test_stack_cluster_and_cone_checks_keep_array_values():
    detector = core.DetectorCore(core.DetectorConfig())
    points = np.array([[4., 2., .25], [4.1, 2., .25], [4.2, 2., .25]])
    assert detector.stack_scan(10**9, points) == points.tolist()
    assert detector.cluster(points) == [points.tolist()]
    assert detector.is_cone(np.ascontiguousarray(points[:, :2]))
    assert detector.process(np.empty(0, dtype=np.float32), 2 * 10**9) == 0


@pytest.mark.parametrize('method', ['stack_scan', 'cluster', 'is_cone'])
def test_double_point_methods_refuse_strided_or_wrong_dtype_buffers(method):
    detector = core.DetectorCore(core.DetectorConfig())
    for points in (np.zeros((4, 3))[::2], np.zeros((4, 3), dtype=np.float32)):
        with pytest.raises(ValueError):
            arguments = (1, points) if method == 'stack_scan' else (points,)
            getattr(detector, method)(*arguments)
