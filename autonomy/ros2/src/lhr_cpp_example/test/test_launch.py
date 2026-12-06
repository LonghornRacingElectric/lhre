"""The example launch file starts range_count from the switch, in either version."""

import importlib.util
import pathlib

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions
from launch_ros.actions import Node
import pytest

LAUNCH_FILE = pathlib.Path(__file__).parent.parent / 'launch' / 'range_count.launch.py'


def _description():
    spec = importlib.util.spec_from_file_location('range_count_launch', LAUNCH_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.generate_launch_description()


@pytest.mark.parametrize('impl, executable', [('python', 'range_count'),
                                              ('cpp', 'range_count_cpp')])
def test_switch_picks_the_executable(impl, executable):
    entities = _description().entities
    argument = next(e for e in entities if isinstance(e, DeclareLaunchArgument))
    node = next(e for e in entities if isinstance(e, Node))
    assert argument.name == 'range_count_impl'
    context = LaunchContext()
    context.launch_configurations['range_count_impl'] = impl

    def resolve(value):
        return perform_substitutions(context, normalize_to_list_of_substitutions(value))

    assert resolve(node.node_package) == 'lhr_cpp_example'
    assert resolve(node.node_executable) == executable
