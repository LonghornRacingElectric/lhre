"""
Run the perception stack on the live Mid-360 and ZED 2i, sensors on a table.

    ros2 launch ./bench.launch.py lidar_height:=0.92 lidar_upside_down:=true \
        camera:=true camera_x:=0.02 camera_z:=1.01 [safety:=true]
    ros2 launch ./bench.launch.py replay:=<bag> [camera:=true] [same mount arguments]

Starts livox_ros_driver2 (lidar:=true) and the ZED ROS 2 wrapper
(camera:=true), remapped to the stack's topic names, or, with
replay:=<bag>, replay.py in place of both drivers. The names include both
ZED images and their compressed copies, so the master Foxglove layout's
Drive tab draws a bench session as it draws a Gazebo run. The sensors sit
still and there is no EKF, so every transform is fixed: map to base_link is
identity (the car at the origin, never moving), and base_link is the floor
directly under the LiDAR. base_link to the LiDAR and to the camera come from
the tape-measured arguments below.

The detector and camera_lidar_fusion are taken from gazebo_demo.launch.py
evaluated with the gate stack's arguments (../tools/gate/stack.args), so they
get exactly the gate's settings (no scan stacking, 1-point clusters, a 0.15
to 1.05 m height band and the rest), with use_sim_time off and
lidar_sensor_transform_source:=tf so the detector reads the taped mount.
lidar_ground_model is the gate's plane: the detector measures heights above
the floor it fits in each scan, so a small error in the taped height or
pitch does not move the band. A rejected fit uses base_link for that scan.

safety_node (safety:=true) runs with its LiDAR check at the gate's 0.3 s.
The bench has no odometry, controller, planner, wheel speeds or car IMU, and
ODOM_STALE and CMD_STALE rank above LIDAR_STALE, so their timeouts and the one
of the path are set out of reach and the IMU and wheel checks are off;
otherwise the status would never show LIDAR_STALE. It still reports STEER_TRACKING (no steering
measurement) and never arms, so it never latches: measure.py reads only
whether its live fault is LIDAR_STALE.

Every resolved argument is written to $BENCH_STATE (default
/tmp/lhr-bench-launch.txt), which record.sh copies into the session sidecar.
"""
import importlib.util
import math
import os
import time

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, ExecuteProcess, GroupAction,
                            IncludeLaunchDescription, OpaqueFunction)
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.utilities import perform_substitutions
from launch_ros.actions import Node, SetRemap

HERE = os.path.dirname(os.path.abspath(__file__))
STACK_ARGS = os.path.join(HERE, '..', 'tools', 'gate', 'stack.args')
GATE_NODES = ('lidar_cone_detector', 'camera_lidar_fusion')
# The stack's camera names (gazebo_demo's ZED bridge), which fusion and the
# master Foxglove layout read.
FUSION_IMAGE = '/lhr/sensor/zed2i/left/image_rect'
FUSION_INFO = '/lhr/sensor/zed2i/left/camera_info'
RIGHT_IMAGE = '/lhr/sensor/zed2i/right/image_rect'
RIGHT_INFO = '/lhr/sensor/zed2i/right/camera_info'

ARGS = [
    ('lidar', 'true', 'Start livox_ros_driver2 (ignored with replay)'),
    ('camera', 'false', 'Start the ZED 2i wrapper and camera_lidar_fusion'),
    ('safety', 'false', 'Run safety_node; read only its LIDAR_STALE status'),
    ('replay', '', 'Play this bag (MCAP file or rosbag2 folder) instead of the drivers'),
    ('replay_loops', '1', 'Times to play the replay bag back to back'),
    ('lidar_height', '0.58', 'Floor to the middle of the Mid-360 window, metres'),
    ('lidar_upside_down', 'false', 'true if the Mid-360 hangs upside down, as on the car'),
    ('lidar_pitch_deg', '0.0', 'Mid-360 pitch, degrees, positive nose down'),
    ('lidar_yaw_deg', '0.0', 'Mid-360 yaw from the layout x axis, degrees, positive left'),
    ('camera_x', '0.0', 'Floor mark to the ZED mounting point, forward, metres'),
    ('camera_y', '0.0', 'Floor mark to the ZED mounting point, left, metres'),
    ('camera_z', '1.0', 'Floor to the ZED mounting point (underside), metres'),
    ('camera_pitch_deg', '0.0', 'ZED pitch, degrees, positive nose down'),
    ('camera_yaw_deg', '0.0', 'ZED yaw from the layout x axis, degrees, positive left'),
    ('lidar_ground_model', 'plane',
     'Detector ground model: plane (the gate) fits the floor in each scan, band cuts at '
     'base_link'),
    ('lidar_config', os.path.join(HERE, 'mid360_config.json'),
     'livox_ros_driver2 network config (host and sensor addresses)'),
    ('zed_params', os.path.join(HERE, 'zed_params.yaml'),
     'ZED wrapper parameter override file; empty for the wrapper defaults'),
    ('zed_root_frame', 'zed_camera_link', 'Root frame of the ZED wrapper URDF'),
    ('zed_image_src', '/zed/zed_node/left/color/rect/image',
     'Rectified left image as the wrapper names it'),
    ('zed_info_src', '/zed/zed_node/left/color/rect/camera_info',
     'Its camera_info as the wrapper names it'),
    ('zed_right_image_src', '/zed/zed_node/right/color/rect/image',
     'Rectified right image as the wrapper names it (viewing only)'),
    ('zed_right_info_src', '/zed/zed_node/right/color/rect/camera_info',
     'Its camera_info as the wrapper names it'),
    ('camera_image_topic', FUSION_IMAGE, 'Image topic fusion reads (and record.sh records)'),
    ('camera_info_topic', FUSION_INFO, 'camera_info topic fusion reads'),
]


def _demo():
    path = os.path.join(get_package_share_directory('lhr_gazebo'), 'launch',
                        'gazebo_demo.launch.py')
    spec = importlib.util.spec_from_file_location('gazebo_demo_for_bench', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _gate_args():
    """Return the gate stack's arguments, without the plant, which picks no node here."""
    args = {}
    with open(STACK_ARGS) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and ':=' in line:
                key, value = line.split(':=', 1)
                if key != 'plant':
                    args[key] = value
    args['lidar_sensor_transform_source'] = 'tf'
    return args


def _wall_clock(node):
    """Turn use_sim_time off in a node from gazebo_demo; return how many sets set it."""
    # As in ../2026-12-05-orin-headroom/car_stack.launch.py: Node turns each
    # parameter key into a tuple of substitutions at construction.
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


def _gate_nodes(context, want):
    """Evaluate gazebo_demo with the gate's arguments and keep only the wanted nodes."""
    demo = _demo()
    configs = context.launch_configurations
    saved = dict(configs)
    for action in demo.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument) and action.name not in configs:
            configs[action.name] = perform_substitutions(context, action.default_value)
    configs.update(_gate_args())
    nodes = [a for a in demo._launch_setup(context)
             if isinstance(a, Node) and a._Node__node_name in want]
    # The nodes resolve their LaunchConfiguration parameters when they run, so
    # the gate's values stay; only the bench's own names are put back.
    for key in ARGS:
        if key[0] in saved:
            configs[key[0]] = saved[key[0]]
    stuck = [n._Node__node_name for n in nodes if not _wall_clock(n)]
    if stuck or len(nodes) != len(want):
        raise RuntimeError(f'gate nodes: wanted {want}, use_sim_time stuck in {stuck}')
    return nodes


def _static_tf(parent, child, x=0.0, y=0.0, z=0.0, roll=0.0, pitch=0.0, yaw=0.0):
    return Node(
        package='tf2_ros', executable='static_transform_publisher',
        name=f'bench_{child}_tf', output='screen',
        arguments=['--x', str(x), '--y', str(y), '--z', str(z),
                   '--roll', str(roll), '--pitch', str(pitch), '--yaw', str(yaw),
                   '--frame-id', parent, '--child-frame-id', child])


def _flag(value):
    return value.lower() == 'true'


def _setup(context):
    c = {name: context.launch_configurations[name] for name, _, _ in ARGS}
    replay = c['replay']
    lidar = _flag(c['lidar']) and not replay
    camera = _flag(c['camera'])
    deg = math.radians
    actions = [
        _static_tf('map', 'base_link'),
        _static_tf('base_link', 'livox_frame', z=float(c['lidar_height']),
                   roll=math.pi if _flag(c['lidar_upside_down']) else 0.0,
                   pitch=deg(float(c['lidar_pitch_deg'])), yaw=deg(float(c['lidar_yaw_deg']))),
    ]
    if camera:
        actions.append(_static_tf(
            'base_link', c['zed_root_frame'], x=float(c['camera_x']), y=float(c['camera_y']),
            z=float(c['camera_z']), pitch=deg(float(c['camera_pitch_deg'])),
            yaw=deg(float(c['camera_yaw_deg']))))

    if lidar:
        actions.append(Node(
            package='livox_ros_driver2', executable='livox_ros_driver2_node',
            name='livox_lidar_publisher', output='screen',
            parameters=[{
                'xfer_format': 0,  # PointCloud2; 1 is Livox's own message
                'multi_topic': 0,
                'data_src': 0,
                'publish_freq': 10.0,
                'output_data_type': 0,
                'frame_id': 'livox_frame',
                'user_config_path': c['lidar_config'],
                'cmdline_input_bd_code': 'livox0000000001',
                'lvx_file_path': '',
            }],
            # The IMU stays on /livox/imu: the driver reports acceleration in
            # g, not the m/s^2 the EKF's /lhr/imu/data expects, and the bench
            # runs no EKF.
            remappings=[('/livox/lidar', '/lhr/lidar/points')]))
    if camera and not replay:
        zed_args = {'camera_model': 'zed2i', 'camera_name': 'zed',
                    'publish_tf': 'false', 'publish_map_tf': 'false'}
        if c['zed_params']:
            zed_args['ros_params_override_path'] = c['zed_params']
        launch_file = os.path.join(get_package_share_directory('zed_wrapper'), 'launch',
                                   'zed_camera.launch.py')
        images = [(c['zed_image_src'], c['camera_image_topic']),
                  (c['zed_right_image_src'], RIGHT_IMAGE)]
        remaps = [*images, (c['zed_info_src'], c['camera_info_topic']),
                  (c['zed_right_info_src'], RIGHT_INFO),
                  # image_transport advertises <image>/compressed itself, and a
                  # remap matches whole names only, so each copy needs its own.
                  *[(f'{src}/compressed', f'{dst}/compressed') for src, dst in images]]
        actions.append(GroupAction([
            *[SetRemap(src=src, dst=dst) for src, dst in remaps],
            IncludeLaunchDescription(PythonLaunchDescriptionSource(launch_file),
                                     launch_arguments=zed_args.items()),
        ]))
    if replay:
        topics = ['/lhr/lidar/points', '/livox/imu']
        if camera:
            topics += [c['camera_image_topic'], c['camera_info_topic']]
        actions.append(ExecuteProcess(
            cmd=['python3', os.path.join(HERE, 'replay.py'), replay,
                 '--loops', c['replay_loops'], '--topics', *topics],
            name='replay', output='screen'))

    want = GATE_NODES if camera else GATE_NODES[:1]
    for node in _gate_nodes(context, want):
        if node._Node__node_name == 'camera_lidar_fusion':
            actions.append(GroupAction([
                SetRemap(src=FUSION_IMAGE, dst=c['camera_image_topic']),
                SetRemap(src=FUSION_INFO, dst=c['camera_info_topic']),
                node]))
        else:
            actions.append(node)

    if _flag(c['safety']):
        out_of_reach = 1e6  # seconds; see the module docstring
        actions.append(Node(
            package='lhr_safety', executable='safety_node_cpp', name='safety_node',
            output='screen', parameters=[{
                'monitor_lidar': True,
                'lidar_timeout_s': 0.3,  # the gate's safety_lidar_timeout_s
                'monitor_imu': False,
                'monitor_wheels': False,
                'monitor_perception': True,
                'cone_topic': '/lhr/sensor/cones_detected',
                'odom_timeout_s': out_of_reach,
                'path_timeout_s': out_of_reach,
                'cmd_timeout_s': out_of_reach,
            }]))

    state = os.environ.get('BENCH_STATE', '/tmp/lhr-bench-launch.txt')
    with open(state, 'w') as f:
        f.write(f'# bench.launch.py, started {time.strftime("%Y-%m-%d %H:%M:%S %Z")}\n')
        f.writelines(f'{name}:={value}\n' for name, value in c.items())
    print(f'bench: lidar={lidar} camera={camera} replay={replay or "no"} '
          f'safety={c["safety"]}; arguments in {state}', flush=True)
    return actions


def generate_launch_description():
    return LaunchDescription(
        [DeclareLaunchArgument(name, default_value=default, description=text)
         for name, default, text in ARGS] + [OpaqueFunction(function=_setup)])
