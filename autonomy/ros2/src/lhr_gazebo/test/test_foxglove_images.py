"""Foxglove gets a compressed copy of every image the Gazebo launch publishes."""

import importlib.util
from pathlib import Path
import re

import pytest
from test_lidar_source import launch_nodes, NodeConfig

PKG = Path(__file__).resolve().parents[1]
LEFT = '/lhr/sensor/zed2i/left/image_rect'
RIGHT = '/lhr/sensor/zed2i/right/image_rect'
COLORS = '/lhr/perception/cone_colors/debug_image'
LAYOUT = PKG.parents[1] / 'foxglove' / 'lhr_master.json'
VIEWERS = {'foxglove_bridge', 'vehicle_viz', 'world_viz'}


def _nodes(monkeypatch, **overrides):
    # stereo_actions and the republishers import Node from launch_ros themselves.
    monkeypatch.setattr('launch_ros.actions.Node', NodeConfig)
    return launch_nodes(monkeypatch, **overrides)


def _republishers(nodes):
    """Raw input topic -> republish node."""
    return {dict(node['remappings'])['in']: node for node in nodes.values()
            if node['package'] == 'image_transport'}


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('cameras, published', [
    ({}, set()),
    ({'enable_stereo_camera': 'true'}, {LEFT, RIGHT}),
    ({'enable_stereo_camera': 'true', 'enable_camera_color_classifier': 'true'},
     {LEFT, RIGHT, COLORS}),
])
@pytest.mark.parametrize('foxglove', ['false', 'true'])
def test_compressed_copies_follow_foxglove_and_sources(
        monkeypatch, perception, cameras, published, foxglove):
    """Each raw image gets one republisher, only with foxglove:=true."""
    baseline = _nodes(monkeypatch, perception=perception, **cameras)
    nodes = _nodes(monkeypatch, perception=perception, foxglove=foxglove, **cameras)
    republishers = _republishers(nodes)
    assert set(republishers) == (published if foxglove == 'true' else set())
    added = {node['name'] for node in republishers.values()}
    assert set(nodes) - set(baseline) == (VIEWERS | added if foxglove == 'true' else set())
    assert all(nodes[name] == config for name, config in baseline.items())
    for topic, node in republishers.items():
        assert node['executable'] == 'republish'
        assert node['remappings'] == [('in', topic), ('out/compressed', f'{topic}/compressed')]
        assert node['parameters'] == ({
            'in_transport': 'raw',
            'out_transport': 'compressed',
            f'qos_overrides.{topic}.subscription.reliability': 'best_effort',
        },)


def test_master_layout_images_are_published_on_the_fmu_stack(monkeypatch):
    """Every /compressed topic the master layout reads exists on the stack it was built on."""
    from launch import LaunchContext
    from launch.actions import DeclareLaunchArgument, RegisterEventHandler
    from launch.event_handlers import OnShutdown
    from launch.events import Shutdown
    from launch_ros.actions import Node

    wanted = set(re.findall(r'(/[\w/]+/compressed)\b', LAYOUT.read_text()))
    assert wanted, 'the layout no longer reads any compressed image'
    # Real nodes: the FMU plant's process handlers refuse the stand-in.
    spec = importlib.util.spec_from_file_location(
        'foxglove_fmu_launch', PKG / 'launch' / 'gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(PKG))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(
        plant='fmu', perception='lidar', estimator='ekf', foxglove='true',
        enable_stereo_camera='true', enable_camera_color_classifier='true',
        enable_camera_lidar_fusion='true')
    actions = module._launch_setup(context)
    outputs = set()
    for node in actions:
        if isinstance(node, Node) and node.node_package == 'image_transport':
            node._perform_substitutions(context)
            outputs.add(dict(node.expanded_remapping_rules)['out/compressed'])
    for action in actions:  # Remove the launch-local model overlay.
        if (isinstance(action, RegisterEventHandler)
                and isinstance(action.event_handler, OnShutdown)):
            action.event_handler.handle(Shutdown(reason='test complete'), context)
    assert wanted <= outputs
