"""Run the detector on tilted synthetic scans with each ground model."""

import math

from ground_scenes import scan, SCENES, STEPS, TILTED, UNEVEN
from lhr_cpp import component
from lhr_lidar_cone_detector.ground_plane import GROUND_FIT_DEFAULTS, GroundPlane, OK
from lhr_lidar_cone_detector.replay import DetectorReplay
from lhr_vehicle import load_vehicle
import numpy as np
import pytest
from test_detector import cloud_in_sensor, mount_transform, odometry

GROUND_TOPIC = '/lhr/perception/ground_plane'
# A map cone further than this from every real cone is a false cone.
MATCH_M = 0.3
# The node's defaults, and what the Gazebo and the car launch files set: one return makes a cone.
DETECTORS = {
    'defaults': {},
    'launch': {'ground_z_min': .15, 'ground_z_max': 1.05, 'min_cluster_points': 1,
               'max_cluster_points': 50, 'cluster_radius': .5, 'dedup_radius': 1.5,
               'stack_window_sec': 0., 'min_range': .8},
}
# 1 % of the ground returns, as from wet asphalt. This is too few for a fit.
THIN = 150


def start(**params):
    """Make a detector that maps each cone of its one scan, with these node parameters."""
    return DetectorReplay({'min_cone_sightings': 1, **params})


def detect(detector, base_points):
    """Process one scan given in base_link, with map equal to base_link."""
    mount = mount_transform(angles=(0., 0., 0.))
    detector.tf_buffer.set_transform(mount, 'test')
    detector.on_odom(odometry(x=0., y=0., yaw=0.))
    detector.on_cloud(cloud_in_sensor(base_points, mount))
    detector.process()
    return np.array([entry[:2] for entry in detector.core.cone_map]).reshape(-1, 2)


def score(found, centres):
    """Return (real cones with no map cone, map cones with no real cone)."""
    if not len(found):
        return len(centres), 0
    distance = np.linalg.norm(found[:, None, :] - centres[None, :, :2], axis=2)
    return (int(np.count_nonzero(distance.min(axis=0) > MATCH_M)),
            int(np.count_nonzero(distance.min(axis=1) > MATCH_M)))


def test_default_is_the_plane_with_its_ground_topic():
    node = component.start('lhr_lidar_cone_detector')
    assert node.parameters['ground_model'] == 'plane'
    for name, default in GROUND_FIT_DEFAULTS.items():
        assert node.parameters[name] == default
    assert node.publishers.count(GROUND_TOPIC) == 1


def test_band_has_no_ground_topic():
    node = component.start('lhr_lidar_cone_detector', {'ground_model': 'band'})
    assert GROUND_TOPIC not in node.publishers


def test_default_maps_tilted_scans_without_false_cones():
    detector = start()
    ground, cones, centres = scan(SCENES['roll_1_pitch_1p5'])
    assert score(detect(detector, np.concatenate([ground, cones])), centres) == (0, 0)
    assert detector.ground_record['reason'] == OK


@pytest.mark.parametrize('name', sorted(SCENES))
def test_plane_maps_every_cone_and_no_ground(name):
    detector = start(ground_model='plane')
    ground, cones, centres = scan(SCENES[name])
    assert score(detect(detector, np.concatenate([ground, cones])), centres) == (0, 0)
    assert detector.ground_record['reason'] == OK
    assert detector.ground_record['fallbacks'] == 0


@pytest.mark.parametrize('name', TILTED)
def test_band_maps_tilted_ground_as_cones(name):
    # The same scans through the band: tilted ground clusters into false
    # cones, so the plane cases above test something.
    detector = start(ground_model='band')
    ground, cones, centres = scan(SCENES[name])
    _, false_cones = score(detect(detector, np.concatenate([ground, cones])), centres)
    assert false_cones > 0


@pytest.mark.parametrize('params', DETECTORS.values(), ids=DETECTORS)
@pytest.mark.parametrize('name', UNEVEN)
def test_uneven_ground_maps_every_cone_and_no_ground(name, params):
    detector = start(**params)
    ground, cones, centres = scan(UNEVEN[name])
    assert score(detect(detector, np.concatenate([ground, cones])), centres) == (0, 0)
    record = detector.ground_record
    assert record['reason'] == OK
    # The record shows that this ground is not one plane.
    assert abs(record['relief_m']) > 0.1


@pytest.mark.parametrize('name', STEPS)
def test_step_is_no_cone_for_the_launch_settings(name):
    # The defaults cut at 0.05 m, which is lower than the step, and can take its edge for a cone.
    detector = start(**DETECTORS['launch'])
    ground, cones, centres = scan(STEPS[name])
    assert score(detect(detector, np.concatenate([ground, cones])), centres) == (0, 0)


@pytest.mark.parametrize('name', sorted(SCENES))
def test_ground_of_one_plane_has_no_relief(name):
    detector = start()
    detect(detector, np.concatenate(scan(SCENES[name])[:2]))
    assert abs(detector.ground_record['relief_m']) < 0.03


def test_band_on_level_ground_maps_every_cone_and_no_ground():
    detector = start(ground_model='band')
    ground, cones, centres = scan(SCENES['level'])
    assert score(detect(detector, np.concatenate([ground, cones])), centres) == (0, 0)


def test_plane_records_the_fit_for_each_scan():
    # test_detector_shell.cpp checks that the node publishes the record.
    detector = start(ground_model='plane')
    scene = SCENES['roll_1_pitch_1p5']
    detect(detector, np.concatenate(scan(scene)[:2]))
    record = detector.ground_record
    truth = GroundPlane(*scene.true_slopes(), 0, 0, OK)
    assert record['reason'] == OK
    assert record['stamp_ns'] == 10 * 10**9
    assert math.degrees(record['roll_rad']) == pytest.approx(1.0, abs=0.05)
    assert math.degrees(record['pitch_rad']) == pytest.approx(1.5, abs=0.05)
    assert record['offset_m'] == pytest.approx(truth.offset, abs=0.005)
    assert 0 < record['inliers'] <= record['candidates'] <= GROUND_FIT_DEFAULTS[
        'ground_fit_max_points']
    assert (record['frames'], record['fallbacks']) == (1, 0)


@pytest.mark.parametrize('name', sorted(SCENES))
def test_thin_ground_maps_every_cone_and_no_ground(name):
    detector = start(**DETECTORS['launch'])
    ground, cones, centres = scan(SCENES[name], THIN)
    assert score(detect(detector, np.concatenate([ground, cones])), centres) == (0, 0)
    assert detector.ground_record['reason'] == 'too_few_inliers'
    assert detector.ground_record['fallbacks'] == 1


@pytest.mark.parametrize('name', TILTED)
def test_band_maps_thin_tilted_ground_as_cones(name):
    # So the cases above test something.
    detector = start(ground_model='band', **DETECTORS['launch'])
    ground, cones, centres = scan(SCENES[name], THIN)
    _, false_cones = score(detect(detector, np.concatenate([ground, cones])), centres)
    assert false_cones > 0


def test_a_scan_with_no_ground_keeps_the_cones():
    detector = start(**DETECTORS['launch'])
    _, cones, centres = scan(SCENES['level'], 0)
    assert score(detect(detector, cones), centres) == (0, 0)


def test_rejected_plane_reports_why():
    detector = start(ground_model='plane', min_cluster_points=1)
    # Two returns are too few to fit. The cone return stays.
    found = detect(detector, [[7.0, 2.0, 0.25], [7.0, 1.0, 0.0]])
    assert found == pytest.approx(np.array([[7.0, 2.0]]), abs=1e-5)
    record = detector.ground_record
    assert record['reason'] == 'too_few_points'
    assert record['roll_rad'] is None
    assert record['relief_m'] is record['relief_x_m'] is record['relief_y_m'] is None
    assert (record['frames'], record['fallbacks']) == (1, 1)


def test_detector_follows_the_ground_of_a_rejected_plane():
    # Ground 0.2 m below base_link fits well, but its offset is implausible.
    # Both returns are on a cone, 0.1 m and 0.45 m above that ground.
    detector = start(ground_model='plane', min_cluster_points=1)
    ground, _, _ = scan(SCENES['level'])
    ground[:, 2] -= 0.2
    returns = [[7.0, 2.0, -0.1], [9.0, -3.0, 0.25]]
    found = detect(detector, np.concatenate([ground, returns]))
    assert detector.ground_record['reason'] == 'offset'
    assert detector.ground_record['relief_m'] == pytest.approx(-0.2, abs=0.03)
    assert found[np.argsort(found[:, 0])] == pytest.approx(
        np.array([[7.0, 2.0], [9.0, -3.0]]), abs=1e-5)


def test_plane_needs_base_link_heights():
    with pytest.raises(ValueError, match='height_filter_frame'):
        start(ground_model='plane', height_filter_frame='sensor')


def test_default_needs_base_link_heights():
    # A configuration that cuts in the sensor frame must now name the band.
    with pytest.raises(ValueError, match='ground_model band'):
        start(height_filter_frame='sensor')


def test_band_still_cuts_in_the_sensor_frame():
    detector = start(ground_model='band', height_filter_frame='sensor')
    assert detector.core.config.height_filter_frame == 'sensor'
    # In the sensor's frame, the band keeps 0.05 to 0.55 m above the sensor, not the ground.
    found = detect(detector, [[7.0, 2.0, 0.25 + load_vehicle().lidar_position_m[2]]] * 3
                   + [[9.0, 2.0, 0.25]] * 3)
    assert found == pytest.approx(np.array([[7.0, 2.0]]), abs=1e-5)
    assert detector.ground_record is None


@pytest.mark.parametrize('params', [
    {'ground_model': 'mesh'},
    {'ground_model': 'plane', 'ground_fit_window': 0.0},
    {'ground_fit_min_inliers': 2},
])
def test_invalid_ground_settings_fail_startup(params):
    with pytest.raises(ValueError):
        start(**params)
