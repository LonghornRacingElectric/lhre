"""
Give the car stack its own ROS network, and show it in Foxglove read-only.

The launch file of the car must include this file before it starts a node. A
node that starts before it joins the default ROS domain, which laptops use,
and a crash of another node can block it.
"""

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction, SetEnvironmentVariable
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from lhr_jetson import shm_clean
from lhr_vehicle.dds import keep_port_locks


def generate_launch_description():
    network = Path(get_package_share_directory('lhr_jetson'), 'config', 'car_network.env')
    variables = [line.split('=', 1) for line in network.read_text().splitlines()
                 if line and not line.startswith('#')]
    return LaunchDescription([
        *[SetEnvironmentVariable(name, value) for name, value in variables],
        # Without it, a node that crashes can block the other nodes for 2 s, many times.
        keep_port_locks(),
        # Killed nodes of the last run leave 34 MB each. It runs to its end before the launch
        # goes on, so no node of the car starts meanwhile.
        OpaqueFunction(function=lambda context: shm_clean.main()),
        DeclareLaunchArgument(
            'foxglove', default_value='true', description='Serve the ROS graph to Foxglove'),
        DeclareLaunchArgument('foxglove_port', default_value='8765'),
        Node(
            package='foxglove_bridge',
            executable='foxglove_bridge',
            name='foxglove_bridge',
            parameters=[{
                'port': ParameterValue(LaunchConfiguration('foxglove_port'), value_type=int),
                # Without clientPublish, parameters and services, a viewer cannot command the
                # car. The default list has them.
                'capabilities': ['connectionGraph', 'assets'],
            }],
            output='screen',
            condition=IfCondition(LaunchConfiguration('foxglove')),
        ),
    ])
