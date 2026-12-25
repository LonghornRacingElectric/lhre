"""Keep Gazebo's detector defaults and verify typed detector overrides."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_cpp import component
from lhr_lidar_cone_detector.replay import DetectorReplay
from lhr_lidar_sim.sensor import MountPose
from nav_msgs.msg import Odometry
import numpy as np
import pytest
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('override', [False, True])
def test_gazebo_detector_defaults_and_overrides(perception, override, monkeypatch):
    path = Path(__file__).parents[1] / 'launch/gazebo_demo.launch.py'
    spec = importlib.util.spec_from_file_location('gazebo_detector_launch', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda _: '/tmp/test.sdf')
    monkeypatch.setattr(module, 'get_package_share_directory',
                        lambda _: str(Path(__file__).parents[1]))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(perception=perception)
    expected = {
        'ground_z_min': 0.15, 'ground_z_max': 1.05, 'min_cluster_points': 1,
        'dedup_radius': 1.5, 'min_cone_sightings': 2, 'max_empty_scans': 10,
        'max_cluster_points': 50, 'stack_window_sec': 0.0,
        'stack_max_frames': 10, 'transform_wait_sec': 0.5,
        'sensor_transform_source': 'vehicle_config', 'height_filter_frame': 'base_link',
        'ground_model': 'plane',
    }
    if override:
        expected.update(
            ground_z_min=-0.4, ground_z_max=0.5, min_cluster_points=2,
            dedup_radius=0.8, min_cone_sightings=3, max_empty_scans=25,
            max_cluster_points=100, stack_window_sec=0.2,
            stack_max_frames=5, transform_wait_sec=1.0,
            # A sensor-frame cut needs the band: the plane fit needs base_link.
            sensor_transform_source='tf', height_filter_frame='sensor', ground_model='band')
        context.launch_configurations.update({
            'lidar_' + name: str(value) for name, value in expected.items()})
    nodes = [action for action in module._launch_setup(context) if isinstance(action, Node)]
    assert not any(node.node_executable == 'static_transform_publisher' for node in nodes)
    detectors = [node for node in nodes if node._Node__node_name == 'lidar_cone_detector']
    if perception == 'sim':
        assert not detectors
        return
    assert detectors[0].node_executable == 'lidar_cone_detector_cpp'
    params = evaluate_parameters(context, detectors[0]._Node__parameters)[0]
    for name, value in expected.items():
        assert params[name] == value
        assert type(params[name]) is type(value)
    started = component.start('lhr_lidar_cone_detector', params).parameters
    for name, value in expected.items():
        assert started[name] == value
    if override:
        return
    # Use Gazebo's generated frame without inserting a mount TF: the
    # detector places the cloud at autonomy.yml's mount. Ground is
    # rejected; a point 0.25 m up is retained, and its second sighting maps it.
    detector = DetectorReplay(params)
    mount = MountPose()
    base = np.array([[8., 2., 0.], [8., -2., 0.25]])
    sensor = (base - [mount.x_m, mount.y_m, mount.z_m]) @ mount.rotation()
    for sec, cones in ((10, 0), (11, 1)):
        odom = Odometry()
        odom.header.frame_id, odom.child_frame_id = 'map', 'base_link'
        odom.header.stamp.sec = sec
        odom.pose.pose.orientation.w = 1.0
        detector.on_odom(odom)
        header = Header(frame_id='fsae_vehicle/chassis/lidar')
        header.stamp.sec = sec
        detector.on_cloud(point_cloud2.create_cloud_xyz32(header, sensor.tolist()))
        assert detector.process()
        assert len(detector.core.cone_map) == cones
    assert detector.core.cone_map[0][:2] == pytest.approx((8.0, -2.0))
