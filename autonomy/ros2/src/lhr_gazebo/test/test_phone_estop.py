"""phone_estop:=true wiring and node (#396). Without it, nothing changes."""

import importlib.util
import json
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from diagnostic_msgs.msg import DiagnosticStatus, KeyValue
from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_gazebo import phone_estop
from lhr_gazebo.phone_estop import HEARTBEAT, HEARTBEAT_RAW, PhoneEstop
from lhr_phone_estop.keys import phone_id
from lhr_phone_estop.packets import Mission, Reason, Relay, State, U8_UNKNOWN
from lhr_phone_estop.phone import Mode, PhoneApp
from lhr_phone_estop.sender import new_key, public_bytes, signer
import pytest
import rclpy
from std_msgs.msg import String, UInt32

MS = 1_000_000
BEVO, PHONE = ('127.0.0.1', 47396), ('127.0.0.1', 50000)


# ----------------------------------------------------------------------
# The launch
# ----------------------------------------------------------------------
def _launch(monkeypatch, **overrides):
    """Evaluate the launch file with its declared defaults plus overrides."""
    pkg = Path(__file__).parents[1]
    spec = importlib.util.spec_from_file_location(
        'gazebo_phone_estop', pkg / 'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world',
                        lambda context: str(pkg / 'worlds/autocross_seed1.sdf'))
    monkeypatch.setattr(module, 'get_package_share_directory', lambda package: str(pkg))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    assert set(overrides) <= set(context.launch_configurations)
    context.launch_configurations.update(overrides)
    nodes = [a for a in module._launch_setup(context) if isinstance(a, Node)]
    return {node._Node__node_name or node.node_executable: (
        node.node_package, node.node_executable,
        evaluate_parameters(context, node._Node__parameters),
        [tuple(''.join(s.text for s in part) for part in rule)
         for rule in node._Node__remappings]) for node in nodes}


@pytest.fixture
def key_list(tmp_path):
    return new_key(tmp_path / 'keys', 'ana')


def _on(key_list, **overrides):
    return {'phone_estop': 'true', 'safety': 'true', 'auto_go': 'false',
            'phone_estop_max_age_ms': '700', 'phone_estop_keys': str(key_list), **overrides}


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('safety', ['true', 'false'])
def test_it_is_off_by_default(monkeypatch, perception, safety):
    nodes = _launch(monkeypatch, perception=perception, safety=safety)
    assert 'phone_estop' not in nodes
    for _, _, _, remaps in nodes.values():
        assert not any(HEARTBEAT_RAW in rule for rule in remaps)


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_it_adds_one_node_and_moves_one_topic(monkeypatch, perception, key_list):
    common = {'perception': perception, 'safety': 'true', 'auto_go': 'false'}
    without = _launch(monkeypatch, **common)
    nodes = _launch(monkeypatch, **_on(key_list, perception=perception))
    package, executable, (params,), remaps = nodes.pop('phone_estop')
    assert (package, executable, remaps) == ('lhr_gazebo', 'phone_estop', [])
    assert params == {'port': 47396, 'max_age_ms': 700, 'settle_ms': 2000,
                      'key_list': str(key_list), 'log_path': ''}
    assert nodes['safety_node'][3] == [(HEARTBEAT, HEARTBEAT_RAW)]
    nodes['safety_node'] = (*nodes['safety_node'][:3], [])
    # Only the checker counts the time in READY. See the next test.
    nodes['mission_manager'][2][0]['ready_hold_sec'] = 5.0
    assert nodes == without


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('asked', ['5.0', '8.0'])
def test_only_one_node_counts_the_time_in_ready(monkeypatch, perception, asked, key_list):
    # The checker counts real time and mission_manager counts sim time. At half
    # speed, a hold of 5 s in mission_manager would drop the phone's Go.
    common = {'perception': perception, 'safety': 'true', 'auto_go': 'false',
              'ready_hold_sec': asked}
    hold = {}
    for name, launched in (('without', _launch(monkeypatch, **common)),
                           ('with', _launch(monkeypatch, **_on(key_list, **common)))):
        (params,) = launched['mission_manager'][2]
        hold[name] = params['ready_hold_sec']
    assert hold == {'without': float(asked), 'with': 0.0}


@pytest.mark.parametrize('override, message', [
    ({'safety': 'false'}, 'safety:=true'),
    ({'auto_go': 'true'}, 'auto_go:=false'),
    ({'phone_estop_max_age_ms': '0'}, 'phone_estop_max_age_ms'),
    ({'phone_estop_keys': ''}, 'phone_estop_keys'),
    ({'phone_estop_keys': '/no/such/file'}, 'phone_estop_keys'),
])
def test_a_launch_that_cannot_stop_the_car_is_refused(
        monkeypatch, key_list, override, message):
    with pytest.raises(RuntimeError, match=message):
        _launch(monkeypatch, **_on(key_list, **override))


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_overrides_reach_the_node_with_their_types(monkeypatch, tmp_path, perception, key_list):
    log = tmp_path / 'log.jsonl'
    nodes = _launch(monkeypatch, **_on(
        key_list, perception=perception, phone_estop_max_age_ms='900', phone_estop_port='0',
        phone_estop_settle_ms='500', phone_estop_log=str(log)))
    (params,) = nodes['phone_estop'][2]
    args = ['--ros-args']
    for name, value in params.items():
        args.extend(['-p', f'{name}:={json.dumps(value)}'])
    rclpy.init(args=args)
    node = PhoneEstop()  # a real socket: port 0 picks a free one
    try:
        assert (node.checker.config.max_age_ms, node.checker.config.settle_ms) == (900, 500)
        assert node._socket.getsockname()[0] == '127.0.0.1'
        node._step()
    finally:
        node.destroy_node()
        rclpy.shutdown()
    assert json.loads(log.read_text(encoding='utf-8').splitlines()[0])['reason'] == 'BOOT'


# ----------------------------------------------------------------------
# The node
# ----------------------------------------------------------------------
class _Recorder:
    """Stands in for a publisher and keeps what was published."""

    def __init__(self):
        self.values = []

    def publish(self, msg):
        self.values.append(msg.data)

    def take(self):
        values, self.values = self.values, []
        return values


class _Socket:
    """Stands in for the UDP socket, with no delay."""

    def __init__(self):
        self.to_bevo, self.to_phone = [], []

    def sendto(self, data, address):
        assert address == PHONE
        self.to_phone.append(data)

    def recvfrom(self, _size):
        if not self.to_bevo:
            raise BlockingIOError
        return self.to_bevo.pop(0), PHONE

    def getsockname(self):
        return BEVO

    def close(self):
        pass


class _Car:
    """One phone, the node, and the topics around it. 20 ms in each step."""

    def __init__(self, key_list):
        self.ns = 0
        self.node = PhoneEstop(clock_ns=lambda: self.ns)
        self.socket = self.node._socket
        self.heartbeat, self.emergency, self.go = _Recorder(), _Recorder(), _Recorder()
        self.node._heartbeat_pub = self.heartbeat
        self.node._emergency_pub = self.emergency
        self.node._go_pub = self.go
        key = serialization.load_pem_private_key(
            (key_list.parent / 'ana.pem').read_bytes(), password=None)
        self.app = PhoneApp(signer(key), phone_id(public_bytes(key)), 1, 0)
        self.mission = 'OFF'
        self.link = True
        self.count = 0

    def run(self, ms):
        for _ in range(ms // 20):
            self.ns += 20 * MS
            if self.ns >= self.app.due_ns:
                data = self.app.next_packet(self.ns)
                if self.link:
                    self.socket.to_bevo.append(data)
            if self.mission:
                self.node._mission_cb(String(data=self.mission))
            self.count += 1
            self.node._heartbeat_cb(UInt32(data=self.count))
            self.node._step()
            for reply in self.socket.to_phone:
                if self.link:
                    self.app.on_status(reply, self.ns)
            self.socket.to_phone.clear()

    def take(self):
        return self.heartbeat.take(), self.emergency.take(), self.go.take()

    def ready(self):
        """Let the car be READY until the app offers Go."""
        self.mission = 'READY'
        self.run(4900)
        assert not self.app.press_go(self.ns)  # too early
        self.run(200)

    def arm(self):
        self.run(2200)
        assert self.app.slide_arm(self.ns)
        self.run(100)
        assert self.app.mode == Mode.HOLDING
        self.take()


@pytest.fixture
def car(monkeypatch, key_list):
    monkeypatch.setattr(phone_estop, 'open_socket', lambda port: _Socket())
    rclpy.init(args=['--ros-args', '-p', 'max_age_ms:=500', '-p', f'key_list:={key_list}'])
    car = _Car(key_list)
    yield car
    car.node.destroy_node()
    rclpy.shutdown()


def test_the_topics(car):
    names = {s.topic_name for s in car.node.subscriptions}
    assert {HEARTBEAT_RAW, '/lhr/mission/status', '/lhr/safety/status'} <= names
    assert HEARTBEAT not in names


def test_no_heartbeat_passes_before_an_arm(car):
    car.run(3000)
    heartbeats, emergencies, goes = car.take()
    assert heartbeats == goes == []
    assert emergencies and all(emergencies)


def test_arm_passes_every_heartbeat_and_go_is_sent_once(car):
    car.arm()
    first = car.count + 1
    car.run(1000)
    assert car.take() == (list(range(first, first + 50)), [], [])
    # Not ready yet: no Go now, and no Go later. The app does not offer it, so
    # this is an app that asks anyway.
    assert not car.app.press_go(car.ns)
    car.app._press(Mode.GOING, car.ns)
    car.run(200)
    # Ready, but not for 5 s (DD.3.2). It is the same with this app.
    car.mission = 'READY'
    car.run(200)
    car.app._press(Mode.GOING, car.ns)
    car.run(200)
    assert car.app.message == 'GO refused: NOT_READY'
    car.run(4400)
    assert not car.app.press_go(car.ns)
    car.run(300)
    assert car.take()[2] == []
    assert car.app.press_go(car.ns)
    car.run(1000)
    assert car.take()[1:] == ([], [True])


def test_silence_starts_the_time_in_ready_again(car):
    # mission_manager is silent for longer than 1 s, so its last READY is too old.
    car.arm()
    car.ready()
    car.mission = None
    car.run(1200)
    car.ready()
    assert car.app.press_go(car.ns)
    car.run(20)
    assert car.take()[2] == [True]


def test_a_stop_acts_in_the_same_callback(car):
    car.arm()
    car.app.press_stop(car.ns)
    car.socket.to_bevo.append(car.app.next_packet(car.ns))
    car.node._heartbeat_cb(UInt32(data=1))
    assert car.take() == ([], [True], [])
    car.run(1000)
    heartbeats, emergencies, _ = car.take()
    assert heartbeats == [] and len(emergencies) >= 50


def test_a_lost_link_stops_the_car_and_latches(car):
    car.arm()
    car.link = False
    # The limit is 500 ms from the issue of the challenge. The last proof is
    # up to two send periods old here, and those are 60 ms on this 20 ms grid.
    car.run(360)
    assert car.take()[1] == []
    car.run(160)
    assert car.take()[1]
    car.link = True
    car.run(3000)
    assert car.take()[0] == []
    assert car.node.checker.poll(car.ns).state == State.STOPPED


def test_a_drive_without_a_go_stops_the_car(car):
    # For example a person who sends /lhr/mission/go from a terminal.
    car.arm()
    car.mission = 'DRIVING'
    car.run(20)
    heartbeats, emergencies, goes = car.take()
    assert (heartbeats, goes) == ([], [])
    assert emergencies and all(emergencies)
    assert car.node.checker.poll(car.ns).reason == Reason.NO_GO


def test_a_second_drive_with_the_old_go_stops_the_car(car):
    car.arm()
    car.ready()
    assert car.app.press_go(car.ns)
    car.run(100)
    car.mission = 'DRIVING'
    car.run(200)
    # safety_node trips, and then a person sends the reset but no Stop.
    for mission in ('EMERGENCY', 'OFF', None, 'READY'):
        car.mission = mission
        car.run(1200)
    assert car.node.checker.poll(car.ns).state == State.GO
    assert not car.app.press_go(car.ns)  # the app has no Go to give in GO
    assert car.take()[1:] == ([], [True])
    car.mission = 'DRIVING'
    car.run(200)
    heartbeats, emergencies, goes = car.take()
    assert (heartbeats, goes) == ([], [])
    assert emergencies and all(emergencies)
    assert car.node.checker.poll(car.ns).reason == Reason.NO_GO


@pytest.mark.parametrize('mission', ['READY', None])  # None: mission_manager died
def test_a_go_that_starts_no_drive_stops_the_car(car, mission):
    car.arm()
    car.ready()
    assert car.app.press_go(car.ns)
    car.run(20)
    assert car.take()[2] == [True]
    car.mission = mission
    car.run(4900)
    heartbeats, emergencies, _ = car.take()
    assert heartbeats and emergencies == []
    car.run(200)
    car.take()
    car.run(1000)
    heartbeats, emergencies, goes = car.take()
    assert (heartbeats, goes) == ([], [])
    assert emergencies and all(emergencies)
    assert car.node.checker.poll(car.ns).reason == Reason.GO_UNUSED


@pytest.mark.parametrize('mission', ['DRIVING', None])  # None: mission_manager died
def test_a_missed_stop_blocks_the_next_arm(car, mission):
    car.arm()
    car.ready()
    assert car.app.press_go(car.ns)
    car.run(100)
    car.mission = 'DRIVING'
    car.run(200)
    car.app.press_stop(car.ns)
    car.run(200)
    car.mission = mission
    car.take()
    car.run(3000)
    assert not car.app.slide_arm(car.ns)
    car.app._press(Mode.ARMING, car.ns)  # an app that asks anyway
    car.run(100)
    assert car.app.message == 'ARM refused: DRIVING'
    assert car.take()[0] == []  # no heartbeat, so the car stays braked
    car.mission = 'EMERGENCY'
    car.run(100)
    assert car.app.slide_arm(car.ns)


def test_the_phone_sees_the_car(car):
    status = DiagnosticStatus(values=[KeyValue(key='code', value='7')])
    car.mission = 'DRIVING'
    car.node._fault_cb(status)
    car.run(100)
    seen = car.app.status.car
    assert (seen.mission, seen.fault, seen.relay) == (Mission.DRIVING, 7, Relay.UNKNOWN)
    assert seen.orin_age_ms <= 20
    # Silence is "unknown", so a dead mission manager cannot allow a Go.
    car.mission = None
    car.run(1200)
    seen = car.app.status.car
    assert (seen.mission, seen.fault) == (Mission.UNKNOWN, U8_UNKNOWN)


def test_a_new_word_for_the_mission_is_unknown(car):
    car.mission = 'PARKED'
    car.run(100)
    assert car.app.status.car.mission == Mission.UNKNOWN


@pytest.mark.parametrize('args, message', [
    (['-p', 'max_age_ms:=0'], 'max_age_ms'), ([], 'max_age_ms')])
def test_the_node_needs_an_age_limit(key_list, args, message):
    rclpy.init(args=['--ros-args', '-p', f'key_list:={key_list}', *args])
    try:
        with pytest.raises(ValueError, match=message):
            PhoneEstop()
    finally:
        rclpy.shutdown()


def test_an_empty_key_list_is_refused(tmp_path):
    empty = tmp_path / 'phones.txt'
    empty.write_text('# nobody\n', encoding='ascii')
    rclpy.init(args=['--ros-args', '-p', 'max_age_ms:=500', '-p', f'key_list:={empty}'])
    try:
        with pytest.raises(ValueError, match='no phone'):
            PhoneEstop()
    finally:
        rclpy.shutdown()
