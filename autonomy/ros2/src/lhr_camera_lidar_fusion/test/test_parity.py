"""Recorded messages exercise both fusion versions and expose deliberate drift."""

from copy import deepcopy
import math
from pathlib import Path
from types import SimpleNamespace

from geometry_msgs.msg import TransformStamped
from lhr_camera_lidar_fusion.parity import DEFAULTS, FusionAdapter
from lhr_cpp import bags, parity
from lhr_perception.transforms import rigid_transform_matrix, rpy_quaternion
import numpy as np
import pytest
from sensor_msgs.msg import CameraInfo, Image
from tf2_msgs.msg import TFMessage
from visualization_msgs.msg import Marker, MarkerArray

TOLERANCES = parity.Tolerances.from_yaml(
    Path(__file__).parents[1] / 'parity_tolerances.yaml')
SEC = 1_000_000_000
WIDTH, HEIGHT, FOCAL = 320, 180, 200.
RGB = {'blue': (0, 0, 255), 'yellow': (255, 255, 0), 'orange': (255, 100, 0)}


def _set_stamp(header, stamp_ns):
    header.stamp.sec, header.stamp.nanosec = divmod(stamp_ns, SEC)


def _transform(parent, child, stamp_ns, xyz=(0., 0., 0.), rpy=(0., 0., 0.)):
    transform = TransformStamped()
    transform.header.frame_id, transform.child_frame_id = parent, child
    _set_stamp(transform.header, stamp_ns)
    translation = transform.transform.translation
    translation.x, translation.y, translation.z = xyz
    rotation = transform.transform.rotation
    rotation.x, rotation.y, rotation.z, rotation.w = rpy_quaternion(*rpy)
    return transform


def _matrix(transform):
    return rigid_transform_matrix(SimpleNamespace(
        rotation=transform.transform.rotation, translation=transform.transform.translation))


def _map(stamp_ns, cones):
    message = MarkerArray()
    for cone_id, (x, y, ns) in cones.items():
        marker = Marker()
        marker.header.frame_id = 'map'
        _set_stamp(marker.header, stamp_ns)
        marker.id, marker.ns, marker.type = cone_id, ns, Marker.SPHERE
        marker.pose.position.x, marker.pose.position.y = x, y
        marker.pose.orientation.w = 1.
        marker.scale.x = marker.scale.y = marker.scale.z = .35
        message.markers.append(marker)
    return message


def _camera(stamp_ns, map_to_optical, cones, colors, encoding='rgb8'):
    """Paint a 12 px patch at each colored cone's projected sample point."""
    info = CameraInfo(width=WIDTH, height=HEIGHT)
    info.header.frame_id = 'camera_optical'
    _set_stamp(info.header, stamp_ns)
    info.p = [FOCAL, 0., WIDTH / 2, 0., 0., FOCAL, HEIGHT / 2, 0., 0., 0., 1., 0.]
    info.r = [1., 0., 0., 0., 1., 0., 0., 0., 1.]
    info.d = [0.] * 5
    rgb = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
    for cone_id, color in colors.items():
        x, y, _ = cones[cone_id]
        point = map_to_optical @ np.array([x, y, DEFAULTS['sample_height_m'], 1.])
        if point[2] <= 0:
            continue
        u = int(FOCAL * point[0] / point[2] + WIDTH / 2)
        v = int(FOCAL * point[1] / point[2] + HEIGHT / 2)
        rgb[max(v - 6, 0):max(v + 6, 0), max(u - 6, 0):max(u + 6, 0)] = RGB[color]
    image = Image(width=WIDTH, height=HEIGHT, step=WIDTH * 3, encoding=encoding)
    image.header = info.header
    image.data = rgb.tobytes()
    return image, info


def _replay_python(adapter, bag):
    """Return the Python node's final color labels and all its warnings."""
    python = adapter.python()
    warnings = []
    for event in parity.replay_events(adapter, bag):
        if event[0] == 'tick':
            python.tick(event[1])
        else:
            _, name, message, stamp = event
            python.feed(name, message, stamp)
        warnings += python.node.warnings
    return python.node._evidence.labels(), warnings


@pytest.fixture
def bag(tmp_path):
    """Write a fixed camera over five cones, with conflicts, faults and a reset."""
    cones = {1: (5., 1., 'left_cones'), 2: (5., -1., 'right_cones'), 3: (8., 1.5, 'cones'),
             4: (8., -1.5, 'cones'), 5: (12., 0., 'cones')}
    colors = {1: 'blue', 2: 'yellow', 3: 'blue', 4: 'yellow', 5: 'orange'}
    mount = _transform('base_link', 'camera_optical', 0, (0., 0., 1.),
                       (-math.pi / 2, 0., -math.pi / 2))
    pose = _transform('map', 'base_link', 0)
    to_optical = np.linalg.inv(_matrix(pose) @ _matrix(mount))
    messages = [('/tf_static', TFMessage(transforms=[mount]), 10 * SEC)]
    for frame in range(24):
        stamp = 10 * SEC + frame * 100_000_000 + 30_000_000
        pose = _transform('map', 'base_link', stamp + 20_000_000)
        messages.append(('/tf', TFMessage(transforms=[pose]), stamp))
        snapshot = _map(stamp, cones)
        if frame == 4:
            # Two bad cones: they drop out and lose their votes, and the others stay (#564).
            snapshot = _map(stamp, {**cones, 2: (math.nan, -1., 'right_cones'),
                                    4: (8., -math.inf, 'cones')})
        if frame == 13:
            # No finite cone: the last map and its stamp stay.
            snapshot = _map(stamp, {cone_id: (math.nan, 0., 'cones') for cone_id in cones})
        if frame == 6:
            # Duplicate IDs that disagree: the whole snapshot is rejected.
            snapshot.markers.append(deepcopy(snapshot.markers[0]))
            snapshot.markers[-1].pose.position.x = 6.
        if frame == 15:
            snapshot = MarkerArray(markers=[Marker(action=Marker.DELETEALL)])
        messages.append(('/lhr/sensor/cones_detected', snapshot, stamp + 1))
        shown = dict(colors)
        if frame in (9, 10):
            shown[1] = 'yellow'
        image, info = _camera(stamp + 20_000_000, to_optical, cones, shown,
                              'mono8' if frame == 12 else 'rgb8')
        messages.append(('/lhr/sensor/zed2i/left/camera_info', info, stamp + 2))
        if frame not in (18, 19, 20):
            messages.append(('/lhr/sensor/zed2i/left/image_rect', image, stamp + 3))
    path = tmp_path / 'fusion'
    bags.write_messages(path, messages)
    return path


def test_bag_parity_confirms_colors_and_recovers_from_faults(bag):
    adapter = FusionAdapter({})
    report = parity.run(adapter, [bag], TOLERANCES)
    assert report.passed, report.summary()
    assert report.outputs > 40
    labels, warnings = _replay_python(adapter, bag)
    # The run confirmed every color, so the bag tests more than unknown cones.
    assert labels == {1: 'blue', 2: 'yellow', 3: 'blue', 4: 'yellow', 5: 'orange'}
    # It also reached each fault, so parity covers more than clean maps.
    assert {'Dropped 2 cones with a NaN or an infinite position.',
            'Dropped 5 cones with a NaN or an infinite position.',
            'Rejecting malformed LiDAR map snapshot',
            'Unsupported image encoding: mono8'} <= set(warnings)


def test_rotated_moving_camera_matches_exactly(tmp_path):
    """Forty frames from a turning car through a tilted camera mount, with camera loss."""
    rng = np.random.default_rng(373)
    cones, colors = {}, {}
    for index, x in enumerate(np.arange(4., 40., 3.)):
        for side, color in ((1., 'blue'), (-1., 'yellow')):
            cone_id = 2 * index + (side < 0)
            cones[cone_id] = (float(x), float(side * 1.6 + .1 * math.sin(x)),
                              'left_cones' if side > 0 else 'right_cones')
            colors[cone_id] = color
    colors[0] = 'orange'
    mount = _transform('base_link', 'camera_optical', 0, (1.0, .06, .9),
                       (-math.pi / 2 + .04, 0., -math.pi / 2 + .02))
    messages = [('/tf_static', TFMessage(transforms=[mount]), 10 * SEC)]
    for frame in range(40):
        stamp = 10 * SEC + frame * 100_000_000 + 30_000_000
        image_stamp = stamp + 20_000_000
        pose = _transform('map', 'base_link', image_stamp,
                          (.3 * frame, .02 * frame, 0.), (0., .01 * math.sin(frame), .015 * frame))
        to_optical = np.linalg.inv(_matrix(pose) @ _matrix(mount))
        messages.append(('/tf', TFMessage(transforms=[pose]), stamp))
        seen = {cone_id: cone for cone_id, cone in cones.items() if cone[0] < 12. + .3 * frame}
        jittered = {cone_id: (x + rng.normal(0., .02), y + rng.normal(0., .02), ns)
                    for cone_id, (x, y, ns) in seen.items()}
        messages.append(('/lhr/sensor/cones_detected', _map(stamp, jittered), stamp + 1))
        image, info = _camera(image_stamp, to_optical, jittered,
                              {cone_id: colors[cone_id] for cone_id in jittered})
        messages.append(('/lhr/sensor/zed2i/left/camera_info', info, stamp + 2))
        if not 25 <= frame < 32:
            messages.append(('/lhr/sensor/zed2i/left/image_rect', image, stamp + 3))
    path = tmp_path / 'rotated'
    bags.write_messages(path, messages)
    adapter = FusionAdapter({})
    report = parity.run(adapter, [path], TOLERANCES)
    assert report.passed, report.summary()
    assert report.outputs > 70
    labels, _ = _replay_python(adapter, path)
    assert labels[0] == 'orange'
    assert {'blue', 'yellow'} <= set(labels.values())


def test_drift_in_real_cpp_core_fails_parity(bag):
    import lhr_camera_lidar_fusion_core as core

    class Drifted(FusionAdapter):
        def cpp(self):
            implementation = super().cpp()
            config = core.FusionConfig()
            config.min_color_votes = 1
            implementation.node._cpp = core.FusionCore(config, 0)
            return implementation

    report = parity.run(Drifted({}), [bag], TOLERANCES)
    assert not report.passed
    assert report.mismatched > 0


def test_replay_defaults_match_original_node_and_binding():
    import lhr_camera_lidar_fusion_core as core
    from lhr_perception.camera_lidar_fusion import CameraLidarFusion
    import rclpy
    from rclpy.context import Context

    context = Context()
    rclpy.init(context=context, domain_id=85)
    node = CameraLidarFusion(context=context)
    try:
        config = core.FusionConfig()
        for name, value in DEFAULTS.items():
            assert node.get_parameter(name).value == value
            if name.endswith('_hsv'):
                assert dict(config.thresholds)[name[:-4]] == value
            else:
                assert getattr(config, name) == value
    finally:
        node.destroy_node()
        context.shutdown()


@pytest.mark.parametrize('name, value', [
    ('process_hz', 0.), ('process_hz', float('nan')), ('process_hz', 1e-300),
    ('vote_window', 0), ('min_region_area', 0), ('blue_hsv', [1, 2, 3]),
])
def test_replay_rejects_invalid_parameters(name, value):
    with pytest.raises(ValueError):
        FusionAdapter({name: value}).python()
