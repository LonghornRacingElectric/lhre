"""Run the detector on tilted synthetic scans with each ground model."""

import json
import math

from ground_scenes import scan, SCENES, TILTED
from lhr_perception.ground_plane import GROUND_FIT_DEFAULTS, GroundPlane, OK
from lhr_perception.lidar_cone_detector import LidarConeDetector
import numpy as np
import pytest
import rclpy
from test_detector import cloud_in_sensor, mount_transform, odometry

GROUND_TOPIC = '/lhr/perception/ground_plane'
# A map cone further than this from every real cone is a false cone.
MATCH_M = 0.3


@pytest.fixture
def start():
    """Start a detector with node parameters given as keyword arguments."""
    nodes = []

    def make(**params):
        args = ['--ros-args']
        for name, value in params.items():
            args += ['-p', f'{name}:={value}']
        rclpy.init(args=args)
        nodes.append(LidarConeDetector())
        return nodes[-1]

    yield make
    for node in nodes:
        node.destroy_node()
    if rclpy.ok():
        rclpy.shutdown()


def detect(detector, base_points):
    """Process one scan given in base_link, with map equal to base_link."""
    mount = mount_transform(angles=(0., 0., 0.))
    detector._tf_buffer.set_transform(mount, 'test')
    detector._odom_cb(odometry(x=0., y=0., yaw=0.))
    detector._cloud_cb(cloud_in_sensor(base_points, mount))
    detector._process()
    return np.array([entry[:2] for entry in detector._cone_map]).reshape(-1, 2)


def score(found, centres):
    """Return (real cones with no map cone, map cones with no real cone)."""
    if not len(found):
        return len(centres), 0
    distance = np.linalg.norm(found[:, None, :] - centres[None, :, :2], axis=2)
    return (int(np.count_nonzero(distance.min(axis=0) > MATCH_M)),
            int(np.count_nonzero(distance.min(axis=1) > MATCH_M)))


def sent_records(detector, monkeypatch):
    sent = []
    monkeypatch.setattr(detector._ground_pub, 'publish', sent.append)
    return sent


def test_default_is_the_plane_with_its_ground_topic(start):
    detector = start()
    assert detector.get_parameter('ground_model').value == 'plane'
    for name, default in GROUND_FIT_DEFAULTS.items():
        assert detector.get_parameter(name).value == default
    assert detector._ground_pub is not None
    assert detector.count_publishers(GROUND_TOPIC) == 1


def test_band_has_no_ground_topic(start):
    detector = start(ground_model='band')
    assert detector._ground_pub is None
    assert detector.count_publishers(GROUND_TOPIC) == 0


def test_default_maps_tilted_scans_without_false_cones(start):
    detector = start()
    ground, cones, centres = scan(SCENES['roll_1_pitch_1p5'])
    assert score(detect(detector, np.concatenate([ground, cones])), centres) == (0, 0)
    assert detector._ground_record['reason'] == OK


@pytest.mark.parametrize('name', sorted(SCENES))
def test_plane_maps_every_cone_and_no_ground(start, name):
    detector = start(ground_model='plane')
    ground, cones, centres = scan(SCENES[name])
    assert score(detect(detector, np.concatenate([ground, cones])), centres) == (0, 0)
    assert detector._ground_record['reason'] == OK
    assert detector._ground_record['fallbacks'] == 0


@pytest.mark.parametrize('name', TILTED)
def test_band_maps_tilted_ground_as_cones(start, name):
    # The same scans through the band: tilted ground clusters into false
    # cones, so the plane cases above test something.
    detector = start(ground_model='band')
    ground, cones, centres = scan(SCENES[name])
    _, false_cones = score(detect(detector, np.concatenate([ground, cones])), centres)
    assert false_cones > 0


def test_band_on_level_ground_maps_every_cone_and_no_ground(start):
    detector = start(ground_model='band')
    ground, cones, centres = scan(SCENES['level'])
    assert score(detect(detector, np.concatenate([ground, cones])), centres) == (0, 0)


def test_plane_publishes_the_fit_for_each_scan(start, monkeypatch):
    detector = start(ground_model='plane')
    sent = sent_records(detector, monkeypatch)
    scene = SCENES['roll_1_pitch_1p5']
    detect(detector, np.concatenate(scan(scene)[:2]))
    (message,) = sent
    record = json.loads(message.data)
    truth = GroundPlane(*scene.true_slopes(), 0, 0, OK)
    assert record['reason'] == OK
    assert record['stamp_ns'] == 10 * 10**9
    assert math.degrees(record['roll_rad']) == pytest.approx(1.0, abs=0.05)
    assert math.degrees(record['pitch_rad']) == pytest.approx(1.5, abs=0.05)
    assert record['offset_m'] == pytest.approx(truth.offset, abs=0.005)
    assert 0 < record['inliers'] <= record['candidates'] <= GROUND_FIT_DEFAULTS[
        'ground_fit_max_points']
    assert (record['frames'], record['fallbacks']) == (1, 0)


def test_plane_falls_back_to_the_band_and_reports_why(start, monkeypatch):
    detector = start(ground_model='plane', min_cluster_points=1)
    sent = sent_records(detector, monkeypatch)
    # Two returns are too few to fit. The band still keeps the cone return.
    found = detect(detector, [[7.0, 2.0, 0.25], [7.0, 1.0, 0.0]])
    assert found == pytest.approx(np.array([[7.0, 2.0]]), abs=1e-5)
    record = json.loads(sent[-1].data)
    assert record['reason'] == 'too_few_points'
    assert record['roll_rad'] is None
    assert (record['frames'], record['fallbacks']) == (1, 1)


def test_rejected_plane_falls_back_to_the_band(start):
    # Ground 0.2 m below base_link fits well, but its offset is implausible.
    # The plane would keep both returns, 0.1 m and 0.45 m above it. The band
    # keeps only the one between 0.05 m and 0.55 m in base_link.
    detector = start(ground_model='plane', min_cluster_points=1)
    ground, _, _ = scan(SCENES['level'])
    ground[:, 2] -= 0.2
    returns = [[7.0, 2.0, -0.1], [9.0, -3.0, 0.25]]
    found = detect(detector, np.concatenate([ground, returns]))
    assert detector._ground_record['reason'] == 'offset'
    assert found == pytest.approx(np.array([[9.0, -3.0]]), abs=1e-5)


def test_plane_needs_base_link_heights(start):
    with pytest.raises(ValueError, match='height_filter_frame'):
        start(ground_model='plane', height_filter_frame='sensor')


def test_default_needs_base_link_heights(start):
    # A configuration that cuts in the sensor frame must now name the band.
    with pytest.raises(ValueError, match='ground_model band'):
        start(height_filter_frame='sensor')


def test_band_still_cuts_in_the_sensor_frame(start):
    detector = start(ground_model='band', height_filter_frame='sensor')
    assert detector._height_filter_frame == 'sensor'
    assert detector._ground_pub is None


@pytest.mark.parametrize('params', [
    {'ground_model': 'mesh'},
    {'ground_model': 'plane', 'ground_fit_window': 0.0},
    {'ground_fit_min_inliers': 2},
])
def test_invalid_ground_settings_fail_startup(start, params):
    with pytest.raises(ValueError):
        start(**params)
