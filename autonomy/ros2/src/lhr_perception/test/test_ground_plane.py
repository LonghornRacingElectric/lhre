"""Check the per-scan ground fit, its fallbacks and the heights it gives."""

import dataclasses
import math

from ground_scenes import CONE_RETURNS, CONES_XY, scan, Scene, SCENES, TILTED
from lhr_perception.ground_plane import (
    DEFAULT_GROUND_MODEL,
    DEGENERATE,
    fit_ground_plane,
    GROUND_FIT_DEFAULTS,
    GroundFitConfig,
    GroundPlane,
    OFFSET,
    OK,
    TILT,
    TOO_FEW_INLIERS,
    TOO_FEW_POINTS,
)
from lhr_vehicle import load_vehicle
import numpy as np
import pytest

# The detector's own default band, metres above the ground.
Z_MIN, Z_MAX = 0.05, 0.55
SENSOR_XY = tuple(load_vehicle().lidar_position_m[:2])


def car_box():
    vehicle = load_vehicle()
    return (-(vehicle.wheel_radius_m + 0.3),
            vehicle.chassis_center_x_m + vehicle.body_length_m / 2.0 + 0.25,
            vehicle.half_track_m + vehicle.wheel_width_m / 2.0 + 0.12)


def fit(points, config=None):
    return fit_ground_plane(points, SENSOR_XY, config or GroundFitConfig(), car_box())


def level_ground(count=2000, height=0.0, slope_x=0.0, seed=3):
    rng = np.random.default_rng(seed)
    radius = rng.uniform(2.0, 14.0, count)
    azimuth = rng.uniform(-math.pi, math.pi, count)
    x = SENSOR_XY[0] + radius * np.cos(azimuth)
    y = radius * np.sin(azimuth)
    return np.column_stack([x, y, height + slope_x * x])


def test_default_model_is_the_band():
    # The C++ port's parity check runs at the default (#372). Flipping it
    # waits for that core to fit the plane too.
    assert DEFAULT_GROUND_MODEL == 'band'


@pytest.mark.parametrize('name', sorted(SCENES))
def test_fit_recovers_body_roll_pitch_and_offset(name):
    scene = SCENES[name]
    ground, cones, _ = scan(scene)
    plane = fit(np.concatenate([ground, cones]))
    slope_x, slope_y, height = scene.true_slopes()
    truth = GroundPlane(slope_x, slope_y, height, 0, 0, OK)
    assert plane.reason == OK
    assert math.degrees(plane.roll) == pytest.approx(math.degrees(truth.roll), abs=0.02)
    assert math.degrees(plane.pitch) == pytest.approx(math.degrees(truth.pitch), abs=0.02)
    assert plane.offset == pytest.approx(truth.offset, abs=0.003)
    assert plane.inliers > 0.9 * plane.candidates


def test_roll_and_pitch_follow_the_ros_convention():
    # Nose down and left side up, each by a positive angle.
    plane = fit(np.concatenate(scan(Scene(roll_deg=2.0, pitch_deg=3.0))[:2]))
    assert math.degrees(plane.roll) == pytest.approx(2.0, abs=0.02)
    assert math.degrees(plane.pitch) == pytest.approx(3.0, abs=0.02)
    assert math.degrees(plane.tilt) == pytest.approx(math.hypot(2.0, 3.0), abs=0.05)


@pytest.mark.parametrize('name', sorted(SCENES))
def test_plane_heights_drop_the_ground_and_keep_the_cones(name):
    ground, cones, _ = scan(SCENES[name])
    plane = fit(np.concatenate([ground, cones]))
    ground_heights = plane.heights(ground)
    # Along-beam noise reaches about 1.5 cm of height near the car. No ground
    # return comes near a cone's height above the plane.
    assert ground_heights.max() < 0.08
    assert np.count_nonzero((ground_heights > Z_MIN) & (ground_heights < Z_MAX)) <= 3
    kept = (plane.heights(cones) > Z_MIN).reshape(len(CONES_XY), CONE_RETURNS)
    assert kept.sum(axis=1).min() >= CONE_RETURNS // 2


@pytest.mark.parametrize('name', TILTED)
def test_fixed_band_lets_tilted_ground_through(name):
    # This is what makes the plane cases bite: on the same scans, base_link z
    # puts thousands of ground returns inside the band.
    ground, _, _ = scan(SCENES[name])
    assert np.count_nonzero((ground[:, 2] > Z_MIN) & (ground[:, 2] < Z_MAX)) > 1000


def test_level_ground_stays_out_of_the_fixed_band():
    ground, _, _ = scan(SCENES['level'])
    assert np.count_nonzero((ground[:, 2] > Z_MIN) & (ground[:, 2] < Z_MAX)) <= 3


def test_trims_ignore_low_clutter_inside_the_window():
    # A 0.2 m kerb along one side lies inside the 0.3 m candidate window.
    rng = np.random.default_rng(5)
    kerb = np.column_stack([rng.uniform(2.0, 12.0, 300), rng.uniform(-4.2, -4.0, 300),
                            np.full(300, 0.2)])
    plane = fit(np.concatenate([level_ground(), kerb]))
    assert plane.reason == OK
    assert abs(math.degrees(plane.roll)) < 0.02
    assert abs(plane.offset) < 0.003


def test_too_few_candidates_falls_back():
    plane = fit(level_ground(count=150))
    assert plane.reason == TOO_FEW_POINTS
    assert not plane.valid
    assert plane.candidates == 150
    assert math.isnan(plane.slope_x)


def test_empty_scan_falls_back():
    plane = fit(np.empty((0, 3)))
    assert plane.reason == TOO_FEW_POINTS
    assert plane.candidates == 0


def test_too_few_inliers_after_the_trims_falls_back():
    # Half the candidates sit 0.2 m above the rest: no plane holds 200 of
    # them within 8 cm once the trims start.
    low = level_ground(count=150)
    high = level_ground(count=150, height=0.2, seed=4)
    plane = fit(np.concatenate([low, high]))
    assert plane.reason == TOO_FEW_INLIERS


def test_candidates_on_one_line_are_degenerate():
    x = np.linspace(3.0, 14.0, 400)
    plane = fit(np.column_stack([x, np.full_like(x, 2.0), np.zeros_like(x)]))
    assert plane.reason == DEGENERATE


def test_implausible_tilt_falls_back():
    # A 3 m window keeps the whole 8 degree plane as candidates.
    plane = fit(level_ground(count=6000, slope_x=math.tan(math.radians(8.0))),
                GroundFitConfig(window=3.0))
    assert plane.reason == TILT
    assert math.degrees(plane.pitch) == pytest.approx(8.0, abs=0.05)


def test_implausible_offset_falls_back():
    plane = fit(level_ground(height=0.2))
    assert plane.reason == OFFSET
    assert plane.offset == pytest.approx(0.2, abs=1e-6)


def test_plausible_tilt_and_offset_are_kept():
    plane = fit(level_ground(height=0.14, slope_x=math.tan(math.radians(4.0))),
                GroundFitConfig(window=1.5))
    assert plane.reason == OK


def test_points_outside_the_ring_and_car_box_are_never_candidates():
    rng = np.random.default_rng(6)
    under_car = np.column_stack([rng.uniform(0.0, 1.5, 500), rng.uniform(-0.5, 0.5, 500),
                                 np.full(500, 0.1)])
    far = np.column_stack([np.full(500, 18.0), rng.uniform(-3.0, 3.0, 500),
                           np.full(500, 0.1)])
    plane = fit(np.concatenate([level_ground(), under_car, far]))
    assert plane.candidates == 2000
    assert abs(plane.offset) < 1e-9


def test_subsampling_bounds_the_candidates():
    ground = level_ground(count=20000)
    plane = fit(ground, GroundFitConfig(max_points=2000))
    assert plane.reason == OK
    assert plane.candidates == 2000


def test_fit_is_deterministic():
    points = np.concatenate(scan(SCENES['roll_1_pitch_1p5'])[:2])
    assert fit(points) == fit(points.copy())


def test_config_reads_node_parameters():
    values = dict(GROUND_FIT_DEFAULTS, ground_fit_window=0.4, ground_fit_trim_passes=3)
    config = GroundFitConfig.from_parameters(values)
    assert config.window == 0.4
    assert config.trim_passes == 3
    assert GroundFitConfig.from_parameters(GROUND_FIT_DEFAULTS) == GroundFitConfig()


@pytest.mark.parametrize('change', [
    {'min_range': 5.0, 'max_range': 4.0},
    {'min_range': -1.0},
    {'window': 0.0},
    {'inlier_threshold': -0.1},
    {'max_offset': 0.0},
    {'min_spread': -1.0},
    {'max_tilt_deg': 0.0},
    {'max_tilt_deg': 90.0},
    {'trim_passes': -1},
    {'trim_passes': 1.5},
    {'min_inliers': 2},
    {'min_inliers': 6000},
    {'max_points': True},
    {'window': math.inf},
    {'max_offset': math.nan},
])
def test_invalid_config_is_refused(change):
    with pytest.raises(ValueError):
        dataclasses.replace(GroundFitConfig(), **change)
