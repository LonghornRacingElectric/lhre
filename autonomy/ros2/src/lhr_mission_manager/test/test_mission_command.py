"""mission_command works while other nodes listen, and says when it did not work."""

from pathlib import Path
import re
import subprocess
import threading
import time

from ament_index_python.packages import get_package_prefix
from diagnostic_msgs.msg import DiagnosticStatus, KeyValue
import domain_coordinator
from geometry_msgs.msg import PoseStamped
from lhr_mission_manager.mission_command import decide, EARLY_GO, main, PERIOD_S
import nav_msgs.msg
import pytest
import rclpy
from rclpy.executors import SingleThreadedExecutor
from std_msgs.msg import Bool, String

PROGRAMS = Path(get_package_prefix('lhr_mission_manager')) / 'lib/lhr_mission_manager'
AUTONOMY = Path(__file__).resolve().parents[4]
STATES = ('OFF', 'READY', 'DRIVING', 'FINISHED', 'EMERGENCY')


class Listeners:
    """Three nodes that get each command, as a recorder and a viewer do."""

    def __init__(self):
        self.got = {command: [] for command in PERIOD_S}
        self.state = None
        self.nodes = [rclpy.create_node(f'listener_{i}') for i in range(3)]
        for node in self.nodes:
            for command, got in self.got.items():
                node.create_subscription(
                    String if command == 'select' else Bool, f'/lhr/mission/{command}',
                    lambda msg, got=got: got.append(msg.data), 10)
        first = self.nodes[0]
        first.create_subscription(
            String, '/lhr/mission/status', lambda msg: setattr(self, 'state', msg.data), 10)
        # The manager gets READY only with a path.
        path = nav_msgs.msg.Path(poses=[PoseStamped()])
        centerline = first.create_publisher(nav_msgs.msg.Path, '/lhr/track/centerline', 10)
        first.create_timer(0.1, lambda: centerline.publish(path))
        self.executor = SingleThreadedExecutor()
        for node in self.nodes:
            self.executor.add_node(node)
        self.thread = threading.Thread(target=self.executor.spin)
        self.thread.start()

    def wait(self, condition):
        deadline = time.monotonic() + 30
        while not condition():
            assert time.monotonic() < deadline, self.state
            time.sleep(0.01)

    def close(self):
        self.executor.shutdown()
        self.thread.join()
        for node in self.nodes:
            node.destroy_node()


@pytest.fixture
def listeners(monkeypatch, tmp_path):
    with domain_coordinator.domain_id() as domain:
        monkeypatch.setenv('ROS_DOMAIN_ID', str(domain))
        monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
        monkeypatch.setenv('ROS_LOG_DIR', str(tmp_path))
        rclpy.init()
        nodes = Listeners()
        try:
            yield nodes
        finally:
            nodes.close()
            rclpy.shutdown()


@pytest.fixture
def start_manager():
    managers = []

    def start(ready_hold_sec=0.0):
        managers.append(subprocess.Popen(
            [PROGRAMS / 'mission_manager_cpp', '--ros-args', '-p', 'auto_go:=false',
             '-p', f'ready_hold_sec:={ready_hold_sec}']))

    yield start
    for manager in managers:
        manager.kill()
        manager.wait()


def command(name, timeout=30, mission='skidpad'):
    """Start a command. On a busy computer, the nodes can need seconds to find each other."""
    return subprocess.Popen(
        [PROGRAMS / 'mission_command', name, *([mission] if name == 'select' else []),
         '--timeout', str(timeout)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def finish(process):
    out, err = process.communicate(timeout=60)
    return process.returncode, out, err


def test_the_emergency_reaches_a_manager_that_it_finds_last(listeners, start_manager):
    # A command that sends once is gone when the first listener has it.
    emergency = command('emergency')
    listeners.wait(lambda: listeners.got['emergency'])
    start_manager()
    assert finish(emergency) == (0, 'emergency: the mission is in EMERGENCY\n', '')
    listeners.wait(lambda: listeners.state == 'EMERGENCY')


def test_a_run_with_each_command(listeners, start_manager):
    start_manager()
    listeners.wait(lambda: listeners.state == 'READY')
    assert finish(command('go')) == (0, 'go: the mission is in DRIVING\n', '')
    assert finish(command('emergency'))[0] == 0
    code, out, err = finish(command('reset'))
    assert code == 0, err
    assert out == 'reset: the mission is in OFF, safety_node: no status\n'
    # A reset ends the selection. The same mission can run again.
    for mission in ('autocross', 'skidpad'):
        code, out, err = finish(command('select', mission=mission))
        assert code == 0, err
        assert re.fullmatch(
            f'select: {mission} is selected, the mission is in (OFF|READY)\n', out), out
        # A selection must not start the car, and a go counts only in READY.
        listeners.wait(lambda: listeners.state == 'READY')
        assert finish(command('select')) == (
            1, '', 'select: no effect, because the mission is in READY and not OFF\n')
        assert finish(command('emergency'))[0] == 0
        assert finish(command('reset'))[0] == 0


def test_a_go_in_the_ready_hold_is_not_repeated(listeners, start_manager):
    # A tool that repeats it until the hold is over starts the car when nobody expects it.
    start_manager(ready_hold_sec=600.0)
    listeners.wait(lambda: listeners.state == 'READY')
    assert finish(command('go')) == (
        1, '', 'go: no effect, because the READY hold is not over. Send a new go when the car has '
        'been READY for 5 s\n')


def test_the_log_of_an_earlier_go_does_not_stop_a_new_one(listeners):
    # /rosout keeps old logs for new subscribers.
    node = listeners.nodes[1]
    node.get_logger().info(EARLY_GO)
    publisher = node.create_publisher(String, '/lhr/mission/status', 10)
    first_go = []

    def publish():
        if listeners.got['go'] and not first_go:
            first_go.append(time.monotonic())
        # 1 s gives an old log the time to arrive.
        drives = first_go and time.monotonic() > first_go[0] + 1.0
        publisher.publish(String(data='DRIVING' if drives else 'READY'))

    node.create_timer(0.05, publish)
    assert finish(command('go')) == (0, 'go: the mission is in DRIVING\n', '')


@pytest.mark.parametrize('state', ['OFF', 'EMERGENCY', 'FINISHED'])
def test_go_is_not_sent_outside_ready(listeners, state):
    # In OFF, a go that repeats would start the car at the next READY.
    publisher = listeners.nodes[1].create_publisher(String, '/lhr/mission/status', 10)
    listeners.nodes[1].create_timer(0.1, lambda: publisher.publish(String(data=state)))
    assert finish(command('go')) == (
        1, '', f'go: no effect, because the mission is in {state} and not READY\n')
    assert listeners.got['go'] == []


@pytest.mark.parametrize('arguments', [['select'], ['go', 'skidpad'], ['select', 'endurance']])
def test_only_a_selection_has_a_mission(arguments):
    with pytest.raises(SystemExit):
        main(arguments)


@pytest.mark.parametrize('name', sorted(PERIOD_S))
def test_no_manager_is_a_failure(listeners, name):
    code, out, err = finish(command(name, timeout=1))
    assert (code, out) == (1, '')
    assert 'no state from mission_manager in 1 s' in err


@pytest.mark.parametrize('clears', [True, False])
def test_a_reset_goes_on_until_safety_node_has_it(listeners, clears):
    # The manager had its reset, and safety_node missed it.
    node = listeners.nodes[1]
    mission = node.create_publisher(String, '/lhr/mission/status', 10)
    safety = node.create_publisher(DiagnosticStatus, '/lhr/safety/status', 10)

    def publish():
        latched = not (clears and listeners.got['reset'])
        mission.publish(String(data='OFF'))
        safety.publish(DiagnosticStatus(
            message='ODOM_STALE' if latched else 'OK',
            values=[KeyValue(key='latched', value=str(latched))]))

    node.create_timer(0.05, publish)
    code, out, err = finish(command('reset', timeout=30 if clears else 10))
    if clears:
        assert (code, out) == (0, 'reset: the mission is in OFF, safety_node: OK\n'), err
    else:
        assert (code, err) == (1, 'reset: no effect in 10 s, the mission is in OFF\n'), out
    assert listeners.got['reset']


def test_what_each_command_does_in_each_state():
    assert [decide('emergency', state) for state in (None, *STATES)] == ['send'] * 5 + ['done']
    assert [decide('go', state) for state in STATES] == [
        'refused', 'send', 'done', 'refused', 'refused']
    assert [decide('reset', state) for state in STATES] == ['done'] * 3 + ['send'] * 2
    assert [decide('select', state) for state in STATES] == ['send'] + ['refused'] * 4
    # The path can come back before this tool reads the answer.
    assert [decide('select', state, selected=True) for state in STATES] == ['done'] * 5
    assert [decide('reset', state, latched=True) for state in STATES] == ['send'] * 5


def test_the_docs_give_no_command_that_can_miss_the_manager():
    commands = []
    for page in AUTONOMY.rglob('*.md'):
        text = page.read_text(encoding='utf-8')
        commands += re.findall(r'mission_command (\w+)', text)
        assert not re.search(
            r'ros2 topic pub .*/lhr/mission/(go|emergency|reset|select)', text), page
    assert set(commands) == set(PERIOD_S)
