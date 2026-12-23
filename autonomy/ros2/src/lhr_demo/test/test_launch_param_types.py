"""Every launch argument reaches its node as the type the node declares."""

from collections import Counter
import importlib.util
import json
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.utilities import evaluate_parameters
from lhr_control.pursuit_node import PurePursuit
from lhr_mission_manager.mission_manager_node import MissionManager
from lhr_perception.lidar_cone_detector import LidarConeDetector
from lhr_sensor_sim.inertial_sim_node import InertialSim
from lhr_sensor_sim.sensor_sim_node import SensorSim
from lhr_sim_kinematic.sim_node import SimKinematic
from lhr_state_estimation.ekf_node import EkfNode
from lhr_trackgen.publish_cones import ConePublisher
import pytest
import rclpy
import yaml

# Executable -> (node class, launch arguments it gets under the same name).
NODES = {
    'publish_cones': (ConePublisher, ['seed', 'track_style', 'num_waypoints']),
    'sensor_sim': (SensorSim, ['fov_deg', 'max_range_m']),
    'sim_node': (SimKinematic, ['init_x', 'init_y', 'init_yaw']),
    'inertial_sim': (InertialSim, ['gyro_bias', 'wheel_scale_error']),
    # The Python node checks the launch values against the shared parameter types.
    'ekf_node_cpp': (EkfNode, ['init_x', 'init_y', 'init_yaw']),
    # The C++ shells are the default (#377, #379). Each declares the Python
    # node's parameters with the same types (its shell gtest pins them), and
    # rclcpp refuses a mistyped override as rclpy does, so the Python node
    # stands in to start.
    'pursuit_node_cpp': (PurePursuit, [
        'lookahead_dist', 'a_lat_max', 'v_min', 'v_max', 'max_accel',
        'max_decel']),
    'mission_manager_cpp': (MissionManager, ['mission', 'auto_go', 'ready_hold_sec']),
}

# Argument -> (command-line text, value the node must see). Each differs from
# both the launch default and the node's own, and every double is written as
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
}

# Conditions pick among these at run time, so the description always holds
# all of them. The plant and estimator nodes come from _launch_sim instead.
TOP_LEVEL = ['vehicle_viz', 'publish_cones', 'sensor_sim', 'track_builder_cpp',
             'pursuit_node_cpp', 'metrics_node', 'mission_manager_cpp', 'lidar_sim',
             'lidar_cone_detector_cpp', 'foxglove_bridge']
PLANT = {'truth': ['sim_node'],
         'ekf': ['sim_node', 'inertial_sim', 'ekf_node_cpp']}

# Launch configurations that between them reach every branch.
CONFIGS = [
    {},
    {'perception': 'lidar', 'estimator': 'ekf'},
    {'plant': 'bobsim', 'estimator': 'ekf'},
]


def _launch(**overrides):
    """Evaluate the launch arguments with overrides; return the nodes."""
    path = Path(__file__).parents[1] / 'launch/mvs_demo.launch.py'
    spec = importlib.util.spec_from_file_location('mvs_demo', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    entities = module.generate_launch_description().entities
    context = LaunchContext()
    for action in entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    # A misspelled or renamed argument would otherwise be silently ignored.
    assert set(overrides) <= set(context.launch_configurations)
    context.launch_configurations.update(overrides)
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


def _exe(context, node):
    """Return the node's executable, resolving a launch switch's substitution."""
    exe = node.node_executable
    if isinstance(exe, str):
        return exe
    return perform_substitutions(context, normalize_to_list_of_substitutions(exe))


def _evaluate(context, nodes, exe):
    """Evaluate the parameters of every node running exe."""
    found = [evaluate_parameters(context, n._Node__parameters)[0]
             for n in nodes if _exe(context, n) == exe]
    assert found, exe
    return found


def _start(node_class, params, names):
    """Start the node on params as ROS would, and read names back."""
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
    assert Counter(_exe(context, n) for n in nodes) == Counter(
        TOP_LEVEL + PLANT[estimator])
    # Per node, not per executable, so no node can hide behind another.
    untyped = [(_exe(context, n), _untyped(n)) for n in nodes]
    assert [(exe, names) for exe, names in untyped if names] == []
    # _launch_sim reads its arguments with perform() and hands over plain
    # values, which the check above cannot see. None of them is text, and
    # the plant really is the one asked for.
    plant = context.launch_configurations['plant']
    for node in nodes:
        executable = _exe(context, node)
        if executable not in PLANT[estimator]:
            continue
        if executable == 'sim_node':
            assert node.node_package == 'lhr_sim_' + plant
        params = evaluate_parameters(context, node._Node__parameters)[0]
        text = [name for name, value in params.items() if isinstance(value, str)]
        assert text == [], executable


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
            assert defaults[arg] != want, f'{arg} override is the node default'
            assert reached[arg] == want, arg
            assert type(reached[arg]) is type(want), arg


def test_pursuit_waits_for_the_mission_manager():
    # The launch always starts mission_manager, so the car must not move
    # before it says DRIVING.
    context, nodes = _launch()
    assert any(_exe(context, n) == 'mission_manager_cpp' for n in nodes)
    (params,) = _evaluate(context, nodes, 'pursuit_node_cpp')
    assert params['wait_for_mission'] is True


@pytest.mark.parametrize('impl, executable', [
    (None, 'mission_manager_cpp'), ('cpp', 'mission_manager_cpp'),
    ('python', 'mission_manager')])
def test_mission_impl_swaps_only_the_executable(impl, executable):
    # The C++ port is the default (#379); both run as mission_manager with
    # the same parameters.
    context, nodes = _launch(**({'mission_impl': impl} if impl else {}))
    (node,) = [n for n in nodes if n.node_package == 'lhr_mission_manager']
    assert _exe(context, node) == executable
    assert node._Node__node_name == 'mission_manager'
    py_context, py_nodes = _launch(mission_impl='python')
    (python,) = [n for n in py_nodes if n.node_package == 'lhr_mission_manager']
    assert (evaluate_parameters(context, node._Node__parameters)
            == evaluate_parameters(py_context, python._Node__parameters))


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('impl, executable', [
    (None, 'track_builder_cpp'), ('python', 'track_builder'), ('cpp', 'track_builder_cpp')])
def test_track_builder_impl_swaps_only_the_executable(perception, impl, executable):
    overrides = {'track_builder_impl': impl} if impl else {}
    context, nodes = _launch(perception=perception, **overrides)
    (node,) = [n for n in nodes if n.node_package == 'lhr_track_builder']
    assert _exe(context, node) == executable
    assert node._Node__node_name == 'track_builder'
    py_context, py_nodes = _launch(perception=perception, track_builder_impl='python')
    (python,) = [n for n in py_nodes if n.node_package == 'lhr_track_builder']
    assert (evaluate_parameters(context, node._Node__parameters)
            == evaluate_parameters(py_context, python._Node__parameters))


@pytest.mark.parametrize('impl, executable', [
    (None, 'pursuit_node_cpp'), ('python', 'pursuit_node'), ('cpp', 'pursuit_node_cpp')])
@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_pursuit_impl_swaps_only_the_executable(perception, impl, executable):
    overrides = {'pursuit_impl': impl} if impl else {}
    context, nodes = _launch(perception=perception, **overrides)
    (node,) = [n for n in nodes if n.node_package == 'lhr_control']
    assert _exe(context, node) == executable
    assert node._Node__node_name == 'pure_pursuit'
    py_context, py_nodes = _launch(perception=perception, pursuit_impl='python')
    (python,) = [n for n in py_nodes if n.node_package == 'lhr_control']
    assert (evaluate_parameters(context, node._Node__parameters)
            == evaluate_parameters(py_context, python._Node__parameters))


@pytest.mark.parametrize('impl, executable', [
    (None, 'ekf_node_cpp'), ('python', 'ekf_node'), ('cpp', 'ekf_node_cpp'),
])
def test_ekf_impl_keeps_the_explicit_start_pose(impl, executable):
    overrides = {'ekf_impl': impl} if impl else {}
    context, nodes = _launch(
        estimator='ekf', start_on_track='false', use_sim_time='false',
        init_x='3', init_y='4', init_yaw='1', **overrides)
    (node,) = [n for n in nodes if n.node_package == 'lhr_state_estimation']
    assert _exe(context, node) == executable
    assert node._Node__node_name == 'ekf_node'
    assert node._Node__remappings == []
    (params,) = _evaluate(context, nodes, executable)
    assert params == {'use_sim_time': False, 'init_x': 3.0, 'init_y': 4.0, 'init_yaw': 1.0}
    assert params['use_sim_time'] is False
    assert all(type(params[name]) is float for name in ('init_x', 'init_y', 'init_yaw'))


def test_ekf_impl_does_not_select_the_estimator():
    _, nodes = _launch(estimator='truth', ekf_impl='cpp')
    assert all(n.node_package != 'lhr_state_estimation' for n in nodes)


@pytest.mark.parametrize('arg', ['track_style', 'mission'])
def test_skidpad_is_refused_and_pointed_at_gazebo(arg):
    # Nothing here starts the skidpad planner: track_builder would pair the
    # figure eight's rings and the mission would never get a layout.
    with pytest.raises(ValueError, match='Gazebo stack only'):
        _launch(**{arg: 'skidpad'})


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('impl, package, executable', [
    (None, 'lhr_lidar_cone_detector', 'lidar_cone_detector_cpp'),
    ('python', 'lhr_perception', 'lidar_cone_detector'),
    ('cpp', 'lhr_lidar_cone_detector', 'lidar_cone_detector_cpp')])
def test_detector_switch_preserves_contract(perception, impl, package, executable):
    overrides = {'detector_impl': impl} if impl else {}
    context, nodes = _launch(perception=perception, **overrides)
    (node,) = [n for n in nodes if n._Node__node_name == 'lidar_cone_detector']
    assert _exe(context, node) == executable
    assert perform_substitutions(
        context, normalize_to_list_of_substitutions(node.node_package)) == package
    assert node.condition.evaluate(context) is (perception == 'lidar')
    assert not node._Node__remappings
    py_context, py_nodes = _launch(perception=perception, detector_impl='python')
    (python,) = [n for n in py_nodes if n._Node__node_name == 'lidar_cone_detector']
    assert (evaluate_parameters(context, node._Node__parameters)
            == evaluate_parameters(py_context, python._Node__parameters))


@pytest.mark.parametrize('impl', ['python', 'cpp'])
@pytest.mark.parametrize('override', [False, True])
def test_detector_defaults_and_typed_overrides(impl, override):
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
    context, nodes = _launch(perception='lidar', detector_impl=impl, **overrides)
    (node,) = [n for n in nodes if n._Node__node_name == 'lidar_cone_detector']
    assert _exe(context, node) == (
        'lidar_cone_detector_cpp' if impl == 'cpp' else 'lidar_cone_detector')
    params = evaluate_parameters(context, node._Node__parameters)[0]
    assert params == expected
    for name, value in expected.items():
        assert type(params[name]) is type(value)
    if impl == 'python':
        # The C++ shell declares the same names and types (its test_detector_shell).
        reached = _start(LidarConeDetector, params, expected)
        assert reached == expected
