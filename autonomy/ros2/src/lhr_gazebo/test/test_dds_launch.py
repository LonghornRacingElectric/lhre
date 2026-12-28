"""Each process of the Gazebo stack gets the repair of Fast DDS (lhr_vehicle/README.md)."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument, ExecuteLocal, RegisterEventHandler
from launch.events import Shutdown

PKG = Path(__file__).resolve().parents[1]


def test_the_repair_comes_before_the_first_process(monkeypatch):
    monkeypatch.setenv('LD_PRELOAD', '')
    spec = importlib.util.spec_from_file_location(
        'gazebo_dds', PKG / 'launch' / 'gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda _: '/tmp/world.sdf')
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(PKG))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    actions = module._launch_setup(context)
    for action in actions:
        if isinstance(action, RegisterEventHandler):
            # Removes the launch's temporary model overlay.
            action.event_handler.handle(Shutdown(reason='test complete'), context)
    for action in actions:
        if isinstance(action, ExecuteLocal):
            break
        action.execute(context)
    assert 'liblhr_dds_port_lock.so' in context.environment['LD_PRELOAD']
