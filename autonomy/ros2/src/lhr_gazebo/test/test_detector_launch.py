"""The detector switch preserves the launch contract for each perception branch."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
import pytest


def _launch(monkeypatch, **overrides):
    path = Path(__file__).parents[1] / 'launch/gazebo_demo.launch.py'
    spec = importlib.util.spec_from_file_location('gazebo_detector_switch', path)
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
             if isinstance(a, Node) and a._Node__node_name == 'lidar_cone_detector']
    return context, nodes


@pytest.mark.parametrize('perception, source', [
    ('sim', 'gazebo'), ('lidar', 'gazebo'), ('lidar', 'mid360')])
@pytest.mark.parametrize('impl, package, executable', [
    (None, 'lhr_perception', 'lidar_cone_detector'),
    ('python', 'lhr_perception', 'lidar_cone_detector'),
    ('cpp', 'lhr_lidar_cone_detector', 'lidar_cone_detector_cpp')])
def test_detector_switch_preserves_contract(
        monkeypatch, perception, source, impl, package, executable):
    overrides = {'detector_impl': impl} if impl else {}
    context, nodes = _launch(monkeypatch, perception=perception,
                             lidar_source=source, **overrides)
    if perception == 'sim':
        assert nodes == []
        return
    (node,) = nodes
    assert node.node_package == package
    assert node.node_executable == executable
    assert not node._Node__remappings
    py_context, (python,) = _launch(monkeypatch, perception=perception,
                                    lidar_source=source, detector_impl='python')
    assert (evaluate_parameters(context, node._Node__parameters)
            == evaluate_parameters(py_context, python._Node__parameters))


def test_detector_switch_rejects_unknown_implementation(monkeypatch):
    with pytest.raises(RuntimeError, match='detector_impl'):
        _launch(monkeypatch, detector_impl='rust')
