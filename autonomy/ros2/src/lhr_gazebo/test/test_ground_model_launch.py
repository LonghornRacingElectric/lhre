"""Forward the detector's ground model arguments with the node's defaults and types."""

import importlib.util
import json
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_perception.ground_plane import GROUND_FIT_DEFAULTS
from lhr_perception.lidar_cone_detector import LidarConeDetector
import pytest
import rclpy

# Each value differs from the default, and every double is a whole number on
# the command line, which an untyped argument would turn into an integer.
OVERRIDES = {
    'ground_model': ('band', 'band'),
    'ground_fit_max_points': ('8000', 8000),
    'ground_fit_min_range': ('2', 2.0),
    'ground_fit_max_range': ('12', 12.0),
    'ground_fit_window': ('1', 1.0),
    'ground_fit_inlier_threshold': ('1', 1.0),
    'ground_fit_trim_passes': ('3', 3),
    'ground_fit_min_inliers': ('300', 300),
    'ground_fit_min_spread': ('2', 2.0),
    'ground_fit_max_tilt_deg': ('3', 3.0),
    'ground_fit_max_offset': ('1', 1.0),
}


def _launch(monkeypatch, perception, overrides):
    path = Path(__file__).parents[1] / 'launch/gazebo_demo.launch.py'
    spec = importlib.util.spec_from_file_location('gazebo_ground_launch', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda _: '/tmp/test.sdf')
    monkeypatch.setattr(module, 'get_package_share_directory',
                        lambda _: str(Path(__file__).parents[1]))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    arguments = {'lidar_' + name: text for name, (text, _) in overrides.items()}
    # A misspelled argument would otherwise be ignored without a word.
    assert set(arguments) <= set(context.launch_configurations)
    context.launch_configurations.update(arguments, perception=perception)
    nodes = [action for action in module._launch_setup(context) if isinstance(action, Node)]
    detectors = [node for node in nodes if node._Node__node_name == 'lidar_cone_detector']
    return context, detectors


def _start(params):
    args = ['--ros-args']
    # Do not bind the node to a simulated clock that is not running.
    for name, value in dict(params, use_sim_time=False).items():
        args += ['-p', f'{name}:={json.dumps(value)}']
    rclpy.init(args=args)
    return LidarConeDetector()


def _node_defaults():
    rclpy.init(args=[])
    detector = LidarConeDetector()
    try:
        return {name: detector.get_parameter(name).value
                for name in ('ground_model', *GROUND_FIT_DEFAULTS)}
    finally:
        detector.destroy_node()
        rclpy.shutdown()


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('override', [False, True])
def test_ground_arguments_reach_the_detector(monkeypatch, perception, override):
    defaults = _node_defaults()
    assert defaults['ground_model'] == 'plane'
    context, detectors = _launch(monkeypatch, perception, OVERRIDES if override else {})
    if perception == 'sim':
        # sensor_sim stands in for the detector, so nothing reads these.
        assert not detectors
        return
    expected = ({name: value for name, (_, value) in OVERRIDES.items()} if override
                else defaults)
    params = evaluate_parameters(context, detectors[0]._Node__parameters)[0]
    for name, value in expected.items():
        assert params[name] == value, name
        assert type(params[name]) is type(value), name
    detector = _start(params)
    try:
        for name, value in expected.items():
            assert detector.get_parameter(name).value == value, name
        assert detector._ground_model == expected['ground_model']
        assert detector._ground_fit.window == expected['ground_fit_window']
        assert (detector._ground_pub is not None) == (expected['ground_model'] == 'plane')
    finally:
        detector.destroy_node()
        rclpy.shutdown()


def test_every_override_differs_from_the_default():
    defaults = dict(GROUND_FIT_DEFAULTS, ground_model='plane')
    assert set(OVERRIDES) == set(defaults)
    for name, (_, value) in OVERRIDES.items():
        assert value != defaults[name], name
