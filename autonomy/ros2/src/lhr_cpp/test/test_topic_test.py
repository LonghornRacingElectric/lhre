"""Check that a topic test fails for the mistakes that it is there to find."""

from lhr_cpp.topic_test import Graph, running
import pytest
import rclpy
from rclpy._rclpy_pybind11 import RCLError
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from std_msgs.msg import Int32, String


class Doubler(Node):
    """Answer each number on /out with a multiple of it."""

    def __init__(self):
        super().__init__('doubler')
        factor = self.declare_parameter('factor', 2).value
        publisher = self.create_publisher(Int32, '/out', 10)
        self.create_subscription(
            Int32, '/in', lambda m: publisher.publish(Int32(data=m.data * factor)), 10)


@pytest.fixture(autouse=True)
def short_wait(monkeypatch):
    """Give up after 1 s, because most of these tests wait for something that never comes."""
    wait = Graph.wait_for
    monkeypatch.setattr(Graph, 'wait_for', lambda self, condition, problem='nothing', seconds=1.:
                        wait(self, condition, problem, seconds))


@pytest.mark.parametrize('parameters, answer', [(None, 10), ({'factor': 3}, 15)])
def test_a_message_goes_through_the_node(parameters, answer):
    with running(Doubler, parameters) as graph:
        out = graph.listen(Int32, '/out')
        graph.publish(Int32, '/in', Int32(data=5))
        graph.wait_for(lambda: out)
    assert [m.data for m in out] == [answer]


def test_a_wrong_topic_fails_and_the_message_names_it():
    with running(Doubler) as graph:
        with pytest.raises(AssertionError, match='publisher of Int32 on /output, after 1 s'):
            graph.listen(Int32, '/output')
        with pytest.raises(AssertionError, match='does not listen to Int32 on /input'):
            graph.publish(Int32, '/input', Int32())


def test_a_wrong_message_type_fails():
    # Some versions of ROS refuse a second type on a topic of the same process.
    with running(Doubler) as graph, pytest.raises((AssertionError, RCLError)):
        graph.listen(String, '/out')


def test_a_qos_that_cannot_match_fails():
    latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
    with running(Doubler) as graph, pytest.raises(AssertionError, match='Int32 on /out'):
        graph.listen(Int32, '/out', latched)


def test_a_node_that_does_not_answer_fails():
    with running(Doubler) as graph, pytest.raises(AssertionError):
        out = graph.listen(Int32, '/out')
        graph.wait_for(lambda: out)


def test_ros_is_down_after_a_test_that_fails():
    with pytest.raises(ValueError), running(Doubler):
        raise ValueError
    assert not rclpy.ok()
