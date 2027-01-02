"""The FMU must own all motion/truth in both Gazebo perception branches."""

import importlib.util
import json
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from launch import LaunchContext
from launch.actions import (
    DeclareLaunchArgument, ExecuteProcess, RegisterEventHandler, SetEnvironmentVariable,
)
from launch.events import Shutdown
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_gazebo.fault_injector import FAULTS, PLANT_ODOM
from lhr_gazebo.fmu_launch import world_spawn
import pytest
import yaml

PKG = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('estimator', ['truth', 'ekf'])
@pytest.mark.parametrize('stereo', ['false', 'true'])
@pytest.mark.parametrize('override', [False, True])
def test_fmu_launch_owns_truth_and_sensor_model(
        perception, estimator, stereo, override, monkeypatch):
    spec = importlib.util.spec_from_file_location('fmu_launch', PKG/'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(PKG))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(plant='fmu', perception=perception, estimator=estimator,
                                         enable_stereo_camera=stereo)
    if override:
        context.launch_configurations.update(fmu_path='/tmp/a.fmu', fmu_pedal_gain='1',
                                             fmu_command_timeout_sec='2', fmu_pose_timeout_sec='9',
                                             fmu_startup_timeout_sec='90',
                                             fmu_step_timeout_sec='45',
                                             fmu_lockstep='false', fmu_step_sec='0.04',
                                             fmu_ebs_heartbeat_timeout_s='1',
                                             imu_noise='true', imu_seed='23', gyro_bias='-0.03',
                                             wheel_scale_error='1.1',
                                             wheel_speed_noise_std='1',
                                             imu_startup_bias='false', safety='true',
                                             fmu_body_motion='false',
                                             fmu_input_ramp='true',
                                             fmu_private_tire='true',
                                             fmu_stuck_tilt_deg='1',
                                             fmu_stuck_tilt_speed_mps='0.2',
                                             fmu_stuck_tilt_hold_s='3')
    actions = module._launch_setup(context)
    from launch.utilities import perform_substitutions
    gazebo = next(a for a in actions if type(a) is ExecuteProcess)
    command = [perform_substitutions(context, arg) for arg in gazebo.cmd]
    assert ('-r' in command) == override
    nodes = {n._Node__node_name: n for n in actions if isinstance(n, Node)}
    assert 'joint_cmd_adapter' not in nodes
    assert 'inertial_sim' not in nodes
    plant = evaluate_parameters(context, nodes['sim_fmu']._Node__parameters)[0]
    nodes['sim_fmu']._perform_substitutions(context)
    remaps = nodes['sim_fmu'].expanded_remapping_rules
    expected_truth = '/lhr/vehicle/odom_truth' if estimator == 'ekf' else '/lhr/vehicle/odom'
    assert ('/lhr/vehicle/odom', expected_truth) in remaps
    assert (('/tf', '/tf_truth') in remaps) == (estimator == 'ekf')
    assert plant['external_clock'] is True and plant['publish_clock'] is False
    assert plant['use_sim_time'] is True
    assert plant['publish_sensors'] is (estimator == 'ekf')
    assert plant['imu_noise'] is override
    assert plant['imu_startup_bias'] is (not override)
    assert plant['imu_seed'] == (23 if override else 1)
    assert plant['gyro_bias'] == (-.03 if override else 0.)
    assert plant['wheel_scale_error'] == (1.1 if override else 1.)
    # A whole number still arrives as a double, and the default is the node's.
    assert plant['wheel_speed_noise_std'] == (1. if override else .05)
    assert type(plant['wheel_speed_noise_std']) is float
    assert plant['update_hz'] == (25. if override else 50.)
    assert plant['pedal_gain'] == (1. if override else .1)
    assert type(plant['pedal_gain']) is float
    assert plant['command_timeout_sec'] == (2. if override else .5)
    # A whole number must still arrive as the double the node declares.
    assert plant['ebs_heartbeat_timeout_s'] == (1. if override else .25)
    assert type(plant['ebs_heartbeat_timeout_s']) is float
    # The plant opens the circuit at the start only for a mission_manager that closes the check.
    mission = evaluate_parameters(context, nodes['mission_manager']._Node__parameters)[0]
    assert plant['shutdown_open_at_start'] is mission['require_shutdown_circuit'] is override
    assert plant['fmu_path'] == ('/tmp/a.fmu' if override else '')
    # The rig rides the body unless asked not to (#460), as the node's own bool.
    assert plant['body_motion'] is (not override)
    # Commands hold over each step unless asked to ramp, as the node's own bool.
    assert plant['input_ramp'] is override
    # The public tire unless asked: the outputs of a private run must not be shared.
    assert plant['private_tire'] is override
    # The stuck-tilt watch's limits, whole numbers too, as the node's doubles.
    watch = ('stuck_tilt_deg', 'stuck_tilt_speed_mps', 'stuck_tilt_hold_s')
    assert tuple(plant[name] for name in watch) == ((1., .2, 3.) if override else (.25, .1, 2.))
    assert all(type(plant[name]) is float for name in watch)
    # Start the real ROS node with an injected plant to verify declared types;
    # this is interface testing, never a substitute physics acceptance run.
    from types import SimpleNamespace
    from lhr_sim_fmu.sim_node import SimFmu
    import rclpy
    built = {}
    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', lambda *a, **k: built.update(k) or
                        SimpleNamespace(provenance={}, time=0., close=lambda: None))
    args = ['--ros-args']
    for name, value in plant.items():
        args.extend(['-p', f'{name}:={json.dumps(value)}'])
    rclpy.init(args=args)
    node = SimFmu()
    try:
        for name in ('pedal_gain', 'command_timeout_sec', 'fmu_path', 'external_clock',
                     'ebs_heartbeat_timeout_s', 'publish_sensors', 'wheel_scale_error',
                     'imu_noise', 'imu_seed', 'gyro_bias', 'wheel_speed_noise_std',
                     'imu_startup_bias', 'body_motion', 'input_ramp', 'private_tire',
                     'stuck_tilt_deg', 'stuck_tilt_speed_mps', 'stuck_tilt_hold_s',
                     'shutdown_open_at_start'):
            assert node.get_parameter(name).value == plant[name]
        assert node._body_motion is plant['body_motion']
        assert built['input_ramp'] is plant['input_ramp']
        assert built['private_tire'] is plant['private_tire']
        watch = node._stuck_tilt
        assert (watch.tilt_deg, watch.speed_mps, watch.hold_s) == (
            plant['stuck_tilt_deg'], plant['stuck_tilt_speed_mps'], plant['stuck_tilt_hold_s'])
        assert node._loop.heartbeat_timeout_s == plant['ebs_heartbeat_timeout_s']
        assert node._sensor_model.wheel_std == plant['wheel_speed_noise_std']
        if override and estimator == 'ekf':
            # Noise on, startup bias off: white noise and the explicit offset only.
            assert node._sensor_model.gyro_std > 0.
            assert node._sensor_model.accel_bias.tolist() == [0., 0., 0.]
            assert node._sensor_model.gyro_bias.tolist() == [0., 0., -.03]
        assert node._timer.is_canceled()
        publishers = dict(node.get_publisher_names_and_types_by_node('sim_fmu', '/'))
        assert publishers['/lhr/vehicle/steering_measured'] == ['sensor_msgs/msg/JointState']
        # The viewer's joints, in both estimator modes, on their own topic (#454).
        assert publishers['/lhr/vehicle/joint_states'] == ['sensor_msgs/msg/JointState']
        # The body pose Gazebo's rig and the caster ride on (#460), also never TF.
        assert publishers['/lhr/sim/body_pose'] == ['nav_msgs/msg/Odometry']
        # The gate's stuck-tilt count, latched from startup.
        assert publishers['/lhr/sim/stuck_tilt'] == ['std_msgs/msg/String']
        assert publishers.get('/lhr/imu/data') == (
            ['sensor_msgs/msg/Imu'] if estimator == 'ekf' else None)
        assert publishers.get('/lhr/sensor/wheel_speeds') == (
            ['sensor_msgs/msg/JointState'] if estimator == 'ekf' else None)
    finally:
        node.destroy_node()
        rclpy.shutdown()
    pose = evaluate_parameters(context, nodes['fmu_pose']._Node__parameters)[0]
    assert pose['request_timeout_sec'] == (9. if override else 5.)
    assert pose['startup_timeout_sec'] == (90. if override else 60.)
    assert pose['step_timeout_sec'] == (45. if override else 30.)
    assert pose['lockstep'] is (not override)
    assert pose['step_sec'] == (.04 if override else .02)
    assert pose['physics_step_sec'] == .001
    from lhr_gazebo.fmu_pose import FmuPose
    args = ['--ros-args']
    for name, value in pose.items():
        args.extend(['-p', f'{name}:={json.dumps(value)}'])
    rclpy.init(args=args)
    pose_node = FmuPose()
    try:
        for name in ('lockstep', 'step_sec', 'physics_step_sec', 'request_timeout_sec',
                     'startup_timeout_sec', 'step_timeout_sec', 'lidar_topic', 'truth_topic'):
            assert pose_node.get_parameter(name).value == pose[name]
    finally:
        pose_node.destroy_node()
        rclpy.shutdown()
    # The rig follows the plant's body pose in every estimator mode, never the
    # driving odometry.
    assert pose['truth_topic'] == '/lhr/sim/body_pose'
    metrics = evaluate_parameters(context, nodes['metrics_node']._Node__parameters)[0]
    assert metrics['plant'] == 'fmu' and metrics['fmu_pedal_gain'] == plant['pedal_gain']
    assert metrics['fmu_input_ramp'] is plant['input_ramp']
    assert metrics['fmu_private_tire'] is plant['private_tire']
    assert metrics['imu_noise'] is (override and estimator == 'ekf')
    assert metrics['imu_seed'] == plant['imu_seed']
    assert metrics['gyro_bias'] == (plant['gyro_bias'] if estimator == 'ekf' else 0.)
    bridge = evaluate_parameters(context, nodes['ros_gz_bridge']._Node__parameters)[0]
    mappings = yaml.safe_load(Path(bridge['config_file']).read_text())
    assert {m['ros_topic_name'] for m in mappings} == {
        '/clock', '/lhr/lidar/points', '/lhr/sim/render_pose'}
    for action in actions:
        if isinstance(action, SetEnvironmentVariable):
            action.execute(context)
    assert context.environment['GZ_PARTITION']
    model_path = Path(context.environment['GZ_SIM_RESOURCE_PATH'].split(os.pathsep)[0])
    model = ET.parse(model_path/'fsae_vehicle/model.sdf')
    assert model.findtext('model/static') == 'true'
    assert len(model.findall(".//sensor[@type='camera']")) == (2 if stereo == 'true' else 0)
    for action in actions:
        if isinstance(action, RegisterEventHandler):
            # Only run the cleanup handler; process-exit guards need a process event.
            from launch.event_handlers import OnShutdown
            if isinstance(action.event_handler, OnShutdown):
                action.event_handler.handle(Shutdown(reason='test'), context)


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_gate_stack_noise_reaches_the_fmu_sensor_model(perception, monkeypatch):
    """The gated runs' IMU noise and wheel noise arrive at sim_fmu, not just at launch."""
    stack = Path(__file__).resolve().parents[4]/'testing/tools/gate/stack.args'
    args = dict(line.split(':=', 1) for line in (
        raw.split('#', 1)[0].strip() for raw in stack.read_text().splitlines()) if line)
    if perception == 'sim':
        # The sim branch cannot take the Mid-360 or fusion; the sensors are the same.
        args = {**args, 'perception': 'sim', 'lidar_source': 'gazebo',
                'enable_stereo_camera': 'false', 'enable_camera_lidar_fusion': 'false'}
    spec = importlib.util.spec_from_file_location('gate_noise', PKG/'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(PKG))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    assert set(args) <= set(context.launch_configurations)
    context.launch_configurations.update(args, imu_seed='41')
    actions = module._launch_setup(context)
    nodes = {n._Node__node_name: n for n in actions if isinstance(n, Node)}
    plant = evaluate_parameters(context, nodes['sim_fmu']._Node__parameters)[0]
    assert plant['publish_sensors'] is True and plant['imu_noise'] is True
    assert plant['imu_seed'] == 41 and plant['wheel_speed_noise_std'] == .05
    assert plant['imu_startup_bias'] is False
    from types import SimpleNamespace
    from lhr_sim_fmu.sim_node import SimFmu
    import rclpy
    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', lambda *a, **k: SimpleNamespace(
        provenance={}, time=0., close=lambda: None))
    ros_args = ['--ros-args']
    for name, value in plant.items():
        ros_args.extend(['-p', f'{name}:={json.dumps(value)}'])
    rclpy.init(args=ros_args)
    node = SimFmu()
    try:
        model = node._sensor_model
        assert model.wheel_std == .05
        assert model.gyro_std > 0. and model.accel_std > 0.
        # No startup bias until the EKF estimates it (#87).
        assert not model.gyro_bias.any() and not model.accel_bias.any()
    finally:
        node.destroy_node()
        rclpy.shutdown()


def test_spawn_is_the_saved_world_pose():
    world, pose = world_spawn(PKG/'worlds/autocross_seed1.sdf')
    assert world == 'fsae_world'
    assert pose == pytest.approx((18.1095, -14.7442, .9405))


@pytest.mark.parametrize(('fault', 'estimator'), [
    (fault, estimator)
    for fault, kind in FAULTS.items()
    for estimator in ('truth', 'ekf')
    if ('estimator', 'ekf') not in kind.needs or estimator == 'ekf'
])
@pytest.mark.parametrize('lidar_source', ['gazebo', 'mid360'])
def test_fmu_fault_routing_preserves_truth_and_rendered_sensor_stream(
        fault, estimator, lidar_source, monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location(
        'fault_launch', PKG/'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(PKG))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(
        plant='fmu', perception='lidar', estimator=estimator, fault=fault,
        lidar_source=lidar_source, enable_stereo_camera='true',
        enable_camera_lidar_fusion='true', safety='true')
    if fault.startswith('phone_'):
        keys = tmp_path/'phones.txt'
        keys.touch()
        context.launch_configurations.update(
            phone_estop='true', phone_estop_max_age_ms='1000', phone_estop_keys=str(keys),
            auto_go='false')
    actions = module._launch_setup(context)
    nodes = {n._Node__node_name: n for n in actions if isinstance(n, Node)}

    def remaps(name):
        node = nodes[name]
        node._perform_substitutions(context)
        return dict(node.expanded_remapping_rules or [])

    truth = ('/lhr/vehicle/odom_truth' if estimator == 'ekf' else
             '/lhr/vehicle/odom_raw' if fault.startswith('odom_') else '/lhr/vehicle/odom')
    assert remaps('sim_fmu')['/lhr/vehicle/odom'] == truth
    kind = FAULTS[fault]
    assert remaps('fault_injector')[PLANT_ODOM] == truth
    if kind.process:
        # pkill -f matches the pattern anywhere in the installed command line, so
        # mission_kill finds mission_manager_cpp, the launch default (#379), too.
        assert any(re.search(kind.process, f'lib/{node.node_package}/{node.node_executable}')
                   for node in nodes.values())
    elif fault == 'steer_freeze':
        assert remaps('sim_fmu')['/lhr/vehicle/cmd'] == '/lhr/vehicle/cmd_actuated'
        assert 'joint_cmd_adapter' not in nodes
    elif fault.startswith('odom_'):
        assert remaps('ekf_node' if estimator == 'ekf' else 'sim_fmu')[kind.dst] == kind.src
    elif fault.startswith('phone_') or fault == 'remote_stop':
        assert (kind.src, kind.dst) == (None, None)  # nothing to reroute
    else:
        lidar = 'lidar_sim' if lidar_source == 'mid360' else 'ros_gz_bridge'
        producer = {
            'imu_drop': 'sim_fmu',
            'wheel_drop': 'sim_fmu',
            'cmd_nan': 'pure_pursuit',
            'lidar_drop': lidar,
            'lidar_blind': lidar,
            'lidar_old': lidar,
        }[fault]
        assert remaps(producer)[kind.dst] == kind.src
    pose = evaluate_parameters(context, nodes['fmu_pose']._Node__parameters)[0]
    # The rig and the caster render the plant's body pose, which no fault reroutes.
    assert pose['truth_topic'] == '/lhr/sim/body_pose'
    cloud = '/lhr/lidar/gazebo_points' if lidar_source == 'mid360' else '/lhr/lidar/points'
    if fault.startswith('lidar_') and lidar_source == 'gazebo':
        cloud = kind.src
    assert pose['lidar_topic'] == cloud
    assert remaps('ros_gz_bridge').get('/lhr/lidar/points', '/lhr/lidar/points') == cloud
    if lidar_source == 'mid360':
        assert remaps('lidar_sim')['/lhr/vehicle/odom'] == '/lhr/sim/body_pose'
    for action in actions:
        if isinstance(action, RegisterEventHandler):
            from launch.event_handlers import OnShutdown
            if isinstance(action.event_handler, OnShutdown):
                action.event_handler.handle(Shutdown(reason='test'), context)


@pytest.mark.parametrize('pose,match', [
    ('0 0 0 0 0 0', 'world-relative'),
    ('0 0 1 0 0 0', 'planar'),
    ('0 0 0 0.1 0 0', 'planar'),
    ('nan 0 0 0 0 0', 'Invalid'),
    ('0 0', 'Invalid'),
])
def test_invalid_world_spawn_is_rejected(tmp_path, pose, match):
    relative = ' relative_to="track"' if match == 'world-relative' else ''
    world = tmp_path/'world.sdf'
    world.write_text('<sdf><world name="test"><include><uri>model://fsae_vehicle</uri>'
                     f'<pose{relative}>{pose}</pose></include></world></sdf>')
    with pytest.raises(ValueError, match=match):
        world_spawn(world)


def test_fractional_physics_step_is_rejected(monkeypatch):
    from lhr_gazebo.fmu_launch import fmu_actions
    context = LaunchContext()
    context.launch_configurations['fmu_step_sec'] = '0.0205'
    with pytest.raises(ValueError, match='multiple of the world physics step'):
        fmu_actions(context, PKG/'worlds/autocross_seed1.sdf', '/truth', False, {})


def test_fmu_imu_dropout_routes_the_model_publisher(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        'imu_fault_launch', PKG/'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(PKG))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(
        plant='fmu', perception='lidar', estimator='ekf', fault='imu_drop',
        lidar_source='mid360', enable_stereo_camera='true',
        enable_camera_lidar_fusion='true', safety='true')
    actions = module._launch_setup(context)
    nodes = {n._Node__node_name: n for n in actions if isinstance(n, Node)}
    plant = nodes['sim_fmu']
    plant._perform_substitutions(context)
    assert ('/lhr/imu/data', '/lhr/imu/data_raw') in (plant.expanded_remapping_rules or [])
    for action in actions:
        if isinstance(action, RegisterEventHandler):
            from launch.event_handlers import OnShutdown
            if isinstance(action.event_handler, OnShutdown):
                action.event_handler.handle(Shutdown(reason='test'), context)


def test_fmu_launch_preserves_requested_transport_partition(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        'partition_launch', PKG/'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(PKG))
    monkeypatch.setenv('GZ_PARTITION', 'operator-selected')
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations['plant'] = 'fmu'
    actions = module._launch_setup(context)
    for action in actions:
        if isinstance(action, SetEnvironmentVariable):
            action.execute(context)
    assert context.environment['GZ_PARTITION'] == 'operator-selected'
    for action in actions:
        if isinstance(action, RegisterEventHandler):
            from launch.event_handlers import OnShutdown
            if isinstance(action.event_handler, OnShutdown):
                action.event_handler.handle(Shutdown(reason='test'), context)
