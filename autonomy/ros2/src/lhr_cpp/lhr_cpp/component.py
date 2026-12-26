"""
Start a node package's component in the test process and read back what it did.

A launch test uses this to run the real C++ node on the parameters that the
launch file gives it. rclcpp throws when an override has another type than the
node declares, but it ignores an override that the node does not declare. So
``start`` refuses that too, or a misspelled name in a launch file would go
unseen. No executor runs, so the node handles no message, and the test waits
for no process and no discovery.
"""

from pathlib import Path
from typing import NamedTuple

from ament_index_python.resources import get_resource
import lhr_cpp_component

# launch_ros gives this to every node that it starts on a simulated clock.
_EVERY_NODE = {'use_sim_time'}


class Started(NamedTuple):
    """What a component declared and connected while it started."""

    name: str
    # Every declared parameter, with the value and the type that the node sees.
    parameters: dict
    subscriptions: list
    publishers: list


def registered(package):
    """Return ``{plugin: library}`` of the components that a package registers."""
    content, prefix = get_resource('rclcpp_components', package)
    pairs = (line.split(';') for line in content.splitlines() if line)
    return {plugin: str(Path(prefix) / library) for plugin, library in pairs}


def start(package, parameters=None, *, remappings=(), plugin=None):
    """
    Make the component once with these parameters, close it and return a Started.

    ``parameters`` is what ``launch_ros.utilities.evaluate_parameters`` gives
    for one node. ``remappings`` holds (from, to) topic pairs. ``plugin`` is
    needed only if the package registers more than one component. Raises
    RuntimeError if the node refuses the parameters, and ValueError if it does
    not declare one of them.
    """
    components = registered(package)
    if plugin is None:
        if len(components) != 1:
            raise ValueError(f'{package} registers {sorted(components)}; name the plugin')
        (plugin,) = components
    # A test has no /clock, and the node would hold its time at zero.
    parameters = {**(parameters or {}), 'use_sim_time': False}
    arguments = [part for source, target in remappings
                 for part in ('-r', f'{source}:={target}')]
    started = Started(**lhr_cpp_component.start(
        components[plugin], plugin, parameters, arguments))
    unknown = sorted(set(parameters) - set(started.parameters) - _EVERY_NODE)
    if unknown:
        raise ValueError(f'{plugin} does not declare {", ".join(unknown)}')
    return started
