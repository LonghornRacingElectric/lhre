"""
Test a Python node through its topics, as the rest of the stack uses it.

A test that calls a callback and replaces a publisher with a fake passes with a
wrong topic name, a wrong message type or a QoS that no subscriber can match.
``running`` puts the node beside a peer that only knows the topics::

    with running(SimKinematic, {'publish_clock': True}) as graph:
        odom = graph.listen(Odometry, '/lhr/vehicle/odom')
        graph.publish(AckermannDriveStamped, '/lhr/vehicle/cmd', command)
        graph.wait_for(lambda: odom)

Discovery stays inside the process, so packages can test at the same time on
the same topic names. The same for a C++ node is in
lhr_cpp_example/test/test_range_count_shell.cpp.
"""

import contextlib
import json
import os
import time
from unittest import mock

import rclpy
from rclpy.executors import SingleThreadedExecutor


class Graph:
    """The node under test, and a peer that publishes and listens."""

    def __init__(self, node, peer, executor):
        self.node = node
        self._peer = peer
        self._executor = executor
        self._publishers = {}

    def listen(self, message_type, topic, qos=10):
        """Return a list that gets each message of a topic, once the node publishes it."""
        messages = []
        subscription = self._peer.create_subscription(message_type, topic, messages.append, qos)
        self.wait_for(lambda: subscription.get_publisher_count() > 0,
                      f'no compatible publisher of {message_type.__name__} on {topic}')
        return messages

    def publish(self, message_type, topic, message, qos=10):
        """Send one message to the node, once the node listens."""
        if topic not in self._publishers:
            self._publishers[topic] = self._peer.create_publisher(message_type, topic, qos)
        publisher = self._publishers[topic]
        self.wait_for(lambda: publisher.get_subscription_count() > 0,
                      f'the node does not listen to {message_type.__name__} on {topic}')
        publisher.publish(message)

    def wait_for(self, condition, problem='the node did not do it', seconds=20.):
        """Run the callbacks until the condition is true, and fail when it never is."""
        deadline = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < deadline, f'{problem}, after {seconds:g} s'
            self._executor.spin_once(timeout_sec=.02)

    def run(self, seconds):
        """Run the callbacks for a time, to show that something does not happen."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self._executor.spin_once(timeout_sec=.02)


@contextlib.contextmanager
def running(make_node, parameters=None):
    """Run a node with these parameters, where no other process hears it."""
    with mock.patch.dict(os.environ, {'ROS_AUTOMATIC_DISCOVERY_RANGE': 'OFF'}):
        arguments = ['--ros-args']
        for name, value in (parameters or {}).items():
            arguments += ['-p', f'{name}:={json.dumps(value)}']  # JSON is YAML, as ROS reads it.
        rclpy.init(args=arguments)
        executor = SingleThreadedExecutor()
        nodes = []
        try:
            nodes.append(make_node())
            nodes.append(rclpy.create_node('peer', use_global_arguments=False))
            for node in nodes:
                executor.add_node(node)
            yield Graph(*nodes, executor)
        finally:
            executor.shutdown()
            for node in nodes:
                node.destroy_node()
            rclpy.try_shutdown()
