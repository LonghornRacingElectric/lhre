"""Start range_count."""

from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():
    """Start the node under the name that parameter files use."""
    return LaunchDescription([
        Node(package='lhr_cpp_example', executable='range_count_cpp', name='range_count',
             output='screen'),
    ])
