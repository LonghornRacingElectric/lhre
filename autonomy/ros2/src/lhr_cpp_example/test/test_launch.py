"""The example launch file starts range_count, under the name that the node has."""

import importlib.util
import pathlib

from launch_ros.actions import Node
from lhr_cpp import component

LAUNCH_FILE = pathlib.Path(__file__).parent.parent / 'launch' / 'range_count.launch.py'


def _description():
    spec = importlib.util.spec_from_file_location('range_count_launch', LAUNCH_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.generate_launch_description()


def test_starts_the_component_under_its_own_name():
    nodes = [e for e in _description().entities if isinstance(e, Node)]
    assert [(n.node_package, n.node_executable) for n in nodes] == [
        ('lhr_cpp_example', 'range_count_cpp')]
    # The launch file's name is the one that a parameter file uses.
    assert component.start('lhr_cpp_example').name == f'/{nodes[0]._Node__node_name}'
