"""Check safety:=true wiring: defaults, overrides, types and node startup."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_cpp import component
from lhr_safety_core import SafetyConfig
from lhr_vehicle import load_vehicle
import pytest

# Launch argument -> node parameter, for every threshold the launch exposes.
ARGS = {
    'safety_lidar_timeout_s': 'lidar_timeout_s',
    'safety_odom_timeout_s': 'odom_timeout_s',
    'safety_imu_timeout_s': 'imu_timeout_s',
    'safety_wheel_timeout_s': 'wheel_timeout_s',
    'safety_mission_timeout_s': 'mission_timeout_s',
    'safety_cmd_timeout_s': 'cmd_timeout_s',
    'safety_path_timeout_s': 'path_timeout_s',
    'safety_max_position_std_m': 'max_position_std_m',
    'safety_max_speed_factor': 'max_speed_factor',
    'safety_geofence_radius_m': 'geofence_radius_m',
    'safety_steer_lag_s': 'steer_lag_s',
    'safety_steer_angle_tol_rad': 'steer_angle_tol_rad',
    'safety_steer_angle_window_s': 'steer_angle_window_s',
    'safety_steer_angle_timeout_s': 'steer_angle_timeout_s',
    'safety_steer_min_speed_mps': 'steer_min_speed_mps',
    'safety_steer_yaw_rate_tol': 'steer_yaw_rate_tol',
    'safety_steer_rel_tol': 'steer_rel_tol',
    'safety_steer_window_s': 'steer_window_s',
    'safety_perception_timeout_s': 'perception_timeout_s',
    'teleop_max_speed': 'teleop_max_speed_mps',
}


def _launch(monkeypatch, everything=False, **overrides):
    """Evaluate the launch file with its declared defaults plus overrides."""
    launch_path = Path(__file__).parents[1] / 'launch/gazebo_demo.launch.py'
    spec = importlib.util.spec_from_file_location('gazebo_demo', launch_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda context: '/tmp/test.sdf')
    monkeypatch.setattr(module, 'get_package_share_directory',
                        lambda package: str(Path(__file__).parents[1]))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(overrides)
    nodes = [a for a in module._launch_setup(context) if isinstance(a, Node)
             and (everything or a.node_package == 'lhr_safety')]
    return context, nodes


def test_safety_is_off_by_default(monkeypatch):
    _, nodes = _launch(monkeypatch)
    assert nodes == []


@pytest.mark.parametrize('estimator, ekf', [('truth', False), ('ekf', True)])
@pytest.mark.parametrize('perception, lidar', [('sim', False), ('lidar', True)])
def test_defaults_match_the_node(monkeypatch, perception, lidar, estimator, ekf):
    context, nodes = _launch(monkeypatch, safety='true', perception=perception,
                             estimator=estimator)
    (node,) = nodes
    params = evaluate_parameters(context, node._Node__parameters)[0]
    assert params['monitor_lidar'] is lidar
    # Only the LiDAR detector stamps a fresh map each scan.
    assert params['monitor_perception'] is lidar
    # Only the EKF reads the IMU and the wheel speeds (#126).
    assert params['monitor_imu'] is ekf
    assert params['monitor_wheels'] is ekf
    started = component.start('lhr_safety', params)
    # The launch file's name replaces the component's own, so they must match.
    assert started.name == f'/{node._Node__node_name}' == '/safety_node'
    config = started.parameters
    assert config['monitor_lidar'] is lidar
    assert config['monitor_perception'] is lidar
    assert config['monitor_imu'] is ekf
    assert config['monitor_wheels'] is ekf
    names = set(started.subscriptions)
    assert ('/lhr/track/centerline/cone_map' in names) is lidar
    assert ('/lhr/imu/data' in names) is ekf
    assert ('/lhr/sensor/wheel_speeds' in names) is ekf
    assert '/lhr/mission/status' in names
    vehicle = load_vehicle()
    defaults = SafetyConfig(wheelbase_m=vehicle.wheelbase_m,
                            max_speed_mps=vehicle.max_speed_mps)
    for param in ARGS.values():
        assert config[param] == getattr(defaults, param), param


def test_overrides_reach_the_node_as_floats(monkeypatch):
    # Integer-looking input must still arrive as a ROS double.
    overrides = {arg: str(i + 2) for i, arg in enumerate(ARGS)}
    context, nodes = _launch(monkeypatch, safety='true', perception='lidar',
                             **overrides)
    (node,) = nodes
    params = evaluate_parameters(context, node._Node__parameters)[0]
    for arg, param in ARGS.items():
        assert params[param] == float(overrides[arg])
        assert type(params[param]) is float
    started = component.start('lhr_safety', params).parameters
    for arg, param in ARGS.items():
        assert started[param] == float(overrides[arg])


@pytest.mark.parametrize('overrides, topic', [
    ({'perception': 'sim'}, '/lhr/sensor/cones_detected'),
    ({'perception': 'lidar'}, '/lhr/sensor/cones_detected'),
    ({'perception': 'lidar', 'enable_stereo_camera': 'true',
      'enable_camera_lidar_fusion': 'true'}, '/lhr/perception/cones_classified'),
])
def test_the_planner_tells_safety_which_cone_map_it_has(monkeypatch, overrides, topic):
    context, nodes = _launch(monkeypatch, everything=True, safety='true', **overrides)
    params = {n.node_executable: evaluate_parameters(context, n._Node__parameters)[0]
              for n in nodes if n.node_executable in ('safety_node_cpp', 'track_builder_cpp')}
    # Without a cone_topic, track_builder reads its own default: the detector's.
    assert params['track_builder_cpp'].get('cone_topic', '/lhr/sensor/cones_detected') == topic
    planner = component.start('lhr_track_builder', params['track_builder_cpp'])
    assert '/lhr/track/centerline/cone_map' in planner.publishers
    safety = component.start('lhr_safety', params['safety_node_cpp'])
    # safety_node has no map of its own, which could go on when the planner's stops (#353).
    assert topic not in safety.subscriptions
