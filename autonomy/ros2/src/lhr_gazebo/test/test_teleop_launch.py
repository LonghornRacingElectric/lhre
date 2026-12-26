"""mission:=teleop runs teleop_bridge and the page, with one speed cap for all."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_cpp import component
import pytest

# Launch argument -> parameter of teleop_bridge.
ARGS = {
    'teleop_max_speed': 'max_speed',
    'teleop_max_accel': 'max_accel',
    'teleop_max_steer_rate': 'max_steer_rate',
    'teleop_command_timeout_s': 'command_timeout_s',
    'teleop_max_extra_delay_s': 'max_extra_delay_s',
}


def _launch(monkeypatch, **overrides):
    """Return {node name: (package, parameters)} for these launch arguments."""
    path = Path(__file__).parents[1] / 'launch/gazebo_demo.launch.py'
    spec = importlib.util.spec_from_file_location('gazebo_teleop', path)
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
    nodes = {}
    for node in module._launch_setup(context):
        if isinstance(node, Node) and node._Node__parameters:
            nodes[node._Node__node_name] = (
                node.node_package, evaluate_parameters(context, node._Node__parameters)[0])
    return nodes


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_the_defaults_match_the_node(monkeypatch, perception):
    nodes = _launch(monkeypatch, mission='teleop', safety='true', perception=perception)
    package, params = nodes['teleop_bridge']
    started, alone = component.start(package, params), component.start(package, {})
    assert started.name == '/teleop_bridge'
    assert '/lhr/vehicle/cmd' in started.publishers
    for param in ARGS.values():
        assert started.parameters[param] == alone.parameters[param], param


def test_overrides_reach_the_nodes_as_floats(monkeypatch):
    overrides = {arg: str(i + 1) for i, arg in enumerate(ARGS)}
    nodes = _launch(monkeypatch, mission='teleop', safety='true', **overrides)
    package, params = nodes['teleop_bridge']
    started = component.start(package, params).parameters
    for arg, param in ARGS.items():
        assert type(params[param]) is float
        assert params[param] == started[param] == float(overrides[arg])
    assert nodes['safety_node'][1]['teleop_max_speed_mps'] == params['max_speed']
    assert nodes['teleop_page'][1]['max_speed'] == params['max_speed']


def test_the_page_comes_with_a_camera(monkeypatch):
    """Without a picture, the page gives nobody control."""
    nodes = _launch(monkeypatch, mission='teleop', teleop_page_port='1234')
    package, params = nodes['teleop_page']
    assert package == 'lhr_teleop_page' and params['port'] == 1234
    without = _launch(monkeypatch, mission='teleop', teleop_page='false')
    camera = {name for name in nodes if name not in without} - {'teleop_page'}
    assert camera
    assert camera <= set(_launch(monkeypatch, mission='autocross', enable_stereo_camera='true'))
    assert set(without) - {'teleop_bridge'} == set(_launch(monkeypatch, mission='autocross'))


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('mission, publishers', [('teleop', 2), ('autocross', 1)])
def test_safety_node_knows_how_many_nodes_command(monkeypatch, perception, mission, publishers):
    nodes = _launch(monkeypatch, mission=mission, safety='true', perception=perception)
    commanding = [name for name in ('pure_pursuit', 'teleop_bridge') if name in nodes]
    assert len(commanding) == publishers
    package, params = nodes['safety_node']
    assert component.start(package, params).parameters['command_publishers'] == publishers


@pytest.mark.parametrize('mission', ['teleop', 'inspection'])
@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_the_planner_is_quiet_in_a_mission_without_a_path(monkeypatch, perception, mission):
    nodes = _launch(monkeypatch, mission=mission, perception=perception)
    assert nodes['mission_manager'][1]['mission'] == mission
    assert nodes['track_builder'][1]['mission'] == 'autocross'
