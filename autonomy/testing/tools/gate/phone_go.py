#!/usr/bin/env python3
"""
Start a run with the go of the phone e-stop, as a person on the track does.

run_gate.sh and run_faults.sh start this next to a launch with phone_estop:=true
auto_go:=false. It plays the phone with the sender of lhr_phone_estop. It arms the
car, waits until the car was READY for 5 s and presses Go. Then it holds the car
until the runner stops it, because a car without its phone stops.

In a fault run, fault_injector says when the phone does its fault: phone_stop
presses STOP, and phone_lost ends this program, as an app that crashes.

    phone_go.py KEY_FOLDER NAME PORT

The 5 s are sim time, as in the start check of score_gate.py. The phone and the
checker count their 5 s in real time. That is less sim time in a slow simulation.
"""

from pathlib import Path
import sys
import threading

from lhr_phone_estop.sender import run
import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, qos_profile_sensor_data, QoSProfile
from rclpy.signals import SignalHandlerOptions
from rosgraph_msgs.msg import Clock
from std_msgs.msg import String

READY_S = 5.0  # in READY before the go (DD.3.2.2)
STOP, LOST = 'phone_stop', 'phone_lost'  # faults of fault_injector


class ReadyTime:
    """How long the car is READY without a break, in sim time."""

    def __init__(self):
        self._now = None
        self._since = None

    def on_clock(self, now):
        self._now = now

    def on_status(self, state):
        if state != 'READY':
            self._since = None
        elif self._since is None:
            self._since = self._now

    def seconds(self):
        return 0.0 if self._since is None else self._now - self._since


class Fault:
    """The fault that fault_injector started, or an empty string."""

    def __init__(self):
        self.kind = ''

    def on_event(self, text):
        edge, kind, _ = text.split()
        if edge == 'start':
            self.kind = kind


def steps(ready_s, fault):
    """Give the steps of the phone, and None while it waits or holds the car."""
    yield 'until', 'can-arm'
    yield 'arm', None
    while ready_s() < READY_S:
        yield None
    yield 'until', 'can-go'
    yield 'go', None
    while fault() not in (STOP, LOST):
        yield None
    if fault() == LOST:
        return  # with no packet that says so
    yield 'stop', None
    while True:
        yield None


def spin(node):
    try:
        rclpy.spin(node)
    except ExternalShutdownException:
        pass


def main():
    folder, name, port = sys.argv[1:]
    # The runner stops this with TERM. The handler of rclpy would only stop the node.
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node, ready, fault = Node('phone_go'), ReadyTime(), Fault()
    node.create_subscription(
        Clock, '/clock',
        lambda msg: ready.on_clock(msg.clock.sec + msg.clock.nanosec * 1e-9),
        qos_profile_sensor_data)
    node.create_subscription(
        String, '/lhr/mission/status', lambda msg: ready.on_status(msg.data), 10)
    node.create_subscription(
        String, '/lhr/sim/fault', lambda msg: fault.on_event(msg.data),
        QoSProfile(depth=10, durability=DurabilityPolicy.TRANSIENT_LOCAL))
    spinner = threading.Thread(target=spin, args=(node,), daemon=True)
    spinner.start()
    code = run(Path(folder), name, int(port), steps(ready.seconds, lambda: fault.kind))
    # A thread that still spins at the end of the program aborts it.
    rclpy.shutdown()
    spinner.join()
    return code


if __name__ == '__main__':
    sys.exit(main())
