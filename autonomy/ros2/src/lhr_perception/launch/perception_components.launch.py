"""Launch the LiDAR and camera perception paths for live inputs or bag replay."""

from pathlib import Path

from ament_index_python.resources import get_resource
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import ComposableNodeContainer
from launch_ros.descriptions import ComposableNode


_POINTS = '/lhr/lidar/points'
_IMAGE = '/lhr/sensor/zed2i/left/image_rect'
_INFO = '/lhr/sensor/zed2i/left/camera_info'


def _component(value, prefix, *, required, extra_arguments, **kwargs):
    package = value(f'{prefix}_package')
    plugin = value(f'{prefix}_plugin')
    if not required and not package and not plugin:
        return None
    if not package or not plugin:
        raise RuntimeError(f'Set both {prefix}_package and {prefix}_plugin.')
    try:
        registration, _ = get_resource('rclcpp_components', package)
    except LookupError as error:
        raise RuntimeError(f'Package {package!r} has no registered components.') from error
    classes = {line.partition(';')[0] for line in registration.splitlines()}
    if plugin not in classes:
        raise RuntimeError(f'Package {package!r} does not register {plugin!r}.')
    return ComposableNode(
        package=package, plugin=plugin, extra_arguments=extra_arguments, **kwargs)


def _parameters(value, prefix, *, node_name):
    parameter_file = value(f'{prefix}_params')
    if parameter_file:
        if not Path(parameter_file).is_file():
            raise RuntimeError(f'{prefix}_params does not name a file.')
        if not node_name:
            raise RuntimeError(f'Set {prefix}_name when you use {prefix}_params.')
    params = [parameter_file] if parameter_file else []
    return [*params, {'use_sim_time': value('use_sim_time') == 'true'}]


def _remaps(pairs):
    return [(source, target) for source, target in pairs if source and source != target]


def _path(context, *, consumer, publisher, node_name, topics):
    def value(name):
        return LaunchConfiguration(name).perform(context)

    extra_arguments = [{'use_intra_process_comms': value('intra_process') == 'true'}]
    targets = [(canonical, source, value(topic)) for canonical, source, topic in topics]
    components = []
    driver_name = value(f'{publisher}_name')
    driver = _component(
        value, publisher, required=False, extra_arguments=extra_arguments,
        name=driver_name or None,
        namespace=value(f'{publisher}_namespace') or None,
        parameters=_parameters(value, publisher, node_name=driver_name),
        remappings=_remaps((value(source), target) for _, source, target in targets))
    if driver is not None:
        components.append(driver)

    params = _parameters(value, consumer, node_name=node_name)
    if value(consumer) == 'true':
        components.append(_component(
            value, consumer, required=True, extra_arguments=extra_arguments,
            name=node_name, parameters=params,
            remappings=_remaps((canonical, target) for canonical, _, target in targets)))
    if not components:
        return []
    return [ComposableNodeContainer(
        package='rclcpp_components', executable=value('container_executable'),
        name=f'{consumer}_components', namespace='', output='screen',
        composable_node_descriptions=components)]


def _launch_setup(context):
    return [
        *_path(context, consumer='lidar', publisher='livox', node_name='lidar_cone_detector',
               topics=[(_POINTS, 'livox_points_source', 'lidar_points_topic')]),
        *_path(context, consumer='fusion', publisher='zed', node_name='camera_lidar_fusion',
               topics=[(_IMAGE, 'zed_image_source', 'left_image_topic'),
                       (_INFO, 'zed_info_source', 'left_info_topic')]),
    ]


def generate_launch_description():
    """Declare each sensor path and start its selected nodes."""
    args = [
        DeclareLaunchArgument(
            'intra_process', default_value='true', choices=['true', 'false'],
            description='Use ROS intra-process communication for loaded components.'),
        DeclareLaunchArgument(
            'container_executable', default_value='component_container',
            choices=['component_container', 'component_container_mt'],
            description='Select the executable for both component containers.'),
        DeclareLaunchArgument(
            'use_sim_time', default_value='false', choices=['true', 'false'],
            description='Read time from the replay clock.'),
        DeclareLaunchArgument('lidar_points_topic', default_value=_POINTS),
        DeclareLaunchArgument('left_image_topic', default_value=_IMAGE),
        DeclareLaunchArgument('left_info_topic', default_value=_INFO),
        DeclareLaunchArgument('livox_points_source', default_value=''),
        DeclareLaunchArgument('zed_image_source', default_value=''),
        DeclareLaunchArgument('zed_info_source', default_value=''),
    ]
    for consumer, node in (('lidar', 'cone detector'), ('fusion', 'camera and LiDAR fusion')):
        args.append(DeclareLaunchArgument(
            consumer, default_value='true', choices=['true', 'false'],
            description=f'Run the {node}. Its driver component does not depend on this.'))
    for prefix, package, plugin in (
            ('lidar', 'lhr_lidar_cone_detector', 'lhr_lidar_cone_detector::DetectorShell'),
            ('fusion', 'lhr_camera_lidar_fusion', 'lhr_camera_lidar_fusion::FusionShell'),
            ('livox', '', ''), ('zed', '', '')):
        args.extend([
            DeclareLaunchArgument(f'{prefix}_package', default_value=package),
            DeclareLaunchArgument(f'{prefix}_plugin', default_value=plugin),
            DeclareLaunchArgument(f'{prefix}_params', default_value=''),
        ])
    for publisher in ('livox', 'zed'):
        args.extend([
            DeclareLaunchArgument(f'{publisher}_name', default_value=''),
            DeclareLaunchArgument(f'{publisher}_namespace', default_value=''),
        ])
    return LaunchDescription([*args, OpaqueFunction(function=_launch_setup)])
