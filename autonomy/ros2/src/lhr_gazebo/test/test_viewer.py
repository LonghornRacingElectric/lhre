"""Foxglove is the only viewer: no RViz in the launch, and the demo serves Foxglove."""

import importlib.util
from pathlib import Path
import shutil
import subprocess

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument, RegisterEventHandler
from launch.events import Shutdown
from launch.utilities import perform_substitutions
from launch_ros.actions import Node
import pytest

PKG = Path(__file__).resolve().parents[1]
WORKSPACE = PKG.parents[1]
DEMO = WORKSPACE / 'scripts' / 'run_gazebo_demo.sh'
LAUNCH = ['launch', 'lhr_gazebo', 'gazebo_demo.launch.py']


def _launch_module():
    spec = importlib.util.spec_from_file_location(
        'gazebo_viewer', PKG / 'launch' / 'gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _declared():
    return {action.name: action
            for action in _launch_module().generate_launch_description().entities
            if isinstance(action, DeclareLaunchArgument)}


def test_launch_declares_no_rviz_argument():
    """A stale rviz:= is ignored by ros2 launch, so nothing may read one."""
    declared = _declared()
    assert 'rviz' not in declared
    # Off in the launch, so the gate and fault runners stay off the graph.
    assert perform_substitutions(
        LaunchContext(), declared['foxglove'].default_value) == 'false'


@pytest.mark.parametrize('overrides', [
    {},
    {'gui': 'false'},
    {'perception': 'lidar', 'estimator': 'ekf', 'foxglove': 'true'},
    {'perception': 'lidar', 'enable_stereo_camera': 'true',
     'enable_camera_color_classifier': 'true', 'foxglove': 'true'},
])
def test_launch_starts_no_rviz(monkeypatch, overrides):
    module = _launch_module()
    monkeypatch.setattr(module, '_find_world', lambda _: '/tmp/world.sdf')
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(PKG))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(overrides)
    actions = module._launch_setup(context)
    for action in actions:
        if isinstance(action, RegisterEventHandler):
            # Removes the launch's temporary model overlay.
            action.event_handler.handle(Shutdown(reason='test complete'), context)
    nodes = [a for a in actions if isinstance(a, Node)]
    assert nodes
    assert not [n for n in nodes if 'rviz' in n.node_package or 'rviz' in n.node_executable]
    assert (overrides.get('foxglove') == 'true') == any(
        n.node_package == 'foxglove_bridge' for n in nodes)


def test_package_installs_no_rviz_config():
    assert not list(PKG.glob('config/*.rviz'))
    assert 'rviz' not in (PKG / 'package.xml').read_text()


@pytest.fixture
def demo(tmp_path):
    """Run a copy of run_gazebo_demo.sh against a ros2 that records its arguments."""
    scripts = tmp_path / 'scripts'
    scripts.mkdir()
    shutil.copy(DEMO, scripts)
    record = tmp_path / 'ros2-args.txt'
    (scripts / '_ros_env.sh').write_text(
        f'ros2() {{ printf "%s\\n" "$@" > "{record}"; }}\n')

    def run(*args):
        subprocess.run(['bash', str(scripts / DEMO.name), *args],
                       capture_output=True, text=True, check=True)
        return record.read_text().splitlines()
    return run


@pytest.mark.parametrize('args, expected', [
    ((), ['foxglove:=true']),
    (('gui:=false',), ['foxglove:=true', 'gui:=false']),
    # The port alone keeps the default viewer.
    (('foxglove_port:=8767',), ['foxglove:=true', 'foxglove_port:=8767']),
    (('foxglove:=false',), ['foxglove:=false']),
    (('gui:=false', 'foxglove:=true'), ['gui:=false', 'foxglove:=true']),
    (('world:=/tmp/a b.sdf',), ['foxglove:=true', 'world:=/tmp/a b.sdf']),
])
def test_demo_serves_foxglove_unless_told_not_to(demo, args, expected):
    assert demo(*args) == LAUNCH + expected
