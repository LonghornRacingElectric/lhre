"""Check safety:=true wiring: defaults, overrides, types and node startup."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_safety.monitors import SafetyConfig
from lhr_safety.safety_node import SafetyNode
import pytest
import rclpy
from rclpy.qos import DurabilityPolicy, ReliabilityPolicy
from sensor_msgs.msg import Imu
from std_msgs.msg import String
from visualization_msgs.msg import Marker, MarkerArray

# Launch argument -> node parameter, for every threshold the launch exposes.
ARGS = {
    'safety_lidar_timeout_s': 'lidar_timeout_s',
    'safety_odom_timeout_s': 'odom_timeout_s',
    'safety_imu_timeout_s': 'imu_timeout_s',
    'safety_wheel_timeout_s': 'wheel_timeout_s',
    'safety_mission_timeout_s': 'mission_timeout_s',
    'safety_cmd_timeout_s': 'cmd_timeout_s',
    'safety_max_position_std_m': 'max_position_std_m',
    'safety_max_speed_factor': 'max_speed_factor',
    'safety_geofence_radius_m': 'geofence_radius_m',
    'safety_steer_angle_tol_rad': 'steer_angle_tol_rad',
    'safety_steer_angle_window_s': 'steer_angle_window_s',
    'safety_steer_angle_timeout_s': 'steer_angle_timeout_s',
    'safety_steer_min_speed_mps': 'steer_min_speed_mps',
    'safety_steer_yaw_rate_tol': 'steer_yaw_rate_tol',
    'safety_steer_rel_tol': 'steer_rel_tol',
    'safety_steer_window_s': 'steer_window_s',
    'safety_perception_timeout_s': 'perception_timeout_s',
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


def _start(parameters):
    """Start SafetyNode on evaluated launch values, as ROS would."""
    ros_args = ['--ros-args']
    for name, value in parameters.items():
        text = str(value).lower() if isinstance(value, bool) else str(value)
        ros_args.extend(['-p', f'{name}:={text}'])
    rclpy.init(args=ros_args)
    return SafetyNode()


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
    started = _start(params)
    try:
        config = started._config
        assert config.monitor_lidar is lidar
        assert config.monitor_perception is lidar
        assert config.monitor_imu is ekf
        assert config.monitor_wheels is ekf
        names = {s.topic_name for s in started.subscriptions}
        assert ('/lhr/sensor/cones_detected' in names) is lidar
        assert ('/lhr/imu/data' in names) is ekf
        assert ('/lhr/sensor/wheel_speeds' in names) is ekf
        assert '/lhr/mission/status' in names
        defaults = SafetyConfig(wheelbase_m=config.wheelbase_m,
                                max_speed_mps=config.max_speed_mps)
        for param in ARGS.values():
            assert getattr(config, param) == getattr(defaults, param), param
    finally:
        started.destroy_node()
        rclpy.shutdown()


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
    started = _start(params)
    try:
        for arg, param in ARGS.items():
            assert getattr(started._config, param) == float(overrides[arg])
    finally:
        started.destroy_node()
        rclpy.shutdown()


def test_node_feeds_the_sensors_and_mission_status_to_the_monitor(monkeypatch):
    # The callbacks are the only path from the topics to the checks (#126, #127).
    started = _start({})
    try:
        now = [10.0]
        monkeypatch.setattr(started, '_now', lambda: now[0])
        monitor = started._monitor
        started._status_cb(String(data='DRIVING'))
        assert (monitor._last_mission, monitor._mission_armed) == (10.0, True)
        now[0] = 10.5
        imu = Imu()
        # Only the yaw axis is the steering rule's gyro.
        imu.angular_velocity.x, imu.angular_velocity.y, imu.angular_velocity.z = 3.0, 2.0, 0.25
        fed = []
        on_imu = monitor.on_imu

        def record(t, yaw):
            fed.append((t, yaw))
            on_imu(t, yaw)
        monkeypatch.setattr(monitor, 'on_imu', record)
        started._imu_cb(imu)
        assert fed == [(10.5, 0.25)]
        started._wheels_cb(b'raw wheel speeds')
        assert monitor._last_imu == 10.5 and monitor._last_wheels == 10.5
        started._status_cb(String(data='FINISHED'))
        assert monitor._mission_armed is False
    finally:
        started.destroy_node()
        rclpy.shutdown()


@pytest.mark.parametrize('impl, executable', [
    (None, 'safety_node_cpp'), ('cpp', 'safety_node_cpp'), ('python', 'safety_node')])
def test_safety_impl_swaps_only_the_executable(monkeypatch, impl, executable):
    # The C++ port is the default (#380). Both get the same node name and
    # parameters, which the shell declares as the Python node does.
    overrides = {'safety_impl': impl} if impl else {}
    context, nodes = _launch(monkeypatch, safety='true', perception='lidar', **overrides)
    (node,) = nodes
    assert node.node_executable == executable
    py_context, (python,) = _launch(monkeypatch, safety='true', perception='lidar',
                                    safety_impl='python')
    assert (evaluate_parameters(context, node._Node__parameters)
            == evaluate_parameters(py_context, python._Node__parameters))


@pytest.mark.parametrize('impl', ['python', 'cpp'])
@pytest.mark.parametrize('overrides, topic', [
    ({'perception': 'sim'}, '/lhr/sensor/cones_detected'),
    ({'perception': 'lidar'}, '/lhr/sensor/cones_detected'),
    ({'perception': 'lidar', 'enable_stereo_camera': 'true',
      'enable_camera_lidar_fusion': 'true'}, '/lhr/perception/cones_classified'),
])
def test_safety_watches_the_cone_map_the_planner_reads(monkeypatch, overrides, topic, impl):
    context, nodes = _launch(monkeypatch, everything=True, safety='true', safety_impl=impl,
                             **overrides)
    safety = 'safety_node_cpp' if impl == 'cpp' else 'safety_node'
    params = {n.node_executable: evaluate_parameters(context, n._Node__parameters)[0]
              for n in nodes if n.node_executable in (safety, 'track_builder_cpp')}
    assert params[safety]['cone_topic'] == topic
    # Without a cone_topic, track_builder reads its own default: the detector's.
    assert params['track_builder_cpp'].get('cone_topic', '/lhr/sensor/cones_detected') == topic


def test_node_feeds_the_cone_map_stamp_and_driving_to_the_monitor(monkeypatch):
    # odom_nan_v8_r2: fusion relays the detector's stamp, so a republished
    # map is not a fresh one.
    started = _start({'cone_topic': '/lhr/perception/cones_classified'})
    try:
        (sub,) = [s for s in started.subscriptions
                  if s.topic_name == '/lhr/perception/cones_classified']
        # The planner's QoS: a latched map reaches a late subscriber.
        assert sub.qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL
        assert sub.qos_profile.reliability == ReliabilityPolicy.RELIABLE
        now = [20.0]
        monkeypatch.setattr(started, '_now', lambda: now[0])
        monitor = started._monitor
        started._status_cb(String(data='READY'))
        assert monitor._driving is False
        started._status_cb(String(data='DRIVING'))
        assert monitor._driving is True

        def marker(sec, nanosec, action=Marker.ADD):
            m = Marker(action=action)
            m.header.stamp.sec, m.header.stamp.nanosec = sec, nanosec
            return m
        snapshot = MarkerArray(markers=[
            marker(0, 0, Marker.DELETEALL), marker(19, 500_000_000), marker(19, 700_000_000)])
        started._cones_cb(snapshot)
        assert monitor._last_cone_map == 20.0
        assert monitor._cone_map_stamp == pytest.approx(19.7)
        now[0] = 20.1
        started._cones_cb(snapshot)
        assert monitor._last_cone_map == 20.0
        # Deletions alone carry no map.
        started._cones_cb(MarkerArray(markers=[marker(21, 0, Marker.DELETE)]))
        assert monitor._last_cone_map == 20.0
        started._cones_cb(MarkerArray(markers=[marker(20, 0)]))
        assert monitor._last_cone_map == 20.1
        started._status_cb(String(data='FINISHED'))
        assert monitor._driving is False
    finally:
        started.destroy_node()
        rclpy.shutdown()
