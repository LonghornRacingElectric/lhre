"""mission_manager starts on its launch parameters, in either perception mode."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_cpp import component
import pytest


def _launch(monkeypatch, **overrides):
    """Return the launch context and the nodes."""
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
    return context, [a for a in module._launch_setup(context) if isinstance(a, Node)]


def _mission(monkeypatch, **overrides):
    """Return the launch context and the one mission_manager node."""
    context, nodes = _launch(monkeypatch, **overrides)
    (node,) = [node for node in nodes if node.node_package == 'lhr_mission_manager']
    return context, node


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_mission_manager_starts_on_its_launch_parameters(monkeypatch, perception):
    context, node = _mission(monkeypatch, perception=perception)
    assert node.node_executable == 'mission_manager_cpp'
    assert node._Node__node_name == 'mission_manager'
    (params,) = evaluate_parameters(context, node._Node__parameters)
    started = component.start('lhr_mission_manager', params)
    # The launch file's name replaces the component's own, so they must match.
    assert started.name == '/mission_manager'
    assert '/lhr/mission/status' in started.publishers


def test_overrides_reach_the_node_typed(monkeypatch):
    context, node = _mission(monkeypatch, auto_go='false',
                             ready_hold_sec='2', safety='true', safety_settle_s='3',
                             autocross_finish_m='8', keep_lapping='true')
    params = evaluate_parameters(context, node._Node__parameters)[0]
    assert params['use_sim_time'] is True
    started = component.start('lhr_mission_manager', params).parameters
    for values in (params, started):
        assert values['auto_go'] is False
        assert values['ready_hold_sec'] == 2.0 and type(values['ready_hold_sec']) is float
        assert values['require_safety_heartbeat'] is True
        assert values['safety_settle_s'] == 3.0 and type(values['safety_settle_s']) is float
        assert values['autocross_finish_m'] == 8.0
        assert type(values['autocross_finish_m']) is float
        assert values['keep_lapping'] is True


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_the_launch_starts_with_no_go_and_the_node_alone_does_not(monkeypatch, perception):
    # A car launch file that forgets auto_go must wait for a person's go.
    context, node = _mission(monkeypatch, perception=perception)
    (params,) = evaluate_parameters(context, node._Node__parameters)
    assert component.start('lhr_mission_manager', params).parameters['auto_go'] is True
    assert component.start('lhr_mission_manager', {}).parameters['auto_go'] is False


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_a_run_ends_after_one_lap_by_default(monkeypatch, perception):
    context, node = _mission(monkeypatch, perception=perception)
    (params,) = evaluate_parameters(context, node._Node__parameters)
    started = component.start('lhr_mission_manager', params)
    # The finish needs odometry only: the car has no scorer to wait for.
    assert started.parameters['keep_lapping'] is False
    assert started.parameters['autocross_finish_m'] == 10.0
    assert '/lhr/vehicle/odom' in started.subscriptions
    assert '/lhr/metrics/lap_complete' not in started.subscriptions


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('mission', ['acceleration', 'autocross', 'skidpad'])
def test_the_one_planner_works_only_in_the_mission_of_the_launch(monkeypatch, perception, mission):
    course = 'oval' if mission == 'autocross' else mission
    context, nodes = _launch(
        monkeypatch, perception=perception, mission=mission, track_style=course)
    (planner,) = [node for node in nodes
                  if node.node_executable in ('track_builder_cpp', 'skidpad_planner_cpp')]
    (params,) = evaluate_parameters(context, planner._Node__parameters)
    started = component.start(planner.node_package, params)
    assert started.parameters['mission'] == mission
    assert '/lhr/mission/selected' in started.subscriptions
    assert '/lhr/track/centerline' in started.publishers
