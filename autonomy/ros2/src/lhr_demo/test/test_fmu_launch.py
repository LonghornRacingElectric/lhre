"""FMU launch flags reach the selected plant with stable ROS types."""

import importlib.util
import json
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument, ExecuteProcess
from launch.utilities import perform_substitutions
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_sim_fmu.sim_node import SimFmu
from lhr_vehicle import record_qos_path
import pytest
import rclpy
import yaml


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('estimator', ['truth', 'ekf'])
@pytest.mark.parametrize('override', [False, True])
def test_fmu_launch_startup_types_and_estimator_remapping(
        monkeypatch, perception, estimator, override):
    spec = importlib.util.spec_from_file_location(
        'fmu_launch', Path(__file__).parents[1]/'launch/mvs_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(plant='fmu', perception=perception, estimator=estimator)
    if override:
        context.launch_configurations.update(fmu_path='123', fmu_pedal_gain='1',
                                             fmu_input_ramp='true', fmu_private_tire='true')
    simulator = next(action for action in module._launch_sim(context)
                     if isinstance(action, Node) and action.node_package == 'lhr_sim_fmu')
    params = evaluate_parameters(context, simulator._Node__parameters)[0]
    assert params['fmu_path'] == ('123' if override else '')
    assert type(params['pedal_gain']) is float
    assert params['pedal_gain'] == (1. if override else .1)
    assert params['input_ramp'] is override
    assert params['private_tire'] is override
    simulator._perform_substitutions(context)
    if estimator == 'ekf':
        assert ('/lhr/vehicle/odom', '/lhr/vehicle/odom_truth') in (
            simulator.expanded_remapping_rules)
    captured = {}

    class Plant:
        def __init__(self, geometry, pose, path, *, pedal_gain, input_ramp, private_tire):
            captured.update(path=path, gain=pedal_gain, pose=pose, ramp=input_ramp,
                            private=private_tire)
            self.provenance = {}

        def close(self):
            pass

    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', Plant)
    args = ['--ros-args']
    for name, value in params.items():
        args += ['-p', f'{name}:={json.dumps(value)}']
    rclpy.init(args=args)
    node = None
    try:
        node = SimFmu()
        assert captured['gain'] == params['pedal_gain']
        assert captured['ramp'] is params['input_ramp']
        assert captured['private'] is params['private_tire']
        if override:
            assert captured['path'] == Path('123')
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.shutdown()


@pytest.mark.parametrize('plant', ['kinematic', 'fmu'])
@pytest.mark.parametrize('driver', [None, 'true'])
def test_the_fmu_plant_draws_and_records_the_moving_car(plant, driver):
    """On the FMU, vehicle_scene replaces the static car and the bag keeps it (#454)."""
    spec = importlib.util.spec_from_file_location(
        'fmu_car', Path(__file__).parents[1]/'launch/mvs_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    entities = module.generate_launch_description().entities
    context = LaunchContext()
    for action in entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    context.launch_configurations.update(plant=plant, record='true')
    if driver is not None:
        context.launch_configurations['show_driver'] = driver
    fmu = plant == 'fmu'
    (viz,) = [a for a in entities if isinstance(a, Node) and a.node_executable == 'vehicle_viz']
    assert viz.condition.evaluate(context) is not fmu
    scene = [a for a in module._launch_sim(context)
             if isinstance(a, Node) and a.node_executable == 'vehicle_scene']
    assert len(scene) == fmu
    if fmu:
        assert scene[0].node_package == 'lhr_vehicle_viz'
        params = evaluate_parameters(context, scene[0]._Node__parameters)[0]
        # The driver is off unless asked for (#449), and reaches the node as a
        # bool. No use_sim_time: the node reads no clock, and /clock costs CPU.
        assert params == {'show_driver': driver == 'true'}
        from lhr_vehicle_viz.vehicle_scene_node import VehicleSceneNode
        flag = json.dumps(params['show_driver'])
        rclpy.init(args=['--ros-args', '-p', f'show_driver:={flag}'])
        node = None
        try:
            node = VehicleSceneNode()
            assert node.get_parameter('show_driver').value is (driver == 'true')
        finally:
            if node is not None:
                node.destroy_node()
            rclpy.shutdown()
    assert {'/tf', '/lhr/vehicle/joint_states', '/lhr/vehicle/scene'} <= set(
        module.RECORDED_TOPICS)
    # A Node is an ExecuteProcess too; the recorders are the bare ones.
    (recorder,) = [a for a in entities
                   if isinstance(a, ExecuteProcess) and not isinstance(a, Node)
                   and a.condition is not None and a.condition.evaluate(context)]
    cmd = [perform_substitutions(context, part) for part in recorder.cmd]
    path = Path(cmd[cmd.index('--qos-profile-overrides-path') + 1])
    assert path == record_qos_path()
    assert yaml.safe_load(path.read_text())['/lhr/vehicle/scene']['durability'] == \
        'transient_local'
