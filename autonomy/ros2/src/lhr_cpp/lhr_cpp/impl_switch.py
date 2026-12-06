"""
Pick a node's Python or C++ implementation from a launch argument.

During the port both versions of a node are installed (ADR-020).
``<name>_impl`` chooses which one launch starts. Parameters and remappings
stay the same for both, because the C++ shell keeps the Python node's node
name, topics and parameter names.
"""

from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration, PythonExpression

IMPLEMENTATIONS = ('python', 'cpp')


def impl_argument(name, default='python'):
    """Declare ``<name>_impl``, limited to the two implementations."""
    return DeclareLaunchArgument(
        f'{name}_impl',
        default_value=default,
        choices=list(IMPLEMENTATIONS),
        description=f'Which {name} implementation to run: python or cpp',
    )


def impl_executable(name, python, cpp):
    """
    Return the package and executable that ``<name>_impl`` selects.

    ``python`` and ``cpp`` are ``(package, executable)`` pairs. The results are
    substitutions for the ``package`` and ``executable`` of a
    ``launch_ros.actions.Node``.
    """
    impl = LaunchConfiguration(f'{name}_impl')

    def pick(index):
        return PythonExpression(
            [repr(cpp[index]), " if '", impl, "' == 'cpp' else ", repr(python[index])])

    return pick(0), pick(1)
