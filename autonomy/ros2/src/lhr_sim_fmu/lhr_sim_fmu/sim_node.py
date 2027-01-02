"""Publish the full BobLib FMU through the simulator clock, odometry and TF interface."""

import json
import math
import os
from pathlib import Path
import time

from geometry_msgs.msg import TransformStamped
from lhr_sim_fmu.body_pose import body_motion, BODY_OUTPUTS, body_pose
from lhr_sim_fmu.brakes import POWER_ON, ShutdownLoop
from lhr_sim_fmu.car import dependency_paths
from lhr_sim_fmu.joints import JointTracker
from lhr_sim_fmu.plant import default_artifact, FmuPlant, VISUAL
from lhr_sim_fmu.sensors import IMU_FRAME, imu_mount_m, SensorModel
from lhr_sim_fmu.stuck_tilt import HOLD_S, SPEED_MPS, StuckTilt, TILT_DEG
from lhr_sim_kinematic.sim_node import SimKinematic
from lhr_vehicle import load_vehicle, vehicle_sha256
from lhr_vehicle.articulation import JOINTS
from nav_msgs.msg import Odometry
import rclpy
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from rclpy.time import Time
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import Imu, JointState
from std_msgs.msg import Bool, String, UInt32
from tf2_ros import StaticTransformBroadcaster

JOINTS_TOPIC = '/lhr/vehicle/joint_states'
BODY_POSE_TOPIC = '/lhr/sim/body_pose'
BODY_FRAME = 'body'
STUCK_TILT_TOPIC = '/lhr/sim/stuck_tilt'


class SimFmu(SimKinematic):
    """Own a co-simulation instance and publish only accepted model states."""

    def __init__(self):
        super().__init__('sim_fmu')
        try:
            self._configure()
        except Exception:
            # A half-built node still holds its DDS entities, which keep the
            # middleware's threads alive after shutdown; a later fork (flake8's
            # worker pool in the same test run) then deadlocks.
            self.destroy_node()
            raise

    def _configure(self):
        self.declare_parameter('external_clock', False)
        self.declare_parameter('publish_sensors', False)
        self.declare_parameter('wheel_scale_error', 1.0)
        # inertial_sim's wheel noise, which the FMU gate had before #205.
        self.declare_parameter('wheel_speed_noise_std', 0.05)
        self.declare_parameter('imu_noise', False)
        # Off in the Sim v2 gate until the EKF estimates gyro bias (#87).
        self.declare_parameter('imu_startup_bias', True)
        self.declare_parameter('imu_seed', 1)
        self.declare_parameter('gyro_bias', 0.0)
        self.declare_parameter('fmu_path', '')
        self.declare_parameter('pedal_gain', .1)
        self.declare_parameter('input_ramp', False)
        self.declare_parameter('private_tire', False)
        self.declare_parameter('command_timeout_sec', .5)
        # mission_manager's arming gap: five missed 20 Hz beats.
        self.declare_parameter('ebs_heartbeat_timeout_s', .25)
        # For a mission_manager with require_shutdown_circuit, which must see
        # the brake work. Without one, nobody would close the loop.
        self.declare_parameter('shutdown_open_at_start', False)
        # Gazebo's sensor rig and the Mid-360 caster follow the body's roll,
        # pitch and heave (#460); false keeps them planar for comparisons.
        self.declare_parameter('body_motion', True)
        # A body tilt held at standstill (README, "Stuck tilt"): warned and
        # counted for the gate, never corrected.
        self.declare_parameter('stuck_tilt_deg', TILT_DEG)
        self.declare_parameter('stuck_tilt_speed_mps', SPEED_MPS)
        self.declare_parameter('stuck_tilt_hold_s', HOLD_S)
        self._stuck_tilt = StuckTilt(self.get_parameter('stuck_tilt_deg').value,
                                     self.get_parameter('stuck_tilt_speed_mps').value,
                                     self.get_parameter('stuck_tilt_hold_s').value)
        self._loop = ShutdownLoop(self.get_parameter('ebs_heartbeat_timeout_s').value,
                                  self.get_parameter('shutdown_open_at_start').value)
        self._ebs_reason = None
        self._clock_origin_ns = None
        self._last_clock_ns = None
        self._publish_sensors = self.get_parameter('publish_sensors').value
        imu_noise = self._publish_sensors and self.get_parameter('imu_noise').value
        startup_bias = self.get_parameter('imu_startup_bias').value
        imu_seed = self.get_parameter('imu_seed').value
        gyro_bias = self.get_parameter('gyro_bias').value
        wheel_noise = self.get_parameter('wheel_speed_noise_std').value
        vehicle = load_vehicle()
        # Validates the settings even when nothing is published.
        self._sensor_model = SensorModel(
            vehicle.imu, self._dt, seed=imu_seed, imu_noise=imu_noise,
            startup_bias=startup_bias, gyro_bias=gyro_bias,
            wheel_scale=self.get_parameter('wheel_scale_error').value,
            wheel_noise_std=wheel_noise)
        if self._publish_sensors:
            self._imu_pub = self.create_publisher(Imu, '/lhr/imu/data', 50)
            self._wheel_pub = self.create_publisher(JointState, '/lhr/sensor/wheel_speeds', 50)
            # The reading is taken at the chassis mount, so it names that
            # frame. The pose is the design mount; body roll and pitch stay
            # inside the model's own IMU.
            forward, up = imu_mount_m(vehicle)
            mount = TransformStamped()
            mount.header.stamp = self.get_clock().now().to_msg()
            mount.header.frame_id, mount.child_frame_id = self._child_frame_id, IMU_FRAME
            mount.transform.translation.x, mount.transform.translation.z = forward, up
            mount.transform.rotation.w = 1.
            self._imu_tf = StaticTransformBroadcaster(self)
            self._imu_tf.sendTransform(mount)
        if self.get_parameter('external_clock').value:
            if self._publish_clock:
                raise ValueError('external_clock and publish_clock are mutually exclusive')
            self._timer.cancel()
            clock_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
            self.create_subscription(Clock, '/clock', self._clock_cb, clock_qos)
            self._steering_pub = self.create_publisher(
                JointState, '/lhr/vehicle/steering_measured', 10)
        self._target_speed, self._target_steer = 0., 0.
        self._command_time = -math.inf
        # Its own topic, not TF: in EKF mode this node's /tf becomes /tf_truth,
        # which recordings drop. lhr_vehicle_viz's vehicle_scene turns it into TF.
        self._joint_pub = self.create_publisher(JointState, JOINTS_TOPIC, 10)
        self._joints, self._joints_checked = JointTracker(), False
        # Also never TF, for the same reason. Pose only: the twist is unset.
        self._body_pub = self.create_publisher(Odometry, BODY_POSE_TOPIC, 10)
        self._body_motion = self.get_parameter('body_motion').value
        # The FMU turns the body about the rear-axle reference point, which
        # is at its wheel centre height.
        self._body_pivot_z = vehicle.wheel_radius_m
        root, _ = dependency_paths()
        artifact = self.get_parameter('fmu_path').value or default_artifact(root)
        self._plant = FmuPlant(vehicle, (self._x, self._y, self._yaw), Path(artifact),
                               pedal_gain=self.get_parameter('pedal_gain').value,
                               input_ramp=self.get_parameter('input_ramp').value,
                               private_tire=self.get_parameter('private_tire').value)
        if self.get_parameter('private_tire').value:
            self.get_logger().warn('This run uses the private tire. Do not share its outputs.')
        self._timing_count, self._timing_sum, self._timing_max = 0, 0., 0.
        self._timing_overruns = 0
        self._timing_last_log = -math.inf
        self._timing_pub = self.create_publisher(String, '/lhr/sim/fmu_step_timing', 10)
        provenance = {**self._plant.provenance, 'plant': 'fmu',
                      'fmu_pedal_gain': self.get_parameter('pedal_gain').value,
                      'command_timeout_sec': self.get_parameter('command_timeout_sec').value,
                      'ebs_heartbeat_timeout_s': self._loop.heartbeat_timeout_s,
                      'autonomy_vehicle_sha256': vehicle_sha256(),
                      'publish_sensors': self._publish_sensors,
                      'imu_noise': imu_noise, 'imu_startup_bias': imu_noise and startup_bias,
                      'imu_seed': imu_seed,
                      'gyro_bias': gyro_bias if self._publish_sensors else 0.,
                      'wheel_speed_noise_std': wheel_noise if self._publish_sensors else 0.,
                      'external_clock': self.get_parameter('external_clock').value,
                      'body_motion': self._body_motion,
                      'gazebo_partition': os.environ.get('GZ_PARTITION', ''),
                      'step_sec': self._dt}
        qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._provenance_pub = self.create_publisher(String, '/lhr/sim/provenance', qos)
        # Latched, and sent again each FMU second, so a recorder that starts
        # late still holds the record the run ends on.
        self._stuck_tilt_pub = self.create_publisher(String, STUCK_TILT_TOPIC, qos)
        self._stuck_tilt_last, self._stuck_tilt_sent = None, -math.inf
        self._publish_stuck_tilt(0., 0., 0.)
        self._provenance_pub.publish(String(data=json.dumps(provenance)))
        self._ebs_pub = self.create_publisher(String, '/lhr/sim/ebs', qos)
        self.create_subscription(UInt32, '/lhr/safety/heartbeat', self._heartbeat_cb, 10)
        self.create_subscription(Bool, '/lhr/mission/emergency', self._emergency_cb, 10)
        self.create_subscription(String, '/lhr/mission/status', self._mission_cb, 10)
        self.create_subscription(Bool, '/lhr/mission/hold_brake', self._hold_brake_cb, 10)
        self.create_subscription(Bool, '/lhr/sim/remote_stop', self._remote_stop_cb, 10)
        # What vehicle_interface measures on the car (#649).
        self._closed_pub = self.create_publisher(Bool, '/lhr/vehicle/shutdown_closed', 10)
        self._brake_pub = self.create_publisher(Bool, '/lhr/vehicle/brake_applied', 10)
        self.get_logger().info('BobLib co-simulation ready: '+json.dumps(provenance))

    def _heartbeat_cb(self, _message):
        self._loop.heartbeat(self._plant.time)

    def _emergency_cb(self, message):
        if message.data:
            self._loop.emergency()
            self._sync_ebs()

    def _hold_brake_cb(self, message):
        if message.data:
            self._loop.hold()
            self._sync_ebs()

    def _remote_stop_cb(self, message):
        self._loop.remote(message.data)
        self._sync_ebs()
        self._publish_circuit()

    def _publish_circuit(self):
        self._closed_pub.publish(Bool(data=self._loop.others_closed))
        self._brake_pub.publish(Bool(data=self._plant.brakes.applied(self._plant.time)))

    def _mission_cb(self, message):
        self._loop.mission(message.data)
        self._sync_ebs()

    def _sync_ebs(self):
        """Apply and report a change in the safety loop before the next step."""
        reason = self._loop.poll(self._plant.time)
        before, self._ebs_reason = self._ebs_reason, reason
        if reason == before:
            return
        if reason is None:
            self._plant.release_ebs()
            self.get_logger().info('Safety loop re-armed, spring brake released')
        else:
            self._plant.engage_ebs()
            self.get_logger().warning(f'Safety loop open ({reason}), spring brake applied')
        if POWER_ON in (before, reason):
            return  # the record is about a car that was stopped
        self._ebs_pub.publish(String(data=json.dumps({
            'engaged': reason is not None, 'reason': reason,
            'fmu_time_sec': self._plant.time, 'speed_mps': self._v})))

    def _clock_cb(self, message):
        """Integrate fixed steps up to Gazebo time, never ahead of its clock."""
        stamp = Time.from_msg(message.clock).nanoseconds
        if self._last_clock_ns is not None and stamp < self._last_clock_ns:
            raise RuntimeError('Gazebo clock reset; restart the FMU with the world')
        self._last_clock_ns = stamp
        if self._clock_origin_ns is None:
            if stamp == 0:
                return
            self._clock_origin_ns = self._sim_ns = stamp
            self._publish_state(message.clock)
        while self._sim_ns + self._step_ns <= stamp:
            self._advance()
            self._sim_ns += self._step_ns
            step_stamp = Time(nanoseconds=self._sim_ns).to_msg()
            self._publish_state(step_stamp)
            # The rigid Gazebo sensor model has no steering joints. Report the
            # rate-limited angle actually applied to the accepted FMU step.
            steering = JointState(name=['steering'], position=[self._plant.steering])
            steering.header.stamp = step_stamp
            self._steering_pub.publish(steering)

    def _publish_state(self, now):
        super()._publish_state(now)
        self._publish_joints(now)
        if not self._publish_sensors or self._plant.time == 0.:
            return
        sensors, model = self._plant.sensors, self._sensor_model
        imu = Imu()
        imu.header.stamp = now
        imu.header.frame_id = IMU_FRAME
        imu.orientation_covariance[0] = -1.
        accel, rate = model.imu(sensors)
        imu.linear_acceleration.x, imu.linear_acceleration.y, imu.linear_acceleration.z = accel
        imu.angular_velocity.x, imu.angular_velocity.y, imu.angular_velocity.z = rate
        for diagonal in (0, 4, 8):
            imu.linear_acceleration_covariance[diagonal] = model.accel_std**2
            imu.angular_velocity_covariance[diagonal] = model.gyro_std**2
        self._imu_pub.publish(imu)

        wheels = JointState()
        wheels.header.stamp = now
        wheels.header.frame_id = self._child_frame_id
        wheels.name = ['fl', 'fr', 'rl', 'rr']
        wheels.velocity = model.wheels(sensors)
        self._wheel_pub.publish(wheels)

    def _publish_joints(self, now):
        """Publish the viewer's joints (#454) and the body pose the sensors ride on (#460)."""
        plant = self._plant
        if not self._joints_checked:
            self._joints_checked = True
            missing = [name for name in VISUAL if name not in plant.visual]
            if missing:
                self.get_logger().warning(
                    f'FMU lacks {", ".join(missing)}; the viewer draws those joints from '
                    'stand-ins (lhr_sim_fmu README). Run make -C simulation fmu to add them.')
            if self._body_motion and any(name not in plant.visual for name in BODY_OUTPUTS):
                self.get_logger().warning(
                    'FMU lacks body pitch and heave; the Gazebo sensor rig and the Mid-360 '
                    'caster stay planar (lhr_sim_fmu README).')
        positions = self._joints.update(
            plant.time, plant.visual, plant.sensors.wheel_speed, plant.steering)
        names, published = JointTracker.published(plant.visual, positions)
        joints = JointState(name=names, position=published)
        joints.header.stamp = now
        self._joint_pub.publish(joints)
        self._watch_tilt(plant.visual.get('roll', 0.), plant.visual.get('pitch', 0.))
        roll, pitch, heave = body_motion(
            dict(zip(JOINTS, positions)), plant.visual, self._body_motion)
        pose = body_pose(self._x, self._y, self._yaw, roll, pitch, heave, self._body_pivot_z)
        body = Odometry()
        body.header.stamp = now
        body.header.frame_id, body.child_frame_id = self._frame_id, BODY_FRAME
        position, orientation = body.pose.pose.position, body.pose.pose.orientation
        position.x, position.y, position.z = pose.translation
        orientation.x, orientation.y, orientation.z, orientation.w = pose.rotation
        self._body_pub.publish(body)

    def _watch_tilt(self, roll, pitch):
        """Warn once per stuck-tilt episode and keep the latched count current."""
        time_s = self._plant.time
        if self._stuck_tilt.update(time_s, roll, pitch, self._v):
            watch = self._stuck_tilt
            self.get_logger().warning(
                f'Body tilt held at roll {math.degrees(roll):.2f} deg, pitch '
                f'{math.degrees(pitch):.2f} deg for {watch.hold_s:g} s with the car '
                f'below {watch.speed_mps:g} m/s at {time_s:.2f} s: the FMU may be stuck in '
                f'a wrong state (episode {watch.episodes}, lhr_sim_fmu README). '
                'The sensors still see the tilt.')
        self._publish_stuck_tilt(time_s, roll, pitch)

    def _publish_stuck_tilt(self, time_s, roll, pitch):
        record = self._stuck_tilt.record(time_s, roll, pitch)
        key = (record['episodes'], record['worst_deg'])
        if key == self._stuck_tilt_last and time_s - self._stuck_tilt_sent < 1.:
            return
        self._stuck_tilt_last, self._stuck_tilt_sent = key, time_s
        self._stuck_tilt_pub.publish(String(data=json.dumps(record)))

    def _cmd_cb(self, message):
        if not all(math.isfinite(v) for v in (message.drive.speed, message.drive.steering_angle)):
            self._target_speed = 0.
            return
        self._target_speed = message.drive.speed
        self._target_steer = message.drive.steering_angle
        self._command_time = self._plant.time

    def _advance(self):
        target = self._target_speed
        if self._plant.time-self._command_time > self.get_parameter('command_timeout_sec').value:
            target = 0.
        self._sync_ebs()
        start = time.perf_counter()
        (self._x, self._y, self._yaw, self._v, self._vy,
         self._yaw_rate) = self._plant.step(self._dt, target, self._target_steer)
        elapsed = time.perf_counter()-start
        self._publish_circuit()
        self._timing_count += 1
        self._timing_sum += elapsed
        self._timing_max = max(self._timing_max, elapsed)
        self._timing_overruns += elapsed > self._dt
        self._timing_pub.publish(String(data=json.dumps({
            'fmu_time_sec': self._plant.time, 'step_sec': self._dt,
            'clock_origin_sec': (self._clock_origin_ns*1e-9
                                 if self._clock_origin_ns is not None else None),
            'wall_sec': elapsed, 'speed_mps': self._v, 'ebs': self._ebs_reason})))
        if self._plant.time-self._timing_last_log >= 1.:
            self._timing_last_log = self._plant.time
            self.get_logger().info(
                f'FMU step timing samples={self._timing_count} step_ms={self._dt*1000:.3f} '
                f'mean_ms={1000*self._timing_sum/self._timing_count:.3f} '
                f'max_ms={self._timing_max*1000:.3f} overruns={self._timing_overruns}')

    def destroy_node(self):
        """Free native model resources before releasing ROS entities."""
        try:
            if hasattr(self, '_plant'):
                self._plant.close()
        finally:
            result = super().destroy_node()
        return result


def main():
    """Run the FMU plant; integration errors remain failing process exits."""
    rclpy.init()
    node = None
    try:
        node = SimFmu()
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.try_shutdown()
