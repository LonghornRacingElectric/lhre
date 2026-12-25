"""Skidpad launch wiring: mission, planner parameters in both branches, and the world."""

import importlib.util
from pathlib import Path
import xml.etree.ElementTree as ET

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_cpp import component
from lhr_skidpad_planner.defaults import PLANNER_DEFAULTS, TOPIC_DEFAULTS
import pytest
from test_gate_runner import gate_stack

PKG = Path(__file__).parents[1]
WORLD = PKG / 'worlds/skidpad_seed1.sdf'

# Each differs from its default; whole numbers check the double typing (#130).
OVERRIDES = {
    'fit_inlier_distance': 0.4, 'fit_rms_limit': 0.2, 'fit_min_cones_per_circle': 5,
    'fit_min_arc_deg': 45.0, 'fit_max_offset_m': 2.0, 'fit_max_heading_deg': 8.0,
    'fit_stable_frames': 3, 'fit_stable_m': 0.2, 'fit_range_m': 18.0,
    'refit_max_step_m': 0.2, 'refit_max_step_deg': 1.0, 'refit_gain': 0.5,
    'route_ahead_m': 12.0, 'exit_distance_m': 12.0, 'max_cte_m': 0.9, 'odom_timeout_s': 1.0,
}


# The light standalone branch, and the gate stack every gated run uses.
BRANCHES = {
    'sim': {'perception': 'sim'},
    'gate': gate_stack(),
}


def _launch(monkeypatch, **configs):
    spec = importlib.util.spec_from_file_location(
        'gazebo_skidpad', PKG / 'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda context: str(WORLD))
    monkeypatch.setattr(module, 'get_package_share_directory', lambda package: str(PKG))
    declared = [action for action in module.generate_launch_description().entities
                if isinstance(action, DeclareLaunchArgument)]
    # A misspelled or renamed argument would otherwise be silently ignored.
    assert set(configs) <= {action.name for action in declared}
    # Set before the declarations run, as the command line is, so defaults
    # that follow other arguments (reference_closed) see them.
    context = LaunchContext()
    context.launch_configurations.update(configs)
    for action in declared:
        action.execute(context)
    nodes = [a for a in module._launch_setup(context) if isinstance(a, Node)]
    return context, nodes


def _params(context, nodes, executable):
    (node,) = [n for n in nodes if n.node_executable == executable]
    return evaluate_parameters(context, node._Node__parameters)[0]


@pytest.mark.parametrize('branch', sorted(BRANCHES))
@pytest.mark.parametrize('override', [False, True])
def test_planner_parameters_reach_the_node_typed(monkeypatch, branch, override):
    configs = dict(BRANCHES[branch], track_style='skidpad', mission='skidpad')
    expected = dict(PLANNER_DEFAULTS, cone_topic=TOPIC_DEFAULTS['cone_topic'],
                    color_topic='/lhr/perception/cones_fused' if branch == 'gate' else '')
    if override:
        expected.update(OVERRIDES, cone_topic='/test/cones', color_topic='/test/colors')
        configs.update({f'skidpad_{name}': str(value) for name, value in OVERRIDES.items()})
        configs.update(skidpad_cone_topic='/test/cones', skidpad_color_topic='/test/colors')
    context, nodes = _launch(monkeypatch, **configs)
    executables = [n.node_executable for n in nodes]
    # The planner owns the centerline; track_builder must not also publish one.
    assert 'skidpad_planner_cpp' in executables
    assert 'track_builder_cpp' not in executables
    params = _params(context, nodes, 'skidpad_planner_cpp')
    for name, value in expected.items():
        assert params[name] == value, name
        assert type(params[name]) is type(value), name
    started = component.start('lhr_skidpad_planner', params)
    # The launch file's name replaces the component's own, so they must match.
    assert started.name == '/skidpad_planner'
    for name, value in expected.items():
        assert started.parameters[name] == value, name


@pytest.mark.parametrize('branch', sorted(BRANCHES))
@pytest.mark.parametrize('enabled', [False, True])
def test_replay_tracing_reaches_the_planner_and_the_detector(monkeypatch, branch, enabled):
    configs = dict(BRANCHES[branch], track_style='skidpad', mission='skidpad')
    if enabled:
        configs['trace_replay_lineage'] = 'true'
    context, nodes = _launch(monkeypatch, **configs)
    executables = ['skidpad_planner_cpp']
    if branch == 'gate':
        executables.append('lidar_cone_detector_cpp')
    for executable in executables:
        assert _params(context, nodes, executable)['trace_replay_lineage'] is enabled


@pytest.mark.parametrize('branch', sorted(BRANCHES))
@pytest.mark.parametrize('configs', [{'track_style': 'skidpad'},
                                     {'track_style': 'skidpad', 'mission': 'skidpad'}])
def test_the_skidpad_track_runs_the_skidpad_mission(monkeypatch, branch, configs):
    # Moved here from test_acceleration_event and test_launch_param_types,
    # which now use inspection: mission:=skidpad starts this planner instead
    # of track_builder, and needs the skidpad track.
    context, nodes = _launch(monkeypatch, **BRANCHES[branch], **configs)
    assert _params(context, nodes, 'mission_manager_cpp')['mission'] == 'skidpad'
    metrics = _params(context, nodes, 'metrics_node')
    assert metrics['mission'] == 'skidpad' and metrics['reference_closed'] is False
    assert metrics['reference_world'] == str(WORLD)


@pytest.mark.parametrize('override', [False, True])
def test_the_skidpad_planner_tells_safety_which_cone_map_it_has(monkeypatch, override):
    # The gate stack runs safety_node.
    configs = dict(BRANCHES['gate'], track_style='skidpad')
    if override:
        configs.update(skidpad_cone_topic='/test/cones')
    context, nodes = _launch(monkeypatch, **configs)
    planner = component.start(
        'lhr_skidpad_planner', _params(context, nodes, 'skidpad_planner_cpp'))
    cone_topic = '/test/cones' if override else TOPIC_DEFAULTS['cone_topic']
    assert cone_topic in planner.subscriptions
    safety = component.start('lhr_safety', _params(context, nodes, 'safety_node_cpp'))
    assert cone_topic not in safety.subscriptions
    for topics in (planner.publishers, safety.subscriptions):
        assert '/lhr/track/centerline/cone_map' in topics


def test_skidpad_mission_needs_the_skidpad_track(monkeypatch):
    with pytest.raises(RuntimeError, match='needs track_style:=skidpad'):
        _launch(monkeypatch, mission='skidpad')


def test_committed_world_regenerates_with_lanes_and_staged_car(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        'skidpad_world', PKG / 'scripts/generate_world.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    output = tmp_path / 'skidpad.sdf'
    monkeypatch.setattr('sys.argv', [
        'generate_world.py', '--style', 'skidpad', '--output', str(output)])
    module.main()
    # The gate runner looks for exactly this file, and runs skidpad once it exists.
    assert output.read_text() == WORLD.read_text()
    root = ET.fromstring(output.read_text())
    uris = [cone.find('uri').text for cone in root.findall('.//include')]
    assert uris.count('model://cone_orange_small') == 32
    assert uris.count('model://cone_orange_large') == 4
    assert uris.count('model://cone_blue') == uris.count('model://cone_yellow') == 30
    car = next(i for i in root.findall('.//include') if i.find('name').text == 'fsae_vehicle')
    x, y, *_, yaw = (float(v) for v in car.find('pose').text.split())
    assert (x, yaw) == (0.0, 1.5708)
    assert y == pytest.approx(-(15.0 + module._vehicle_nose_m()), abs=1e-4)
