"""Evaluate opt-in fusion and start the node with actual launch parameters."""

from contextlib import contextmanager
import importlib.util
import os
from pathlib import Path
import subprocess
import time

import pytest


@pytest.fixture
def launch_context(monkeypatch):
    """Load Gazebo launch with its real argument declarations and resources."""
    launch = pytest.importorskip('launch')
    pytest.importorskip('launch_ros')
    from launch.actions import DeclareLaunchArgument
    path = Path(__file__).parents[1]
    spec = importlib.util.spec_from_file_location(
        'gazebo_fusion_launch', path / 'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda _: str(path / 'worlds/autocross_seed1.sdf'))
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(path))
    context = launch.LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    return module, context


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('estimator', ['truth', 'ekf'])
def test_fusion_disabled_preserves_planner_topic(launch_context, perception, estimator):
    """Disabled fusion adds no node and preserves existing perception wiring."""
    from launch_ros.actions import Node
    from launch_ros.utilities import evaluate_parameters
    module, context = launch_context
    context.launch_configurations.update(perception=perception, estimator=estimator)
    nodes = [n for n in module._launch_setup(context) if isinstance(n, Node)]
    assert not any(n._Node__node_name == 'camera_lidar_fusion' for n in nodes)
    track_builder = next(n for n in nodes if n.node_executable == 'track_builder_cpp')
    params = evaluate_parameters(context, track_builder._Node__parameters)[0]
    assert params.get('cone_topic', '/lhr/sensor/cones_detected') == '/lhr/sensor/cones_detected'


@pytest.mark.parametrize('perception,stereo', [('sim', 'true'), ('lidar', 'false')])
def test_fusion_rejects_unsupported_inputs(launch_context, perception, stereo):
    """Fusion cannot silently wait forever for an absent LiDAR or camera."""
    module, context = launch_context
    context.launch_configurations.update(
        perception=perception, enable_stereo_camera=stereo, enable_camera_lidar_fusion='true')
    with pytest.raises(RuntimeError, match='perception:=lidar|enable_stereo_camera'):
        module._launch_setup(context)


@pytest.mark.parametrize('estimator', ['truth', 'ekf'])
@pytest.mark.parametrize('debug_classifier', ['false', 'true'])
@pytest.mark.parametrize('override', [False, True])
def test_fusion_parameters_reach_node(launch_context, estimator, debug_classifier, override):
    """Every typed override must reach startup even with the debug classifier off."""
    from launch_ros.actions import Node
    from launch_ros.utilities import evaluate_parameters
    from lhr_camera_lidar_fusion.defaults import FUSION_DEFAULTS
    from lhr_cpp import component
    module, context = launch_context
    context.launch_configurations.update(
        perception='lidar', estimator=estimator, enable_stereo_camera='true',
        enable_camera_lidar_fusion='true', enable_camera_color_classifier=debug_classifier)
    expected = dict(FUSION_DEFAULTS)
    if override:
        expected.update(process_hz=6., map_max_age_sec=.8, camera_max_age_sec=.9,
                        sample_height_m=.2,
                        max_color_range_m=12., pixel_margin=3., vote_window=7,
                        min_color_votes=4, min_color_fraction=.8, id_reset_distance_m=.7)
        context.launch_configurations.update(
            {f'fusion_{name}': str(value) for name, value in expected.items()})
        context.launch_configurations.update(
            cone_color_min_region_area='50', cone_color_blue_hsv='[95, 80, 40, 135, 255, 255]')
    nodes = [n for n in module._launch_setup(context) if isinstance(n, Node)]
    action = next(n for n in nodes if n._Node__node_name == 'camera_lidar_fusion')
    params = evaluate_parameters(context, action._Node__parameters)[0]
    assert params['use_sim_time'] is True
    expected.update(min_region_area=50 if override else 25,
                    blue_hsv=[95, 80, 40, 135, 255, 255] if override
                    else [100, 100, 50, 130, 255, 255])
    started = component.start('lhr_camera_lidar_fusion', params).parameters
    for name, value in expected.items():
        if isinstance(value, list):
            assert list(started[name]) == list(params[name]) == value
        else:
            assert type(params[name]) is type(value)
            assert started[name] == params[name] == value


@pytest.mark.parametrize('estimator', ['truth', 'ekf'])
@pytest.mark.parametrize('fusion', [False, True])
@pytest.mark.parametrize('side_argument', ['false', 'true'])
@pytest.mark.parametrize('lidar_source', ['gazebo', 'mid360'])
def test_fusion_wires_planner_and_enables_fallback(
        launch_context, estimator, fusion, side_argument, lidar_source):
    """Evaluated planner inputs must select fusion, boundary pairing and fallback together."""
    from launch_ros.actions import Node
    from launch_ros.utilities import evaluate_parameters
    from lhr_cpp import component
    module, context = launch_context
    context.launch_configurations.update(
        perception='lidar', estimator=estimator, lidar_source=lidar_source,
        enable_stereo_camera=str(fusion).lower(), enable_camera_lidar_fusion=str(fusion).lower(),
        lidar_classify_sides=side_argument)
    nodes = [n for n in module._launch_setup(context) if isinstance(n, Node)]
    planner_action = next(n for n in nodes if n.node_executable == 'track_builder_cpp')
    detector_action = next(n for n in nodes if n.node_executable == 'lidar_cone_detector_cpp')
    params = evaluate_parameters(context, planner_action._Node__parameters)[0]
    detector_params = evaluate_parameters(context, detector_action._Node__parameters)[0]
    topic = '/lhr/perception/cones_classified' if fusion else '/lhr/sensor/cones_detected'
    assert params.get('cone_topic', '/lhr/sensor/cones_detected') == topic
    assert params['pairing_strategy'] == 'boundary'
    assert params['boundary_use_color'] is fusion
    assert detector_params['classify_sides'] is (fusion or side_argument == 'true')
    planner = component.start('lhr_track_builder', params)
    assert topic in planner.subscriptions
    assert planner.parameters['pairing_strategy'] == 'boundary'
    assert planner.parameters['boundary_use_color'] is fusion


def test_camera_fusion_drives_color_pairing_and_recovers_from_camera_loss(launch_context):
    """
    Real images and TF must deliver camera/fallback labels to boundary pairing.

    Both C++ cores run on ROS messages here. The next test checks the topic
    between the two nodes.
    """
    from copy import deepcopy

    from geometry_msgs.msg import TransformStamped
    from launch_ros.actions import Node
    from launch_ros.utilities import evaluate_parameters
    from lhr_camera_lidar_fusion.parity import DEFAULTS, FusionReplay
    from lhr_track_builder.parity import cone_observations, TrackBuilderAdapter
    import numpy as np
    from scipy.spatial.transform import Rotation
    from sensor_msgs.msg import CameraInfo, Image
    from visualization_msgs.msg import Marker, MarkerArray

    module, context = launch_context
    context.launch_configurations.update(
        perception='lidar', enable_stereo_camera='true', enable_camera_lidar_fusion='true')
    action = next(n for n in module._launch_setup(context)
                  if isinstance(n, Node) and n.node_executable == 'track_builder_cpp')
    params = evaluate_parameters(context, action._Node__parameters)[0]
    fusion, planner = FusionReplay(), TrackBuilderAdapter(params).core().core
    # Deliberately reverse source sides so camera priority is observable.
    cones = [(7, 6., 1.75, 'right_cones', (0, 0, 255)),
             (8, 6., -1.75, 'left_cones', (255, 255, 0)),
             (9, 9.5, 1.75, 'right_cones', (0, 0, 255)),
             (10, 9.5, -1.75, 'left_cones', (255, 255, 0)),
             (11, 7.75, 0., 'cones', (255, 100, 0))]

    def feed(stamp, *, blank=False, conflict=False):
        fusion.now_ns = stamp * 1_000_000_000
        source = MarkerArray()
        rgb = np.zeros((80, 100, 3), dtype=np.uint8)
        for cone_id, x, y, namespace, color in cones:
            marker = Marker(id=cone_id, ns=namespace, type=Marker.SPHERE)
            marker.header.frame_id, marker.header.stamp.sec = 'map', stamp
            marker.pose.position.x, marker.pose.position.y = x, y
            marker.pose.orientation.w = 1.
            marker.scale.x = marker.scale.y = marker.scale.z = .35
            source.markers.append(marker)
            if not blank:
                u = round(50. - 100. * y / x)
                rgb[37:44, u-3:u+4] = (255, 255, 0) if conflict and cone_id == 7 else color
        fusion.on_map(source)
        info = CameraInfo(width=100, height=80)
        info.header.frame_id, info.header.stamp.sec = 'camera_optical', stamp
        info.p = [100., 0., 50., 0., 0., 100., 40., 0., 0., 0., 1., 0.]
        info.r = [1., 0., 0., 0., 1., 0., 0., 0., 1.]
        info.d = [0.] * 5
        image = Image(width=100, height=80, step=300, encoding='rgb8', data=rgb.tobytes())
        image.header = deepcopy(info.header)
        transform = TransformStamped()
        transform.header = deepcopy(info.header)
        transform.child_frame_id = 'map'
        q = Rotation.from_matrix([[0., -1., 0.], [0., 0., -1.], [1., 0., 0.]]).as_quat()
        rotation = transform.transform.rotation
        rotation.x, rotation.y, rotation.z, rotation.w = map(float, q)
        transform.transform.translation.y = DEFAULTS['sample_height_m']
        fusion.tf_buffer.set_transform(transform, 'test')
        fusion.on_info(info)
        fusion.on_image(image)
        fusion.process()
        maps = [message for topic, message in fusion.published if topic == 'classified']
        fusion.published.clear()
        assert maps
        for message in maps:
            planner.cones(cone_observations(message))

    def check_sides(left, right):
        assert set(planner.left_cones) == left
        assert set(planner.right_cones) == right
        assert planner.unknown_cones == {11: (7.75, 0.)}

    # The planner publishes the 3.5 m step between the two gates split
    # into three (#225); every point is still on the gates' centerline.
    gates = {(6., 0.), (7.166666667, 0.), (8.333333333, 0.), (9.5, 0.)}

    def path():
        return {(round(x, 9), round(y, 9)) for x, y in planner.tick()}

    for stamp in (10, 11, 12):
        feed(stamp)
    check_sides({7, 9}, {8, 10})
    assert path() == gates
    feed(13, conflict=True)
    check_sides({9}, {7, 8, 10})
    feed(14, blank=True)
    check_sides({8, 10}, {7, 9})
    assert path() == gates
    feed(15)
    check_sides({7, 9}, {8, 10})


@contextmanager
def running(action, context, directory):
    """Run the executable of a launch action with its parameters."""
    from ament_index_python.packages import get_package_prefix
    from launch_ros.utilities import evaluate_parameters
    import yaml
    (parameters,) = evaluate_parameters(context, action._Node__parameters)
    parameters = {name: value if isinstance(value, (bool, int, float, str)) else list(value)
                  for name, value in parameters.items()}
    file = directory / f'{action.node_executable}.yaml'
    file.write_text(yaml.safe_dump({'/**': {'ros__parameters': parameters}}))
    package = action.node_package
    with open(directory / f'{action.node_executable}.log', 'w') as log:
        process = subprocess.Popen(
            [Path(get_package_prefix(package)) / 'lib' / package / action.node_executable,
             '--ros-args', '--params-file', file],
            cwd=directory, stdout=log, stderr=subprocess.STDOUT,
            env={**os.environ, 'ROS_LOG_DIR': str(directory)})
        try:
            yield process
        finally:
            process.terminate()
            try:
                process.wait(timeout=30)
            finally:
                process.kill()


def test_the_planner_node_receives_the_map_of_the_fusion_node(
        launch_context, tmp_path, monkeypatch):
    """The two nodes that the launch file starts connect, and one map gives the path."""
    import domain_coordinator
    from launch_ros.actions import Node
    from nav_msgs.msg import Path as Centerline
    import rclpy
    from rclpy.qos import DurabilityPolicy, QoSProfile
    from rosgraph_msgs.msg import Clock
    from std_msgs.msg import String
    from visualization_msgs.msg import Marker, MarkerArray

    module, context = launch_context
    context.launch_configurations.update(
        perception='lidar', enable_stereo_camera='true', enable_camera_lidar_fusion='true')
    # The planner works only in its mission. mission_manager says it on each tick.
    mission = String(data=context.launch_configurations['mission'])
    nodes = {n.node_executable: n for n in module._launch_setup(context) if isinstance(n, Node)}
    cones = MarkerArray()
    for cone_id, x, y, namespace in (
            (7, 6., 1.75, 'left_cones'), (8, 6., -1.75, 'right_cones'),
            (9, 9.5, 1.75, 'left_cones'), (10, 9.5, -1.75, 'right_cones')):
        marker = Marker(id=cone_id, ns=namespace, type=Marker.SPHERE)
        marker.header.frame_id, marker.header.stamp.sec = 'map', 10
        marker.pose.position.x, marker.pose.position.y = x, y
        marker.pose.orientation.w = 1.
        marker.scale.x = marker.scale.y = marker.scale.z = .35
        cones.markers.append(marker)
    paths = []
    gates = {(6., 0.), (7.166666667, 0.), (8.333333333, 0.), (9.5, 0.)}

    def arrived():
        return paths and {(round(p.pose.position.x, 9), round(p.pose.position.y, 9))
                          for p in paths[-1].poses} == gates

    with domain_coordinator.domain_id() as domain:
        # A ROS domain on this machine only, so that no other node hears these topics.
        monkeypatch.setenv('ROS_DOMAIN_ID', str(domain))
        monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
        rclpy.init()
        try:
            node = rclpy.create_node('fusion_launch_test')
            latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
            source = node.create_publisher(MarkerArray, '/lhr/sensor/cones_detected', latched)
            clock = node.create_publisher(Clock, '/clock', 10)
            selected = node.create_publisher(String, '/lhr/mission/selected', 10)
            node.create_subscription(Centerline, '/lhr/track/centerline', paths.append, 10)
            source.publish(cones)
            now = Clock()
            now.clock.sec = 10
            with running(nodes['camera_lidar_fusion_cpp'], context, tmp_path) as fusion, \
                    running(nodes['track_builder_cpp'], context, tmp_path) as planner:
                deadline = time.monotonic() + 30.
                while not arrived() and time.monotonic() < deadline:
                    now.clock.nanosec += 10_000_000
                    if now.clock.nanosec == 1_000_000_000:
                        now.clock.sec, now.clock.nanosec = now.clock.sec + 1, 0
                    clock.publish(now)
                    selected.publish(mission)
                    rclpy.spin_once(node, timeout_sec=.01)
                assert fusion.poll() is None and planner.poll() is None
                assert arrived(), f'{len(paths)} paths, the last not on the center of the gates'
                # The planner reads the map of the fusion only, not the source map.
                assert source.get_subscription_count() == 1
        finally:
            rclpy.shutdown()


@pytest.mark.parametrize('infer_orange_sides', [False, True])
def test_confirmed_acceleration_orange_keeps_path_beyond_finish(infer_orange_sides):
    """Confirming finish/exit orange must not turn the finish into a path endpoint."""
    from lhr_camera_lidar_fusion.parity import FusionReplay
    from lhr_track_builder.parity import cone_observations, TrackBuilderAdapter
    from lhr_trackgen.publish_cones import (
        ACCEL_LENGTH_M, cone_kinds, generate_acceleration_track, pairing_width_m)
    from visualization_msgs.msg import Marker, MarkerArray

    fusion = FusionReplay()
    planner = TrackBuilderAdapter({'track_width': pairing_width_m('acceleration')}).core().core
    left, right = generate_acceleration_track()
    left_kinds, right_kinds = cone_kinds('acceleration', left, right)
    source, colors = MarkerArray(), {}
    for points, kinds, side in ((left, left_kinds, 'left_cones'),
                                (right, right_kinds, 'right_cones')):
        for (x, y), kind in zip(points, kinds):
            cone_id = len(source.markers)
            orange = kind.startswith('orange')
            namespace = side if not orange or infer_orange_sides else 'cones'
            marker = Marker(id=cone_id, ns=namespace, type=Marker.SPHERE)
            marker.header.frame_id, marker.header.stamp.sec = 'map', 10
            marker.pose.position.x, marker.pose.position.y = x, y
            marker.pose.orientation.w = 1.
            source.markers.append(marker)
            colors[cone_id] = 'orange' if orange else kind
    fusion.now_ns = 10_000_000_000
    fusion.on_map(source)
    generations = fusion.core.map_history()[-1][2]
    for stamp in (10_000_000_001, 10_000_000_002, 10_000_000_003):
        fusion.core.evidence.observe(colors, stamp, generations)
    fusion.now_ns = 10_300_000_000
    planner.cones(cone_observations(fusion.output_snapshot(classified=True)))
    planner.odom(70., 0., 0.)
    path = planner.tick()
    assert path
    end_x = max(x for x, _ in path)
    assert end_x > ACCEL_LENGTH_M, f'Path stops before finish at x={end_x:.3f}'
    assert (len(planner.left_cones) + len(planner.right_cones)
            + len(planner.unknown_cones)) == len(source.markers)
    assert any(m.ns == 'orange_cones' for m in fusion.output_snapshot().markers)
