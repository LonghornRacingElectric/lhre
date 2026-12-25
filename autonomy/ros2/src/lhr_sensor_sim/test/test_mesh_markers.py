"""Keep the cone meshes intact, and keep them from slowing the detections."""

from geometry_msgs.msg import Point
from lhr_sensor_sim.sensor_sim_node import SensorSim
import pytest
import rclpy
from std_msgs.msg import ColorRGBA
from visualization_msgs.msg import Marker, MarkerArray


class Capture:
    """Capture published markers."""

    def __init__(self, viewers=0):
        self.messages, self.viewers = [], viewers

    def publish(self, message):
        """Remember the most recent message, and all of them in order."""
        self.message = message
        self.messages.append(message)

    def get_subscription_count(self):
        """Return the number of subscribers that the test asks for."""
        return self.viewers


def mesh(number, x):
    """Return a cone with a mesh of three points."""
    marker = Marker()
    marker.ns, marker.id = 'left_cones', number
    marker.type = Marker.TRIANGLE_LIST
    marker.pose.position.x = x
    marker.points = [Point(x=0., y=0., z=.325)] * 3
    marker.colors = [ColorRGBA(r=0., g=.2, b=1., a=1.)] * 3
    marker.color = ColorRGBA(r=1., g=1., b=1., a=1.)
    return marker


@pytest.fixture
def node():
    """Return a node at the origin with a cone at 5 m and one out of range at 25 m."""
    rclpy.init()
    node = SensorSim()
    node._det_pub, node._viz_pub = Capture(), Capture()
    node._have_odom = True
    node._cones_cb(MarkerArray(markers=[mesh(1, 5.), mesh(2, 25.)]))
    yield node
    node.destroy_node()
    rclpy.shutdown()


def ids(message):
    """Return the cone numbers of a message."""
    return [marker.id for marker in message.markers]


def test_detections_go_out_only_when_a_new_cone_is_seen(node):
    """170 meshes at 10 Hz took 4 s for each message, and the car ran out of path."""
    for _ in range(3):
        node._detect()
    assert [ids(m) for m in node._det_pub.messages] == [[1]]
    node._veh_x = 10.
    for _ in range(3):
        node._detect()
    assert [ids(m) for m in node._det_pub.messages] == [[1], [1, 2]]


def test_an_empty_view_is_reported_once(node):
    """A subscriber can tell a sensor that sees no cone from one that is not up yet."""
    node._veh_x = -100.
    for _ in range(3):
        node._detect()
    assert [ids(m) for m in node._det_pub.messages] == [[]]


def test_no_copy_of_the_mesh_points(node):
    """A full copy of the 516 points of each cone took 2 s for a track."""
    node._viz_pub.viewers = 1
    node._detect()
    truth = node._all_cones
    assert node._accumulated[('left_cones', 1)].points is truth[0].points
    shown = node._viz_pub.message.markers
    assert [a.points is b.points for a, b in zip(shown, truth)] == [True, True]


def test_the_picture_of_all_cones_goes_out_only_to_a_viewer_that_needs_it(node):
    node._detect()
    assert node._viz_pub.messages == []
    node._viz_pub.viewers = 1
    for _ in range(3):
        node._detect()
    assert len(node._viz_pub.messages) == 1
    # The topic is not latched, so a second viewer needs its own message.
    node._viz_pub.viewers = 2
    node._detect()
    assert len(node._viz_pub.messages) == 2
    node._veh_x = 10.
    node._detect()
    assert len(node._viz_pub.messages) == 3
    node._cones_cb(MarkerArray(markers=[mesh(1, 5.), mesh(3, 60.)]))
    node._detect()
    assert ids(node._viz_pub.message) == [1, 3]


def test_the_picture_dims_a_cone_until_it_is_seen(node):
    node._viz_pub.viewers = 1
    node._detect()
    seen, unseen = node._viz_pub.message.markers
    assert (seen.ns, seen.color.a, seen.colors[0].b) == ('left_cones_viz', 1., 1.)
    assert unseen.color.a == .25
    assert unseen.colors[0].b == pytest.approx(.6)
    node._veh_x = 10.
    node._detect()
    unseen = node._viz_pub.message.markers[1]
    assert (unseen.color.a, unseen.colors[0].b) == (1., 1.)
    truth = node._all_cones[1]
    assert (truth.ns, truth.color.a, truth.colors[0].b) == ('left_cones', 1., 1.)


def test_detection_preserves_triangles_and_does_not_move_ground_truth():
    rclpy.init()
    node = SensorSim()
    try:
        marker = Marker()
        marker.ns, marker.id = 'left_cones', 7
        marker.type = Marker.TRIANGLE_LIST
        marker.pose.position.x = 5.
        marker.points = [Point(x=0., y=0., z=.325)] * 3
        marker.colors = [ColorRGBA(r=0., g=.2, b=1., a=1.)] * 3
        node._all_cones, node._have_odom = [marker], True
        node._noise_std = .1
        node._detect()
        detected = node._accumulated[('left_cones', 7)]
        assert detected.points == marker.points and detected.colors == marker.colors
        assert marker.pose.position.x == 5.
        assert detected.pose.position.x != marker.pose.position.x
        node._viz_pub = Capture()
        node._publish_cones_viz()
        assert node._viz_pub.message.markers[0].points == marker.points
    finally:
        node.destroy_node()
        rclpy.shutdown()


def test_a_new_track_gets_its_own_dim_colors(node):
    node._viz_pub.viewers = 1
    node._detect()
    changed = mesh(2, 25.)
    changed.colors = [ColorRGBA(r=1., g=1., b=0., a=1.)] * 3
    node._cones_cb(MarkerArray(markers=[mesh(1, 5.), changed]))
    node._detect()
    shown = node._viz_pub.message.markers[1].colors[0]
    assert (shown.r, shown.b) == pytest.approx((.6, .2))
