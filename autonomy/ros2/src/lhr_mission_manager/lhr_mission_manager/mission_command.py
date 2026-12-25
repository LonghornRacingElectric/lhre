"""
Send go, emergency, reset or a selection until the mission manager acts on it.

``ros2 topic pub --once`` sends one message when it finds one subscriber. That
can be a recorder or the Foxglove bridge. The mission manager then misses the
message, and nothing says so. This tool reads the state back, so it succeeds
only when the command had its effect.

It is for the simulation and for the bench. At the event, no computer that is not
part of the car may select the mission (FSAE Driverless Supplement 2027, DO.1.2).
"""

import argparse
import sys
import time

from diagnostic_msgs.msg import DiagnosticStatus
from lhr_mission_manager_core import MISSIONS
from rcl_interfaces.msg import Log
import rclpy
from rclpy.executors import ExternalShutdownException
from std_msgs.msg import Bool, String

# The mission manager can need one more discovery message to find this tool.
# Fast DDS sends that message every 3 s, so this waits for three of them.
TIMEOUT_S = 10.0
# An emergency repeats fast, because each repeat is harmless. A go or a reset
# waits for the answer first (the manager publishes its state every 0.1 s). So
# it does not arrive again after its effect, when it could start the car again
# or clear a new fault.
PERIOD_S = {'emergency': 0.05, 'go': 0.4, 'reset': 0.4, 'select': 0.4}
# How long after the first state a reset waits for the status of safety_node. It
# is optional, and it too can need one more discovery message.
SAFETY_WAIT_S = 4.0
# The manager logs this when it drops a go in the READY hold (mission_core.cpp).
# A tool that sent on would start the car seconds after the command.
EARLY_GO = 'Ignored a go: the READY hold is not over'


def decide(command, state, latched=False, selected=False):
    """
    Return what to do in this mission state: 'send', 'done' or 'refused'.

    ``latched`` says that safety_node still holds a fault. Both nodes need the
    reset, and the car cannot leave OFF while one of them missed it.
    ``selected`` says that the selection had its effect.
    """
    if command == 'emergency':
        return 'done' if state == 'EMERGENCY' else 'send'
    if command == 'reset':
        return 'send' if state in ('EMERGENCY', 'FINISHED') or latched else 'done'
    if command == 'select':
        return 'done' if selected else 'send' if state == 'OFF' else 'refused'
    return {'READY': 'send', 'DRIVING': 'done'}.get(state, 'refused')


def run(command, timeout_s=TIMEOUT_S, mission=''):
    """Send ``command`` until it has its effect; return the exit code and a text."""
    rclpy.init()
    node = rclpy.create_node('mission_command')
    seen = {'state': None, 'safety': None, 'early': False, 'selected': None}
    # The manager acts only on a change of the selection. So this turns the selector to no mission
    # first, and it waits for that. Then a mission that is already selected starts a new run too.
    cleared = False
    node.create_subscription(
        String, '/lhr/mission/status', lambda msg: seen.update(state=msg.data), 10)
    if command == 'reset':
        node.create_subscription(
            DiagnosticStatus, '/lhr/safety/status', lambda msg: seen.update(safety=msg), 10)
    if command == 'go':
        # This gets only new messages, so not the log of an earlier go.
        node.create_subscription(
            Log, '/rosout',
            lambda msg: seen.update(early=seen['early'] or msg.msg == EARLY_GO), 100)
    if command == 'select':
        node.create_subscription(
            String, '/lhr/mission/selected', lambda msg: seen.update(selected=msg.data), 10)
    publisher = node.create_publisher(
        String if command == 'select' else Bool, f'/lhr/mission/{command}', 10)

    start = time.monotonic()
    next_send = start
    first_state = None
    try:
        while (now := time.monotonic()) < start + timeout_s:
            rclpy.spin_once(node, timeout_sec=0.02)
            state, safety = seen['state'], seen['safety']
            # The emergency does not wait for a state. It must also work when
            # the state cannot come back.
            if state is None and command != 'emergency':
                continue
            first_state = first_state or now
            if command == 'reset' and safety is None and now < first_state + SAFETY_WAIT_S:
                continue
            latched = safety is not None and any(
                value.key == 'latched' and value.value == 'True' for value in safety.values)
            if command == 'select':
                if seen['selected'] is None:
                    continue
                cleared = cleared or seen['selected'] == ''
            action = decide(command, state, latched, cleared and seen['selected'] == mission)
            if action == 'done':
                if command == 'select':
                    return 0, f'select: {mission} is selected, the mission is in {state}'
                if command == 'reset':
                    state += f', safety_node: {safety.message if safety else "no status"}'
                return 0, f'{command}: the mission is in {state}'
            if action == 'refused':
                needed = 'OFF' if command == 'select' else 'READY'
                return 1, (
                    f'{command}: no effect, because the mission is in {state} and not {needed}')
            if seen['early']:
                return 1, (
                    'go: no effect, because the READY hold is not over. Send a new go when the '
                    'car has been READY for 5 s')
            if now >= next_send:
                if command != 'select':
                    publisher.publish(Bool(data=True))
                else:
                    publisher.publish(String(data=''))
                    if cleared:
                        publisher.publish(String(data=mission))
                next_send = now + PERIOD_S[command]
        if seen['state'] is None:
            return 1, (
                f'{command}: no state from mission_manager in {timeout_s:.0f} s. Is it running, '
                'and is this shell in its ROS domain?')
        return 1, f'{command}: no effect in {timeout_s:.0f} s, the mission is in {seen["state"]}'
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


def main(argv=None):
    """Send one command from the command line."""
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument('command', choices=sorted(PERIOD_S))
    parser.add_argument('mission', nargs='?', choices=MISSIONS, help='only for select')
    parser.add_argument('--timeout', type=float, default=TIMEOUT_S, metavar='SECONDS',
                        help='when to give up (default: %(default)s)')
    args = parser.parse_args(argv)
    if (args.command == 'select') != (args.mission is not None):
        parser.error('give a mission with select, and only with select')
    try:
        code, text = run(args.command, args.timeout, args.mission)
    except (KeyboardInterrupt, ExternalShutdownException):
        return 130
    print(text, file=sys.stderr if code else sys.stdout)
    return code
