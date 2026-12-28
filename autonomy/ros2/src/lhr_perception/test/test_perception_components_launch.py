"""Evaluate the perception launch without starting drivers or containers."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch.utilities import perform_substitutions
from launch_ros.actions import ComposableNodeContainer
from launch_ros.actions.load_composable_nodes import get_composable_node_load_request
from launch_ros.utilities import evaluate_parameters
import pytest


@pytest.fixture
def perception_launch():
    """Load the launch file and evaluate its declared argument defaults."""
    path = Path(__file__).parents[1] / 'launch' / 'perception_components.launch.py'
    spec = importlib.util.spec_from_file_location('perception_components_launch', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def evaluate(**overrides):
        context = LaunchContext()
        context.launch_configurations.update(overrides)
        for action in module.generate_launch_description().entities:
            if isinstance(action, DeclareLaunchArgument):
                action.execute(context)
        return context, module._launch_setup(context)

    return evaluate


def _register(tmp_path, monkeypatch, **plugins):
    """Set a test-only component registry with no loadable hardware libraries."""
    resources = tmp_path / 'share/ament_index/resource_index/rclcpp_components'
    resources.mkdir(parents=True)
    for package, plugin in plugins.items():
        (resources / package).write_text(f'{plugin};lib/libfixture.so\n')
    monkeypatch.setenv('AMENT_PREFIX_PATH', str(tmp_path))


def _components(container):
    return container._ComposableNodeContainer__composable_node_descriptions


def _remappings(context, component):
    return [(perform_substitutions(context, source), perform_substitutions(context, target))
            for source, target in component.remappings or ()]


def test_defaults_start_the_installed_nodes_with_external_inputs(perception_launch):
    """The defaults name components that exist, and require no vendor driver."""
    context, actions = perception_launch()
    assert all(isinstance(action, ComposableNodeContainer) for action in actions)
    nodes = [node for action in actions for node in _components(action)]
    assert [(perform_substitutions(context, node.package),
             perform_substitutions(context, node.node_plugin),
             perform_substitutions(context, node.node_name)) for node in nodes] == [
        ('lhr_lidar_cone_detector', 'lhr_lidar_cone_detector::DetectorShell',
         'lidar_cone_detector'),
        ('lhr_camera_lidar_fusion', 'lhr_camera_lidar_fusion::FusionShell',
         'camera_lidar_fusion')]
    for node in nodes:
        assert _remappings(context, node) == []
        assert evaluate_parameters(context, node.parameters)[0] == {'use_sim_time': False}


def test_each_path_can_be_off(perception_launch):
    """A path that is off starts no container, and the other one still runs."""
    for off, on in (('lidar', 'camera_lidar_fusion'), ('fusion', 'lidar_cone_detector')):
        context, (container,) = perception_launch(**{off: 'false'})
        node, = _components(container)
        assert perform_substitutions(context, node.node_name) == on
    assert perception_launch(lidar='false', fusion='false')[1] == []


@pytest.mark.parametrize('enabled', ['true', 'false'])
def test_driver_and_consumer_share_only_their_own_container(
        perception_launch, tmp_path, monkeypatch, enabled):
    """Both ends receive the same IPC setting and share their input topics."""
    _register(tmp_path, monkeypatch, detector='DemoDetector', fusion='DemoFusion',
              lidar_driver='DemoLidar', camera_driver='DemoCamera')
    context, actions = perception_launch(
        lidar_package='detector', lidar_plugin='DemoDetector',
        fusion_package='fusion', fusion_plugin='DemoFusion',
        livox_package='lidar_driver', livox_plugin='DemoLidar',
        zed_package='camera_driver', zed_plugin='DemoCamera',
        livox_points_source='/livox/lidar', lidar_points_topic='/bench/cloud',
        zed_image_source='~/image_rect', zed_info_source='~/camera_info',
        left_image_topic='/bench/left/image', left_info_topic='/bench/left/info',
        zed_name='zed_node', zed_namespace='/zed', intra_process=enabled)
    assert len(actions) == 2
    assert all(isinstance(action, ComposableNodeContainer) for action in actions)
    assert [action.node_executable for action in actions] == ['component_container'] * 2
    lidar_driver, detector = _components(actions[0])
    camera_driver, fusion = _components(actions[1])
    assert [perform_substitutions(context, node.node_plugin)
            for node in (lidar_driver, detector, camera_driver, fusion)] == [
                'DemoLidar', 'DemoDetector', 'DemoCamera', 'DemoFusion']
    assert lidar_driver.node_name is None
    assert perform_substitutions(context, camera_driver.node_name) == 'zed_node'
    assert perform_substitutions(context, camera_driver.node_namespace) == '/zed'
    assert _remappings(context, lidar_driver) == [('/livox/lidar', '/bench/cloud')]
    assert _remappings(context, detector) == [('/lhr/lidar/points', '/bench/cloud')]
    assert _remappings(context, camera_driver) == [
        ('~/image_rect', '/bench/left/image'), ('~/camera_info', '/bench/left/info')]
    assert _remappings(context, fusion) == [
        ('/lhr/sensor/zed2i/left/image_rect', '/bench/left/image'),
        ('/lhr/sensor/zed2i/left/camera_info', '/bench/left/info')]
    for node in (lidar_driver, detector, camera_driver, fusion):
        extra, = evaluate_parameters(context, node.extra_arguments)
        assert extra == {'use_intra_process_comms': (enabled == 'true')}


def test_external_bag_input_needs_no_driver_component(
        perception_launch, tmp_path, monkeypatch):
    """A recording can feed a single consumer on its original topic."""
    _register(tmp_path, monkeypatch, detector='DemoDetector')
    context, actions = perception_launch(
        lidar_package='detector', lidar_plugin='DemoDetector',
        fusion='false', lidar_points_topic='/recorded/points', use_sim_time='true',
        container_executable='component_container_mt')
    container, = actions
    assert container.node_executable == 'component_container_mt'
    detector, = _components(container)
    assert _remappings(context, detector) == [('/lhr/lidar/points', '/recorded/points')]
    assert evaluate_parameters(context, detector.parameters)[0] == {'use_sim_time': True}


def test_incomplete_component_names_fail_before_launch(perception_launch):
    """Catch incomplete contracts before launching any processes."""
    with pytest.raises(RuntimeError, match='lidar_package and lidar_plugin'):
        perception_launch(lidar_plugin='')
    with pytest.raises(RuntimeError, match='lidar_package and lidar_plugin'):
        perception_launch(lidar_package='', lidar_plugin='')
    with pytest.raises(RuntimeError, match='livox_package and livox_plugin'):
        perception_launch(livox_package='driver_without_class')


def test_unregistered_component_fails_before_launch(perception_launch, tmp_path, monkeypatch):
    """Reject absent packages and incorrect plugin names."""
    _register(tmp_path, monkeypatch, detector='DemoDetector')
    with pytest.raises(RuntimeError, match='no registered components'):
        perception_launch(lidar_package='missing', lidar_plugin='DemoDetector')
    with pytest.raises(RuntimeError, match='does not register'):
        perception_launch(lidar_package='detector', lidar_plugin='WrongClass')


@pytest.mark.parametrize('prefix', ['lidar', 'fusion', 'livox', 'zed'])
def test_missing_parameter_file_fails_before_launch(perception_launch, tmp_path, prefix):
    """Refuse a configuration whose optional file does not exist."""
    with pytest.raises(RuntimeError, match=f'{prefix}_params does not name a file'):
        perception_launch(**{f'{prefix}_params': str(tmp_path / 'missing.yaml')})


@pytest.mark.parametrize(('prefix', 'yaml_node'), [('livox', '/vendor/driver'), ('zed', '/**')])
def test_driver_parameter_file_reaches_load_request(
        perception_launch, tmp_path, monkeypatch, prefix, yaml_node):
    """Read the effective service request for node-specific and wildcard parameter files."""
    _register(tmp_path, monkeypatch, sensor_driver='DemoDriver')
    settings = tmp_path / 'driver.yaml'
    settings.write_text(f'{yaml_node}:\n  ros__parameters:\n    fixture_value: expected\n')
    driver_args = {f'{prefix}_package': 'sensor_driver', f'{prefix}_plugin': 'DemoDriver',
                   f'{prefix}_params': str(settings), f'{prefix}_namespace': '/vendor'}
    with pytest.raises(RuntimeError, match=f'Set {prefix}_name'):
        perception_launch(lidar='false', fusion='false', **driver_args)
    context, actions = perception_launch(
        lidar='false', fusion='false', **driver_args, **{f'{prefix}_name': 'driver'})
    container, = actions
    driver, = _components(container)
    request = get_composable_node_load_request(driver, context)
    assert request.node_name == 'driver'
    assert request.node_namespace == '/vendor'
    assert {param.name: param.value.string_value for param in request.parameters}[
        'fixture_value'] == 'expected'
