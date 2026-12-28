"""Each process of the 2D demo gets the repair of Fast DDS (lhr_vehicle/README.md)."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import ExecuteLocal


def test_the_repair_comes_before_the_first_process(monkeypatch):
    monkeypatch.setenv('LD_PRELOAD', '')
    path = Path(__file__).parents[1] / 'launch' / 'mvs_demo.launch.py'
    spec = importlib.util.spec_from_file_location('mvs_dds', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, ExecuteLocal):
            break
        action.execute(context)
    assert 'liblhr_dds_port_lock.so' in context.environment['LD_PRELOAD']
