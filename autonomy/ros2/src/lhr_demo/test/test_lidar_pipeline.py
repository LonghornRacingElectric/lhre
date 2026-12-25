"""Exercise vendor beams through detection, boundary planning, and control."""

import importlib.util
import math
from pathlib import Path

from geometry_msgs.msg import TransformStamped
from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_control.parity import PursuitAdapter
from lhr_lidar_cone_detector.replay import DetectorReplay
from lhr_lidar_sim.lidar_sim_node import yaw_pitch_roll_to_quat
from lhr_lidar_sim.mid360 import Mid360Config
from lhr_lidar_sim.sensor import Mid360Sensor, MountPose
from lhr_track_builder.parity import TrackBuilderAdapter
from lhr_track_builder_core import UNKNOWN
from lhr_trackgen.publish_cones import generate_autocross_track
from nav_msgs.msg import Odometry
import numpy as np
import pytest
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header


@pytest.mark.parametrize(
    'mode,cloud_only', [('sim', 'false'), ('sim', 'true'), ('lidar', 'false')])
@pytest.mark.parametrize('classify_sides', ['false', 'true'])
def test_launch_selects_exactly_one_cone_source(mode, cloud_only, classify_sides):
    path = Path(__file__).parents[1] / 'launch' / 'mvs_demo.launch.py'
    spec = importlib.util.spec_from_file_location('mvs_launch', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    description = module.generate_launch_description()
    context = LaunchContext()
    context.launch_configurations.update(
        perception=mode, lidar=cloud_only, lidar_classify_sides=classify_sides)
    for action in description.entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    nodes = [action for action in description.entities if isinstance(action, Node)]
    active = {
        node.node_executable: node
        for node in nodes if node.condition is None or node.condition.evaluate(context)
    }
    assert ('sensor_sim' in active) == (mode == 'sim')
    assert ('lidar_cone_detector_cpp' in active) == (mode == 'lidar')
    assert ('lidar_sim' in active) == (mode == 'lidar' or cloud_only == 'true')
    params = evaluate_parameters(context, active['track_builder_cpp']._Node__parameters)
    expected = 'boundary_graph' if mode == 'lidar' else 'boundary'
    assert params[0]['pairing_strategy'] == expected
    metrics = evaluate_parameters(context, active['metrics_node']._Node__parameters)[0]
    assert metrics['timeout_sec'] == 0.0
    context.launch_configurations['timeout_sec'] = '60'
    fresh = module.generate_launch_description()
    metrics_node = next(node for node in fresh.entities
                        if isinstance(node, Node) and node.node_executable == 'metrics_node')
    metrics = evaluate_parameters(context, metrics_node._Node__parameters)[0]
    assert metrics['timeout_sec'] == 60.0
    assert type(metrics['timeout_sec']) is float
    control_params = evaluate_parameters(context, active['pursuit_node_cpp']._Node__parameters)
    assert control_params[0]['closed_path'] == (mode == 'sim')
    assert control_params[0]['v_max'] == (4.0 if mode == 'lidar' else 12.0)


def test_imported_cloud_drives_boundary_path_and_command_without_cone_ids():
    detector = DetectorReplay()
    planning = TrackBuilderAdapter({'pairing_strategy': 'boundary_graph'})
    pursuit = PursuitAdapter({'closed_path': False})
    builder, control = planning.core(), pursuit.core()
    mount = MountPose()   # autonomy.yml: upside down inside the main hoop
    sensor = Mid360Sensor(Mid360Config(range_noise_std_m=0.0), mount, seed=1)
    tf = TransformStamped()
    tf.header.frame_id, tf.child_frame_id = 'base_link', 'lidar'
    tf.header.stamp.sec = 10
    tf.transform.translation.x = mount.x_m
    tf.transform.translation.y = mount.y_m
    tf.transform.translation.z = mount.z_m
    q = yaw_pitch_roll_to_quat(mount.roll_rad, mount.pitch_rad, mount.yaw_rad)
    tf.transform.rotation.x, tf.transform.rotation.y = q[0], q[1]
    tf.transform.rotation.z, tf.transform.rotation.w = q[2], q[3]
    detector.tf_buffer.set_transform(tf, 'test')
    odom = Odometry()
    odom.header.frame_id, odom.child_frame_id = 'map', 'base_link'
    odom.header.stamp.sec = 10
    odom.pose.pose.orientation.w = 1.0
    detector.on_odom(odom)
    builder.feed('odom', planning.decode('odom', odom), 0)
    control.feed('odom', pursuit.decode('odom', odom), 0)
    cones = np.array([[x, y] for x in (6., 8., 10., 12., 14., 16., 18.)
                      for y in (-1.75, 1.75)])
    header = Header(frame_id='lidar')
    for frame in range(40):
        header.stamp.sec = 10 + frame // 10
        header.stamp.nanosec = (frame % 10) * 100000000
        tf.header.stamp = header.stamp
        odom.header.stamp = header.stamp
        detector.tf_buffer.set_transform(tf, 'test')
        detector.on_odom(odom)
        points = sensor.frame(frame / 10., 0., 0., 0., cones)
        detector.on_cloud(point_cloud2.create_cloud_xyz32(header, points))
        detector.process()
    # No side is known, so the planner gets a map of uncoloured cones.
    assert not any(detector.core.cone_sides)
    positions = np.array([cone[:2] for cone in detector.core.cone_map])
    # Far sparse cones need not meet three-point evidence in a 0.5 s window.
    assert 10 <= len(positions) <= len(cones)
    for cone in cones[cones[:, 0] <= 14.]:
        assert np.linalg.norm(positions - cone, axis=1).min() < 0.15
    for position in positions:
        assert np.linalg.norm(cones - position, axis=1).min() < 0.15
    builder.feed('cones', [(UNKNOWN, i, x, y) for i, (x, y) in enumerate(positions)], 0)
    path = [(pose['x'], pose['y']) for pose in builder.tick(0)['centerline']['poses']]
    assert len(path) >= 3
    assert max(abs(y) for _, y in path) < 0.15
    control.feed('centerline', path, 0)
    command = control.tick(0)['cmd']
    assert command['speed'] > 0.0
    assert abs(command['steering_angle']) < 0.1


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('seed', [1, 4])
def test_start_is_on_generated_track_and_manual_start_is_preserved(perception, seed):
    path = Path(__file__).parents[1] / 'launch' / 'mvs_demo.launch.py'
    spec = importlib.util.spec_from_file_location('mvs_spawn_launch', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(perception=perception, seed=str(seed))
    params = evaluate_parameters(context, module._launch_sim(context)[0]._Node__parameters)[0]
    left, right = generate_autocross_track(seed=seed)
    centers = (np.asarray(left) + np.asarray(right)) / 2.
    position = np.array([params['init_x'], params['init_y']])
    assert np.linalg.norm(centers - position, axis=1).min() < 1e-9
    index = int(np.linalg.norm(centers - position, axis=1).argmin())
    tangent = centers[(index + 1) % len(centers)] - centers[index - 1]
    heading = np.array([math.cos(params['init_yaw']), math.sin(params['init_yaw'])])
    assert float(heading @ tangent / np.linalg.norm(tangent)) > 0.999
    context.launch_configurations['start_on_track'] = 'false'
    manual = evaluate_parameters(context, module._launch_sim(context)[0]._Node__parameters)[0]
    assert (manual['init_x'], manual['init_y'], manual['init_yaw']) == (25., 0., 1.5708)


@pytest.mark.parametrize('plant', ['kinematic', 'bobsim', 'fmu'])
def test_estimator_starts_at_resolved_plant_pose(plant):
    """Track spawning must move both the plant and its estimator together."""
    path = Path(__file__).parents[1] / 'launch' / 'mvs_demo.launch.py'
    spec = importlib.util.spec_from_file_location('mvs_ekf_launch', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(
        perception='lidar', estimator='ekf', plant=plant)
    nodes = module._launch_sim(context)
    plant_params = evaluate_parameters(context, nodes[0]._Node__parameters)[0]
    estimator_params = evaluate_parameters(context, nodes[2]._Node__parameters)[0]
    for name in ('init_x', 'init_y', 'init_yaw'):
        assert plant_params[name] == estimator_params[name]
    assert '/lhr/vehicle/odom_truth' in module.RECORDED_TOPICS
    assert '/lhr/sensor/wheel_speeds' in module.RECORDED_TOPICS
    assert '/lhr/vehicle/joint_states' in module.RECORDED_TOPICS


def test_provenance_uses_repository_mount_when_autonomy_mount_has_no_git(tmp_path, monkeypatch):
    """Docker's separate autonomy mount must retain a useful code identity."""
    import subprocess

    path = Path(__file__).parents[1] / 'launch' / 'mvs_demo.launch.py'
    spec = importlib.util.spec_from_file_location('mvs_provenance', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # A fixed time gives a fixed id, and an id that is a number would get more characters.
    monkeypatch.setenv('GIT_AUTHOR_DATE', '2026-01-01T00:00:00Z')
    monkeypatch.setenv('GIT_COMMITTER_DATE', '2026-01-01T00:00:00Z')
    repository = tmp_path / 'repository'
    repository.mkdir()
    subprocess.run(['git', 'init', '-q', str(repository)], check=True)
    subprocess.run(['git', '-C', str(repository), '-c', 'user.name=Test',
                    '-c', 'user.email=test@example.com', 'commit', '-q',
                    '--allow-empty', '-m', 'fixture'], check=True)
    expected = subprocess.check_output(
        ['git', '-C', str(repository), 'rev-parse', '--short', 'HEAD'], text=True).strip()
    module.__file__ = str(tmp_path / 'mounted-launch.py')
    monkeypatch.setenv('LHRE_ROOT', str(repository))
    assert module._git_sha() == expected
    (repository / 'uncommitted').write_text('changed')
    assert module._git_sha() == expected + '-dirty'
