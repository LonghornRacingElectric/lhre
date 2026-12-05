"""Launch only the nodes that run on Orion, on the wall clock.

    ros2 launch car_stack.launch.py [any gazebo_demo argument:=value ...]

Evaluates lhr_gazebo's gazebo_demo.launch.py with the same arguments and
keeps only the car-side nodes, so they get exactly the parameters a gate run
gives them and cannot drift from it. The simulator, its bridges, the sensor
casters, the command adapter, metrics, viewers and fault injection are
dropped, and use_sim_time is turned off in every kept node. Static transform
publishers (the ZED rig) stay: on the car something publishes those too.
"""
import importlib.util
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch_ros.actions import Node

CAR_NODES = {
    'lidar_cone_detector', 'camera_lidar_fusion', 'camera_color_classifier',
    'ekf_node', 'track_builder', 'skidpad_planner', 'pure_pursuit',
    'mission_manager', 'safety_node',
}


def _demo():
    path = os.path.join(get_package_share_directory('lhr_gazebo'), 'launch',
                        'gazebo_demo.launch.py')
    spec = importlib.util.spec_from_file_location('gazebo_demo_for_car', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DEMO = _demo()


def _car_side(node):
    # The launch tests read the same private fields (test_launch_param_types).
    return (node._Node__node_name in CAR_NODES
            or node.node_executable == 'static_transform_publisher')


def _setup(context):
    nodes = []
    for action in DEMO._launch_setup(context):
        if not isinstance(action, Node) or not _car_side(action):
            continue
        for params in action._Node__parameters or []:
            if isinstance(params, dict) and 'use_sim_time' in params:
                params['use_sim_time'] = False
        nodes.append(action)
    names = sorted(str(n._Node__node_name) for n in nodes)
    print(f'car_stack: {len(nodes)} nodes: {" ".join(names)}', flush=True)
    return nodes


def generate_launch_description():
    declared = [a for a in DEMO.generate_launch_description().entities
                if isinstance(a, DeclareLaunchArgument)]
    return LaunchDescription(declared + [OpaqueFunction(function=_setup)])
