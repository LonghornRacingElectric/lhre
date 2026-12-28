"""
Evaluate the live sensor bench launch the way ros2 launch does.

testing/2026-12-06-bench-session/bench.launch.py takes the detector and
camera_lidar_fusion out of gazebo_demo.launch.py evaluated with the gate
stack's arguments. A change to gazebo_demo or stack.args that the bench
would miss, or a bench argument that clobbers a gate setting, fails here.
"""

import importlib.util
import math
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument, ExecuteProcess, GroupAction
from launch.utilities import perform_substitutions
from launch_ros.actions import Node, SetRemap
from launch_ros.utilities import evaluate_parameters
from lhr_lidar_cone_detector.ground_plane import DEFAULT_GROUND_MODEL
import pytest

PACKAGE = Path(__file__).resolve().parents[1]
AUTONOMY = Path(__file__).resolve().parents[4]
BENCH = AUTONOMY / 'testing' / '2026-12-06-bench-session' / 'bench.launch.py'
STACK_ARGS = AUTONOMY / 'testing' / 'tools' / 'gate' / 'stack.args'
WRAPPER = {
    '/zed/zed_node/left/color/rect/image': '/lhr/sensor/zed2i/left/image_rect',
    '/zed/zed_node/left/color/rect/camera_info': '/lhr/sensor/zed2i/left/camera_info',
    '/zed/zed_node/right/color/rect/image': '/lhr/sensor/zed2i/right/image_rect',
    '/zed/zed_node/right/color/rect/camera_info': '/lhr/sensor/zed2i/right/camera_info',
    '/zed/zed_node/left/color/rect/image/compressed':
        '/lhr/sensor/zed2i/left/image_rect/compressed',
    '/zed/zed_node/right/color/rect/image/compressed':
        '/lhr/sensor/zed2i/right/image_rect/compressed',
}


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _demo(monkeypatch):
    """Load gazebo_demo from this tree, with its world and share lookups pointed here."""
    demo = _load(PACKAGE / 'launch' / 'gazebo_demo.launch.py', 'gazebo_demo_for_bench')
    monkeypatch.setattr(demo, '_find_world',
                        lambda _: str(PACKAGE / 'worlds' / 'autocross_seed1.sdf'))
    monkeypatch.setattr(demo, 'get_package_share_directory', lambda _: str(PACKAGE))
    return demo


def _declare(module, context):
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)


def _bench(monkeypatch, tmp_path, **arguments):
    """Return the context and actions of bench.launch.py with these arguments."""
    monkeypatch.setenv('BENCH_STATE', str(tmp_path / 'launch.txt'))
    bench = _load(BENCH, 'bench_launch')
    demo = _demo(monkeypatch)
    monkeypatch.setattr(bench, '_demo', lambda: demo)
    # The ZED wrapper is not installed here. The bench only names its launch file.
    monkeypatch.setattr(bench, 'get_package_share_directory', lambda name: f'/opt/{name}')
    context = LaunchContext()
    _declare(bench, context)
    # A misspelled argument would otherwise be ignored without a word.
    assert set(arguments) <= set(context.launch_configurations)
    context.launch_configurations.update(arguments)
    return context, bench._setup(context)


def _flatten(actions):
    for action in actions:
        if isinstance(action, GroupAction):
            yield from _flatten(action.get_sub_entities())
        else:
            yield action


def _nodes(actions):
    return [a for a in _flatten(actions) if isinstance(a, Node)]


def _params(context, node):
    merged = {}
    for params in evaluate_parameters(context, node._Node__parameters):
        merged.update(params)
    return merged


def _remaps(context, group):
    return {perform_substitutions(context, a.src): perform_substitutions(context, a.dst)
            for a in _flatten([group]) if isinstance(a, SetRemap)}


def _named(actions, name):
    (node,) = [n for n in _nodes(actions) if n._Node__node_name == name]
    return node


def _gate_node(monkeypatch, name):
    """Evaluate gazebo_demo with stack.args alone and return one node and its parameters."""
    demo = _demo(monkeypatch)
    context = LaunchContext()
    _declare(demo, context)
    for line in STACK_ARGS.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            key, value = line.split(':=', 1)
            # The bench takes no plant, so the reference does not either.
            if key != 'plant':
                context.launch_configurations[key] = value
    node = _named(demo._launch_setup(context), name)
    return node, _params(context, node)


@pytest.mark.parametrize('name', ['lidar_cone_detector', 'camera_lidar_fusion'])
def test_detector_and_fusion_get_the_gate_settings(monkeypatch, tmp_path, name):
    """Only the clock and the detector's mount source differ from a gated run."""
    context, actions = _bench(monkeypatch, tmp_path, camera='true', replay='session.mcap')
    node = _named(actions, name)
    params = _params(context, node)
    gate_node, gate = _gate_node(monkeypatch, name)
    assert (node.node_package, node.node_executable) == (
        gate_node.node_package, gate_node.node_executable)
    assert params.pop('use_sim_time') is False
    assert gate.pop('use_sim_time') is True
    if name == 'lidar_cone_detector':
        assert node.node_executable == 'lidar_cone_detector_cpp'
        assert params.pop('sensor_transform_source') == 'tf'
        gate.pop('sensor_transform_source')
    assert params == gate


def test_the_bench_detector_fits_the_floor_like_the_gate(monkeypatch, tmp_path):
    """A real floor under the stand: plane, the gate's default, unless the bench asks for band."""
    context, actions = _bench(monkeypatch, tmp_path)
    detector = _named(actions, 'lidar_cone_detector')
    assert _params(context, detector)['ground_model'] == 'plane' == DEFAULT_GROUND_MODEL

    context, actions = _bench(monkeypatch, tmp_path, lidar_ground_model='band')
    detector = _named(actions, 'lidar_cone_detector')
    assert _params(context, detector)['ground_model'] == 'band'


def test_the_zed_wrapper_publishes_the_stack_names(monkeypatch, tmp_path):
    """Fusion and the master Foxglove layout read both images, their info and compressed copies."""
    context, actions = _bench(monkeypatch, tmp_path, camera='true')
    groups = [a for a in actions if isinstance(a, GroupAction)]
    wrapper = next(g for g in groups if not _nodes([g]))
    assert _remaps(context, wrapper) == WRAPPER
    fusion = next(g for g in groups
                  if any(n._Node__node_name == 'camera_lidar_fusion' for n in _nodes([g])))
    assert all(src == dst for src, dst in _remaps(context, fusion).items())


def test_replay_plays_the_bag_in_place_of_both_drivers(monkeypatch, tmp_path):
    """No driver starts, and the player sends the camera topics only with the camera on."""
    for camera, topics in (('false', ['/lhr/lidar/points', '/livox/imu']),
                           ('true', ['/lhr/lidar/points', '/livox/imu',
                                     '/lhr/sensor/zed2i/left/image_rect',
                                     '/lhr/sensor/zed2i/left/camera_info'])):
        context, actions = _bench(monkeypatch, tmp_path, camera=camera, replay='s.mcap')
        assert not [n for n in _nodes(actions) if n.node_package == 'livox_ros_driver2']
        assert not [g for g in actions if isinstance(g, GroupAction) and not _nodes([g])]
        # Node is an ExecuteProcess too.
        player = next(a for a in actions
                      if isinstance(a, ExecuteProcess) and not isinstance(a, Node))
        cmd = [perform_substitutions(context, part) for part in player.cmd]
        assert cmd[2] == 's.mcap'
        assert cmd[cmd.index('--topics') + 1:] == topics


def test_the_live_lidar_publishes_the_stack_cloud(monkeypatch, tmp_path):
    """The driver's cloud goes to the detector's topic; its IMU, in g, stays on /livox/imu."""
    context, actions = _bench(monkeypatch, tmp_path)
    driver = next(n for n in _nodes(actions) if n.node_package == 'livox_ros_driver2')
    remaps = {perform_substitutions(context, src): perform_substitutions(context, dst)
              for src, dst in driver._Node__remappings}
    assert remaps == {'/livox/lidar': '/lhr/lidar/points'}
    assert _params(context, driver)['frame_id'] == 'livox_frame'


def test_the_taped_mount_becomes_static_transforms(monkeypatch, tmp_path):
    """Degrees on the command line, radians in TF, and upside down is a half turn of roll."""
    context, actions = _bench(
        monkeypatch, tmp_path, camera='true', replay='s.mcap', lidar_height='0.92',
        lidar_upside_down='true', lidar_pitch_deg='7', lidar_yaw_deg='-90', camera_x='0.05',
        camera_y='-0.1', camera_z='1.02', camera_pitch_deg='5', camera_yaw_deg='2')
    transforms = {}
    for node in _nodes(actions):
        if node.node_executable == 'static_transform_publisher':
            args = node._Node__arguments
            values = dict(zip(args[::2], args[1::2]))
            transforms[values['--child-frame-id']] = values
    assert set(transforms) == {'base_link', 'livox_frame', 'zed_camera_link'}
    assert transforms['base_link']['--frame-id'] == 'map'
    lidar = {k: float(v) for k, v in transforms['livox_frame'].items() if '-id' not in k}
    assert lidar == pytest.approx({'--x': 0.0, '--y': 0.0, '--z': 0.92, '--roll': math.pi,
                                   '--pitch': math.radians(7), '--yaw': math.radians(-90)})
    camera = {k: float(v) for k, v in transforms['zed_camera_link'].items() if '-id' not in k}
    assert camera == pytest.approx({'--x': 0.05, '--y': -0.1, '--z': 1.02, '--roll': 0.0,
                                    '--pitch': math.radians(5), '--yaw': math.radians(2)})


def test_the_sidecar_lists_every_bench_argument(monkeypatch, tmp_path):
    """record.sh copies this file into the session, so each argument must be in it."""
    context, _ = _bench(monkeypatch, tmp_path, lidar_ground_model='band', safety='true')
    lines = (tmp_path / 'launch.txt').read_text().splitlines()
    assert lines[0].startswith('# bench.launch.py, started ')
    written = dict(line.split(':=', 1) for line in lines[1:])
    bench = _load(BENCH, 'bench_launch_names')
    assert list(written) == [name for name, _, _ in bench.ARGS]
    assert written['lidar_ground_model'] == 'band'
    assert written['safety'] == 'true'
