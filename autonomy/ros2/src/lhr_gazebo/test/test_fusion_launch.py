"""Fusion starts on its launch parameters for each LiDAR source, and only when enabled."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_cpp import component
import pytest

FUSION_ON = {'perception': 'lidar', 'enable_stereo_camera': 'true',
             'enable_camera_lidar_fusion': 'true'}


def _launch(monkeypatch, **overrides):
    path = Path(__file__).parents[1] / 'launch/gazebo_demo.launch.py'
    spec = importlib.util.spec_from_file_location('gazebo_fusion_switch', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    world = str(Path(__file__).parents[1] / 'worlds/autocross_seed1.sdf')
    monkeypatch.setattr(module, '_find_world', lambda _: world)
    monkeypatch.setattr(module, 'get_package_share_directory',
                        lambda _: str(Path(__file__).parents[1]))
    context = LaunchContext()
    context.launch_configurations.update(overrides)
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    assert set(overrides) <= set(context.launch_configurations)
    nodes = [a for a in module._launch_setup(context)
             if isinstance(a, Node) and a._Node__node_name == 'camera_lidar_fusion']
    return context, nodes


def _parameters(context, node):
    return evaluate_parameters(context, node._Node__parameters)


@pytest.mark.parametrize('source', ['gazebo', 'mid360'])
def test_fusion_starts_on_its_launch_parameters(monkeypatch, source):
    context, (node,) = _launch(monkeypatch, lidar_source=source, **FUSION_ON)
    assert node.node_package == 'lhr_camera_lidar_fusion'
    assert node.node_executable == 'camera_lidar_fusion_cpp'
    assert not node._Node__remappings
    (params,) = _parameters(context, node)
    started = component.start(node.node_package, params)
    # The launch file's name replaces the component's own, so they must match.
    assert started.name == '/camera_lidar_fusion'
    assert '/lhr/perception/cones_classified' in started.publishers


@pytest.mark.parametrize('source', ['gazebo', 'mid360'])
def test_fusion_overrides_reach_the_node(monkeypatch, source):
    context, (node,) = _launch(
        monkeypatch, lidar_source=source, **FUSION_ON,
        fusion_process_hz='7', fusion_vote_window='9', cone_color_min_region_area='40')
    (params,) = _parameters(context, node)
    started = component.start(node.node_package, params).parameters
    # Declared ROS types survive integer-looking CLI text.
    for values in (params, started):
        assert type(values['process_hz']) is float and values['process_hz'] == 7.0
        assert type(values['vote_window']) is int and values['vote_window'] == 9
        assert type(values['min_region_area']) is int and values['min_region_area'] == 40


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_fusion_disabled_starts_no_node(monkeypatch, perception):
    _, nodes = _launch(monkeypatch, perception=perception)
    assert nodes == []
