"""Launch only the nodes that run on Orion, on the wall clock.

    ros2 launch car_stack.launch.py [any gazebo_demo argument:=value ...]

Evaluates lhr_gazebo's gazebo_demo.launch.py with the same arguments and
keeps only the car-side nodes, so they get exactly the parameters a gate run
gives them and cannot drift from it. The simulator, its bridges, the sensor
casters, the command adapter, metrics, viewers and fault injection are
dropped, and use_sim_time is turned off in every kept node. Static transform
publishers (the ZED rig) stay: on the car something publishes those too.

CAR_STACK_ONLY=<node>[,<node>...] keeps only those nodes, such as the
detector alone for the real Mid-360 recordings.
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
    only = os.environ.get('CAR_STACK_ONLY')
    if only:
        return node._Node__node_name in only.split(',')
    return (node._Node__node_name in CAR_NODES
            or node.node_executable == 'static_transform_publisher')


def _wall_clock(node):
    """Turn use_sim_time off; return how many parameter sets set it."""
    # Node normalizes each parameter dict at construction: its keys become
    # tuples of substitutions, so match the key's text, not the string.
    found = 0
    for params in node._Node__parameters or []:
        if not isinstance(params, dict):
            continue
        for key in list(params):
            parts = key if isinstance(key, tuple) else (key,)
            if ''.join(p if isinstance(p, str) else getattr(p, 'text', '?')
                       for p in parts) == 'use_sim_time':
                params[key] = False
                found += 1
    return found


def _setup(context):
    nodes = [action for action in DEMO._launch_setup(context)
             if isinstance(action, Node) and _car_side(action)]
    # A node left on sim time waits for a /clock nothing publishes: its
    # subscriptions run but its timers never fire.
    stuck = [str(n._Node__node_name) for n in nodes if not _wall_clock(n)]
    if stuck:
        raise RuntimeError(f'could not turn use_sim_time off in {stuck}')
    names = sorted(str(n._Node__node_name) for n in nodes)
    print(f'car_stack: {len(nodes)} nodes on the wall clock: {" ".join(names)}', flush=True)
    return nodes


def generate_launch_description():
    declared = [a for a in DEMO.generate_launch_description().entities
                if isinstance(a, DeclareLaunchArgument)]
    return LaunchDescription(declared + [OpaqueFunction(function=_setup)])
