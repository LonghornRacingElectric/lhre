"""Verify Gazebo chaining arguments reach track-builder startup in both modes."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_cpp import component
import pytest


@pytest.mark.parametrize('perception, classify_sides, pairing_strategy', [
    ('sim', False, 'boundary'), ('lidar', False, 'boundary'),
    ('lidar', True, 'boundary'),
])
@pytest.mark.parametrize('algorithm', [
    None, 'greedy', 'constrained_greedy', 'fixed_width_beam_search',
])
def test_chaining_launch_parameters(
    perception, classify_sides, pairing_strategy, algorithm, monkeypatch,
):
    """Check matching defaults, CLI types, forwarding, and initialized state."""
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
    context.launch_configurations['perception'] = perception
    context.launch_configurations['lidar_classify_sides'] = str(classify_sides).lower()
    baseline = component.start('lhr_track_builder').parameters
    assert baseline['pairing_strategy'] == 'boundary'
    assert baseline['chaining_alg'] == 'constrained_greedy'
    defaults = {name: baseline[name] for name in (
        'chaining_alg', 'min_step_m', 'max_step_m', 'max_turn_deg', 'distance_weight',
        'heading_weight', 'beam_width', 'beam_depth')}
    expected = defaults.copy()
    if algorithm is not None:
        # Integer-looking float input must still become a ROS double.
        overrides = {
            'chaining_alg': algorithm, 'min_step_m': '0.6',
            'max_step_m': '6', 'max_turn_deg': '45',
            'distance_weight': '2', 'heading_weight': '3',
            'beam_width': '5', 'beam_depth': '20',
        }
        context.launch_configurations.update(overrides)
        expected = {name: type(defaults[name])(value)
                    for name, value in overrides.items()}
    actions = module._launch_setup(context)
    builders = [action for action in actions
                if isinstance(action, Node)
                and action.node_package == 'lhr_track_builder']
    assert len(builders) == 1
    parameters = evaluate_parameters(context, builders[0]._Node__parameters)[0]
    for name, value in expected.items():
        assert parameters[name] == value
        assert type(parameters[name]) is type(value)
    assert parameters['pairing_strategy'] == pairing_strategy
    # Feed the evaluated launch values through ROS startup, including validation.
    started = component.start('lhr_track_builder', parameters).parameters
    assert started['pairing_strategy'] == pairing_strategy
    for name, value in expected.items():
        assert started[name] == value
        assert type(started[name]) is type(value)
