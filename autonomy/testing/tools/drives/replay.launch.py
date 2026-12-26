"""
Play a recorded drive through the real perception nodes and record what they publish.

    ros2 launch ./replay.launch.py drive:=<drive folder> out:=<new bag folder>

The nodes come from gazebo_demo.launch.py with the arguments of the gate
(../gate/stack.args), as on the bench, so they have the default
implementations and the gate's settings. Only two things differ: the detector
reads the LiDAR mount from the bag's TF, and the color classifier also runs.
The bag gives the clock. score.py reads the result.
"""
import importlib.util
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, EmitEvent, ExecuteProcess, OpaqueFunction,
                            RegisterEventHandler, TimerAction)
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch.utilities import perform_substitutions
from launch_ros.actions import Node

STACK_ARGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'gate', 'stack.args')
NODES = ('lidar_cone_detector', 'camera_color_classifier', 'camera_lidar_fusion')
OUTPUTS = ('/lhr/sensor/cones_detected', '/lhr/perception/cones_classified',
           '/lhr/perception/cones_fused')


def stack_args(path=STACK_ARGS):
    """Return the gate's arguments without the plant, which starts none of these nodes."""
    args = {}
    with open(path) as lines:
        for line in lines:
            key, found, value = line.strip().partition(':=')
            if found and not key.startswith('#') and key != 'plant':
                args[key] = value
    return {**args, 'lidar_sensor_transform_source': 'tf', 'enable_camera_color_classifier': 'true'}


def perception_nodes(context):
    """Evaluate gazebo_demo with the gate's arguments and keep the perception nodes."""
    path = os.path.join(get_package_share_directory('lhr_gazebo'), 'launch', 'gazebo_demo.launch.py')
    spec = importlib.util.spec_from_file_location('gazebo_demo_for_drives', path)
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    configs = context.launch_configurations
    for action in demo.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument) and action.name not in configs:
            configs[action.name] = perform_substitutions(context, action.default_value)
    configs.update(stack_args())
    nodes = [a for a in demo._launch_setup(context)
             if isinstance(a, Node) and a._Node__node_name in NODES]
    names = sorted(n._Node__node_name for n in nodes)
    if names != sorted(NODES):
        raise RuntimeError(f'gazebo_demo.launch.py gave {names}, not {sorted(NODES)}')
    return nodes


def _setup(context):
    drive, out = (os.path.abspath(context.launch_configurations[k]) for k in ('drive', 'out'))
    rate = context.launch_configurations['rate']
    play = ExecuteProcess(cmd=['ros2', 'bag', 'play', os.path.join(drive, 'bag'), '--clock', '200',
                               '--delay', '3', '--disable-keyboard-controls', '--rate', rate],
                          output='screen')
    record = ExecuteProcess(cmd=['ros2', 'bag', 'record', '--use-sim-time', '-s', 'mcap', '-o', out,
                                 *(['--topics', *OUTPUTS])], output='screen')
    finished = RegisterEventHandler(OnProcessExit(
        target_action=play, on_exit=[TimerAction(period=2., actions=[EmitEvent(event=Shutdown())])]))
    return [*perception_nodes(context), record, finished, play]


def generate_launch_description():
    """Declare the drive, the output and the play rate."""
    return LaunchDescription([
        DeclareLaunchArgument('drive', description='The folder of a recorded drive'),
        DeclareLaunchArgument('out', description='The new folder for the bag of the outputs'),
        DeclareLaunchArgument('rate', default_value='1.0', description='The play rate'),
        OpaqueFunction(function=_setup)])
