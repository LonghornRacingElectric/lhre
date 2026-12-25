"""
The driverless stack of the car: its values, and what it does without data or a node.

The live tests start the real launch file and a fake car, on the wall clock and in the domain
of the car. They do not leave this computer.
"""

import importlib.util
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import time

from ackermann_msgs.msg import AckermannDriveStamped
from ament_index_python.packages import get_package_share_directory
from diagnostic_msgs.msg import DiagnosticStatus
from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_cpp import component
import pytest
import rclpy
from rclpy.executors import SingleThreadedExecutor
from sensor_msgs.msg import JointState
from std_msgs.msg import Bool, String, UInt32

PACKAGE = Path(__file__).resolve().parents[1]
CAR_LAUNCH = PACKAGE / 'launch' / 'car.launch.py'
FAKE_CAR = PACKAGE / 'test' / 'fake_car.launch.py'
REPO = PACKAGE.parents[3]
DOMAIN = '227'
UNIT = PACKAGE / 'systemd' / 'lhr-car.service'
STACK_ARGS = REPO / 'autonomy' / 'testing' / 'tools' / 'gate' / 'stack.args'


def load(path):
    spec = importlib.util.spec_from_file_location(path.name.replace('.', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CAR = load(CAR_LAUNCH)


def evaluate(launch, setup, **arguments):
    """Return {node name: (package, executable, parameters)} for these launch arguments."""
    context = LaunchContext()
    for action in launch.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    assert set(arguments) <= set(context.launch_configurations)
    context.launch_configurations.update(arguments)
    nodes = {}
    for node in setup(context):
        if isinstance(node, Node):
            parameters = {}
            for source in evaluate_parameters(context, node._Node__parameters):
                parameters.update(source)
            nodes[node._Node__node_name] = (
                node.node_package, node.node_executable, parameters)
    return nodes


def car_nodes(mission):
    return evaluate(CAR, CAR._stack, mission=mission)


def gate_nodes(mission, monkeypatch):
    """Evaluate gazebo_demo.launch.py as run_gate.sh starts it, without the FMU."""
    share = Path(get_package_share_directory('lhr_gazebo'))
    demo = load(share / 'launch' / 'gazebo_demo.launch.py')
    monkeypatch.setattr(
        demo, '_find_world', lambda _: str(share / 'worlds' / 'autocross_seed1.sdf'))
    lines = [line.strip() for line in STACK_ARGS.read_text().splitlines()]
    arguments = dict(line.split(':=', 1) for line in lines if line and not line.startswith('#'))
    # The plant is not part of the stack, and its FMU is not here.
    del arguments['plant']
    return evaluate(demo, demo._launch_setup, track_style=mission, mission=mission, **arguments)


@pytest.mark.parametrize('mission', CAR.DRIVE)
def test_each_difference_from_the_gate_has_a_reason(mission, monkeypatch):
    """Compare what each node gets, with its own defaults, so a default that moves counts too."""
    car, gate = car_nodes(mission), gate_nodes(mission, monkeypatch)
    assert len(car) == 7 and set(car) <= set(gate)
    found = set()
    for name, (package, executable, parameters) in car.items():
        gate_package, gate_executable, gate_parameters = gate[name]
        assert (package, executable) == (gate_package, gate_executable)
        # component.start sets use_sim_time, because a test has no /clock.
        assert parameters['use_sim_time'] is False and gate_parameters['use_sim_time'] is True
        ours = component.start(package, parameters).parameters
        theirs = component.start(package, gate_parameters).parameters
        found |= {(name, key) for key in ours.keys() | theirs.keys()
                  if ours.get(key) != theirs.get(key)}
    assert found | {('*', 'use_sim_time')} == set(CAR.DIFFERENCES)


@pytest.mark.parametrize('mission', CAR.STAY_OFF + CAR.DRIVE)
def test_only_a_person_starts_the_car(mission):
    """auto_go does not matter to the gate comparison, which wants a difference and no value."""
    package, _, parameters = car_nodes(mission)['mission_manager']
    values = component.start(package, parameters).parameters
    assert values['auto_go'] is False
    assert values['require_safety_heartbeat'] is True
    assert values['mission'] == mission


def test_the_launch_knows_each_topic_that_nobody_sends():
    read, sent = set(), {'/lhr/mission/go', '/lhr/mission/reset'}  # by a person
    for mission in CAR.DRIVE:
        for package, _, parameters in car_nodes(mission).values():
            started = component.start(package, parameters)
            read.update(started.subscriptions)
            sent.update(started.publishers)
    assert read - sent == set(CAR.NO_SOURCE)


class Watch:
    """The real launch file, and what a node in the domain of the car sees and sends."""

    def __init__(self, folder):
        self.folder = folder
        self.processes = []
        self.heartbeats, self.states, self.faults, self.commands = [], [], [], []
        self.steering = 0.0
        self.context = rclpy.Context()
        rclpy.init(context=self.context, domain_id=int(DOMAIN))
        self.node = rclpy.create_node('watch', context=self.context)
        self.executor = SingleThreadedExecutor(context=self.context)
        self.executor.add_node(self.node)
        for kind, topic, seen in (
                (UInt32, '/lhr/safety/heartbeat', lambda m: self.note(self.heartbeats, m.data)),
                (String, '/lhr/mission/status', lambda m: self.note(self.states, m.data)),
                (DiagnosticStatus, '/lhr/safety/status',
                 lambda m: self.note(self.faults, m.message)),
                (AckermannDriveStamped, '/lhr/vehicle/cmd', self.command)):
            self.node.create_subscription(kind, topic, seen, 100)
        self.go = self.node.create_publisher(Bool, '/lhr/mission/go', 10)
        self.reset = self.node.create_publisher(Bool, '/lhr/mission/reset', 10)
        self.measured = self.node.create_publisher(
            JointState, '/lhr/vehicle/steering_measured', 10)

    @staticmethod
    def note(log, value):
        log.append((time.monotonic(), value))

    def command(self, message):
        self.note(self.commands, message.drive.speed)
        self.steering = message.drive.steering_angle

    def start(self, *command, **environment):
        log = self.folder / f'{len(self.processes)}.log'
        with open(log, 'w') as output:
            self.processes.append(subprocess.Popen(
                command, cwd=self.folder, env={**os.environ, **environment}, stdout=output,
                stderr=subprocess.STDOUT, start_new_session=True))
        return log

    def car(self, *arguments):
        return self.start('ros2', 'launch', str(CAR_LAUNCH), 'foxglove:=false', *arguments)

    def fake_car(self):
        """Start the sensors. The steering motor is exact: it is where the command wants it."""
        self.start('ros2', 'launch', str(FAKE_CAR), ROS_DOMAIN_ID=DOMAIN)
        self.node.create_timer(0.02, lambda: self.measured.publish(
            JointState(name=['steering'], position=[self.steering])))

    def spin(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.executor.spin_once(timeout_sec=0.05)

    def wait(self, condition, seconds):
        end = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < end, (
                f'state {self.states[-1:]}, safety {self.faults[-1:]}, '
                f'command {self.commands[-1:]}\n'
                + '\n'.join(log.read_text() for log in self.folder.glob('*.log')))
            self.executor.spin_once(timeout_sec=0.05)

    def state(self):
        return self.states[-1][1] if self.states else None

    def close(self):
        for sent in (signal.SIGINT, signal.SIGKILL):
            for process in self.processes:
                try:
                    os.killpg(process.pid, sent)
                except ProcessLookupError:
                    continue
            for process in self.processes:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    # ros2 launch can hang when the SIGINT comes while a node starts.
                    pass
        self.executor.shutdown()
        self.node.destroy_node()
        rclpy.shutdown(context=self.context)


@pytest.fixture
def watch(monkeypatch, tmp_path):
    monkeypatch.delenv('ROS_DOMAIN_ID', raising=False)
    monkeypatch.setenv('ROS_LOG_DIR', str(tmp_path / 'ros'))
    # The sensors are not real, so no car may see them: not one on the network, and not a stack
    # on this computer. If one runs here, this raises "Address already in use".
    monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
    with socket.socket(socket.AF_UNIX) as no_car:
        no_car.bind(CAR.LOCK)
    watch = Watch(tmp_path)
    yield watch
    watch.close()


def test_without_sensors_the_car_stays_off_and_says_why(watch):
    log = watch.car('mission:=autocross')
    watch.wait(lambda: watch.states and watch.faults, 30)
    # A stream counts as missing only 0.25 s after the start of safety_node.
    watch.spin(1)
    watch.heartbeats.clear()
    watch.spin(5)
    assert {state for _, state in watch.states} == {'OFF'}
    assert not watch.heartbeats
    # The status names one fault at a time, the one with the highest priority.
    assert watch.faults[-1][1] == 'IMU_STALE'
    text = log.read_text()
    for topic in (*CAR.NO_SOURCE, *CAR.NO_READER):
        assert re.search(rf'NOTHING (SENDS|READS) {topic}:', text)


def test_the_service_keeps_the_car_off_with_good_sensors(watch):
    """Run the command of the systemd unit, which is also the launch without a mission."""
    unit = UNIT.read_text()
    assert '\nWorkingDirectory=~\n' in unit and '\nRestart=no\n' in unit
    (watch.folder / 'lhre').symlink_to(REPO)
    log = watch.start(*shlex.split(re.search('^ExecStart=(.*)$', unit, re.MULTILINE)[1]))
    watch.fake_car()
    # 3 s of heartbeats. READY needs 2 s of them.
    watch.wait(lambda: len(watch.heartbeats) > 60, 60)
    for _ in range(5):
        watch.spin(1)
        watch.go.publish(Bool(data=True))
    assert {state for _, state in watch.states} == {'OFF'}
    assert {speed for _, speed in watch.commands} == {0.0}
    assert 'The car stays in OFF' in log.read_text()


def test_a_second_car_stack_does_not_start(watch):
    watch.car()
    watch.wait(lambda: watch.states, 30)
    log = watch.car()
    assert watch.processes[-1].wait(timeout=30) != 0
    assert 'The car stack already runs on this computer' in log.read_text()
    assert 'process started' not in log.read_text()


# A node, and the fault that safety_node reports for its death. It cannot report its own. The
# README has all the nodes. To measure one again, add it here and run pytest with -s. CI kills
# the two that stop the car in different ways, because each drive takes 20 s.
DEAD = {'safety_node_cpp': 'NONE', 'mission_manager_cpp': 'MISSION_STALE'}


def kill(executable, log):
    """Kill a node of the launch. Return the time and the text that the launch printed for it."""
    started = rf'\[{executable}-\d+\]: process started with pid \[(\d+)\]'
    os.kill(int(re.search(started, log.read_text())[1]), signal.SIGKILL)
    return time.monotonic(), started


# The same for a car in READY. The planner has a path from the old map, so only the age of its
# map shows a dead detector (#684). To measure another node, add it here.
@pytest.mark.parametrize('executable, fault', [('lidar_cone_detector_cpp', 'PERCEPTION_STALE')])
def test_a_car_in_ready_does_not_start_after_a_node_dies(watch, executable, fault):
    log = watch.car('mission:=acceleration')
    watch.fake_car()
    watch.wait(lambda: watch.state() == 'READY', 60)
    watch.spin(6)
    killed, _ = kill(executable, log)
    watch.wait(lambda: watch.state() != 'READY', 5)
    left = watch.states[-1][0] - killed
    print(f'{executable}: {watch.faults[-1][1]}, {watch.state()} after {left:.2f} s')
    assert left < 2.0
    assert (watch.faults[-1][1], watch.state()) == (fault, 'EMERGENCY')
    # A reset does not make the car READY again, and a go does not start it.
    watch.reset.publish(Bool(data=True))
    watch.wait(lambda: watch.state() == 'OFF', 5)
    for _ in range(8):
        watch.go.publish(Bool(data=True))
        watch.spin(1)
    after = [state for at, state in watch.states if at > killed]
    after = after[after.index('EMERGENCY'):]
    assert set(after) == {'EMERGENCY', 'OFF'} and after[-1] == 'OFF'
    assert {speed for _, speed in watch.commands} == {0.0}


@pytest.mark.parametrize('executable', DEAD)
def test_the_car_stops_when_a_node_dies(watch, executable):
    log = watch.car('mission:=acceleration')
    watch.fake_car()
    watch.wait(lambda: watch.state() == 'READY', 60)
    watch.spin(6)
    # It waits for a person, also after the 5 s in which a go does not count.
    assert watch.state() == 'READY'
    watch.go.publish(Bool(data=True))
    watch.wait(lambda: watch.commands[-1][1] > 1.5, 15)

    killed, started = kill(executable, log)
    watch.spin(4)

    heartbeat, fault, emergency, stop = (
        next((round(at - killed, 2) for at, value in seen if at > killed and wanted(value)), None)
        for seen, wanted in (
            (reversed(watch.heartbeats), lambda _: True),
            (watch.faults, lambda name: name != 'NONE'),
            (watch.states, lambda state: state == 'EMERGENCY'),
            (watch.commands, lambda speed: speed == 0.0)))
    print(f'{executable}: last heartbeat {heartbeat} s, {watch.faults[-1][1]} {fault} s, '
          f'EMERGENCY {emergency} s, command 0 m/s {stop} s, then {watch.commands[-1][1]} m/s')
    # The car brakes when the heartbeat stops. It must not start again without a person.
    assert (heartbeat or 0.0) < 1.5
    assert watch.faults[-1][1] == DEAD[executable]
    assert watch.commands[-1][1] == 0.0
    assert watch.states[-1][1] == (
        'DRIVING' if executable == 'mission_manager_cpp' else 'EMERGENCY')
    assert len(re.findall(started, log.read_text())) == 1
