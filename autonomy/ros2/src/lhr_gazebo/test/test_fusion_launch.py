"""The fusion switch preserves the launch contract for each LiDAR source."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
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
@pytest.mark.parametrize('impl, package, executable', [
    (None, 'lhr_camera_lidar_fusion', 'camera_lidar_fusion_cpp'),
    ('python', 'lhr_perception', 'camera_lidar_fusion'),
    ('cpp', 'lhr_camera_lidar_fusion', 'camera_lidar_fusion_cpp')])
def test_fusion_switch_preserves_contract(monkeypatch, source, impl, package, executable):
    overrides = {'fusion_impl': impl} if impl else {}
    context, (node,) = _launch(monkeypatch, lidar_source=source, **FUSION_ON, **overrides)
    assert node.node_package == package
    assert node.node_executable == executable
    py_context, (python,) = _launch(monkeypatch, lidar_source=source, **FUSION_ON,
                                    fusion_impl='python')
    assert node._Node__remappings == python._Node__remappings
    assert _parameters(context, node) == _parameters(py_context, python)


@pytest.mark.parametrize('source', ['gazebo', 'mid360'])
@pytest.mark.parametrize('impl', ['python', 'cpp'])
def test_fusion_overrides_reach_either_implementation(monkeypatch, source, impl):
    context, (node,) = _launch(
        monkeypatch, lidar_source=source, **FUSION_ON, fusion_impl=impl,
        fusion_process_hz='7', fusion_vote_window='9', cone_color_min_region_area='40')
    (params,) = _parameters(context, node)
    # Declared ROS types survive integer-looking CLI text.
    assert type(params['process_hz']) is float and params['process_hz'] == 7.0
    assert type(params['vote_window']) is int and params['vote_window'] == 9
    assert type(params['min_region_area']) is int and params['min_region_area'] == 40


@pytest.mark.parametrize('impl', ['python', 'cpp'])
@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_fusion_disabled_starts_neither_node(monkeypatch, impl, perception):
    _, nodes = _launch(monkeypatch, perception=perception, fusion_impl=impl)
    assert nodes == []


def test_fusion_switch_rejects_unknown_implementation(monkeypatch):
    with pytest.raises(RuntimeError, match='fusion_impl'):
        _launch(monkeypatch, **FUSION_ON, fusion_impl='rust')
