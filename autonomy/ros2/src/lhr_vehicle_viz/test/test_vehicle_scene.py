"""vehicle_scene: the latched meshes and the per-part TF it sends from joint states."""

import time
from types import SimpleNamespace

from foxglove_msgs.msg import SceneUpdate
from lhr_vehicle import record_qos_path
from lhr_vehicle.articulation import frame_poses, joint_values, load_parts
from lhr_vehicle_viz.vehicle_scene_node import (
    JOINTS_TOPIC, MEDIA_TYPE, SCENE_TOPIC, scene_update, VehicleSceneNode)
import pytest
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import JointState
import yaml


@pytest.fixture
def node():
    rclpy.init()
    try:
        scene = VehicleSceneNode()
        scene.sent = []
        scene._tf = SimpleNamespace(sendTransform=scene.sent.append)
        yield scene
        scene.destroy_node()
    finally:
        rclpy.shutdown()


def test_topics_are_the_documented_ones():
    assert SCENE_TOPIC == '/lhr/vehicle/scene'
    assert JOINTS_TOPIC == '/lhr/vehicle/joint_states'


# Body, four uprights and wheels, and seven links per corner (the damper in
# two); the driver is the 38th part and is off by default.
DRAWN = 37


def test_scene_carries_every_part_in_its_own_frame_with_its_mesh_inside():
    """A bag replays without an asset server only if the bytes are in the message."""
    parts = load_parts()
    update = scene_update(parts)
    drawn = [p for p in parts.parts if not p.optional]
    assert len(update.entities) == len(drawn) == DRAWN
    assert 'orion/driver' not in {e.id for e in update.entities}
    with_driver = scene_update(parts, include_optional=True).entities
    assert [e.id for e in with_driver][-1] == 'orion/driver'
    for entity, part in zip(update.entities, drawn):
        assert entity.frame_id == part.frame
        assert entity.id == 'orion/' + part.name
        assert entity.frame_locked
        assert (entity.lifetime.sec, entity.lifetime.nanosec) == (0, 0)
        (model,) = entity.models
        assert model.url == ''
        assert model.media_type == MEDIA_TYPE
        assert bytes(model.data) == part.file.read_bytes()
        assert (model.scale.x, model.scale.y, model.scale.z) == (1.0, 1.0, 1.0)
        assert not model.override_color
        p = model.pose.position
        assert (p.x, p.y, p.z) == part.mesh_offset
        assert model.pose.orientation.w == 1.0


def _joint_state(stamp_sec, **joints):
    message = JointState(name=list(joints), position=list(joints.values()))
    message.header.stamp.sec = stamp_sec
    return message


def test_joint_state_moves_every_part_frame_at_the_plant_stamp(node):
    joints = {'body_roll': 0.03, 'body_pitch': 0.02, 'body_heave': -0.01,
              'steer_fl': 0.3, 'steer_fr': 0.28, 'spin_fl': 5.0, 'spin_rr': 6.0}
    node._joints_cb(_joint_state(42, **joints))
    (sent,) = node.sent
    # No travel in this joint state, so the suspension follows the body.
    expected = frame_poses(node._parts, joint_values(joints, joints.values()),
                           travel_known=False)
    assert len(sent) == len(expected) == DRAWN
    for t, (parent, child, pose) in zip(sent, expected):
        assert t.header.stamp.sec == 42
        assert (t.header.frame_id, t.child_frame_id) == (parent, child)
        tr, q = t.transform.translation, t.transform.rotation
        assert (tr.x, tr.y, tr.z) == pytest.approx(pose.translation, abs=1e-12)
        assert (q.x, q.y, q.z, q.w) == pytest.approx(pose.rotation, abs=1e-12)


def test_a_nonfinite_joint_drops_the_sample(node):
    node._joints_cb(_joint_state(1, spin_fl=float('nan')))
    assert node.sent == []


def test_an_older_plant_with_fewer_joints_still_moves_what_it_has(node):
    node._joints_cb(_joint_state(1, steer_fl=0.2))
    (sent,) = node.sent
    assert len(sent) == DRAWN


def test_measured_travel_drives_the_suspension(node):
    """With every corner's travel present, the springs move the links, not the body."""
    joints = {'body_roll': 0.02, 'travel_fl': 0.01, 'travel_fr': -0.01,
              'travel_rl': 0.008, 'travel_rr': -0.008}
    node._joints_cb(_joint_state(3, **joints))
    (sent,) = node.sent
    expected = frame_poses(node._parts, joint_values(joints, joints.values()))
    assert [t.child_frame_id for t in sent] == [child for _, child, _ in expected]
    for t, (_, _, pose) in zip(sent, expected):
        tr = t.transform.translation
        assert (tr.x, tr.y, tr.z) == pytest.approx(pose.translation, abs=1e-12)
    derived = frame_poses(node._parts, joint_values(joints, joints.values()),
                          travel_known=False)
    assert [p.translation for _, _, p in derived] != [p.translation for _, _, p in expected]


def test_show_driver_adds_the_driver_to_the_scene_and_the_frames():
    """Off by default, since seat occupancy for autonomous runs is open (#449)."""
    rclpy.init(args=['--ros-args', '-p', 'show_driver:=true'])
    try:
        scene = VehicleSceneNode()
        scene.sent = []
        scene._tf = SimpleNamespace(sendTransform=scene.sent.append)
        assert scene.get_parameter('show_driver').value is True
        scene._joints_cb(_joint_state(1, body_roll=0.01))
        (sent,) = scene.sent
        assert len(sent) == DRAWN + 1
        assert ('orion_body', 'orion_driver') in {(t.header.frame_id, t.child_frame_id)
                                                  for t in sent}
        scene.destroy_node()
    finally:
        rclpy.shutdown()


def test_the_driver_is_off_by_default(node):
    assert node.get_parameter('show_driver').value is False
    node._joints_cb(_joint_state(1))
    (sent,) = node.sent
    assert 'orion_driver' not in {t.child_frame_id for t in sent}


def test_a_late_subscriber_still_gets_the_latched_scene(node):
    """Recorders and viewers join after startup; the meshes are sent once."""
    received = []
    listener = rclpy.create_node('scene_listener')
    try:
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)
        listener.create_subscription(SceneUpdate, SCENE_TOPIC, received.append, qos)
        executor = SingleThreadedExecutor()
        executor.add_node(node)
        executor.add_node(listener)
        deadline = time.monotonic() + 20.0
        while not received and time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.1)
        executor.shutdown()
    finally:
        listener.destroy_node()
    assert received, 'no latched SceneUpdate'
    assert len(received[0].entities) == DRAWN


def _record_qos():
    """Return the QoS the gate, fault and mvs_demo recorders ask for on the scene."""
    raw = yaml.safe_load(record_qos_path().read_text(encoding='utf-8'))
    wanted = raw[SCENE_TOPIC]
    return QoSProfile(history=HistoryPolicy[wanted['history'].upper()],
                      depth=wanted['depth'],
                      reliability=ReliabilityPolicy[wanted['reliability'].upper()],
                      durability=DurabilityPolicy[wanted['durability'].upper()])


def test_the_recorders_override_asks_for_what_the_scene_offers(node):
    """A recorder asking for volatile, or for more than is offered, gets no scene."""
    offered = [info.qos_profile for info in node.get_publishers_info_by_topic(SCENE_TOPIC)]
    assert len(offered) == 1
    wanted = _record_qos()
    assert offered[0].durability == wanted.durability == DurabilityPolicy.TRANSIENT_LOCAL
    assert offered[0].reliability == wanted.reliability == ReliabilityPolicy.RELIABLE
    assert wanted.history == HistoryPolicy.KEEP_LAST and wanted.depth == 1


def test_a_recorder_that_subscribes_first_still_gets_the_scene():
    """The runners start the recorder before the launch; the scene is sent once."""
    received = []
    rclpy.init()
    try:
        recorder = rclpy.create_node('scene_recorder')
        recorder.create_subscription(SceneUpdate, SCENE_TOPIC, received.append, _record_qos())
        scene = VehicleSceneNode()
        executor = SingleThreadedExecutor()
        executor.add_node(recorder)
        executor.add_node(scene)
        deadline = time.monotonic() + 20.0
        while not received and time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.1)
        # A little longer, to catch a second copy.
        for _ in range(5):
            executor.spin_once(timeout_sec=0.1)
        executor.shutdown()
        scene.destroy_node()
        recorder.destroy_node()
    finally:
        rclpy.shutdown()
    assert len(received) == 1
    assert len(received[0].entities) == DRAWN
