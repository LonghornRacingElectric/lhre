"""Check recording frames, gravity leveling and the scoring path end to end."""

import csv
import json
import math
import sys

from lhr_perception.evaluate_recordings import (
    evaluate, frame_slices, level_rotation, main, SETTINGS)
from lhr_vehicle import load_vehicle
import numpy as np
import pytest
import rclpy

SENSOR_HEIGHT_M = 0.58
RANGE_M, BEARING_DEG = 5.0, 10.0
FRAMES_WITH_POINTS = (0, 1, 2, 4, 5)   # frame 3 is an empty interval
ROW = {'sensor_height_m': str(SENSOR_HEIGHT_M), 'range_center_m': str(RANGE_M),
       'bearing_deg': str(BEARING_DEG)}
SETTING = {setting.name: setting for setting in SETTINGS}


def test_complete_frames_include_empty_intervals():
    assert frame_slices(np.array([0., .05, .31])) == [(0, 2), (2, 2), (2, 2)]


def test_out_of_order_timestamps_are_rejected():
    with pytest.raises(ValueError):
        frame_slices(np.array([.2, .1]))


def test_gravity_rotation_levels_a_tilted_stationary_capture():
    up = np.array([.1, .2, 1.])
    up /= np.linalg.norm(up)
    rotation = level_rotation(np.array([[0., 0., 0., *up]]))
    assert rotation @ up == pytest.approx([0., 0., 1.])
    assert rotation @ rotation.T == pytest.approx(np.eye(3))


def capture():
    """
    Return (xyz, times, imu) of a level stationary capture, in the sensor frame.

    Each frame with points holds ground, a cone at the reference range and
    bearing, and one compact clutter object elsewhere. All cone and clutter
    returns are 0.18 to 0.30 m up, above every setting's ground cutoff.
    """
    rng = np.random.default_rng(7)
    mount = np.array([*load_vehicle().lidar_position_m[:2], SENSOR_HEIGHT_M])
    bearing = math.radians(BEARING_DEG)
    cone = mount[:2] + RANGE_M * np.array([math.cos(bearing), math.sin(bearing)])
    clutter = mount[:2] + 3.0 * np.array([math.cos(-1.0), math.sin(-1.0)])
    points, times = [], []
    for frame in FRAMES_WITH_POINTS:
        radius = rng.uniform(2.0, 10.0, 300)
        azimuth = rng.uniform(-math.pi, math.pi, 300)
        ground = np.column_stack([mount[0] + radius * np.cos(azimuth),
                                  radius * np.sin(azimuth), np.zeros(300)])
        around = np.linspace(0.0, 2.0 * math.pi, 8, endpoint=False)
        objects = [np.column_stack([centre[0] + 0.08 * np.cos(around),
                                    centre[1] + 0.08 * np.sin(around),
                                    np.linspace(0.18, 0.30, 8)])
                   for centre in (cone, clutter)]
        frame_points = np.concatenate([ground, *objects])
        points.append(frame_points - mount)
        times.append(0.1 * frame + rng.uniform(0.0, 0.09, len(frame_points)))
    # Frames start at the first return: put it at 0 s. One return after the
    # last frame makes frame 5 complete.
    times[0][0] = 0.0
    points.append(np.array([[3.0, 0.0, -SENSOR_HEIGHT_M]]))
    times.append(np.array([0.6]))
    times = np.concatenate(times)
    order = np.argsort(times, kind='stable')
    imu = np.tile([0.0, 0.0, 0.0, 0.0, 0.0, 9.81], (20, 1))
    return np.concatenate(points)[order].astype(np.float32), times[order], imu


@pytest.fixture
def ros():
    rclpy.init()
    yield
    rclpy.shutdown()


@pytest.mark.parametrize('ground_model', [None, 'band', 'plane'])
def test_scores_reference_matches_on_a_synthetic_capture(ros, ground_model):
    xyz, times, imu = capture()
    options = {} if ground_model is None else {'ground_model': ground_model}
    single = evaluate(xyz, times, imu, ROW, SETTING['legacy_evidence'], **options)
    stacked = evaluate(xyz, times, imu, ROW, SETTING['stack_3'], **options)

    assert single['frames'] == stacked['frames'] == 6
    # One scan at a time, the empty frame is a miss. The 0.5 s stack still
    # holds the earlier frames, so it is not.
    assert single['reference_detected_pct'] == pytest.approx(500 / 6)
    assert stacked['reference_detected_pct'] == pytest.approx(100.0)
    for result in (single, stacked):
        assert result['median_reference_error_m'] < 0.01
    assert single['unmatched_candidates_per_frame'] == pytest.approx(5 / 6)
    assert stacked['unmatched_candidates_per_frame'] == pytest.approx(1.0)
    assert single['ground_model'] in ('band', 'plane')
    if ground_model is not None:
        assert single['ground_model'] == stacked['ground_model'] == ground_model


@pytest.mark.parametrize('ground_model', [None, 'plane'])
def test_command_line_writes_a_report(tmp_path, monkeypatch, ground_model):
    xyz, times, imu = capture()
    # Out of order on disk: the tool must sort points with their timestamps.
    shuffle = np.random.default_rng(3).permutation(len(times))
    raw = tmp_path / 'raw'
    raw.mkdir()
    np.savez(raw / 'small_test.npz', xyz=xyz[shuffle], t=times[shuffle], imu=imu)
    fields = ['run', 'tilt_setting', 'range_center_m', 'bearing_deg', 'raw_npz',
              'sensor_height_m', 'lighting']
    results = tmp_path / 'results.csv'
    with results.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerow({'run': 'small_test', 'tilt_setting': 'level',
                         'raw_npz': 'raw/small_test.npz', 'lighting': 'synthetic', **ROW})
        writer.writerow({'run': 'small_absent', 'tilt_setting': 'level',
                         'raw_npz': 'raw/small_absent.npz', 'lighting': 'synthetic', **ROW})
        writer.writerow({'run': 'large_test', 'tilt_setting': 'level',
                         'raw_npz': 'raw/small_test.npz', 'lighting': 'synthetic', **ROW})
    output = tmp_path / 'out' / 'report.json'
    argv = ['evaluate_recordings', '--raw-dir', str(raw), '--results', str(results),
            '--output', str(output), '--setting', 'legacy_evidence', '--domain-id', '91']
    if ground_model is not None:
        argv += ['--ground-model', ground_model]
    monkeypatch.setattr(sys, 'argv', argv)
    main()
    report = json.loads(output.read_text())
    runs = {run['run']: run for run in report['runs']}
    assert set(runs) == {'small_test', 'small_absent'}
    assert runs['small_absent']['missing'].endswith('small_absent.npz')
    (result,) = runs['small_test']['evaluations']
    assert result['settings']['name'] == 'legacy_evidence'
    assert result['frames'] == 6
    assert result['reference_detected_pct'] == pytest.approx(500 / 6)
    assert result['unmatched_candidates_per_frame'] == pytest.approx(5 / 6)
    if ground_model is not None:
        assert result['ground_model'] == ground_model
