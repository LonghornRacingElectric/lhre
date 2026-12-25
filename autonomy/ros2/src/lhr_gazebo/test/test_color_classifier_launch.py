"""Evaluate optional camera classification and parameter forwarding."""

import importlib.util
from pathlib import Path

from lhr_cpp import component
import pytest


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('estimator', ['truth', 'ekf'])
@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('override', [False, True])
def test_color_classifier_launch(perception, estimator, enabled, override, monkeypatch):
    """Both perception branches must forward typed settings to node startup."""
    launch = pytest.importorskip('launch')
    pytest.importorskip('launch_ros')
    from launch.actions import DeclareLaunchArgument
    from launch_ros.actions import Node
    from launch_ros.utilities import evaluate_parameters

    pkg = Path(__file__).parents[1]
    spec = importlib.util.spec_from_file_location(
        'gazebo_color_launch', pkg / 'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda _: '/tmp/world.sdf')
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(pkg))
    context = launch.LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(
        perception=perception, estimator=estimator,
        enable_camera_color_classifier=str(enabled).lower())
    if override:
        context.launch_configurations.update(
            cone_color_min_region_area='100',
            cone_color_blue_hsv='[95, 80, 40, 135, 255, 255]',
            cone_color_yellow_hsv='[22, 90, 40, 38, 255, 255]',
            cone_color_orange_hsv='[2, 90, 40, 19, 255, 255]')
    # Classification requires explicit camera enablement, never a silent idle node.
    if enabled:
        with pytest.raises(RuntimeError, match='enable_stereo_camera'):
            module._launch_setup(context)
        context.launch_configurations['enable_stereo_camera'] = 'true'
    actions = module._launch_setup(context)
    nodes = [n for n in actions if isinstance(n, Node)
             and n._Node__node_name == 'camera_color_classifier']
    assert len(nodes) == int(enabled)
    if not enabled:
        return
    params = evaluate_parameters(context, nodes[0]._Node__parameters)[0]
    expected = {
        'min_region_area': 100 if override else 25,
        'blue_hsv': [95, 80, 40, 135, 255, 255] if override
        else [100, 100, 50, 130, 255, 255],
        'yellow_hsv': [22, 90, 40, 38, 255, 255] if override
        else [20, 100, 50, 35, 255, 255],
        'orange_hsv': [2, 90, 40, 19, 255, 255] if override
        else [5, 100, 50, 19, 255, 255],
    }
    assert type(params['min_region_area']) is int
    assert params['use_sim_time'] is True
    started = component.start('lhr_camera_color_classifier', params).parameters
    for name, value in expected.items():
        if isinstance(value, list):
            assert list(params[name]) == value
            assert list(started[name]) == value
        else:
            assert params[name] == value
            assert started[name] == value


def _classifier(monkeypatch, **overrides):
    """Return the launch context and the classifier nodes for these arguments."""
    launch = pytest.importorskip('launch')
    from launch.actions import DeclareLaunchArgument
    from launch_ros.actions import Node

    pkg = Path(__file__).parents[1]
    spec = importlib.util.spec_from_file_location(
        'gazebo_color_switch', pkg / 'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda _: '/tmp/world.sdf')
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(pkg))
    context = launch.LaunchContext()
    context.launch_configurations.update(overrides)
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    nodes = [a for a in module._launch_setup(context)
             if isinstance(a, Node) and a._Node__node_name == 'camera_color_classifier']
    return context, nodes


COLOR_ON = {'enable_stereo_camera': 'true', 'enable_camera_color_classifier': 'true'}
OVERRIDES = {'cone_color_min_region_area': '40',
             'cone_color_orange_hsv': '[2, 90, 40, 19, 255, 255]'}


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('override', [False, True])
def test_color_classifier_starts_on_its_launch_parameters(monkeypatch, perception, override):
    """The component takes the launch file's name and parameters, in both branches."""
    from launch_ros.utilities import evaluate_parameters

    arguments = dict(COLOR_ON, perception=perception, **(OVERRIDES if override else {}))
    context, (node,) = _classifier(monkeypatch, **arguments)
    assert node.node_package == 'lhr_camera_color_classifier'
    assert node.node_executable == 'camera_color_classifier_cpp'
    assert not node._Node__remappings
    (params,) = evaluate_parameters(context, node._Node__parameters)
    assert type(params['min_region_area']) is int
    assert params['min_region_area'] == (40 if override else 25)
    started = component.start(node.node_package, params)
    # The launch file's name replaces the component's own, so they must match.
    assert started.name == '/camera_color_classifier'
    assert started.parameters['min_region_area'] == params['min_region_area']
    assert '/lhr/perception/cone_colors/debug_image' in started.publishers


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_color_classifier_disabled_starts_no_node(monkeypatch, perception):
    _, nodes = _classifier(monkeypatch, perception=perception, enable_stereo_camera='true')
    assert nodes == []
