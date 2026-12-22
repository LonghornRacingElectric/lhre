"""Start range_count in Python or C++: ``range_count_impl:=python|cpp``."""

from launch import LaunchDescription
from launch_ros.actions import Node
from lhr_cpp.impl_switch import impl_argument, impl_executable


def generate_launch_description():
    """Declare the switch and start whichever range_count it picks."""
    package, executable = impl_executable(
        'range_count',
        python=('lhr_cpp_example', 'range_count'),
        cpp=('lhr_cpp_example', 'range_count_cpp'))
    return LaunchDescription([
        impl_argument('range_count'),
        # The same node name and parameters for both implementations.
        Node(package=package, executable=executable, name='range_count', output='screen'),
    ])
