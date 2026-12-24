"""Gazebo's forward paths need typed limits and open-path pursuit in both modes."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_control.parity import PursuitAdapter
from lhr_control_core import estimate_curvature, find_lookahead
from lhr_cpp import component
import pytest


@pytest.mark.parametrize('perception,classify_sides', [
    ('sim', False), ('lidar', False), ('lidar', True),
])
@pytest.mark.parametrize('estimator', ['truth', 'ekf'])
@pytest.mark.parametrize('override', [False, True])
def test_local_path_launch_parameters(
    perception, classify_sides, estimator, override, monkeypatch,
):
    path = Path(__file__).parents[1] / 'launch/gazebo_demo.launch.py'
    spec = importlib.util.spec_from_file_location('gazebo_local_paths', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda _: '/tmp/test.sdf')
    monkeypatch.setattr(module, 'get_package_share_directory',
                        lambda _: str(Path(__file__).parents[1]))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(
        perception=perception, lidar_classify_sides=str(classify_sides).lower(),
        estimator=estimator)
    baseline = component.start('lhr_control').parameters
    expected = {'path_timeout_sec': baseline['path_timeout_sec']}
    # Complete circuits still have a supported node-level closed mode.
    assert baseline['closed_path'] is True
    if override:
        # Whole-number CLI strings must reach double-declaring nodes as doubles.
        values = {'path_timeout_sec': '2'}
        context.launch_configurations.update(values)
        expected = {name: float(value) for name, value in values.items()}
    nodes = {node.node_executable: node for node in module._launch_setup(context)
             if isinstance(node, Node)}
    planner = evaluate_parameters(context, nodes['track_builder_cpp']._Node__parameters)[0]
    for name in ('planning_horizon_m', 'max_path_gap_m', 'max_path_turn_deg'):
        assert name not in context.launch_configurations
        assert name not in planner
    params = evaluate_parameters(context, nodes['pursuit_node_cpp']._Node__parameters)[0]
    assert params['path_timeout_sec'] == expected['path_timeout_sec']
    assert type(params['path_timeout_sec']) is float
    assert params['closed_path'] is False
    started = component.start('lhr_control', params).parameters
    assert started['closed_path'] is False
    assert started['path_timeout_sec'] == expected['path_timeout_sec']
    assert type(started['path_timeout_sec']) is float
    # The core that the node builds from these parameters.
    core = PursuitAdapter(params).core().core
    config = core.config
    assert config.closed_path is False
    assert config.path_timeout_sec == expected['path_timeout_sec']
    # #92's straight prefix followed by a bend must not borrow the far end.
    bend = [(0., 0.), (2., 0.), (4., 0.), (6., 0.), (8., 0.), (10., 0.),
            (12., 2.), (12., 4.), (10., 6.), (8., 6.), (6., 6.)]
    assert estimate_curvature(bend, 0, config.curvature_window, False) == 0.0
    core.odom(5.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    core.centerline([(0., 0.), (2., 0.), (4., 0.)], 0)
    assert find_lookahead([(0., 0.), (2., 0.), (4., 0.)], 5., 0., 0.,
                          core.lookahead, False) is None
    assert core.tick(0).speed == 0.0
    core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    core.centerline([(0., 0.), (5., 0.), (10., 0.)], 0)
    core.previous_speed = 3.0
    stale_ns = round((config.path_timeout_sec + 0.1) * 1e9)
    assert core.tick(stale_ns).speed == 0.0
    assert core.previous_speed == 0.0
