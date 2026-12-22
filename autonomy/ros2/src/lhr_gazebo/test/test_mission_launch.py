"""mission_impl swaps mission_manager's executable and nothing else, in either perception mode."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
import pytest


def _mission(monkeypatch, **overrides):
    """Return the launch context and the one mission_manager node."""
    path = Path(__file__).parents[1] / 'launch/gazebo_demo.launch.py'
    spec = importlib.util.spec_from_file_location('gazebo_mission', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda context: '/tmp/test.sdf')
    monkeypatch.setattr(module, 'get_package_share_directory',
                        lambda package: str(Path(__file__).parents[1]))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    assert set(overrides) <= set(context.launch_configurations)
    context.launch_configurations.update(overrides)
    (node,) = [a for a in module._launch_setup(context)
               if isinstance(a, Node) and a.node_package == 'lhr_mission_manager']
    return context, node


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('impl, executable', [
    (None, 'mission_manager_cpp'), ('cpp', 'mission_manager_cpp'),
    ('python', 'mission_manager')])
def test_mission_impl_swaps_only_the_executable(monkeypatch, perception, impl, executable):
    # The C++ port is the default (#379). Both run as mission_manager with
    # the same parameters, which the shell declares as the Python node does.
    overrides = {'mission_impl': impl} if impl else {}
    context, node = _mission(monkeypatch, perception=perception, **overrides)
    assert node.node_executable == executable
    assert node._Node__node_name == 'mission_manager'
    py_context, python = _mission(monkeypatch, perception=perception, mission_impl='python')
    assert (evaluate_parameters(context, node._Node__parameters)
            == evaluate_parameters(py_context, python._Node__parameters))


@pytest.mark.parametrize('impl', ['python', 'cpp'])
def test_overrides_reach_either_implementation_typed(monkeypatch, impl):
    context, node = _mission(monkeypatch, mission_impl=impl, auto_go='false',
                             ready_hold_sec='2', safety='true', safety_settle_s='3')
    params = evaluate_parameters(context, node._Node__parameters)[0]
    assert params['auto_go'] is False
    assert params['ready_hold_sec'] == 2.0 and type(params['ready_hold_sec']) is float
    assert params['require_safety_heartbeat'] is True
    assert params['safety_settle_s'] == 3.0 and type(params['safety_settle_s']) is float
    assert params['use_sim_time'] is True


def test_mission_impl_refuses_anything_else(monkeypatch):
    path = Path(__file__).parents[1] / 'launch/gazebo_demo.launch.py'
    spec = importlib.util.spec_from_file_location('gazebo_mission_choices', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (argument,) = [a for a in module.generate_launch_description().entities
                   if isinstance(a, DeclareLaunchArgument) and a.name == 'mission_impl']
    assert argument.choices == ['python', 'cpp']
    assert argument.default_value[0].text == 'cpp'
