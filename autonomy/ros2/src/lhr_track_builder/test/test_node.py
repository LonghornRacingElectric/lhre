"""The Python node's message handling around its core."""

import math
from types import SimpleNamespace
from unittest.mock import Mock

from lhr_track_builder.track_builder_node import odom_pose, TrackBuilder
from nav_msgs.msg import Odometry
import pytest
import rclpy
from rclpy.parameter import Parameter
from visualization_msgs.msg import Marker


@pytest.fixture
def node():
    rclpy.init()
    builder = TrackBuilder()
    yield builder
    builder.destroy_node()
    rclpy.shutdown()


def _set_strategy(node, strategy):
    node._pairing_strategy = strategy
    node._pairing_algorithm = node._get_pairing_algorithm()


@pytest.mark.parametrize('strategy', ['nearest', 'boundary', 'classified'])
@pytest.mark.parametrize('uncolored', [False, True])
def test_uncolored_cone_warning_preserves_detections(node, strategy, uncolored):
    """Warn with a throttle and strategy guidance only for unclassified inputs."""
    _set_strategy(node, strategy)
    logger = Mock()
    node.get_logger = Mock(return_value=logger)
    namespaces = ['left_cones', 'right_cones']
    if uncolored:
        namespaces.append('cones')
    markers = [
        SimpleNamespace(
            ns=namespace, id=0, action=Marker.ADD,
            pose=SimpleNamespace(position=SimpleNamespace(x=float(i), y=0.0)),
        )
        for i, namespace in enumerate(namespaces)
    ]
    node._cones_cb(SimpleNamespace(markers=markers))
    assert node.left_cones == {0: (0.0, 0.0)}
    assert node.right_cones == {0: (1.0, 0.0)}
    assert node.unknown_cones == ({0: (2.0, 0.0)} if uncolored else {})
    if uncolored:
        logger.warning.assert_called_once()
        message = logger.warning.call_args.args[0]
        assert '1 uncolored cones' in message
        assert ('uses geometry' if strategy == 'boundary' else 'ignores') in message
        assert logger.warning.call_args.kwargs == {'throttle_duration_sec': 5.0}
    else:
        logger.warning.assert_not_called()


def _odometry(**fields):
    msg = Odometry()
    msg.pose.pose.orientation.w = 1.0
    for name, value in fields.items():
        part = msg.pose.pose.orientation if name.startswith('q') else msg.pose.pose.position
        setattr(part, name[-1], value)
    return msg


# atan2 gives a finite yaw for the infinite quaternion.
@pytest.mark.parametrize('bad', [{'x': math.nan}, {'y': math.inf}, {'qw': math.nan},
                                 {'qz': math.inf}])
def test_non_finite_odometry_publishes_nothing_with_a_throttled_warning(node, bad):
    """The last path then expires in pure_pursuit, and no path comes from a bad pose."""
    logger = Mock()
    node.get_logger = Mock(return_value=logger)
    node._path_pub, node._debug_pub = Mock(), Mock()
    node._odom_cb(_odometry(**bad))
    node._on_timer()
    node._path_pub.publish.assert_not_called()
    node._debug_pub.publish.assert_not_called()
    logger.warning.assert_called_once()
    assert 'odometry has a NaN' in logger.warning.call_args.args[0]
    assert logger.warning.call_args.kwargs == {'throttle_duration_sec': 5.0}
    node._odom_cb(_odometry())
    node._on_timer()
    node._path_pub.publish.assert_called_once()
    logger.warning.assert_called_once()


def test_non_finite_cones_are_dropped_with_a_throttled_warning(node):
    """The callback keeps the finite cones and logs how many it dropped (#555)."""
    logger = Mock()
    node.get_logger = Mock(return_value=logger)
    positions = [('left_cones', 0, 0.0, 1.75), ('left_cones', 1, math.nan, 1.75),
                 ('right_cones', 0, 0.0, -1.75), ('right_cones', 1, 3.0, math.inf)]
    markers = [
        SimpleNamespace(
            ns=namespace, id=cone_id, action=Marker.ADD,
            pose=SimpleNamespace(position=SimpleNamespace(x=x, y=y)),
        )
        for namespace, cone_id, x, y in positions
    ]
    node._cones_cb(SimpleNamespace(markers=markers))
    assert node.left_cones == {0: (0.0, 1.75)}
    assert node.right_cones == {0: (0.0, -1.75)}
    logger.warning.assert_called_once()
    assert 'Dropped 2 cones' in logger.warning.call_args.args[0]
    assert logger.warning.call_args.kwargs == {'throttle_duration_sec': 5.0}
    node._on_timer()

    node._cones_cb(SimpleNamespace(markers=markers[::2]))
    assert node.dropped_cones == 0
    logger.warning.assert_called_once()


@pytest.mark.parametrize('namespace, field', [
    ('left_cones', 'left_cones'), ('right_cones', 'right_cones'),
    ('cones', 'unknown_cones'),
])
@pytest.mark.parametrize('action', [Marker.DELETE, Marker.DELETEALL])
def test_cone_callback_ignores_deletion_markers(node, namespace, field, action):
    """Namespace cleanup markers must not replace current cone positions."""
    _set_strategy(node, 'classified')
    node.get_logger = Mock()
    added = Marker()
    added.ns = namespace
    added.id = 1
    added.pose.position.x = 2.0
    deleted = Marker()
    deleted.ns = namespace
    deleted.id = 1
    deleted.action = action
    node._cones_cb(SimpleNamespace(markers=[added, deleted]))
    assert getattr(node, field) == {1: (2.0, 0.0)}


def test_parameters_keep_their_names_types_and_defaults(node):
    """The parameters come from TrackBuilderConfig with the node's original defaults."""
    expected = {
        'frame_id': 'map', 'publish_hz': 5.0, 'max_points': 200,
        'pairing_strategy': 'boundary', 'cone_topic': '/lhr/sensor/cones_detected',
        'track_width': 3.5, 'track_width_tolerance': 1.0, 'planning_horizon_m': 30.0,
        'max_path_gap_m': 4.0, 'max_path_turn_deg': 60.0, 'boundary_use_color': True,
        'chaining_alg': 'constrained_greedy', 'min_step_m': 0.3, 'max_step_m': 4.0,
        'max_turn_deg': 70.0, 'distance_weight': 1.0, 'heading_weight': 1.0,
        'beam_width': 3, 'beam_depth': 10,
    }
    for name, value in expected.items():
        parameter = node.get_parameter(name)
        assert parameter.value == value
        assert type(parameter.value) is type(value)
    assert node.get_parameter('beam_width').type_ == Parameter.Type.INTEGER


def test_odometry_gives_the_planar_yaw():
    """Read yaw from a quaternion with roll and pitch."""
    msg = Odometry()
    msg.pose.pose.position.x = 3.0
    msg.pose.pose.position.y = -2.0
    scale = 1.0 / math.sqrt(30.0)
    q = msg.pose.pose.orientation
    q.x, q.y, q.z, q.w = scale, 2.0 * scale, 3.0 * scale, 4.0 * scale
    x, y, yaw = odom_pose(msg)
    assert (x, y) == (3.0, -2.0)
    assert yaw == pytest.approx(math.atan2(2.0 * (4.0 * 3.0 + 1.0 * 2.0) / 30.0,
                                           1.0 - 2.0 * (4.0 + 9.0) / 30.0))
