#!/usr/bin/env python3
"""
Draw Orion's moving parts in Foxglove, and keep them drawable from a bag.

Publishes the CAD parts once, latched, as a ``foxglove_msgs/SceneUpdate``
with every mesh embedded in the message, and moves each part's TF frame
from the plant's ``/lhr/vehicle/joint_states``. A recording of the two
topics and ``/tf`` replays as a moving car with no stack, no checkout and no
asset server, which a ``package://`` mesh cannot do.

``show_driver`` (default false) adds the seated driver: whether the car runs
with someone in the seat is open (#449). It is read once, at startup, since
the scene is sent once.

Run it without ``use_sim_time``. It reads no clock: the TF carries each joint
state's own stamp and the scene's stamp is zero. On sim time rclpy processes
every ``/clock`` tick, and a slowed FMU run publishes about 600 a second,
which cost the node half a core.
"""

from array import array

from builtin_interfaces.msg import Duration, Time
from foxglove_msgs.msg import Color, ModelPrimitive, SceneEntity, SceneUpdate
from geometry_msgs.msg import TransformStamped
from lhr_vehicle.articulation import frame_poses, joint_values, load_parts, TRAVEL
import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import JointState
from tf2_ros import TransformBroadcaster

SCENE_TOPIC = '/lhr/vehicle/scene'
JOINTS_TOPIC = '/lhr/vehicle/joint_states'
MEDIA_TYPE = 'model/gltf-binary'
# Colour Foxglove shows if it ignores the GLB's own materials. It doesn't,
# with override_color off, so this only names the body's orange.
FALLBACK_RGBA = (0.75, 0.34, 0.0, 1.0)


def scene_update(parts, include_optional: bool = False) -> SceneUpdate:
    """Build one frame-locked entity per part, each carrying its own GLB."""
    update = SceneUpdate()
    for part in parts.parts:
        if part.optional and not include_optional:
            continue
        model = ModelPrimitive()
        model.pose.position.x, model.pose.position.y, model.pose.position.z = part.mesh_offset
        model.pose.orientation.w = 1.0
        # A zero scale, the message default, draws nothing at all.
        model.scale.x = model.scale.y = model.scale.z = 1.0
        model.color = Color(r=FALLBACK_RGBA[0], g=FALLBACK_RGBA[1], b=FALLBACK_RGBA[2],
                            a=FALLBACK_RGBA[3])
        model.override_color = False
        model.media_type = MEDIA_TYPE
        # array('B') takes the setter's fast path; a bytes object is checked
        # element by element, 1.5 million of them for the body.
        model.data = array('B', part.file.read_bytes())
        entity = SceneEntity()
        # Left at zero: the entity follows its frame (frame_locked), and a
        # sim-time stamp taken now would predate the first /clock tick.
        entity.timestamp = Time()
        entity.lifetime = Duration()
        entity.frame_id = part.frame
        entity.id = 'orion/' + part.name
        entity.frame_locked = True
        entity.models.append(model)
        update.entities.append(entity)
    return update


class VehicleSceneNode(Node):
    """Latched part meshes, and a TF frame per part from the plant's joints."""

    def __init__(self):
        super().__init__('vehicle_scene')
        self._show_driver = self.declare_parameter('show_driver', False).value
        self._parts = load_parts()
        self._travel_warned = False
        # Latched and sent once, like vehicle_viz's markers: the meshes never
        # change, and a late viewer or a recorder still gets them.
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._scene_pub = self.create_publisher(SceneUpdate, SCENE_TOPIC, qos)
        update = scene_update(self._parts, include_optional=self._show_driver)
        self._scene_pub.publish(update)
        # Its own broadcaster on /tf. The FMU plant's /tf becomes /tf_truth in
        # EKF mode, which recordings drop, so the parts can't ride on it.
        self._tf = TransformBroadcaster(self)
        self.create_subscription(JointState, JOINTS_TOPIC, self._joints_cb, 10)
        size = sum(len(e.models[0].data) for e in update.entities)
        self.get_logger().info(
            f'{len(update.entities)} parts{" with the driver" if self._show_driver else ""}, '
            f'{size / 1e6:.2f} MB of meshes on {SCENE_TOPIC}; moving them from {JOINTS_TOPIC}')

    def _joints_cb(self, message: JointState):
        try:
            joints = joint_values(message.name, message.position)
        except ValueError as error:
            self.get_logger().warning(f'Dropped a joint state: {error}',
                                      throttle_duration_sec=5.0)
            return
        # A plant that cannot measure its springs leaves travel out; the
        # suspension then follows the body as if the tyres were rigid.
        travel_known = all(name in message.name for name in TRAVEL)
        if not travel_known and not self._travel_warned:
            self._travel_warned = True
            self.get_logger().warning(
                'No spring travel on the joint states; the suspension follows the body '
                'with the wheels held at their design height')
        out = []
        for parent, child, pose in frame_poses(self._parts, joints, travel_known,
                                               include_optional=self._show_driver):
            t = TransformStamped()
            # The plant's step time, so the parts line up with its odometry.
            t.header.stamp = message.header.stamp
            t.header.frame_id = parent
            t.child_frame_id = child
            (t.transform.translation.x, t.transform.translation.y,
             t.transform.translation.z) = pose.translation
            (t.transform.rotation.x, t.transform.rotation.y, t.transform.rotation.z,
             t.transform.rotation.w) = pose.rotation
            out.append(t)
        self._tf.sendTransform(out)


def main():
    """Entry point."""
    rclpy.init()
    node = VehicleSceneNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    node.destroy_node()
    rclpy.try_shutdown()


if __name__ == '__main__':
    main()
