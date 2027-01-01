"""
Launch the FSAE autonomy stack with Gazebo Harmonic physics simulation.

Replaces lhr_sim_kinematic with Gazebo for physics and odometry.
Perception is selectable: 'sim' (physical cones + sensor_sim) or 'lidar' (LiDAR).
The upper stack (track_builder, control, mission_manager, metrics) is unchanged.

Usage:
    ros2 launch lhr_gazebo gazebo_demo.launch.py
    ros2 launch lhr_gazebo gazebo_demo.launch.py gui:=false
    ros2 launch lhr_gazebo gazebo_demo.launch.py foxglove:=true
    ros2 launch lhr_gazebo gazebo_demo.launch.py perception:=lidar
    ros2 launch lhr_gazebo gazebo_demo.launch.py track_style:=oval
    ros2 launch lhr_gazebo gazebo_demo.launch.py track_style:=oval perception:=lidar
"""

import os
from uuid import uuid4
import xml.etree.ElementTree as ET

from ament_index_python.packages import get_package_share_directory, PackageNotFoundError
from launch import LaunchContext, LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    ExecuteProcess,
    LogInfo,
    OpaqueFunction,
    RegisterEventHandler,
    SetEnvironmentVariable,
)
from launch.event_handlers import OnShutdown
from launch.substitutions import LaunchConfiguration, PythonExpression
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from lhr_lidar_cone_detector.ground_plane import (
    DEFAULT_GROUND_MODEL, GROUND_FIT_DEFAULTS, GROUND_MODELS)
from lhr_skidpad_planner.defaults import PLANNER_DEFAULTS, TOPIC_DEFAULTS
from lhr_vehicle import load_vehicle
from lhr_vehicle.dds import keep_port_locks
import yaml


def _float(name):
    """Forward a launch argument as a double, so v_max:=5 is not an int."""
    return ParameterValue(LaunchConfiguration(name), value_type=float)


MID360_MOUNT = ('x_m', 'y_m', 'z_m', 'roll_rad', 'pitch_rad', 'yaw_rad')
# The base_link cut the old sensor-frame band (-0.40 m) gave at the old nose mount.
# At 0.05 m, range noise on ground hits near the car became 123 false cones
# on one lap (testing/2026-11-08-lidar-mount-study).
MID360_MIN_GROUND_CUT_M = 0.15


def _mid360_mount_default():
    """Return the mount the detector assumes without tf: autonomy.yml's."""
    vehicle = load_vehicle()
    return dict(zip(MID360_MOUNT, (*vehicle.lidar_position_m, *vehicle.lidar_rpy_rad)))


def _check_mid360_mount(configs):
    """
    Refuse a moved Mid-360 unless the detector reads the move.

    By default the detector places the cloud at the autonomy.yml mount, so a
    caster moved, pitched or flipped away from it would hand the detector a
    cloud it misplaces, silently.
    """
    moved = any(float(configs.get(f'mid360_mount_{name}', value)) != value
                for name, value in _mid360_mount_default().items())
    if moved and (configs.get('lidar_sensor_transform_source') != 'tf'
                  or configs.get('lidar_height_filter_frame') != 'base_link'
                  or float(configs.get('lidar_ground_z_min', '0')) < MID360_MIN_GROUND_CUT_M):
        raise ValueError(
            'A moved Mid-360 mount needs lidar_sensor_transform_source:=tf, '
            'lidar_height_filter_frame:=base_link and '
            f'lidar_ground_z_min of at least {MID360_MIN_GROUND_CUT_M} m')


def _find_world(context: LaunchContext):
    """
    Resolve the world SDF path from track_style and seed.

    Search order:
      1. Explicit ``world`` argument (if the user overrode it)
      2. Generated ``<track_style>_seed<seed>.sdf`` or fixed ``<layout>.sdf`` in source
      3. Same pattern in the installed share directory

    Fixed competition layouts use seed 1 and observe their physical world cones.
    Generated layouts must agree with trackgen for the selected style and seed.
    """
    world_arg = context.launch_configurations.get('world', '')
    track_style = context.launch_configurations.get('track_style', 'autocross')
    seed = context.launch_configurations.get('seed', '1')

    # An explicit typo must not silently select a different scene.
    if world_arg:
        if not os.path.isfile(world_arg):
            raise ValueError(f'World file does not exist: {world_arg!r}')
        return world_arg

    from lhr_gazebo.imported_tracks import COURSES
    if track_style in COURSES and seed != '1':
        raise ValueError('competition layouts are fixed; use seed:=1')
    expected = (f'{track_style}.sdf' if track_style in COURSES
                else f'{track_style}_seed{seed}.sdf')

    # Source tree (launch/ is one level below the package root)
    launch_dir = os.path.dirname(os.path.abspath(__file__))
    src_worlds = os.path.join(launch_dir, os.pardir, 'worlds')
    src_path = os.path.join(src_worlds, expected)
    if os.path.isfile(src_path):
        return os.path.abspath(src_path)

    # Installed share directory
    try:
        pkg_share = get_package_share_directory('lhr_gazebo')
        share_path = os.path.join(pkg_share, 'worlds', expected)
        if os.path.isfile(share_path):
            return share_path
    except PackageNotFoundError:
        pass  # not installed: the caller reports the missing world

    return ''


def _fault_remaps(fault: str, use_ekf: bool, configs: dict) -> dict:
    """
    Where fault:=<kind> splices fault_injector in: node name -> remappings.

    A topic fault moves the producer (or, for steer_freeze, the consumer) onto
    a side topic so the injector sits in the middle. Process faults need no
    rewiring. No fault means no change to any node. A fault that cannot trip
    under the other launch arguments fails the launch.
    """
    if not fault:
        return {}
    from lhr_gazebo.fault_injector import FAULTS
    if fault not in FAULTS:
        raise RuntimeError(
            f'Unknown fault {fault!r}, expected one of {sorted(FAULTS)}')
    for arg, value in FAULTS[fault].needs:
        if configs.get(arg, '').lower() != value:
            raise RuntimeError(f'fault:={fault} can only trip with {arg}:={value}')
    odom_raw = [('/lhr/vehicle/odom', '/lhr/vehicle/odom_raw')]
    # Under ekf the bridge's odom is already truth; corrupt the estimate.
    odom_owner = 'ekf_node' if use_ekf else 'ros_gz_bridge'
    cloud_owner = 'lidar_sim' if configs.get('lidar_source') == 'mid360' else 'ros_gz_bridge'
    return {
        'odom_nan': {odom_owner: odom_raw},
        'odom_spike': {odom_owner: odom_raw},
        **dict.fromkeys(('lidar_drop', 'lidar_blind', 'lidar_old'), {cloud_owner: [
            ('/lhr/lidar/points', '/lhr/lidar/points_raw')]}),
        # Gazebo's physics IMU comes over the bridge; inertial_sim makes the
        # wheel speeds from truth.
        'imu_drop': {'ros_gz_bridge': [('/lhr/imu/data', '/lhr/imu/data_raw')]},
        'wheel_drop': {'inertial_sim': [
            ('/lhr/sensor/wheel_speeds', '/lhr/sensor/wheel_speeds_raw')]},
        'cmd_nan': {'pure_pursuit': [
            ('/lhr/vehicle/cmd', '/lhr/vehicle/cmd_raw')]},
        'steer_freeze': {'joint_cmd_adapter': [
            ('/lhr/vehicle/cmd', '/lhr/vehicle/cmd_actuated')]},
    }.get(fault, {})


def _phone_estop_on(configs: dict) -> bool:
    """
    Return whether phone_estop:=true, after a check that it can work.

    A wrong combination fails the launch. A phone e-stop that cannot stop the
    car, or a car that starts without a Go from the phone, would look correct.
    """
    if configs.get('phone_estop', 'false').lower() != 'true':
        return False
    if configs.get('safety', 'false').lower() != 'true':
        raise RuntimeError('phone_estop:=true stops the car through the safety heartbeat, '
                           'so it needs safety:=true')
    if configs.get('auto_go', 'true').lower() != 'false':
        raise RuntimeError('phone_estop:=true takes Go from the phone, so it needs auto_go:=false')
    if configs.get('phone_estop_max_age_ms', '0') == '0':
        raise RuntimeError('phone_estop:=true needs phone_estop_max_age_ms:=<ms>. '
                           '#200 picks it for the car, so there is no default')
    if not os.path.isfile(configs.get('phone_estop_keys', '')):
        raise RuntimeError('phone_estop:=true needs phone_estop_keys:=<key list file>. '
                           'phone_estop_sender new-key makes one')
    return True


def _launch_setup(context: LaunchContext):
    """
    Build all launch actions.

    Called via OpaqueFunction so we can resolve the world path from
    track_style + seed at launch time.
    """
    track_style = context.launch_configurations.get('track_style', 'autocross')
    plant = context.launch_configurations.get('plant', 'gazebo')
    if plant not in ('gazebo', 'fmu'):
        raise ValueError('plant must be gazebo or fmu')
    external_plant = plant == 'fmu'
    world_path = _find_world(context)
    if not world_path:
        seed = context.launch_configurations.get('seed', '1')
        raise RuntimeError(
            f'No world for track_style:={track_style} seed:={seed}. Generate it '
            f'from autonomy/ros2 with: python3 src/lhr_gazebo/scripts/generate_world.py '
            f'--style {track_style} --seed {seed} '
            f'--output src/lhr_gazebo/worlds/{track_style}_seed{seed}.sdf, then rebuild')

    from lhr_gazebo.imported_tracks import COURSES
    from lhr_metrics.reference import imported_reference
    try:
        imported = imported_reference(world_path) if os.path.isfile(world_path) else None
    except ET.ParseError as error:
        source = context.launch_configurations.get('lidar_source', 'gazebo')
        reason = 'Unsupported Mid-360 world' if source == 'mid360' else 'Invalid world'
        raise ValueError(f'{reason} {world_path!r}: {error}') from error
    notices = []
    if imported:
        if (track_style != imported['layout_id']
                or context.launch_configurations.get('seed', '1') != '1'):
            raise ValueError('imported world requires its layout_id as track_style and seed:=1')
        violations = imported['rules']['violations']
        if violations:
            if context.launch_configurations.get('allow_noncompliant_track', 'false') != 'true':
                raise ValueError(f'{track_style}: {violations}; acknowledge with '
                                 'allow_noncompliant_track:=true')
            notices.append(LogInfo(msg=f'{track_style} OUTSIDE RULES ENVELOPE: {violations}'))
    elif track_style in COURSES:
        raise ValueError('competition world needs its verified reference sidecar')

    # The event follows the track: the acceleration course only completes
    # under the acceleration mission, which means nothing on a loop.
    mission = context.launch_configurations.get('mission', 'autocross')
    if track_style == 'acceleration':
        mission = 'acceleration'
    elif mission == 'acceleration':
        raise RuntimeError('mission:=acceleration needs track_style:=acceleration')
    if track_style == 'skidpad':
        mission = 'skidpad'
    elif mission == 'skidpad':
        raise RuntimeError('mission:=skidpad needs track_style:=skidpad')
    # As on the car, the planner still runs in the missions without a path, and it is quiet.
    planner_mission = 'autocross' if mission in ('teleop', 'inspection') else mission
    from lhr_trackgen.publish_cones import pairing_width_m
    track_width = pairing_width_m(
        track_style, float(context.launch_configurations.get('width_m', '3.5')))

    pkg_share = get_package_share_directory('lhr_gazebo')
    models_dir = os.path.join(pkg_share, 'models')
    config_dir = os.path.join(pkg_share, 'config')

    perception = context.launch_configurations.get('perception', 'sim')
    lidar_source = context.launch_configurations.get('lidar_source', 'gazebo')
    if lidar_source not in ('gazebo', 'mid360'):
        raise ValueError('lidar_source must be gazebo or mid360')
    if lidar_source == 'mid360' and perception != 'lidar':
        raise ValueError('lidar_source:=mid360 requires perception:=lidar')
    if lidar_source == 'mid360':
        from lhr_lidar_sim.world import load_world_cones
        try:
            load_world_cones(world_path)
        except (OSError, ET.ParseError, ValueError) as error:
            raise ValueError(f'Unsupported Mid-360 world {world_path!r}: {error}') from error
        _check_mid360_mount(context.launch_configurations)
    classify_sides = context.launch_configurations.get(
        'lidar_classify_sides', 'false').lower() == 'true'
    use_ekf = context.launch_configurations.get(
        'estimator', 'truth').lower() == 'ekf'
    fault = context.launch_configurations.get('fault', '')
    fault_remaps = _fault_remaps(fault, use_ekf, context.launch_configurations)
    if external_plant:
        if fault == 'steer_freeze':
            fault_remaps = {'sim_fmu': fault_remaps['joint_cmd_adapter']}
        elif fault == 'imu_drop':
            fault_remaps = {'sim_fmu': fault_remaps['ros_gz_bridge']}
        elif fault == 'wheel_drop':
            fault_remaps = {'sim_fmu': fault_remaps['inertial_sim']}
    # The sensor sim observes the plant, never the injected driving estimate.
    caster_odom = '/lhr/vehicle/odom_truth' if use_ekf else (
        '/lhr/vehicle/odom_raw' if fault in ('odom_nan', 'odom_spike')
        else '/lhr/vehicle/odom')

    teleop_page = mission == 'teleop' and context.launch_configurations.get(
        'teleop_page', 'true').lower() == 'true'
    # Without a picture, the page of the operator gives nobody control.
    enable_stereo = teleop_page or context.launch_configurations.get(
        'enable_stereo_camera', 'false').lower() == 'true'
    camera_nodes = []
    enable_color = context.launch_configurations.get(
        'enable_camera_color_classifier', 'false').lower() == 'true'
    enable_fusion = context.launch_configurations.get(
        'enable_camera_lidar_fusion', 'false').lower() == 'true'
    if enable_fusion and (not enable_stereo or perception != 'lidar'):
        raise RuntimeError(
            'Camera fusion requires enable_stereo_camera:=true and perception:=lidar')
    # Fusion needs inferred sides whenever camera evidence is unavailable.
    classify_sides = classify_sides or enable_fusion
    replay_trace_params = {'trace_replay_lineage': ParameterValue(
        LaunchConfiguration('trace_replay_lineage'), value_type=bool)}
    if enable_color and not enable_stereo:
        raise RuntimeError('Camera classification requires enable_stereo_camera:=true')
    if enable_stereo:
        from lhr_gazebo.stereo_camera import stereo_actions
        camera_nodes = stereo_actions(load_vehicle().stereo_camera, config_dir)
    if enable_color or enable_fusion:
        from lhr_perception_common_core import DEFAULT_THRESHOLDS, validate_config
        thresholds = {
            color: yaml.safe_load(context.launch_configurations[f'cone_color_{color}_hsv'])
            for color in DEFAULT_THRESHOLDS
        }
        min_area = int(context.launch_configurations['cone_color_min_region_area'])
        validate_config(thresholds, min_area)
        color_parameters = {
            'use_sim_time': True,
            'min_region_area': ParameterValue(
                LaunchConfiguration('cone_color_min_region_area'), value_type=int),
            **{f'{color}_hsv': bounds for color, bounds in thresholds.items()},
        }
        if enable_color:
            camera_nodes.append(Node(
                package='lhr_camera_color_classifier',
                executable='camera_color_classifier_cpp',
                name='camera_color_classifier', parameters=[color_parameters], output='screen'))
        if enable_fusion:
            from lhr_camera_lidar_fusion.defaults import FUSION_DEFAULTS
            camera_nodes.append(Node(
                package='lhr_camera_lidar_fusion',
                executable='camera_lidar_fusion_cpp',
                name='camera_lidar_fusion', parameters=[{
                    **color_parameters,
                    **{name: ParameterValue(LaunchConfiguration(f'fusion_{name}'),
                                            value_type=type(default))
                       for name, default in FUSION_DEFAULTS.items()},
                }], output='screen'))

    qt_platform = os.environ.get('QT_QPA_PLATFORM', '')
    qt_env = {}
    if (os.environ.get('WAYLAND_DISPLAY') and os.environ.get('DISPLAY')
            and (not qt_platform or qt_platform.split(';', 1)[0] == 'wayland')):
        # Ogre's GLX windows need XWayland even when Qt prefers Wayland.
        qt_env['QT_QPA_PLATFORM'] = 'xcb'

    resource_path = models_dir
    resource_cleanup = []
    imu_noise = context.launch_configurations.get('imu_noise', 'false').lower() == 'true'
    startup_bias = context.launch_configurations.get(
        'imu_startup_bias', 'true').lower() == 'true'
    gyro_bias = float(context.launch_configurations.get('gyro_bias', '0.0'))
    resources = None
    # Each launch gets its own model overlay without changing the world URI.
    if external_plant:
        from lhr_gazebo.stereo_camera import stereo_model_resources
        resources = stereo_model_resources(models_dir, external_plant=True, stereo=enable_stereo)
    elif enable_stereo or not imu_noise or not startup_bias or gyro_bias != 0.0:
        from lhr_gazebo.imu_model import imu_model_resources
        resources = imu_model_resources(models_dir, stereo=enable_stereo,
                                        noise_enabled=imu_noise, startup_bias=startup_bias,
                                        gyro_bias=gyro_bias)
    if resources is not None:
        resource_path = os.pathsep.join((resources.name, models_dir))
        resource_cleanup.append(RegisterEventHandler(OnShutdown(
            on_shutdown=lambda event, context: resources.cleanup())))
    partition = (context.environment.get('GZ_PARTITION') or 'lhr-fmu-'+uuid4().hex
                 if external_plant else '')
    _gz_env = {
        'GZ_SIM_RESOURCE_PATH': resource_path,
        **({'GZ_PARTITION': partition} if partition else {}),
        'FONTCONFIG_FILE': os.environ.get('FONTCONFIG_FILE') or os.path.join(
            config_dir, 'gazebo-fontconfig.conf'),
        **qt_env,
    }

    # ----- Gazebo server -----
    gui = context.launch_configurations.get('gui', 'true').lower()
    if gui == 'true':
        gz_cmd = ['gz', 'sim', '-r', world_path]
    else:
        gz_cmd = ['gz', 'sim', '-r', '-s', world_path]
    imu_seed = int(context.launch_configurations.get('imu_seed', '1'))
    if not 0 <= imu_seed <= 4294967295:
        raise ValueError('imu_seed must be an unsigned 32-bit integer')
    gz_cmd += ['--seed', str(imu_seed)]

    if external_plant and context.launch_configurations.get(
            'fmu_lockstep', 'true').lower() == 'true':
        gz_cmd.remove('-r')

    gz_sim = ExecuteProcess(
        cmd=gz_cmd,
        output='screen',
        additional_env=_gz_env,
    )

    # ----- ros_gz_bridge -----
    # Under 'ekf' the ground truth Gazebo publishes steps aside so the
    # estimator owns /lhr/vehicle/odom and the map -> base_link transform.
    bridge_remaps = []
    if use_ekf:
        bridge_remaps = [
            ('/lhr/vehicle/odom', '/lhr/vehicle/odom_truth'),
            ('/tf', '/tf_truth'),
        ]

    if lidar_source == 'mid360':
        bridge_remaps.append(('/lhr/lidar/points', '/lhr/lidar/gazebo_points'))

    bridge = Node(
        package='ros_gz_bridge',
        executable='parameter_bridge',
        name='ros_gz_bridge',
        parameters=[{
            'config_file': os.path.join(
                config_dir, 'ros_gz_fmu_bridge.yaml' if external_plant else 'ros_gz_bridge.yaml'),
        }],
        remappings=bridge_remaps + fault_remaps.get('ros_gz_bridge', []),
        output='screen',
    )

    # ----- State estimation -----
    estimation_nodes = []
    if use_ekf and not external_plant:
        # The default Gazebo plant supplies its own physics IMU.
        estimation_nodes.append(Node(
            package='lhr_sensor_sim',
            executable='inertial_sim',
            name='inertial_sim',
            parameters=[{
                'publish_imu': False,
                'wheel_scale_error': _float('wheel_scale_error'),
                'wheel_speed_noise_std': _float('wheel_speed_noise_std'),
                'use_sim_time': True,
            }],
            remappings=fault_remaps.get('inertial_sim', []),
            output='screen',
        ))
    if use_ekf:
        estimation_nodes.append(Node(
            package='lhr_state_estimation',
            executable='ekf_node_cpp',
            name='ekf_node',
            parameters=[{
                # The world file picks the spawn pose, so seed from the
                # first truth sample rather than from a launch argument.
                'init_pose_topic': '/lhr/vehicle/odom_truth',
                'use_sim_time': True,
            }],
            remappings=fault_remaps.get('ekf_node', []),
            output='screen',
        ))

    # ----- Joint command adapter -----
    cmd_adapter = Node(
        package='lhr_gazebo',
        executable='joint_cmd_adapter',
        name='joint_cmd_adapter',
        parameters=[{
            'cmd_timeout_s': ParameterValue(
                LaunchConfiguration('adapter_cmd_timeout_s'), value_type=float),
            'heartbeat_timeout_s': ParameterValue(
                LaunchConfiguration('adapter_heartbeat_timeout_s'), value_type=float),
            'use_sim_time': True,
        }],
        remappings=fault_remaps.get('joint_cmd_adapter', []),
        output='screen',
    )

    plant_nodes = []
    if external_plant:
        from lhr_gazebo.fmu_launch import fmu_actions
        plant_nodes = fmu_actions(context, world_path, caster_odom, use_ekf, fault_remaps)

    # ----- Perception nodes -----
    perception_nodes = []

    if perception == 'sim':
        if imported:
            perception_nodes.append(Node(
                package='lhr_gazebo', executable='world_cones', name='world_cones',
                parameters=[{
                    'world_sdf': ParameterValue(world_path, value_type=str),
                    'use_sim_time': True,
                }], output='screen'))
        else:
            perception_nodes.append(Node(
                package='lhr_trackgen',
                executable='publish_cones',
                name='publish_cones',
                parameters=[{
                    'seed': ParameterValue(LaunchConfiguration('seed'), value_type=int),
                    'track_style': ParameterValue(
                        LaunchConfiguration('track_style'), value_type=str),
                    'num_waypoints': ParameterValue(
                        LaunchConfiguration('num_waypoints'), value_type=int),
                    'width_m': _float('width_m'),
                    'cone_spacing_m': _float('cone_spacing_m'),
                    'use_sim_time': True,
                }],
                output='screen',
            ))
        perception_nodes.append(Node(
            package='lhr_sensor_sim',
            executable='sensor_sim',
            name='sensor_sim',
            parameters=[{
                'fov_deg': _float('fov_deg'),
                'max_range_m': _float('max_range_m'),
                'use_sim_time': True,
            }],
            output='screen',
        ))
    elif perception == 'lidar':
        if lidar_source == 'mid360':
            # On the FMU the caster rides the body like Gazebo's rig does (#460).
            from lhr_gazebo.fmu_launch import BODY_POSE_TOPIC
            perception_nodes.append(Node(
                package='lhr_lidar_sim',
                executable='lidar_sim',
                name='lidar_sim',
                parameters=[{
                    'world_sdf': ParameterValue(world_path, value_type=str),
                    'seed': ParameterValue(LaunchConfiguration('seed'), value_type=int),
                    **{name: _float(f'mid360_{name}') for name in (
                        'frame_rate_hz', 'point_rate_hz', 'max_range_m',
                        'range_noise_std_m', 'dropout_rate')},
                    **{f'mount_{name}': _float(f'mid360_mount_{name}') for name in MID360_MOUNT},
                    **{name: ParameterValue(LaunchConfiguration(f'mid360_{name}'),
                                            value_type=str)
                       for name in ('elevation_profile', 'return_profile', 'self_occlusion')},
                    'self_occlusion_driver': ParameterValue(
                        LaunchConfiguration('mid360_self_occlusion_driver'), value_type=bool),
                    'use_sim_time': True,
                }],
                remappings=[('/lhr/vehicle/odom',
                             BODY_POSE_TOPIC if external_plant else caster_odom),
                            *fault_remaps.get('lidar_sim', [])],
                output='screen',
            ))
        perception_nodes.append(Node(
            package='lhr_lidar_cone_detector',
            executable='lidar_cone_detector_cpp',
            name='lidar_cone_detector',
            parameters=[{
                'use_sim_time': True,
                'max_range': 20.0,
                'min_range': 0.8,
                'cluster_radius': 0.5,
                'ground_z_min': ParameterValue(
                    LaunchConfiguration('lidar_ground_z_min'), value_type=float),
                'ground_z_max': ParameterValue(
                    LaunchConfiguration('lidar_ground_z_max'), value_type=float),
                'min_cluster_points': ParameterValue(
                    LaunchConfiguration('lidar_min_cluster_points'), value_type=int),
                'dedup_radius': ParameterValue(
                    LaunchConfiguration('lidar_dedup_radius'), value_type=float),
                'min_cone_sightings': ParameterValue(
                    LaunchConfiguration('lidar_min_cone_sightings'), value_type=int),
                'max_empty_scans': ParameterValue(
                    LaunchConfiguration('lidar_max_empty_scans'), value_type=int),
                'max_cluster_points': ParameterValue(
                    LaunchConfiguration('lidar_max_cluster_points'), value_type=int),
                'stack_window_sec': ParameterValue(
                    LaunchConfiguration('lidar_stack_window_sec'), value_type=float),
                'stack_max_frames': ParameterValue(
                    LaunchConfiguration('lidar_stack_max_frames'), value_type=int),
                'transform_wait_sec': ParameterValue(
                    LaunchConfiguration('lidar_transform_wait_sec'), value_type=float),
                'sensor_transform_source': ParameterValue(
                    LaunchConfiguration('lidar_sensor_transform_source'), value_type=str),
                'height_filter_frame': ParameterValue(
                    LaunchConfiguration('lidar_height_filter_frame'), value_type=str),
                'ground_model': ParameterValue(
                    LaunchConfiguration('lidar_ground_model'), value_type=str),
                **{name: ParameterValue(LaunchConfiguration(f'lidar_{name}'),
                                        value_type=type(default))
                   for name, default in GROUND_FIT_DEFAULTS.items()},
                'classify_sides': classify_sides,
                **replay_trace_params,
            }],
            output='screen',
        ))

    # ----- Track builder -----
    if mission == 'skidpad':
        # The skidpad follows the rules geometry, not a centerline built from
        # cones, so its planner replaces track_builder in both branches. It
        # reads plain cone positions either way; the camera colors fusion
        # measures are only a check on its fit.
        color_topic = context.launch_configurations.get('skidpad_color_topic', '') or (
            '/lhr/perception/cones_fused' if enable_fusion else '')
        centerline = Node(
            package='lhr_skidpad_planner',
            executable='skidpad_planner_cpp',
            name='skidpad_planner',
            parameters=[{
                'use_sim_time': True,
                **{name: ParameterValue(LaunchConfiguration(f'skidpad_{name}'),
                                        value_type=type(default))
                   for name, default in PLANNER_DEFAULTS.items()},
                'cone_topic': ParameterValue(
                    LaunchConfiguration('skidpad_cone_topic'), value_type=str),
                'color_topic': ParameterValue(color_topic, value_type=str),
                # As on the car, where the planners of all missions run, and only the one of the
                # selected mission sends a path. Not an argument: it follows the mission.
                'mission': mission,
                **replay_trace_params,
            }],
            output='screen',
        )
    elif perception == 'lidar':
        centerline = Node(
            package='lhr_track_builder',
            executable='track_builder_cpp',
            name='track_builder',
            parameters=[{
                'use_sim_time': True,
                'cone_topic': ('/lhr/perception/cones_classified' if enable_fusion
                               else '/lhr/sensor/cones_detected'),
                # Side inference waits for motion; geometry bootstraps unknown cones.
                'pairing_strategy': 'boundary',
                # Geometry-only inferred sides must not stop their own recovery motion.
                'boundary_use_color': enable_fusion,
                'chaining_alg': ParameterValue(
                    LaunchConfiguration('chaining_alg'), value_type=str),
                'min_step_m': ParameterValue(
                    LaunchConfiguration('min_step_m'), value_type=float),
                'max_step_m': ParameterValue(
                    LaunchConfiguration('max_step_m'), value_type=float),
                'max_turn_deg': ParameterValue(
                    LaunchConfiguration('max_turn_deg'), value_type=float),
                'distance_weight': ParameterValue(
                    LaunchConfiguration('distance_weight'), value_type=float),
                'heading_weight': ParameterValue(
                    LaunchConfiguration('heading_weight'), value_type=float),
                'beam_width': ParameterValue(
                    LaunchConfiguration('beam_width'), value_type=int),
                'beam_depth': ParameterValue(
                    LaunchConfiguration('beam_depth'), value_type=int),
                'track_width': track_width,
                **replay_trace_params,
                'mission': planner_mission,
                'track_width_tolerance': 1.0,
            }],
            output='screen',
        )
    else:
        centerline = Node(
            package='lhr_track_builder',
            executable='track_builder_cpp',
            name='track_builder',
            parameters=[{
                'use_sim_time': True,
                'pairing_strategy': 'boundary',
                'chaining_alg': ParameterValue(
                    LaunchConfiguration('chaining_alg'), value_type=str),
                'min_step_m': ParameterValue(
                    LaunchConfiguration('min_step_m'), value_type=float),
                'max_step_m': ParameterValue(
                    LaunchConfiguration('max_step_m'), value_type=float),
                'max_turn_deg': ParameterValue(
                    LaunchConfiguration('max_turn_deg'), value_type=float),
                'distance_weight': ParameterValue(
                    LaunchConfiguration('distance_weight'), value_type=float),
                'heading_weight': ParameterValue(
                    LaunchConfiguration('heading_weight'), value_type=float),
                'beam_width': ParameterValue(
                    LaunchConfiguration('beam_width'), value_type=int),
                'beam_depth': ParameterValue(
                    LaunchConfiguration('beam_depth'), value_type=int),
                'track_width': track_width,
                'mission': planner_mission,
                **replay_trace_params,
            }],
            output='screen',
        )

    # ----- Control -----
    control = Node(
        package='lhr_control',
        executable='pursuit_node_cpp',
        name='pure_pursuit',
        parameters=[{
            'lookahead_dist': _float('lookahead_dist'),
            'lookahead_min': _float('lookahead_min'),
            'lookahead_curvature_gain': _float('lookahead_curvature_gain'),
            'a_lat_max': _float('a_lat_max'),
            'v_min': _float('v_min'),
            'v_max': _float('v_max'),
            'max_accel': _float('max_accel'),
            'max_decel': _float('max_decel'),
            'use_sim_time': True,
            # Both planners publish a forward prefix, not a complete circuit.
            'closed_path': False,
            'path_timeout_sec': ParameterValue(
                LaunchConfiguration('path_timeout_sec'), value_type=float),
            # Not an argument: this launch always starts the mission manager,
            # so the car must never move before it says DRIVING.
            'wait_for_mission': True,
            **replay_trace_params,
        }],
        remappings=fault_remaps.get('pure_pursuit', []),
        output='screen',
    )

    # ----- Teleop (#438) -----
    # A person drives.
    teleop_nodes = []
    if mission == 'teleop':
        teleop_nodes.append(Node(
            package='lhr_teleop',
            executable='teleop_bridge_cpp',
            name='teleop_bridge',
            parameters=[{
                **{name: _float(f'teleop_{name}') for name in (
                    'max_speed', 'max_accel', 'max_steer_rate', 'command_timeout_s',
                    'max_extra_delay_s')},
                'use_sim_time': True,
            }],
            output='screen',
        ))
    # Without the page, another program sends /lhr/teleop/command.
    if teleop_page:
        teleop_nodes.append(Node(
            package='lhr_teleop_page',
            executable='teleop_page',
            name='teleop_page',
            parameters=[{
                'port': ParameterValue(LaunchConfiguration('teleop_page_port'), value_type=int),
                'max_speed': _float('teleop_max_speed'),
                'use_sim_time': True,
            }],
            output='screen',
        ))

    # ----- Metrics -----
    metrics_nodes = []
    if context.launch_configurations.get(
            'enable_metrics', 'true').lower() == 'true':
        metrics_nodes.append(Node(
            package='lhr_metrics',
            executable='metrics_node',
            name='metrics_node',
            parameters=[{
                'reference_world': ParameterValue(
                    context.launch_configurations.get('reference_world', '') or world_path,
                    value_type=str),
                # The forced mission, so a finished acceleration run is not
                # scored as an autocross that never lapped.
                'mission': mission,
                'output_csv': ParameterValue(LaunchConfiguration('output_csv'), value_type=str),
                'off_track_threshold': ParameterValue(
                    LaunchConfiguration('off_track_threshold'), value_type=float),
                'start_radius': ParameterValue(
                    LaunchConfiguration('start_radius'), value_type=float),
                'min_lap_time': ParameterValue(
                    LaunchConfiguration('min_lap_time'), value_type=float),
                'reference_closed': ParameterValue(
                    LaunchConfiguration('reference_closed'), value_type=bool),
                'min_progress_fraction': ParameterValue(
                    LaunchConfiguration('min_progress_fraction'), value_type=float),
                'lap_start_speed': ParameterValue(
                    LaunchConfiguration('lap_start_speed'), value_type=float),
                'max_odom_gap_sec': ParameterValue(
                    LaunchConfiguration('max_odom_gap_sec'), value_type=float),
                'truth_odom_topic': '/lhr/vehicle/odom_truth' if use_ekf else '',
                'scenario': 'gazebo_demo',
                'plant': plant,
                **({'fmu_pedal_gain': _float('fmu_pedal_gain')} if external_plant else {}),
                'seed': ParameterValue(LaunchConfiguration('seed'), value_type=int),
                'num_waypoints': ParameterValue(
                    LaunchConfiguration('num_waypoints'), value_type=int),
                'track_style': ParameterValue(
                    LaunchConfiguration('track_style'), value_type=str),
                'perception': perception,
                'estimator': 'ekf' if use_ekf else 'truth',
                'gyro_bias': gyro_bias if not external_plant or use_ekf else 0.,
                'imu_noise': imu_noise and (not external_plant or use_ekf),
                'imu_seed': ParameterValue(LaunchConfiguration('imu_seed'), value_type=int),
                'wheel_scale_error': ParameterValue(
                    LaunchConfiguration('wheel_scale_error'), value_type=float),
                'lidar_classify_sides': classify_sides,
                # What pure_pursuit drives under, recorded so a row says what
                # it ran with and the gate can compute its reference lap (#232).
                **{name: _float(name) for name in (
                    'lookahead_dist', 'a_lat_max', 'v_min', 'v_max', 'max_accel', 'max_decel')},
                'use_sim_time': True,
            }],
            output='screen',
        ))

    # ----- Mission manager -----
    safety_on = context.launch_configurations.get('safety', 'false').lower() == 'true'
    phone_estop = _phone_estop_on(context.launch_configurations)
    # Both perception branches share this node.
    mission_mgr = Node(
        package='lhr_mission_manager',
        executable='mission_manager_cpp',
        name='mission_manager',
        parameters=[{
            'mission': mission,
            'auto_go': ParameterValue(
                LaunchConfiguration('auto_go'), value_type=bool),
            # With the phone, its checker counts the 5 s in READY, in real
            # time. A second count in sim time would drop the Go that the
            # checker accepted when the simulation is slow, and the checker
            # then stops the car with GO_UNUSED.
            'ready_hold_sec': 0.0 if phone_estop else _float('ready_hold_sec'),
            'autocross_finish_m': _float('autocross_finish_m'),
            'keep_lapping': ParameterValue(
                LaunchConfiguration('keep_lapping'), value_type=bool),
            # Follows safety:= rather than being an argument: without
            # safety_node there is no heartbeat to wait for.
            'require_safety_heartbeat': safety_on,
            'safety_settle_s': _float('safety_settle_s'),
            # Only this plant has a shutdown circuit and a brake to report.
            'require_shutdown_circuit': safety_on and external_plant,
            'use_sim_time': True,
        }],
        output='screen',
    )

    # ----- Safety monitor -----
    safety_nodes = []
    if phone_estop:
        # Sim only (#396). This node passes safety_node's heartbeat on.
        safety_nodes.append(Node(
            package='lhr_gazebo',
            executable='phone_estop',
            name='phone_estop',
            parameters=[{
                'port': ParameterValue(LaunchConfiguration('phone_estop_port'), value_type=int),
                'max_age_ms': ParameterValue(
                    LaunchConfiguration('phone_estop_max_age_ms'), value_type=int),
                'settle_ms': ParameterValue(
                    LaunchConfiguration('phone_estop_settle_ms'), value_type=int),
                'key_list': ParameterValue(
                    LaunchConfiguration('phone_estop_keys'), value_type=str),
                'log_path': ParameterValue(
                    LaunchConfiguration('phone_estop_log'), value_type=str),
                # No use_sim_time: the phone link lives in real time.
            }],
            output='screen',
        ))
    if safety_on:
        safety_nodes.append(Node(
            package='lhr_safety',
            executable='safety_node_cpp',
            name='safety_node',
            parameters=[{
                # Follows the perception mode rather than being an argument:
                # the Gazebo LiDAR always publishes, but under
                # perception:=sim nothing reads the cloud.
                'monitor_lidar': perception == 'lidar',
                # Likewise the estimator: only the EKF reads the IMU and the
                # wheel speeds, and the wheel speeds only exist under it.
                'monitor_imu': use_ekf,
                'monitor_wheels': use_ekf,
                # The cone map only comes from the LiDAR under
                # perception:=lidar; sensor_sim sends the cones only when it
                # sees a new one, with their fixed stamps.
                'monitor_perception': perception == 'lidar',
                'lidar_timeout_s': _float('safety_lidar_timeout_s'),
                'perception_timeout_s': _float('safety_perception_timeout_s'),
                'odom_timeout_s': _float('safety_odom_timeout_s'),
                'imu_timeout_s': _float('safety_imu_timeout_s'),
                'wheel_timeout_s': _float('safety_wheel_timeout_s'),
                'mission_timeout_s': _float('safety_mission_timeout_s'),
                'cmd_timeout_s': _float('safety_cmd_timeout_s'),
                'path_timeout_s': _float('safety_path_timeout_s'),
                'max_position_std_m': _float('safety_max_position_std_m'),
                'max_speed_factor': _float('safety_max_speed_factor'),
                'geofence_radius_m': _float('safety_geofence_radius_m'),
                'steer_lag_s': _float('safety_steer_lag_s'),
                'steer_angle_tol_rad': _float('safety_steer_angle_tol_rad'),
                'steer_angle_window_s': _float('safety_steer_angle_window_s'),
                'steer_angle_timeout_s': _float('safety_steer_angle_timeout_s'),
                'steer_min_speed_mps': _float('safety_steer_min_speed_mps'),
                'steer_yaw_rate_tol': _float('safety_steer_yaw_rate_tol'),
                'steer_rel_tol': _float('safety_steer_rel_tol'),
                'steer_window_s': _float('safety_steer_window_s'),
                # One argument for both nodes: teleop_bridge keeps the cap, and this one checks it.
                'teleop_max_speed_mps': _float('teleop_max_speed'),
                # pure_pursuit, and teleop_bridge in its mission.
                'command_publishers': 2 if mission == 'teleop' else 1,
                'use_sim_time': True,
            }],
            remappings=([('/lhr/safety/heartbeat', '/lhr/safety/heartbeat_raw')]
                        if phone_estop else []),
            output='screen',
        ))

    # ----- Fault injection (safety testing, #117; sim only) -----
    fault_nodes = []
    if fault:
        fault_nodes.append(Node(
            package='lhr_gazebo',
            executable='fault_injector',
            name='fault_injector',
            parameters=[{
                'fault': ParameterValue(LaunchConfiguration('fault'),
                                        value_type=str),
                'fault_after_s': ParameterValue(
                    LaunchConfiguration('fault_after_s'), value_type=float),
                'fault_duration_s': ParameterValue(
                    LaunchConfiguration('fault_duration_s'), value_type=float),
                'fault_min_speed_mps': ParameterValue(
                    LaunchConfiguration('fault_min_speed_mps'), value_type=float),
                'fault_min_curvature': ParameterValue(
                    LaunchConfiguration('fault_min_curvature'), value_type=float),
                'use_sim_time': True,
            }],
            # Both gates read the plant, like the caster: an odometry
            # fault must not decide when it starts itself.
            remappings=[('/lhr/sim/plant_odom', caster_odom)],
            output='screen',
        ))

    # ----- Viewers: the FMU car always, Foxglove when asked -----
    viewer_nodes = []
    if external_plant:
        # The FMU publishes the body and wheel joints, so draw the moving CAD
        # parts (#454). Their meshes travel inside the message, so a recording
        # replays them with no asset server. On with or without Foxglove: the
        # gate and fault runners record the car but never open a viewer.
        # No use_sim_time: the node reads no clock (its TF carries the joint
        # states' stamps), and /clock at a slowed run's 600 Hz cost it half a core.
        viewer_nodes.append(Node(
            package='lhr_vehicle_viz',
            executable='vehicle_scene',
            name='vehicle_scene',
            parameters=[{
                'show_driver': ParameterValue(LaunchConfiguration('show_driver'),
                                              value_type=bool),
            }],
            output='screen',
        ))
    if context.launch_configurations.get('foxglove', 'false').lower() == 'true':
        viewer_nodes.append(Node(
            package='foxglove_bridge',
            executable='foxglove_bridge',
            name='foxglove_bridge',
            parameters=[{
                'port': ParameterValue(LaunchConfiguration('foxglove_port'), value_type=int),
                'use_sim_time': True,
            }],
            output='screen',
        ))
        if not external_plant:
            viewer_nodes.append(Node(
                package='lhr_vehicle_viz',
                executable='vehicle_viz',
                name='vehicle_viz',
                parameters=[{'use_mesh': False, 'use_sim_time': True}],
                output='screen',
            ))
        viewer_nodes.append(Node(
            package='lhr_gazebo',
            executable='world_viz',
            name='world_viz',
            parameters=[{
                # Fixed to the rendered world, not the scoring override.
                'world_sdf': ParameterValue(world_path, value_type=str),
                'acceleration': mission == 'acceleration',
                'use_sim_time': True,
            }],
            output='screen',
        ))
        # Compressed copies of whichever images this launch publishes, so the
        # master layout's image panels work live as they do on the car.
        if enable_stereo:
            from lhr_gazebo.stereo_camera import compressed_image_actions
            viewer_nodes.extend(compressed_image_actions([
                '/lhr/sensor/zed2i/left/image_rect', '/lhr/sensor/zed2i/right/image_rect',
                *(['/lhr/perception/cone_colors/debug_image'] if enable_color else []),
            ]))

    return [
        *notices,
        # Without it, a node that crashes can block the other nodes for 2 s, many times.
        keep_port_locks(),
        SetEnvironmentVariable('GZ_SIM_RESOURCE_PATH', resource_path),
        *([SetEnvironmentVariable('GZ_PARTITION', partition),
           LogInfo(msg=f'FMU Gazebo transport partition: {partition}')] if partition else []),
        *resource_cleanup,
        gz_sim,
        bridge,
        *([cmd_adapter] if not external_plant else plant_nodes),
        *camera_nodes,
        *estimation_nodes,
        *perception_nodes,
        centerline,
        mission_mgr,
        control,
        *teleop_nodes,
        *metrics_nodes,
        *safety_nodes,
        *fault_nodes,
        *viewer_nodes,
    ]


def generate_launch_description():
    return LaunchDescription([
        # ----- Launch arguments -----
        DeclareLaunchArgument('plant', default_value='gazebo', choices=['gazebo', 'fmu']),
        DeclareLaunchArgument('fmu_path', default_value=''),
        DeclareLaunchArgument('fmu_lockstep', default_value='true', choices=['true', 'false']),
        DeclareLaunchArgument('fmu_step_sec', default_value='0.02'),
        DeclareLaunchArgument('fmu_pedal_gain', default_value='0.1'),
        DeclareLaunchArgument('fmu_command_timeout_sec', default_value='0.5'),
        DeclareLaunchArgument(
            'fmu_ebs_heartbeat_timeout_s', default_value='0.25',
            description='Safety heartbeat gap that fires the spring brake on the FMU plant'),
        DeclareLaunchArgument('fmu_pose_timeout_sec', default_value='5.0'),
        DeclareLaunchArgument('fmu_startup_timeout_sec', default_value='60.0'),
        DeclareLaunchArgument('fmu_step_timeout_sec', default_value='30.0'),
        DeclareLaunchArgument(
            'fmu_body_motion', default_value='true', choices=['true', 'false'],
            description=("Move Gazebo's sensor rig and the Mid-360 caster with the FMU "
                         "body's roll, pitch and heave; false keeps them planar")),
        DeclareLaunchArgument(
            'fmu_stuck_tilt_deg', default_value='0.25',
            description='Roll or pitch above this, held with the car stopped, is a stuck tilt'),
        DeclareLaunchArgument(
            'fmu_stuck_tilt_speed_mps', default_value='0.1',
            description='Below this speed the car counts as stopped for the stuck-tilt watch'),
        DeclareLaunchArgument(
            'fmu_stuck_tilt_hold_s', default_value='2.0',
            description='How long a tilt at standstill lasts before it is a stuck tilt'),
        DeclareLaunchArgument(
            'world', default_value='',
            description='Override: absolute path to world SDF file'),
        DeclareLaunchArgument(
            'gui', default_value='true',
            description='Launch Gazebo GUI (set false for headless)'),
        DeclareLaunchArgument(
            'perception', default_value='sim',
            description='Perception mode: "sim" or "lidar"'),
        DeclareLaunchArgument(
            'lidar_source', default_value='gazebo', choices=['gazebo', 'mid360'],
            description='Raw cloud source; mid360 requires perception:=lidar'),
        DeclareLaunchArgument('foxglove', default_value='false', choices=['true', 'false']),
        DeclareLaunchArgument('foxglove_port', default_value='8765'),
        DeclareLaunchArgument(
            'show_driver', default_value='false', choices=['true', 'false'],
            description='Draw the seated driver in the FMU car (vehicle_scene); seat '
                        'occupancy for autonomous runs is open (#449)'),
        DeclareLaunchArgument('mid360_frame_rate_hz', default_value='10.0'),
        DeclareLaunchArgument('mid360_point_rate_hz', default_value='200000.0'),
        DeclareLaunchArgument('mid360_max_range_m', default_value='40.0'),
        DeclareLaunchArgument('mid360_range_noise_std_m',
                              default_value=str(load_vehicle().lidar_range_noise_std_m)),
        DeclareLaunchArgument('mid360_dropout_rate', default_value='0.0'),
        DeclareLaunchArgument('mid360_elevation_profile', default_value='livox',
                              choices=['livox', 'rosette', 'uniform']),
        DeclareLaunchArgument('mid360_return_profile', default_value='baseline',
                              choices=['baseline', 'acceptance_overcast']),
        DeclareLaunchArgument(
            'mid360_self_occlusion', default_value='surface', choices=['surface', 'drop', 'none'],
            description=('Beams that meet the car: return its surface, return nothing, '
                         'or pass through it')),
        DeclareLaunchArgument(
            'mid360_self_occlusion_driver', default_value='false', choices=['true', 'false'],
            description='Also occlude with the seated driver (seat occupancy is open, #449)'),
        # The mount study's six numbers, in base_link; roll pi is upside down.
        *[DeclareLaunchArgument(f'mid360_mount_{name}', default_value=str(value))
          for name, value in _mid360_mount_default().items()],
        DeclareLaunchArgument(
            'lidar_classify_sides', default_value='false',
            description='Infer LiDAR sides; always enabled when camera fusion is enabled'),
        DeclareLaunchArgument(
            'track_style', default_value='autocross',
            description=('Track style: "autocross", "oval", "simple", "acceleration", '
                         '"skidpad", or a fixed course')),
        DeclareLaunchArgument(
            'estimator', default_value='truth',
            description='Odometry source: "truth" (Gazebo) or "ekf"'),
        DeclareLaunchArgument(
            'gyro_bias', default_value='0.0',
            description='Additional signed native IMU z-gyro offset (rad/s)'),
        DeclareLaunchArgument(
            'imu_noise', default_value='false', choices=['true', 'false'],
            description='Native gyro/accelerometer noise and startup bias from autonomy.yml'),
        DeclareLaunchArgument(
            'imu_startup_bias', default_value='true', choices=['true', 'false'],
            description='With imu_noise, also draw the startup bias (false: white noise only)'),
        DeclareLaunchArgument(
            'imu_seed', default_value='1',
            description='Gazebo and FMU IMU seed, independent of the track seed'),
        DeclareLaunchArgument(
            'wheel_scale_error', default_value='1.0',
            description='Simulated rolling-radius error (1.0 = exact)'),
        DeclareLaunchArgument(
            'wheel_speed_noise_std', default_value='0.05',
            description='White noise on each wheel speed (rad/s), FMU or inertial_sim'),
        DeclareLaunchArgument('seed', default_value='1'),
        DeclareLaunchArgument(
            'allow_noncompliant_track', default_value='false', choices=['true', 'false'],
            description='Acknowledge explicitly flagged imported course geometry'),
        DeclareLaunchArgument('num_waypoints', default_value='10'),
        DeclareLaunchArgument('width_m', default_value='3.5'),
        DeclareLaunchArgument('cone_spacing_m', default_value='2.0'),
        DeclareLaunchArgument(
            'enable_stereo_camera', default_value='false',
            choices=['true', 'false'],
            description='Spawn ZED 2i sensors and bridge stereo images/calibration and TF'),
        DeclareLaunchArgument(
            'enable_camera_color_classifier', default_value='false',
            choices=['true', 'false'],
            description='Label ZED color regions; requires enable_stereo_camera'),
        DeclareLaunchArgument(
            'enable_camera_lidar_fusion', default_value='false', choices=['true', 'false'],
            description='Color a separate LiDAR map; requires stereo and perception:=lidar'),
        *[DeclareLaunchArgument(
            f'fusion_{name}', default_value=str(default), description=description)
          for name, default, description in (
              ('process_hz', 10.0, 'Maximum fusion processing frequency'),
              ('map_max_age_sec', 0.5, 'Maximum map age at image time, at most 2 seconds'),
              ('camera_max_age_sec', 0.5, 'Maximum camera age before using LiDAR sides'),
              ('sample_height_m', 0.1625, 'Height above planar map points to sample color'),
              ('max_color_range_m', 20.0, 'Maximum 3D camera-to-sample distance'),
              ('pixel_margin', 6.0, 'Region bounding-box expansion in pixels'),
              ('vote_window', 5, 'Maximum accepted color votes per cone'),
              ('min_color_votes', 3, 'Minimum matching votes to confirm a color'),
              ('min_color_fraction', 0.7, 'Minimum fraction of matching color votes'),
              ('id_reset_distance_m', 0.5, 'Map displacement that clears camera evidence'),
          )],
        DeclareLaunchArgument(
            'cone_color_min_region_area', default_value='25',
            description='Minimum connected color region area in pixels'),
        DeclareLaunchArgument(
            'cone_color_blue_hsv', default_value='[100, 100, 50, 130, 255, 255]',
            description='Blue HSV bounds [h_min, s_min, v_min, h_max, s_max, v_max]'),
        DeclareLaunchArgument(
            'cone_color_yellow_hsv', default_value='[20, 100, 50, 35, 255, 255]',
            description='Yellow HSV bounds [h_min, s_min, v_min, h_max, s_max, v_max]'),
        DeclareLaunchArgument(
            'cone_color_orange_hsv', default_value='[5, 100, 50, 19, 255, 255]',
            description='Orange HSV bounds [h_min, s_min, v_min, h_max, s_max, v_max]'),
        # Sensor sim
        DeclareLaunchArgument('fov_deg', default_value='200.0'),
        DeclareLaunchArgument('max_range_m', default_value='20.0'),
        # Height is cut in base_link, at ground level, because the sensor
        # is mounted upside down and pitched (autonomy.yml): its own z is
        # not height. 0.15 m keeps range noise on near ground hits out.
        DeclareLaunchArgument('lidar_ground_z_min', default_value=str(MID360_MIN_GROUND_CUT_M)),
        DeclareLaunchArgument('lidar_ground_z_max', default_value='1.05'),
        DeclareLaunchArgument('lidar_min_cluster_points', default_value='1'),
        DeclareLaunchArgument('lidar_dedup_radius', default_value='1.5'),
        DeclareLaunchArgument('lidar_min_cone_sightings', default_value='2'),
        DeclareLaunchArgument('lidar_max_empty_scans', default_value='10'),
        DeclareLaunchArgument('lidar_max_cluster_points', default_value='50'),
        DeclareLaunchArgument('lidar_stack_window_sec', default_value='0.0'),
        DeclareLaunchArgument('lidar_stack_max_frames', default_value='10'),
        DeclareLaunchArgument('lidar_transform_wait_sec', default_value='0.5'),
        DeclareLaunchArgument('lidar_sensor_transform_source', default_value='vehicle_config'),
        DeclareLaunchArgument('lidar_height_filter_frame', default_value='base_link'),
        # band cuts heights above base_link's origin. plane cuts them above
        # the ground fitted to each scan, which follows body roll and pitch.
        DeclareLaunchArgument(
            'lidar_ground_model', default_value=DEFAULT_GROUND_MODEL,
            choices=list(GROUND_MODELS),
            description='Detector ground model: band (fixed base_link band) or plane'),
        # The detector's own defaults, from the same table it declares them from.
        *[DeclareLaunchArgument(f'lidar_{name}', default_value=str(default))
          for name, default in GROUND_FIT_DEFAULTS.items()],
        # Track builder chaining (both perception modes)
        DeclareLaunchArgument('chaining_alg', default_value='constrained_greedy'),
        DeclareLaunchArgument('min_step_m', default_value='0.3'),
        DeclareLaunchArgument('max_step_m', default_value='4.0'),
        DeclareLaunchArgument('max_turn_deg', default_value='70.0'),
        DeclareLaunchArgument('distance_weight', default_value='1.0'),
        DeclareLaunchArgument('heading_weight', default_value='1.0'),
        DeclareLaunchArgument('beam_width', default_value='3'),
        DeclareLaunchArgument('beam_depth', default_value='10'),
        DeclareLaunchArgument(
            'trace_replay_lineage', default_value='false', choices=['true', 'false'],
            description='Log the scan, path and command stamps of each node'),
        # Skidpad planner (mission:=skidpad, either perception branch)
        *[DeclareLaunchArgument(f'skidpad_{name}', default_value=str(default))
          for name, default in PLANNER_DEFAULTS.items()],
        DeclareLaunchArgument('skidpad_cone_topic', default_value=TOPIC_DEFAULTS['cone_topic']),
        DeclareLaunchArgument(
            'skidpad_color_topic', default_value=TOPIC_DEFAULTS['color_topic'],
            description='Camera colors to check the fit; empty is cones_fused under fusion'),
        # Control
        DeclareLaunchArgument('path_timeout_sec', default_value='1.0'),
        DeclareLaunchArgument('lookahead_dist', default_value='5.0'),
        DeclareLaunchArgument('lookahead_min', default_value='2.0'),
        DeclareLaunchArgument('lookahead_curvature_gain', default_value='9.0'),
        DeclareLaunchArgument('a_lat_max', default_value='3.0'),
        DeclareLaunchArgument('v_min', default_value='1.0'),
        DeclareLaunchArgument('v_max', default_value='5.0'),
        DeclareLaunchArgument('max_accel', default_value='1.0'),
        DeclareLaunchArgument('max_decel', default_value='2.0'),
        # Metrics
        DeclareLaunchArgument('enable_metrics', default_value='true'),
        DeclareLaunchArgument('output_csv', default_value='data/metrics.csv'),
        DeclareLaunchArgument('reference_world', default_value=''),
        DeclareLaunchArgument('off_track_threshold', default_value='2.0'),
        DeclareLaunchArgument('start_radius', default_value='2.0'),
        DeclareLaunchArgument('min_lap_time', default_value='5.0'),
        DeclareLaunchArgument('min_progress_fraction', default_value='0.98'),
        DeclareLaunchArgument('lap_start_speed', default_value='0.1'),
        DeclareLaunchArgument('max_odom_gap_sec', default_value='1.0'),

        # Mission
        DeclareLaunchArgument(
            'mission', default_value='autocross',
            description='In teleop, a person drives from the page on port 8790'),
        DeclareLaunchArgument(
            'reference_closed', default_value=PythonExpression([
                "'false' if '", LaunchConfiguration('track_style'),
                "' in ('acceleration', 'skidpad') or '", LaunchConfiguration('mission'),
                "' in ('acceleration', 'skidpad') else 'true'"
            ])),
        DeclareLaunchArgument('auto_go', default_value='true'),
        DeclareLaunchArgument('ready_hold_sec', default_value='5.0'),
        DeclareLaunchArgument(
            'autocross_finish_m', default_value='10.0',
            description='Autocross ends this far ahead of the start pose, after one lap'),
        DeclareLaunchArgument(
            'keep_lapping', default_value='false',
            description='Never end an autocross run: fault trials and a viewer only'),
        # Joint adapter: stop the wheels when commands stop (0 disables)
        DeclareLaunchArgument('adapter_cmd_timeout_s', default_value='0.3'),
        DeclareLaunchArgument(
            'adapter_heartbeat_timeout_s', default_value='0.25',
            description=('Safety heartbeat gap, once armed, that brakes the Gazebo plant '
                         'like the spring brake (0 disables)')),
        # Fault injection for safety testing (#117). Empty = no injector.
        DeclareLaunchArgument(
            'fault', default_value='',
            description='One fault_injector kind, e.g. ekf_kill, lidar_drop'),
        DeclareLaunchArgument('fault_after_s', default_value='30.0'),
        DeclareLaunchArgument('fault_duration_s', default_value='0.0'),
        DeclareLaunchArgument('fault_min_speed_mps', default_value='0.0',
                              description='Also wait until the car is this fast (0 = any)'),
        DeclareLaunchArgument('fault_min_curvature', default_value='0.0',
                              description='Also wait for a turn this tight (1/m, 0 = any)'),
        # Safety monitor (lhr_safety). Off until #117's fault injection
        # has tuned the thresholds; defaults match the node's.
        DeclareLaunchArgument(
            'safety', default_value='false',
            description='Run safety_node: trips the mission on stack faults'),
        # READY waits until safety's heartbeat has been steady this long
        DeclareLaunchArgument('safety_settle_s', default_value='2.0'),
        DeclareLaunchArgument('safety_lidar_timeout_s', default_value='0.3'),
        DeclareLaunchArgument('safety_perception_timeout_s', default_value='1.0'),
        DeclareLaunchArgument('safety_odom_timeout_s', default_value='0.25'),
        DeclareLaunchArgument('safety_imu_timeout_s', default_value='0.25'),
        DeclareLaunchArgument('safety_wheel_timeout_s', default_value='0.25'),
        DeclareLaunchArgument('safety_mission_timeout_s', default_value='0.5'),
        DeclareLaunchArgument('safety_cmd_timeout_s', default_value='0.25'),
        DeclareLaunchArgument('safety_path_timeout_s', default_value='0.6'),
        DeclareLaunchArgument('safety_max_position_std_m', default_value='0.0'),
        DeclareLaunchArgument('safety_max_speed_factor', default_value='1.5'),
        DeclareLaunchArgument('safety_geofence_radius_m', default_value='300.0'),
        DeclareLaunchArgument('safety_steer_lag_s', default_value='0.1'),
        DeclareLaunchArgument('safety_steer_angle_tol_rad', default_value='0.035'),
        DeclareLaunchArgument('safety_steer_angle_window_s', default_value='0.2'),
        DeclareLaunchArgument('safety_steer_angle_timeout_s', default_value='0.25'),
        DeclareLaunchArgument('safety_steer_min_speed_mps', default_value='2.0'),
        DeclareLaunchArgument('safety_steer_yaw_rate_tol', default_value='0.15'),
        DeclareLaunchArgument('safety_steer_rel_tol', default_value='0.5'),
        DeclareLaunchArgument('safety_steer_window_s', default_value='1.0'),
        # Teleop, with mission:=teleop. The defaults match the node's.
        DeclareLaunchArgument(
            'teleop_max_speed', default_value='1.4',
            description='Speed cap in m/s of teleop_bridge, and the one safety_node checks'),
        DeclareLaunchArgument('teleop_max_accel', default_value='1.0'),
        DeclareLaunchArgument('teleop_max_steer_rate', default_value='0.5'),
        DeclareLaunchArgument('teleop_command_timeout_s', default_value='0.25'),
        DeclareLaunchArgument('teleop_max_extra_delay_s', default_value='0.25'),
        DeclareLaunchArgument(
            'teleop_page', default_value='true', choices=['true', 'false'],
            description='Serve the page of the operator, and turn the ZED camera on for it'),
        DeclareLaunchArgument('teleop_page_port', default_value='8790'),
        # Phone e-stop on localhost, for tests of the message format (#396).
        DeclareLaunchArgument(
            'phone_estop', default_value='false', choices=['true', 'false'],
            description='Run the phone e-stop checker. Needs safety:=true auto_go:=false'),
        DeclareLaunchArgument(
            'phone_estop_max_age_ms', default_value='0',
            description='Age limit of the phone link. 0 = not set, and the launch refuses it'),
        DeclareLaunchArgument('phone_estop_keys', default_value='',
                              description='Key list file with the public keys of the phones'),
        DeclareLaunchArgument('phone_estop_port', default_value='47396',
                              description='UDP port on 127.0.0.1'),
        DeclareLaunchArgument(
            'phone_estop_settle_ms', default_value='2000',
            description='How long the phone link must be fresh before an Arm'),
        DeclareLaunchArgument('phone_estop_log', default_value='',
                              description='Write the checker log here, as JSON lines'),
        # ----- Build all nodes via OpaqueFunction -----
        OpaqueFunction(function=_launch_setup),
    ])
