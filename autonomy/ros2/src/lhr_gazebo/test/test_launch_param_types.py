"""Every launch argument reaches its node as the type the node declares."""

from collections import Counter
import importlib.util
import json
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.utilities import evaluate_parameters
from lhr_cpp import component
from lhr_sensor_sim.inertial_sim_node import InertialSim
from lhr_sensor_sim.sensor_sim_node import SensorSim
from lhr_trackgen.publish_cones import ConePublisher
import pytest
import rclpy
import yaml

# Executable -> (a Python node class or a C++ component's package, launch
# arguments it gets under the same name).
NODES = {
    'pursuit_node_cpp': ('lhr_control', [
        'lookahead_dist', 'lookahead_min', 'lookahead_curvature_gain',
        'a_lat_max', 'v_min', 'v_max', 'max_accel', 'max_decel']),
    'mission_manager_cpp': ('lhr_mission_manager', [
        'mission', 'auto_go', 'ready_hold_sec', 'autocross_finish_m', 'keep_lapping']),
    'inertial_sim': (InertialSim, ['wheel_scale_error', 'wheel_speed_noise_std']),
    'publish_cones': (ConePublisher, ['seed', 'track_style', 'num_waypoints',
                                      'width_m', 'cone_spacing_m']),
    'sensor_sim': (SensorSim, ['fov_deg', 'max_range_m']),
}

# Argument -> (command-line text, value the node must see). Each differs from
# both the launch default and the node's own (auto_go cannot), and every double is written as
# a whole number: untyped, "8" arrived as an INTEGER and killed the node (#130).
OVERRIDES = {
    'lookahead_dist': ('6', 6.0),
    'lookahead_min': ('3', 3.0),
    'lookahead_curvature_gain': ('4', 4.0),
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
    'gyro_bias': ('1', 1.0),
    'wheel_scale_error': ('2', 2.0),
    'wheel_speed_noise_std': ('1', 1.0),
    'seed': ('7', 7),
    'track_style': ('oval', 'oval'),
    'num_waypoints': ('12', 12),
    'width_m': ('4', 4.0),
    'cone_spacing_m': ('3', 3.0),
    'fov_deg': ('360', 360.0),
    'max_range_m': ('30', 30.0),
}

ALWAYS = ['parameter_bridge', 'joint_cmd_adapter', 'pursuit_node_cpp',
          'mission_manager_cpp', 'metrics_node']
EKF = ['inertial_sim', 'ekf_node_cpp']
SAFETY = ['safety_node_cpp', 'fault_injector']

# Every branch that adds nodes, with the executables it must start, so a
# renamed flag cannot quietly drop a branch from the coverage check.
CONFIGS = [
    ({'perception': 'sim', 'estimator': 'truth'},
     ALWAYS + ['publish_cones', 'sensor_sim', 'track_builder_cpp']),
    ({'perception': 'sim', 'estimator': 'ekf', 'safety': 'true',
      'fault': 'cmd_nan'},
     ALWAYS + EKF + SAFETY + ['publish_cones', 'sensor_sim', 'track_builder_cpp']),
    ({'perception': 'lidar', 'estimator': 'truth',
      'lidar_classify_sides': 'true'},
     ALWAYS + ['lidar_cone_detector_cpp', 'track_builder_cpp']),
    ({'perception': 'lidar', 'estimator': 'ekf', 'safety': 'true',
      'fault': 'lidar_drop', 'enable_stereo_camera': 'true',
      'enable_camera_color_classifier': 'true'},
     ALWAYS + EKF + SAFETY + ['lidar_cone_detector_cpp', 'track_builder_cpp',
                              'parameter_bridge', 'static_transform_publisher',
                              'camera_color_classifier_cpp']),
]


def _launch(monkeypatch, **overrides):
    """Evaluate the launch file with its declared defaults plus overrides."""
    pkg = Path(__file__).parents[1]
    spec = importlib.util.spec_from_file_location(
        'gazebo_param_types', pkg / 'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # A real world, since lidar_source:=mid360 reads it.
    world = str(pkg / 'worlds/autocross_seed1.sdf')
    monkeypatch.setattr(module, '_find_world', lambda context: world)
    monkeypatch.setattr(module, 'get_package_share_directory',
                        lambda package: str(pkg))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    # A misspelled or renamed argument would otherwise be silently ignored.
    assert set(overrides) <= set(context.launch_configurations)
    context.launch_configurations.update(overrides)
    nodes = [a for a in module._launch_setup(context) if isinstance(a, Node)]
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


def _evaluate(context, nodes):
    """Evaluate the parameters of the NODES executables, one node each."""
    found = [n for n in nodes if n.node_executable in NODES]
    assert sorted(n.node_executable for n in found) == sorted(NODES)
    return {n.node_executable: evaluate_parameters(context, n._Node__parameters)[0]
            for n in found}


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


def test_untyped_check_catches_a_bare_argument():
    def node(value):
        return Node(package='p', executable='e', parameters=[{'x': value}])

    assert _untyped(node(LaunchConfiguration('v_max'))) == ['x']
    assert _untyped(node(ParameterValue(
        LaunchConfiguration('v_max'), value_type=float))) == []
    assert _untyped(node(1.0)) == []


@pytest.mark.parametrize('config, expected', CONFIGS)
def test_every_forwarded_argument_is_typed(monkeypatch, config, expected):
    context, nodes = _launch(monkeypatch, **config)
    started = Counter(n.node_executable for n in nodes)
    assert not Counter(expected) - started, 'a branch did not start'
    if config.get('lidar_classify_sides') == 'true':
        (builder,) = [n for n in nodes if n.node_executable == 'track_builder_cpp']
        params = evaluate_parameters(context, builder._Node__parameters)[0]
        assert params['pairing_strategy'] == 'boundary'
    # Per node, not per executable: several share one (parameter_bridge).
    untyped = [(n.node_executable, _untyped(n)) for n in nodes]
    assert [(exe, names) for exe, names in untyped if names] == []


def test_defaults_are_unchanged(monkeypatch):
    # Untyped, launch_ros YAML-parsed each default; the types must agree.
    context, nodes = _launch(monkeypatch, perception='sim', estimator='ekf')
    params = _evaluate(context, nodes)
    for exe, (_, args) in NODES.items():
        for arg in args:
            expected = yaml.safe_load(context.launch_configurations[arg])
            assert params[exe][arg] == expected, arg
            assert type(params[exe][arg]) is type(expected), arg
            assert OVERRIDES[arg][1] != expected, f'{arg} override is the default'


@pytest.mark.parametrize('exe', sorted(NODES))
def test_overrides_start_the_node_with_their_types(monkeypatch, exe):
    context, nodes = _launch(monkeypatch, perception='sim', estimator='ekf',
                             **{arg: text for arg, (text, _) in OVERRIDES.items()})
    params = _evaluate(context, nodes)[exe]
    node_class, args = NODES[exe]
    for arg in args:
        assert params[arg] == OVERRIDES[arg][1], arg
        assert type(params[arg]) is type(OVERRIDES[arg][1]), arg
    defaults = _start(node_class, {}, args)
    reached = _start(node_class, params, args)
    for arg in args:
        want = OVERRIDES[arg][1]
        # auto_go is on in the launch and off in the node, so no value differs
        # from both. test_mission_launch.py shows that it arrives.
        if arg != 'auto_go':
            assert defaults[arg] != want, f'{arg} override is the node default'
        assert reached[arg] == want, arg
        assert type(reached[arg]) is type(want), arg


def _remap_text(node):
    return [tuple(''.join(s.text for s in part) for part in rule)
            for rule in node._Node__remappings]


def _start_launched(context, node):
    """Start a launched component on its own parameters and remaps."""
    (params,) = evaluate_parameters(context, node._Node__parameters)
    started = component.start(node.node_package, params, remappings=_remap_text(node))
    # The launch file's name replaces the component's own, so they must match.
    assert started.name == f'/{node._Node__node_name}'
    return started


@pytest.mark.parametrize('source', ['gazebo', 'mid360'])
def test_detector_starts_on_its_launch_parameters(monkeypatch, source):
    # test_detector_parameters checks that perception sim starts no detector.
    context, nodes = _launch(monkeypatch, perception='lidar', lidar_source=source)
    (node,) = [n for n in nodes if n._Node__node_name == 'lidar_cone_detector']
    assert node.node_package == 'lhr_lidar_cone_detector'
    assert node.node_executable == 'lidar_cone_detector_cpp'
    assert not node._Node__remappings
    started = _start_launched(context, node)
    assert started.parameters['trace_replay_lineage'] is False
    assert '/lhr/sensor/cones_detected' in started.publishers


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_track_builder_starts_on_its_launch_parameters(monkeypatch, perception):
    context, nodes = _launch(monkeypatch, perception=perception)
    (node,) = [n for n in nodes if n.node_package == 'lhr_track_builder']
    assert node.node_executable == 'track_builder_cpp'
    assert node._Node__node_name == 'track_builder'
    started = _start_launched(context, node)
    assert started.parameters['trace_replay_lineage'] is False
    assert started.parameters['pairing_strategy'] == 'boundary'
    assert '/lhr/sensor/cones_detected' in started.subscriptions


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_pursuit_starts_on_its_launch_parameters(monkeypatch, perception):
    context, nodes = _launch(monkeypatch, perception=perception, fault='cmd_nan')
    (node,) = [n for n in nodes if n.node_package == 'lhr_control']
    assert node.node_executable == 'pursuit_node_cpp'
    assert node._Node__node_name == 'pure_pursuit'
    assert ('/lhr/vehicle/cmd', '/lhr/vehicle/cmd_raw') in _remap_text(node)
    started = _start_launched(context, node)
    assert started.parameters['trace_replay_lineage'] is False
    # The fault injector sits between the controller and the car.
    assert '/lhr/vehicle/cmd_raw' in started.publishers
    assert '/lhr/vehicle/cmd' not in started.publishers


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('enabled', ['true', 'false'])
def test_replay_trace_reaches_track_builder_and_pursuit(monkeypatch, perception, enabled):
    context, nodes = _launch(monkeypatch, perception=perception, trace_replay_lineage=enabled)
    for package in ('lhr_track_builder', 'lhr_control'):
        (node,) = [n for n in nodes if n.node_package == package]
        (params,) = evaluate_parameters(context, node._Node__parameters)
        assert params['trace_replay_lineage'] is (enabled == 'true')
