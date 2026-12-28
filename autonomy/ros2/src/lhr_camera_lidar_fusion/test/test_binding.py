"""The fusion binding: its defaults, its type and buffer checks, and its conversions."""

import array
import math
import random
from types import SimpleNamespace

from lhr_camera_lidar_fusion.defaults import FUSION_DEFAULTS
import lhr_camera_lidar_fusion_core as core
import numpy as np
import pytest


def calibration():
    return SimpleNamespace(
        width=100, height=80, p=[100., 0., 50., 0., 0., 100., 40., 0., 0., 0., 1., 0.],
        r=[1., 0., 0., 0., 1., 0., 0., 0., 1.], d=[0.] * 5, binning_x=0, binning_y=0,
        roi=SimpleNamespace(x_offset=0, y_offset=0, width=0, height=0, do_rectify=False))


def test_defaults_are_the_nodes_and_match_the_config():
    defaults = {
        'process_hz': 10.0, 'map_max_age_sec': 0.5, 'camera_max_age_sec': 0.5,
        'sample_height_m': 0.1625, 'max_color_range_m': 20.0, 'pixel_margin': 6.0,
        'vote_window': 5, 'min_color_votes': 3, 'min_color_fraction': 0.7,
        'id_reset_distance_m': 0.5}
    # The types too: gazebo_demo.launch.py gives each parameter the type of its default.
    assert list(FUSION_DEFAULTS.items()) == list(defaults.items())
    assert [type(value) for value in FUSION_DEFAULTS.values()] == [
        type(value) for value in defaults.values()]
    config = core.FusionConfig()
    for name, value in FUSION_DEFAULTS.items():
        assert getattr(config, name) == value
    assert config.min_region_area == 25
    assert [color for color, _ in config.thresholds] == ['blue', 'yellow', 'orange']


def test_dist_matches_math_dist_at_every_scale():
    rng = random.Random(373)
    for _ in range(20000):
        scale = 10 ** rng.uniform(-310, 300)
        p = [rng.uniform(-1., 1.) * scale for _ in range(3)]
        q = [rng.uniform(-1., 1.) * scale * rng.choice((0., 1e-3, 1.)) for _ in range(3)]
        assert core.dist(p, q) == math.dist(p, q)


@pytest.mark.parametrize('name, value', [
    ('vote_window', True), ('vote_window', 5.), ('process_hz', '10'), ('process_hz', None),
    ('pixel_margin', np.float64(1.)),
])
def test_validate_settings_checks_python_types(name, value):
    with pytest.raises(ValueError, match=f'^{name}: invalid fusion setting$'):
        core.validate_settings(dict(FUSION_DEFAULTS, **{name: value}))


def test_validate_settings_accepts_integers_for_floats_and_needs_every_key():
    core.validate_settings(dict(FUSION_DEFAULTS, process_hz=10, sample_height_m=0))
    settings = dict(FUSION_DEFAULTS)
    del settings['pixel_margin']
    with pytest.raises(KeyError):
        core.validate_settings(settings)


@pytest.mark.parametrize('matrix', [np.eye(3), np.eye(4).reshape(2, 8), np.zeros(16)])
def test_project_cones_refuses_wrong_shapes_with_its_message(matrix):
    with pytest.raises(ValueError, match='finite map-to-optical transform'):
        core.project_cones({}, matrix, calibration(), 0., 20.)


def test_project_cones_converts_nested_lists_and_float32_like_numpy():
    pixels = core.project_cones(
        {7: (1., -.5, 5.)}, np.eye(4, dtype=np.float32).tolist(), calibration(), 0., 20.)
    # The image point of the cone and its largest width in pixels.
    assert pixels == {7: (70., 30., pytest.approx(8.22, abs=.01))}
    assert core.project_cones(
        {7: [1., -.5, 5.]}, np.asfortranarray(np.eye(4)), calibration(), 0., 20.) == pixels


def test_core_round_trip_with_queued_buffers_and_keys():
    config = core.FusionConfig()
    fusion = core.FusionCore(config, 0)
    outputs = fusion.on_map([(7, 'cones', 0, 10**10, 'map', 0., 0., 5.)],
                            lambda a, b: True, 0)
    assert outputs['accepted_map'] and not outputs['reset']
    assert [classified for classified, _ in outputs['publications']] == [False, True]
    assert fusion.current_map() == [(7, 'cones', 0)]
    data = array.array('B', bytes(80 * 300))
    fusion.on_info(10**10, 'camera', calibration())
    fusion.on_image(10**10, 'camera', data, 100, 80, 300, 'rgb8')
    assert fusion.images() == [(10**10, 'camera')]
    # The queued image keeps the buffer exported, so it cannot move.
    with pytest.raises(BufferError):
        data.append(0)
    outputs = fusion.process(0, lambda frame, stamp: np.eye(4))
    assert fusion.processed_stamp == 10**10
    assert fusion.images() == []
    data.append(0)
    fusion.published_keys = {('blue_cones', 3)}
    assert fusion.output_snapshot(False, 0)['deletions'] == [('blue_cones', 3)]
    assert fusion.evidence.labels() == {7: None}


def test_lookup_errors_become_warnings_and_exceptions_propagate():
    fusion = core.FusionCore(core.FusionConfig(), 0)
    fusion.on_map([(7, 'cones', 0, 10**10, 'map', 0., 0., 5.)], lambda a, b: True, 0)
    fusion.on_info(10**10, 'camera', calibration())
    fusion.on_image(10**10, 'camera', bytes(80 * 300), 100, 80, 300, 'rgb8')
    outputs = fusion.process(0, lambda frame, stamp: f'no {frame} at {stamp}')
    assert outputs['warnings'] == ['no camera at 10000000000']

    def broken(frame, stamp):
        raise KeyError(frame)

    with pytest.raises(KeyError):
        fusion.process(0, broken)


def test_on_image_refuses_strided_buffers():
    fusion = core.FusionCore(core.FusionConfig(), 0)
    strided = np.zeros((80, 600), dtype=np.uint8)[:, ::2]
    with pytest.raises(ValueError, match='contiguous'):
        fusion.on_image(10**10, 'camera', strided, 100, 80, 300, 'rgb8')
