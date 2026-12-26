"""Every launch argument reaches its node as the type the node declares."""

from collections import Counter
import importlib.util
import json
from pathlib import Path
import subprocess

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.utilities import evaluate_parameters
from lhr_cpp import component
from lhr_sensor_sim.inertial_sim_node import InertialSim
from lhr_sensor_sim.sensor_sim_node import SensorSim
from lhr_sim_kinematic.sim_node import SimKinematic
from lhr_trackgen.publish_cones import ConePublisher
import pytest
import rclpy
import yaml

# Executable -> (a Python node class or a C++ component's package, launch
# arguments it gets under the same name).
NODES = {
    'publish_cones': (ConePublisher, ['seed', 'track_style', 'num_waypoints']),
    'sensor_sim': (SensorSim, ['fov_deg', 'max_range_m']),
    'sim_node': (SimKinematic, ['init_x', 'init_y', 'init_yaw']),
    'inertial_sim': (InertialSim, ['gyro_bias', 'wheel_scale_error']),
    'ekf_node_cpp': ('lhr_state_estimation', ['init_x', 'init_y', 'init_yaw']),
    'pursuit_node_cpp': ('lhr_control', [
        'lookahead_dist', 'a_lat_max', 'v_min', 'v_max', 'max_accel',
        'max_decel']),
    'mission_manager_cpp': ('lhr_mission_manager', [
        'mission', 'auto_go', 'ready_hold_sec', 'autocross_finish_m', 'keep_lapping']),
}

# Argument -> (command-line text, value the node must see). Each differs from
# both the launch default and the node's own (auto_go cannot), and every double is written as
# a whole number: untyped, "8" arrived as an INTEGER and killed the node (#130).
OVERRIDES = {
    'seed': ('7', 7),
    'track_style': ('oval', 'oval'),
    'num_waypoints': ('12', 12),
    'fov_deg': ('360', 360.0),
    'max_range_m': ('30', 30.0),
    'init_x': ('3', 3.0),
    'init_y': ('4', 4.0),
    'init_yaw': ('1', 1.0),
    'gyro_bias': ('1', 1.0),
    'wheel_scale_error': ('2', 2.0),
    'lookahead_dist': ('6', 6.0),
    'a_lat_max': ('4', 4.0),
    'v_min': ('3', 3.0),
    'v_max': ('8', 8.0),
    'max_accel': ('3', 3.0),
    'max_decel': ('4', 4.0),
    'mission': ('inspection', 'inspection'),
    'auto_go': ('false', False),
    'ready_hold_sec': ('0', 0.0),
    'autocross_finish_m': ('8', 8.0),
    'keep_lapping': ('true', True),
}

# Conditions pick among these at run time, so the description always holds
# all of them. The plant and estimator nodes come from _launch_sim instead.
TOP_LEVEL = ['vehicle_viz', 'publish_cones', 'sensor_sim', 'track_builder_cpp',
             'pursuit_node_cpp', 'metrics_node', 'mission_manager_cpp', 'lidar_sim',
             'lidar_cone_detector_cpp', 'foxglove_bridge']
PLANT = {'truth': ['sim_node'],
         'ekf': ['sim_node', 'inertial_sim', 'ekf_node_cpp']}
# On the FMU plant, _launch_sim also starts the node that draws the moving car.
VIEWER = {'kinematic': [], 'fmu': ['vehicle_scene']}

# Launch configurations that between them reach every branch.
CONFIGS = [
    {},
    {'perception': 'lidar', 'estimator': 'ekf'},
    {'plant': 'fmu', 'estimator': 'ekf'},
]


def _launch(**overrides):
    """Evaluate the launch arguments with overrides; return the nodes."""
    path = Path(__file__).parents[1] / 'launch/mvs_demo.launch.py'
    spec = importlib.util.spec_from_file_location('mvs_demo', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    entities = module.generate_launch_description().entities
    context = LaunchContext()
    # As on a command line: first, because some defaults depend on other arguments.
    context.launch_configurations.update(overrides)
    declared = [a for a in entities if isinstance(a, DeclareLaunchArgument)]
    for action in declared:
        action.execute(context)
    # A misspelled or renamed argument would otherwise be silently ignored.
    assert set(overrides) <= {action.name for action in declared}
    nodes = [a for a in entities if isinstance(a, Node)]
    nodes += [a for a in module._launch_sim(context) if isinstance(a, Node)]
    return context, nodes


def _uses_argument(value):
    if isinstance(value, LaunchConfiguration):
        return True
    if isinstance(value, (list, tuple)):
        return any(_uses_argument(v) for v in value)
    return False


def _untyped(node):
    """Return the node's parameters fed by a bare LaunchConfiguration."""
    names = []
    for params in node._Node__parameters:
        if not isinstance(params, dict):
            continue  # a parameter file
        for name, value in params.items():
            if isinstance(value, ParameterValue):
                if getattr(value, 'value_type', None) is not None:
                    continue
                value = value.value
            if _uses_argument(value):
                names.append(name if isinstance(name, str) else ''.join(
                    getattr(s, 'text', '?') for s in name))
    return names


def _evaluate(context, nodes, exe):
    """Evaluate the parameters of every node running exe."""
    found = [evaluate_parameters(context, n._Node__parameters)[0]
             for n in nodes if n.node_executable == exe]
    assert found, exe
    return found


def _start(node_class, params, names):
    """Start the node on params as ROS would, and read names back."""
    if isinstance(node_class, str):
        started = component.start(node_class, params).parameters
        return {name: started[name] for name in names}
    ros_args = ['--ros-args']
    for name, value in params.items():
        ros_args.extend(['-p', f'{name}:={json.dumps(value)}'])
    rclpy.init(args=ros_args)
    node = None
    try:
        node = node_class()
        return {name: node.get_parameter(name).value for name in names}
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.shutdown()


@pytest.mark.parametrize('full, expected', [
    ('3250e76' + '12b' + 30 * '0', '3250e7612b'),  # 3.25e79 for ROS
    ('0123489' + 'c' + 32 * '0', '0123489c'),  # 123489.0 for ROS
    ('1234567' + 'e' + 32 * '0', '1234567e'),
    ('e123456' + 33 * '0', 'e123456'),
])
def test_ros_reads_the_commit_id_as_text(full, expected, monkeypatch, tmp_path):
    """Send the id through a parameter file, as launch does. A type in launch has no effect."""
    def git(command, **_):
        return '' if 'status' in command else full[:7] if '--short' in command else full

    monkeypatch.setattr(subprocess, 'check_output', git)
    context, nodes = _launch()
    params = _evaluate(context, nodes, 'metrics_node')[0]
    path = tmp_path / 'params.yaml'
    path.write_text(yaml.dump({'/**': {'ros__parameters': {'git_sha': params['git_sha']}}}))
    rclpy.init(args=['--ros-args', '--params-file', str(path)])
    try:
        node = rclpy.create_node('reader', automatically_declare_parameters_from_overrides=True)
        assert node.get_parameter('git_sha').value == expected
        node.destroy_node()
    finally:
        rclpy.shutdown()


def test_untyped_check_catches_a_bare_argument():
    def node(value):
        return Node(package='p', executable='e', parameters=[{'x': value}])

    assert _untyped(node(LaunchConfiguration('v_max'))) == ['x']
    assert _untyped(node(ParameterValue(
        LaunchConfiguration('v_max'), value_type=float))) == []
    assert _untyped(node(1.0)) == []


@pytest.mark.parametrize('config', CONFIGS)
def test_every_forwarded_argument_is_typed(config):
    context, nodes = _launch(**config)
    estimator = context.launch_configurations['estimator']
    plant = context.launch_configurations['plant']
    assert Counter(n.node_executable for n in nodes) == Counter(
        TOP_LEVEL + PLANT[estimator] + VIEWER[plant])
    # Per node, not per executable, so no node can hide behind another.
    untyped = [(n.node_executable, _untyped(n)) for n in nodes]
    assert [(exe, names) for exe, names in untyped if names] == []
    # _launch_sim reads its arguments with perform() and hands over plain
    # values, which the check above cannot see. Only the path of the FMU is
    # text, and the plant really is the one asked for.
    for node in nodes:
        executable = node.node_executable
        if executable not in PLANT[estimator]:
            continue
        if executable == 'sim_node':
            assert node.node_package == 'lhr_sim_' + plant
        params = evaluate_parameters(context, node._Node__parameters)[0]
        text = [name for name, value in params.items() if isinstance(value, str)]
        path = ['fmu_path'] if (plant, executable) == ('fmu', 'sim_node') else []
        assert text == path, executable


@pytest.mark.parametrize('spelling', ['True', '1'])
def test_sim_time_reaches_the_plant_as_the_other_nodes_read_it(spelling):
    # Compared against 'true', these left the plant off /clock while every
    # node typed through _b waited on it.
    context, nodes = _launch(use_sim_time=spelling, estimator='ekf')
    (sim,) = _evaluate(context, nodes, 'sim_node')
    assert sim['publish_clock'] is True
    for exe in ('inertial_sim', 'ekf_node_cpp'):
        (params,) = _evaluate(context, nodes, exe)
        assert params['use_sim_time'] is True, exe


def test_defaults_are_unchanged():
    # Untyped, launch_ros YAML-parsed each default; the types must agree.
    # The EKF branch is the one that starts every node class below.
    # Raw init arguments are forwarded only in explicit manual-spawn mode.
    context, nodes = _launch(estimator='ekf', start_on_track='false')
    for exe, (_, args) in NODES.items():
        for params in _evaluate(context, nodes, exe):
            for arg in args:
                expected = yaml.safe_load(context.launch_configurations[arg])
                assert params[arg] == expected, arg
                assert type(params[arg]) is type(expected), arg
                assert OVERRIDES[arg][1] != expected, \
                    f'{arg} override is the default'


@pytest.mark.parametrize('exe', sorted(NODES))
def test_overrides_start_the_node_with_their_types(exe):
    context, nodes = _launch(
        estimator='ekf', start_on_track='false',
        **{arg: text for arg, (text, _) in OVERRIDES.items()})
    node_class, args = NODES[exe]
    defaults = _start(node_class, {}, args)
    for params in _evaluate(context, nodes, exe):
        for arg in args:
            assert params[arg] == OVERRIDES[arg][1], arg
            assert type(params[arg]) is type(OVERRIDES[arg][1]), arg
        reached = _start(node_class, params, args)
        for arg in args:
            want = OVERRIDES[arg][1]
            # auto_go is on in the launch and off in the node, so no value
            # differs from both. The next test shows that it arrives.
            if arg != 'auto_go':
                assert defaults[arg] != want, f'{arg} override is the node default'
            assert reached[arg] == want, arg
            assert type(reached[arg]) is type(want), arg


def test_the_launch_starts_with_no_go_and_the_node_alone_does_not():
    # A car launch file that forgets auto_go must wait for a person's go.
    context, nodes = _launch()
    (params,) = _evaluate(context, nodes, 'mission_manager_cpp')
    assert _start('lhr_mission_manager', params, ['auto_go']) == {'auto_go': True}
    assert _start('lhr_mission_manager', {}, ['auto_go']) == {'auto_go': False}


def test_pursuit_waits_for_the_mission_manager():
    # The launch always starts mission_manager, so the car must not move
    # before it says DRIVING.
    context, nodes = _launch()
    assert any(n.node_executable == 'mission_manager_cpp' for n in nodes)
    (params,) = _evaluate(context, nodes, 'pursuit_node_cpp')
    assert params['wait_for_mission'] is True


def _start_launched(context, nodes, package, executable):
    """Start a launched component on its own parameters, and check its launch entry."""
    (node,) = [n for n in nodes if n.node_package == package]
    assert node.node_executable == executable
    assert not node._Node__remappings
    (params,) = evaluate_parameters(context, node._Node__parameters)
    started = component.start(package, params)
    # The launch file's name replaces the component's own, so they must match.
    assert started.name == f'/{node._Node__node_name}'
    return started


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_mission_manager_starts_on_its_launch_parameters(perception):
    context, nodes = _launch(perception=perception)
    started = _start_launched(context, nodes, 'lhr_mission_manager', 'mission_manager_cpp')
    assert started.name == '/mission_manager'
    assert started.parameters['mission'] == 'autocross'


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_track_builder_starts_on_its_launch_parameters(perception):
    context, nodes = _launch(perception=perception)
    started = _start_launched(context, nodes, 'lhr_track_builder', 'track_builder_cpp')
    assert started.name == '/track_builder'
    assert started.parameters['pairing_strategy'] == (
        'boundary_graph' if perception == 'lidar' else 'boundary')


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_pursuit_starts_on_its_launch_parameters(perception):
    context, nodes = _launch(perception=perception)
    started = _start_launched(context, nodes, 'lhr_control', 'pursuit_node_cpp')
    assert started.name == '/pure_pursuit'
    assert started.parameters['closed_path'] is (perception == 'sim')
    assert started.parameters['v_max'] == (4.0 if perception == 'lidar' else 12.0)


def test_ekf_keeps_the_explicit_start_pose():
    context, nodes = _launch(
        estimator='ekf', start_on_track='false', use_sim_time='false',
        init_x='3', init_y='4', init_yaw='1')
    started = _start_launched(context, nodes, 'lhr_state_estimation', 'ekf_node_cpp')
    assert started.name == '/ekf_node'
    (params,) = _evaluate(context, nodes, 'ekf_node_cpp')
    assert params == {'use_sim_time': False, 'init_x': 3.0, 'init_y': 4.0, 'init_yaw': 1.0}
    assert params['use_sim_time'] is False
    for name in ('init_x', 'init_y', 'init_yaw'):
        assert type(params[name]) is float
        assert started.parameters[name] == params[name]


def test_truth_estimator_starts_no_ekf():
    _, nodes = _launch(estimator='truth')
    assert all(n.node_package != 'lhr_state_estimation' for n in nodes)


@pytest.mark.parametrize('arg', ['track_style', 'mission'])
def test_skidpad_is_refused_and_pointed_at_gazebo(arg):
    # Nothing here starts the skidpad planner: track_builder would pair the
    # figure eight's rings and the mission would never get a layout.
    with pytest.raises(ValueError, match='Gazebo stack only'):
        _launch(**{arg: 'skidpad'})


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_detector_starts_on_its_launch_parameters(perception):
    context, nodes = _launch(perception=perception)
    started = _start_launched(
        context, nodes, 'lhr_lidar_cone_detector', 'lidar_cone_detector_cpp')
    assert started.name == '/lidar_cone_detector'
    assert '/lhr/sensor/cones_detected' in started.publishers
    (node,) = [n for n in nodes if n.node_package == 'lhr_lidar_cone_detector']
    assert node.condition.evaluate(context) is (perception == 'lidar')


@pytest.mark.parametrize('override', [False, True])
def test_detector_defaults_and_typed_overrides(override):
    expected = {
        'use_sim_time': True, 'max_range': 20.0, 'classify_sides': False,
        'stack_window_sec': 0.5, 'min_cluster_points': 3, 'ground_z_min': 0.05,
    }
    overrides = {}
    if override:
        expected.update(use_sim_time=False, max_range=30.0, classify_sides=True,
                        stack_window_sec=1.0, min_cluster_points=2, ground_z_min=0.15)
        overrides = {
            'use_sim_time': 'false', 'max_range_m': '30', 'lidar_classify_sides': 'true',
            'stack_window_sec': '1', 'min_cluster_points': '2', 'ground_z_min': '0.15',
        }
    context, nodes = _launch(perception='lidar', **overrides)
    (node,) = [n for n in nodes if n._Node__node_name == 'lidar_cone_detector']
    assert node.node_executable == 'lidar_cone_detector_cpp'
    params = evaluate_parameters(context, node._Node__parameters)[0]
    assert params == expected
    for name, value in expected.items():
        assert type(params[name]) is type(value)
    # The starter keeps the node off a simulated clock that is not running.
    del expected['use_sim_time']
    assert _start('lhr_lidar_cone_detector', params, expected) == expected
