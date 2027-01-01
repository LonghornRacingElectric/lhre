"""
The driverless stack of the car: its values, and what it does without data or a node.

The live tests start the real launch file and a fake car, on the wall clock and in the domain
of the car. They do not leave this computer.
"""

import asyncio
import importlib.util
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import threading
import time
from types import SimpleNamespace

from ackermann_msgs.msg import AckermannDriveStamped
from ament_index_python.packages import get_package_share_directory
from diagnostic_msgs.msg import DiagnosticStatus
from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_cpp import component
from lhr_teleop_page.client import PageClient
from lhr_teleop_page.teleop_page import TeleopPage
from nav_msgs.msg import Path as PathMessage
import pytest
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.parameter import Parameter
from sensor_msgs.msg import JointState
from std_msgs.msg import Bool, String, UInt32
from visualization_msgs.msg import MarkerArray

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
MISSIONS = CAR.STAY_OFF + CAR.INSPECTION + CAR.DRIVE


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


def start(package, parameters):
    """Do what component.start does, also for the one node that is not in C++."""
    if package != 'lhr_teleop_page':
        return component.start(package, parameters)
    context = rclpy.Context()
    rclpy.init(context=context)
    # On any port, because the test needs no page.
    node = TeleopPage(context=context, parameter_overrides=[
        Parameter(name, value=value) for name, value in {**parameters, 'port': 0}.items()])
    started = SimpleNamespace(
        parameters={name: value.value for name, value in node._parameters.items()},
        publishers={publisher.topic_name for publisher in node.publishers},
        subscriptions={subscription.topic_name for subscription in node.subscriptions})
    node.destroy_node()
    rclpy.shutdown(context=context)
    return started


def car_nodes(mission, **arguments):
    return evaluate(CAR, CAR._stack, mission=mission, **arguments)


def car_nodes_as_gate(mission):
    """
    Return the nodes of the car that work in this mission, with their names in the gate.

    The planners of the other missions run too, but they are quiet.
    """
    return {name.removesuffix(f'_{mission}'): node for name, node in car_nodes(mission).items()
            if node[2].get('mission', mission) == mission}


def gate_nodes(mission, monkeypatch):
    """Evaluate gazebo_demo.launch.py as run_gate.sh starts it."""
    share = Path(get_package_share_directory('lhr_gazebo'))
    demo = load(share / 'launch' / 'gazebo_demo.launch.py')
    monkeypatch.setattr(
        demo, '_find_world', lambda _: str(share / 'worlds' / 'autocross_seed1.sdf'))
    lines = [line.strip() for line in STACK_ARGS.read_text().splitlines()]
    arguments = dict(line.split(':=', 1) for line in lines if line and not line.startswith('#'))
    return evaluate(demo, demo._launch_setup, track_style=mission, mission=mission, **arguments)


@pytest.mark.parametrize('mission', CAR.DRIVE)
def test_each_difference_from_the_gate_has_a_reason(mission, monkeypatch):
    """Compare what each node gets, with its own defaults, so a default that moves counts too."""
    car, gate = car_nodes_as_gate(mission), gate_nodes(mission, monkeypatch)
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


def test_the_launch_argument_changes_only_the_first_selection():
    """So a person can select each mission later, and get the same nodes."""
    stacks = {mission: car_nodes(mission) for mission in MISSIONS}
    for mission, stack in stacks.items():
        assert stack['mission_manager'][2].pop('mission') == mission
    assert all(stack == stacks['manual'] for stack in stacks.values())


def test_each_mission_that_drives_has_one_planner():
    planners = [
        parameters.get('mission') for package, _, parameters in car_nodes('manual').values()
        if '/lhr/track/centerline' in component.start(package, parameters).publishers]
    assert sorted(planners) == sorted(CAR.DRIVE)


@pytest.mark.parametrize('mission', MISSIONS)
def test_only_a_person_starts_the_car(mission):
    """auto_go does not matter to the gate comparison, which wants a difference and no value."""
    package, _, parameters = car_nodes(mission)['mission_manager']
    values = component.start(package, parameters).parameters
    assert values['auto_go'] is False
    assert values['require_safety_heartbeat'] is True
    assert values['require_shutdown_circuit'] is True
    assert values['mission'] == mission


@pytest.mark.parametrize('teleop, no_source', [
    ('false', CAR.NO_SOURCE), ('true', CAR.TELEOP_NO_SOURCE)])
def test_the_launch_knows_each_topic_that_nobody_sends(teleop, no_source):
    read, sent = set(), {'/lhr/mission/go', '/lhr/mission/reset'}  # by a person
    for mission in CAR.DRIVE:
        for package, _, parameters in car_nodes(mission, teleop=teleop).values():
            started = start(package, parameters)
            read.update(started.subscriptions)
            sent.update(started.publishers)
    assert read - sent == set(no_source)


def test_teleop_adds_two_nodes_and_changes_only_what_safety_node_knows_of_them():
    without, teleop = car_nodes('manual'), car_nodes('manual', teleop='true')
    package, executable, bridge = teleop.pop('teleop_bridge')
    assert (package, executable) == ('lhr_teleop', 'teleop_bridge_cpp')
    page_package, page_executable, page = teleop.pop('teleop_page')
    assert (page_package, page_executable) == ('lhr_teleop_page', 'teleop_page')
    # The full pedal is the cap, and not a part of it.
    assert page['max_speed'] == bridge['max_speed']
    assert not {'/lhr/vehicle/cmd', '/lhr/mission/go', '/lhr/mission/select'} & start(
        page_package, page).publishers
    changed = {name for name in teleop if teleop[name] != without[name]}
    assert set(teleop) == set(without) and changed == {'safety_node'}
    safety = teleop['safety_node'][2]
    assert {key: safety[key] for key in safety.keys() - without['safety_node'][2].keys()} == {
        'command_publishers': 2, 'teleop_max_speed_mps': bridge['max_speed']}
    senders = [
        name for name, (package, _, parameters) in teleop.items()
        if '/lhr/vehicle/cmd' in component.start(package, parameters).publishers]
    assert senders == ['pure_pursuit']
    assert '/lhr/vehicle/cmd' in component.start(package, bridge).publishers


def test_the_nodes_have_the_same_default_of_the_teleop_speed():
    # Another launch file can start them without a value.
    assert component.start('lhr_teleop', {}).parameters['max_speed'] == component.start(
        'lhr_safety', {}).parameters['teleop_max_speed_mps'] == start(
        'lhr_teleop_page', {}).parameters['max_speed'] == CAR.TELEOP_MAX_SPEED


class Watch:
    """The real launch file, and what a node in the domain of the car sees and sends."""

    def __init__(self, folder):
        self.folder = folder
        self.processes = []
        self.heartbeats, self.states, self.faults, self.commands = [], [], [], []
        self.brakes, self.selections = [], []
        # Only track_builder sends the markers, and only skidpad_planner sends the status.
        self.paths, self.track_builder, self.skidpad_planner = [], [], []
        self.angles = []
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
                (Bool, '/lhr/mission/hold_brake', lambda m: self.note(self.brakes, m.data)),
                (String, '/lhr/mission/selected', lambda m: self.note(self.selections, m.data)),
                (PathMessage, '/lhr/track/centerline',
                 lambda m: self.note(self.paths, len(m.poses))),
                (MarkerArray, '/lhr/track/centerline_markers',
                 lambda m: self.note(self.track_builder, None)),
                (String, '/lhr/skidpad/status',
                 lambda m: self.note(self.skidpad_planner, None)),
                (AckermannDriveStamped, '/lhr/vehicle/cmd', self.command)):
            self.node.create_subscription(kind, topic, seen, 100)
        self.go = self.node.create_publisher(Bool, '/lhr/mission/go', 10)
        self.reset = self.node.create_publisher(Bool, '/lhr/mission/reset', 10)
        self.selector = self.node.create_publisher(String, '/lhr/mission/select', 10)
        self.measured = self.node.create_publisher(
            JointState, '/lhr/vehicle/steering_measured', 10)
        self.vehicle = None
        self.shutdown_closed = self.node.create_publisher(Bool, '/lhr/vehicle/shutdown_closed', 10)
        self.brake_applied = self.node.create_publisher(Bool, '/lhr/vehicle/brake_applied', 10)
        # The crew closes the shutdown circuit when no node came up for this time. The car cannot
        # arm before that. Nodes that start together can miss each other, and Fast DDS looks for
        # them again after 3 s. A node that then finds a reader can stop sending for a moment
        # (lhr_vehicle/README.md, "DDS profile"), and safety_node stops an armed car for that.
        self.circuit_closed, self.crew = False, 4.0
        self.nodes, self.last_node = set(), 0.0

    @staticmethod
    def note(log, value):
        log.append((time.monotonic(), value))

    def command(self, message):
        self.note(self.commands, message.drive.speed)
        self.steering = message.drive.steering_angle
        self.note(self.angles, self.steering)

    def start(self, *command, **environment):
        log = self.folder / f'{len(self.processes)}.log'
        with open(log, 'w') as output:
            self.processes.append(subprocess.Popen(
                command, cwd=self.folder, env={**os.environ, **environment}, stdout=output,
                stderr=subprocess.STDOUT, start_new_session=True))
        return log

    def car(self, *arguments):
        return self.start('ros2', 'launch', str(CAR_LAUNCH), 'foxglove:=false', *arguments)

    def fake_car(self, course='acceleration'):
        """Start the sensors and what vehicle_interface will send."""
        self.start('ros2', 'launch', str(FAKE_CAR), f'course:={course}', ROS_DOMAIN_ID=DOMAIN)
        self.vehicle = self.vehicle or self.node.create_timer(0.02, self.report)

    def report(self):
        """Send what the car measures. The motor is where the command wants it."""
        if self.crew is not None and self.states:
            nodes = set(self.node.get_node_names())
            if nodes != self.nodes:
                self.nodes, self.last_node = nodes, time.monotonic()
            elif time.monotonic() > self.last_node + self.crew:
                self.circuit_closed, self.crew = True, None
        self.measured.publish(JointState(name=['steering'], position=[self.steering]))
        self.shutdown_closed.publish(Bool(data=self.circuit_closed))
        stack_brakes = self.state() == 'EMERGENCY' or bool(self.brakes and self.brakes[-1][1])
        self.brake_applied.publish(Bool(data=not self.circuit_closed or stack_brakes))

    def turn_selector(self, mission):
        """Turn the selector away and to this mission."""
        for position in ('', mission):
            self.selector.publish(String(data=position))

    def select(self, mission):
        """
        Turn the selector away and to this mission, and see that the manager has it.

        A node that just started can need 3 s to find this one, and it gets no message from
        before. So send each position until the manager shows it. Only a change counts there.
        """
        for position in ('', mission):
            def send_and_look(position=position):
                self.selector.publish(String(data=position))
                return self.selections and self.selections[-1][1] == position
            self.wait(send_and_look, 10)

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

    @staticmethod
    def stop(processes):
        for sent in (signal.SIGINT, signal.SIGKILL):
            for process in processes:
                try:
                    os.killpg(process.pid, sent)
                except ProcessLookupError:
                    continue
            for process in processes:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    # ros2 launch can hang when the SIGINT comes while a node starts.
                    pass

    def close(self):
        self.stop(self.processes)
        self.executor.shutdown()
        self.node.destroy_node()
        rclpy.shutdown(context=self.context)


class Operator:
    """The page of the operator, as a browser runs it. It sends 30 commands each second."""

    def __init__(self):
        self.pedal, self.sends, self.stays = 0.0, True, True
        self.page = None
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever)
        self._thread.start()
        self._work = asyncio.run_coroutine_threadsafe(self._drive(), self._loop)

    async def _drive(self):
        page = PageClient(8790)
        assert await page.connect() == 200
        self.page = page
        try:
            while self.stays:
                if self.sends:
                    page.send(time.monotonic() * 1000, self.pedal, 0.0)
                await asyncio.sleep(1 / 30)
        finally:
            await page.close()

    def close(self):
        self.stays = False
        self._work.result(timeout=10)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join()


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


def test_the_service_keeps_the_car_off_until_a_person_selects_a_mission(watch):
    """Run the command of the systemd unit, which is also the launch without a mission."""
    unit = UNIT.read_text()
    assert '\nWorkingDirectory=~\n' in unit and '\nRestart=no\n' in unit
    (watch.folder / 'lhre').symlink_to(REPO)
    log = watch.start(*shlex.split(re.search('^ExecStart=(.*)$', unit, re.MULTILINE)[1]))
    watch.fake_car()
    # The sensors are good. The path is missing, because no planner is for this mission.
    watch.wait(lambda: watch.faults and watch.faults[-1][1] == 'PATH_STALE', 60)
    for _ in range(5):
        watch.spin(1)
        watch.go.publish(Bool(data=True))
    assert {state for _, state in watch.states} == {'OFF'}
    assert {name for _, name in watch.selections} == {'manual'}
    assert not watch.paths
    assert 'The car stays in OFF' in log.read_text()
    watch.select('acceleration')
    watch.wait(lambda: watch.state() == 'READY', 20)
    # The goes from before do not count.
    watch.spin(6)
    assert watch.state() == 'READY'
    assert {speed for _, speed in watch.commands} == {0.0}


def test_two_missions_one_after_the_other_with_one_launch(watch):
    """Autocross and then skidpad: another planner, another map topic and another finish."""
    log = watch.car()

    def run(mission, seconds):
        """Drive the mission to its end. Return the time of the go and of the end."""
        watch.select(mission)
        selected = time.monotonic()
        watch.wait(lambda: watch.state() == 'READY', 30)
        assert time.monotonic() - selected < 10
        watch.spin(5.5)
        # The rules want straight wheels at the start (DD.3.1.2).
        assert watch.commands[-1][1] == watch.steering == 0.0
        go = time.monotonic()
        watch.go.publish(Bool(data=True))
        watch.wait(lambda: watch.state() == 'DRIVING', 5)
        watch.wait(lambda: watch.state() != 'DRIVING', seconds)
        assert watch.state() == 'FINISHED', watch.faults[-1][1]
        assert watch.brakes[-1][1] is True
        assert watch.selections[-1][1] == mission
        return go, time.monotonic()

    def count(log, start, end):
        return sum(start < at < end for at, _ in log)

    watch.fake_car('oval')
    # The car can arm and the sensors are good before the crew selects.
    watch.wait(lambda: watch.circuit_closed and watch.faults[-1][1] == 'PATH_STALE', 60)
    start, end = run('autocross', 90)
    # 5 Hz of one track_builder. The other one and skidpad_planner send nothing.
    assert 4 < count(watch.paths, start, end) / (end - start) < 6
    assert not watch.skidpad_planner
    assert 'Autocross: crossed the finish' in log.read_text()

    # A selection and a go do nothing in FINISHED. The brake stays on.
    watch.turn_selector('skidpad')
    watch.go.publish(Bool(data=True))
    watch.spin(2)
    assert watch.state() == 'FINISHED'
    assert watch.selections[-1][1] == 'autocross'
    assert {on for at, on in watch.brakes if at > end} == {True}

    # A person at the car releases the brake. The crew then moves the car to the other course.
    # No wheel turns, so the car thinks that it still stands about where it stopped.
    watch.reset.publish(Bool(data=True))
    watch.wait(lambda: watch.state() == 'OFF', 5)
    off = time.monotonic()
    watch.stop(watch.processes[1:])
    watch.wait(lambda: watch.faults[-1][1] != 'PATH_STALE', 10)
    watch.fake_car('skidpad')
    watch.wait(lambda: watch.faults[-1][1] == 'PATH_STALE', 60)
    watch.go.publish(Bool(data=True))
    watch.spin(3)
    # Without a new selection, nothing happens.
    assert {state for at, state in watch.states if at > off} == {'OFF'}
    assert {name for at, name in watch.selections if at > off} == {''}
    assert {on for at, on in watch.brakes if at > off} == {False}
    assert {speed for at, speed in watch.commands if at > off} == {0.0}
    assert count(watch.paths, off + 1, time.monotonic()) == 0

    start, end = run('skidpad', 150)
    assert count(watch.skidpad_planner, start, end) / (end - start) > 15
    assert count(watch.track_builder, off + 1, end) == 0
    assert 'Skidpad: lap 4 done, left' in log.read_text()
    # The same nodes drove both missions.
    text = log.read_text()
    assert 'process has died' not in text and 'process has finished' not in text


def test_a_person_drives_in_teleop_and_then_the_car_drives(watch, request):
    log = watch.car('teleop:=true')
    watch.fake_car()
    watch.wait(lambda: watch.faults and watch.faults[-1][1] == 'PATH_STALE', 60)
    watch.wait(lambda: 'Operator page on' in log.read_text(), 20)
    operator = Operator()
    request.addfinalizer(operator.close)
    watch.select('teleop')
    # No path and no cone map belong to this mission.
    watch.wait(lambda: watch.state() == 'READY', 20)
    assert watch.faults[-1][1] == 'NONE'
    watch.spin(5.5)
    watch.go.publish(Bool(data=True))
    watch.wait(lambda: watch.state() == 'DRIVING', 5)

    # The bridge must see the released pedal after the go. Then the operator wants 8 m/s and
    # gets the cap.
    watch.spin(0.5)
    operator.pedal = 8.0
    watch.wait(lambda: watch.commands[-1][1] > 1.39, 5)
    watch.spin(2)
    assert max(speed for _, speed in watch.commands) == pytest.approx(CAR.TELEOP_MAX_SPEED)
    shown = operator.page.states[-1]
    assert (shown['selected'], shown['mission'], shown['bridge'], shown['fault']) == (
        'teleop', 'DRIVING', 'DRIVING', 'NONE')

    # The page stops. The car stands, and it waits for the operator.
    operator.sends = False
    silent = time.monotonic()
    watch.wait(lambda: watch.commands[-1][1] == 0.0, 2)
    stop = watch.commands[-1][0] - silent
    print(f'command 0 m/s {stop:.2f} s after the last command of the operator')
    assert stop < 0.5
    # It comes back with the pedal down.
    operator.sends = True
    watch.spin(2)
    assert watch.commands[-1][1] == 0.0
    operator.pedal = 0.0
    watch.spin(0.5)
    operator.pedal = 1.0
    watch.wait(lambda: watch.commands[-1][1] == 1.0, 5)
    assert watch.state() == 'DRIVING' and not watch.paths
    # Two nodes send commands, but never in the same mission. safety_node expects the two.
    assert 'has 2 publishers' not in log.read_text()

    kill('teleop_bridge_cpp', log)
    watch.wait(lambda: watch.state() == 'EMERGENCY', 2)
    assert watch.faults[-1][1] == 'CMD_STALE'

    # The same nodes drive the next mission, without teleop_bridge. The page is still there, and
    # its pedal does nothing.
    watch.reset.publish(Bool(data=True))
    watch.wait(lambda: watch.state() == 'OFF', 5)
    watch.select('acceleration')
    watch.wait(lambda: watch.state() == 'READY', 20)
    watch.spin(5.5)
    watch.go.publish(Bool(data=True))
    watch.wait(lambda: watch.commands[-1][1] > 2.0, 15)


def test_the_inspection_turns_the_wheels_of_a_car_on_supports(watch):
    """No cone, no path and no LiDAR. The wheels turn, and it can do it again (DI.4)."""
    log = watch.car()
    watch.fake_car('supports')

    def ready():
        watch.select('inspection')
        watch.wait(lambda: watch.state() == 'READY', 60)

    ready()
    watch.spin(5.5)
    assert {speed for _, speed in watch.commands} == {0.0}
    watch.go.publish(Bool(data=True))
    watch.wait(lambda: watch.state() == 'DRIVING', 5)
    start = next(at for at, state in reversed(watch.states) if state != 'DRIVING')
    watch.wait(lambda: watch.state() != 'DRIVING', 40)
    end = watch.states[-1][0]
    assert watch.state() == 'FINISHED', watch.faults[-1][1]
    assert watch.brakes[-1][1] is True
    moving = [at for at, speed in watch.commands if speed > 0.0]
    print(f'FINISHED {end - start:.1f} s after the go, {end - moving[0]:.1f} s after the motion')
    # DO.1.3.2, whether the 3 s after the go count or not.
    assert end - moving[0] > 25.0 and end - start < 30.0
    assert max(speed for _, speed in watch.commands) == 1.0
    angles = [angle for _, angle in watch.angles]
    assert (min(angles), max(angles)) == pytest.approx((-0.2, 0.2), abs=0.01)
    # The wheels end straight.
    assert watch.steering == pytest.approx(0.0, abs=0.02)
    assert not watch.paths
    assert {fault for at, fault in watch.faults if at > start} == {'NONE'}
    assert 'process has died' not in log.read_text()

    watch.reset.publish(Bool(data=True))
    watch.wait(lambda: watch.state() == 'OFF', 5)
    ready()


def test_an_open_shutdown_circuit_stops_the_car_until_a_new_go(watch):
    """The relay of the remote stop opens and closes. No node of the stack sends an emergency."""
    log = watch.car('mission:=acceleration')
    watch.fake_car()
    watch.wait(lambda: watch.state() == 'READY', 60)
    watch.spin(5.5)
    watch.go.publish(Bool(data=True))
    watch.wait(lambda: watch.commands[-1][1] > 1.5, 15)

    watch.circuit_closed = False
    opened = time.monotonic()
    watch.wait(lambda: watch.state() == 'EMERGENCY', 2)
    watch.wait(lambda: watch.commands[-1][1] == 0.0, 2)
    print(f'EMERGENCY {watch.states[-1][0] - opened:.2f} s after the circuit opened, '
          f'command 0 m/s after {watch.commands[-1][0] - opened:.2f} s')
    assert watch.commands[-1][0] - opened < 0.5
    assert watch.faults[-1][1] == 'NONE'
    assert 'The shutdown circuit opened in DRIVING' in log.read_text()

    # A phone gets its signal back. Neither that nor a go starts the car.
    watch.circuit_closed = True
    for _ in range(3):
        watch.spin(1)
        watch.go.publish(Bool(data=True))
    assert watch.state() == 'EMERGENCY'
    assert {speed for at, speed in watch.commands if at > opened + 0.5} == {0.0}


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
    watch.select('acceleration')
    for _ in range(8):
        watch.go.publish(Bool(data=True))
        watch.spin(1)
    assert watch.selections[-1][1] == 'acceleration'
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
