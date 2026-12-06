"""
Skidpad planner: fit the rules layout from staging, then drive its ordered route.

The layout comes from geometry, not color: the car's first pose plus the
DD.4.3 staging distance gives a prior, and the fit (skidpad_fit) pulls it
onto the cones the LiDAR sees while the car is still parked. Until the fit
is steady the centerline stays empty, so the mission manager stays OFF and
the car does not move. Once it is, the planner publishes the layout pose for
the mission manager, which counts the laps, and a forward window of the
route (skidpad_route) for pure pursuit. Driving needs no cones; while they
keep coming the layout is refit in small steps so drift in the map shows.
A planner fault escalates to the mission manager as an emergency.
"""

import json
import math

from geometry_msgs.msg import Point, PoseStamped
from lhr_track_builder.skidpad_fit import color_check, FIT_DEFAULTS, fit_layout
from lhr_track_builder.skidpad_route import SkidpadRoute
from lhr_trackgen.skidpad_geometry import (
    CENTER_SEPARATION, from_layout, layout_from_staging, MID_RADIUS, to_layout)
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry, Path
import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import Bool, String
from visualization_msgs.msg import Marker, MarkerArray

PLANNER_DEFAULTS = {
    **FIT_DEFAULTS,
    'fit_stable_frames': 5,
    'fit_stable_m': 0.1,
    'fit_range_m': 20.0,
    'refit_max_step_m': 0.3,
    'refit_max_step_deg': 2.0,
    'refit_gain': 0.3,
    'route_ahead_m': 10.0,
    'exit_distance_m': 15.0,
    'max_cte_m': 1.0,
    'odom_timeout_s': 0.5,
}
TOPIC_DEFAULTS = {
    'cone_topic': '/lhr/sensor/cones_detected',
    # Empty: no camera color check. Fusion's physical colors live on cones_fused.
    'color_topic': '',
}
# Camera colors reject a fit only on clear evidence against it.
_COLOR_REJECT_MIN = 3


def _wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


def _yaw(q):
    return math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def nose_m(vehicle):
    """Return how far the car's foremost point is ahead of base_link, as the world uses."""
    return max(vehicle.chassis_center_x_m + vehicle.body_length_m / 2.0,
               vehicle.wheelbase_m + vehicle.wheel_radius_m)


class SkidpadPlanner(Node):
    """Acquire the skidpad layout from staging, then publish the route ahead."""

    def __init__(self, **kwargs):
        super().__init__('skidpad_planner', **kwargs)
        for name, value in {**PLANNER_DEFAULTS, **TOPIC_DEFAULTS}.items():
            self.declare_parameter(name, value)
        self._limits = {name: self.get_parameter(name).value for name in PLANNER_DEFAULTS}
        if any(not math.isfinite(v) or v <= 0 for v in self._limits.values()):
            raise ValueError('skidpad planner limits must be positive and finite')
        if self._limits['refit_gain'] > 1 or self._limits['fit_min_cones_per_circle'] < 3:
            raise ValueError('refit_gain must be at most 1, fit_min_cones_per_circle at least 3')
        self._nose = nose_m(load_vehicle())

        self._pose = None
        self._odom_time = None
        self._prior = None
        self._candidate = None
        self._stable = 0
        self._fit = None
        self._colors = (np.zeros((0, 2)), np.zeros(0, dtype=int))
        self._color_counts = (0, 0)
        self._layout = None
        self._route = None
        self._fault = ''
        self._refits = 0
        self._correction = 0.0
        self._phase = None
        self._why = ''

        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(Odometry, '/lhr/vehicle/odom', self._odom_cb, 10)
        self.create_subscription(
            MarkerArray, self.get_parameter('cone_topic').value, self._cones_cb, latched)
        color_topic = self.get_parameter('color_topic').value
        if color_topic:
            self.create_subscription(MarkerArray, color_topic, self._colors_cb, latched)
        self._path_pub = self.create_publisher(Path, '/lhr/track/centerline', 10)
        self._layout_pub = self.create_publisher(PoseStamped, '/lhr/skidpad/layout', latched)
        self._markers_pub = self.create_publisher(
            MarkerArray, '/lhr/skidpad/layout_markers', latched)
        self._status_pub = self.create_publisher(String, '/lhr/skidpad/status', 10)
        self._emergency_pub = self.create_publisher(Bool, '/lhr/mission/emergency', 10)
        self.create_timer(0.05, self._tick)
        self.create_timer(5.0, self._report)

    # ------------------------------------------------------------------
    def _now(self):
        return self.get_clock().now().nanoseconds * 1e-9

    def _odom_cb(self, msg):
        p = msg.pose.pose.position
        pose = (p.x, p.y, _yaw(msg.pose.pose.orientation))
        if msg.header.frame_id != 'map' or not all(map(math.isfinite, pose)):
            return
        self._receive_pose(pose)

    def _receive_pose(self, pose):
        self._pose, self._odom_time = pose, self._now()
        if self._prior is None:
            # The car stages per DD.4.3 and the EKF starts from that spot.
            self._prior = np.array(layout_from_staging(*pose, self._nose))

    @staticmethod
    def _points(msg, namespaces=None):
        points, names = [], []
        for marker in msg.markers:
            if (marker.action != Marker.ADD or marker.header.frame_id != 'map'
                    or (namespaces is not None and marker.ns not in namespaces)):
                continue
            point = (marker.pose.position.x, marker.pose.position.y)
            if all(map(math.isfinite, point)):
                points.append(point)
                names.append(marker.ns)
        return np.asarray(points, dtype=float).reshape(-1, 2), names

    def _colors_cb(self, msg):
        self._colors = self._decode_colors(msg)

    @classmethod
    def _decode_colors(cls, msg):
        points, names = cls._points(msg, ('blue_cones', 'yellow_cones'))
        return points, np.array([0 if n == 'blue_cones' else 1 for n in names], dtype=int)

    def _cones_cb(self, msg):
        if self._pose is not None and not self._fault:
            self._receive_cones(self._points(msg)[0])

    def _receive_cones(self, points):
        if self._pose is None or self._prior is None or self._fault:
            return
        near = np.linalg.norm(points - self._pose[:2], axis=1) <= self._limits['fit_range_m']
        points = points[near]
        if self._route is None:
            self._acquire(points)
        else:
            self._refit(points)

    # ------------------------------------------------------------------
    def _acquire(self, points):
        fit = fit_layout(points, self._prior, self._limits, start=self._candidate)
        if fit is None:
            self._stable, self._candidate = 0, None
            self._why = f'no fit from {len(points)} cones in range'
            return
        steady = (self._candidate is not None
                  and np.linalg.norm(fit['pose'][:2] - self._candidate[:2])
                  <= self._limits['fit_stable_m']
                  and abs(_wrap(fit['pose'][2] - self._candidate[2])) <= math.radians(1.0))
        self._stable = self._stable + 1 if steady else 1
        self._candidate, self._fit = fit['pose'], fit
        self._color_counts = color_check(fit['pose'], *self._colors,
                                         self._limits['fit_inlier_distance'])
        agree, disagree = self._color_counts
        if disagree >= _COLOR_REJECT_MIN and disagree > agree:
            self._stable = 0
            self._why = f'camera colors disagree with the fit ({agree} agree, {disagree} not)'
            return
        if self._stable < self._limits['fit_stable_frames']:
            self._why = f'fit steady for {self._stable} frames'
            return
        self._layout = np.array(fit['pose'])
        _, start_y, _ = to_layout(*self._pose, self._layout)
        try:
            self._route = SkidpadRoute(start_y - 1.0, self._limits['exit_distance_m'],
                                       self._limits['max_cte_m'])
        except ValueError as error:
            self._set_fault(f'car is not behind the timing line: {error}')
            return
        self._publish_layout()
        self.get_logger().info(
            f'Skidpad layout acquired: pose {np.round(self._layout, 3).tolist()}, '
            f'rms {fit["rms"]:.3f} m, support {fit["support"]}, colors {self._color_counts}')

    def _refit(self, points):
        limits = dict(self._limits, fit_max_offset_m=self._limits['refit_max_step_m'],
                      fit_max_heading_deg=self._limits['refit_max_step_deg'])
        fit = fit_layout(points, self._layout, limits)
        if fit is None:
            return
        step = fit['pose'] - self._layout
        step[2] = _wrap(step[2])
        self._layout = self._layout + self._limits['refit_gain'] * step
        self._fit, self._refits = fit, self._refits + 1
        self._correction = float(np.linalg.norm(step[:2]))
        self._publish_layout()

    # ------------------------------------------------------------------
    def _tick(self):
        now = self._now()
        path = Path()
        path.header.frame_id = 'map'
        path.header.stamp = self.get_clock().now().to_msg()
        fresh = self._odom_time is not None and now - self._odom_time <= self._limits[
            'odom_timeout_s']
        if self._route is not None and fresh and not self._fault:
            self._route.update(*to_layout(*self._pose, self._layout))
            if self._route.fault:
                self._set_fault(self._route.fault)
            else:
                for x, y in self._route.window(self._limits['route_ahead_m']):
                    pose = PoseStamped(header=path.header)
                    pose.pose.position.x, pose.pose.position.y = from_layout(x, y, self._layout)
                    pose.pose.orientation.w = 1.0
                    path.poses.append(pose)
        if self._fault:
            # Like a safety trip: every tick while latched.
            self._emergency_pub.publish(Bool(data=True))
        self._path_pub.publish(path)
        phase = ('FAULT' if self._fault else 'WAIT' if self._prior is None
                 else 'ACQUIRE' if self._route is None
                 else 'DONE' if self._route.done else self._route.label)
        status = self._status(phase)
        self._status_pub.publish(String(data=json.dumps(status)))
        if phase != self._phase:
            self.get_logger().info(json.dumps(status))
            self._phase = phase

    def _status(self, phase):
        status = {'phase': phase, 'stable_frames': self._stable,
                  'colors_agree': self._color_counts[0],
                  'colors_disagree': self._color_counts[1], 'refits': self._refits,
                  'last_correction_m': round(self._correction, 4)}
        if self._fault:
            status['fault'] = self._fault
        elif self._route is None:
            status['waiting'] = self._why
        if self._fit is not None:
            status.update(rms_m=round(self._fit['rms'], 4), support=self._fit['support'],
                          rings=self._fit['rings'])
        if self._layout is not None:
            status['layout'] = [round(float(v), 4) for v in self._layout]
        if self._route is not None:
            status.update(segment=self._route.label, laps=self._route.laps.laps,
                          progress_m=round(self._route.progress, 2),
                          cte_m=round(self._route.cte, 3))
        return status

    def _report(self):
        if self._route is None and not self._fault and self._prior is not None:
            self.get_logger().info(f'Skidpad layout not acquired yet: {self._why}')

    def _set_fault(self, reason):
        if not self._fault:
            self._fault = reason
            self.get_logger().error(f'Skidpad planner fault: {reason}')

    def _publish_layout(self):
        stamp = self.get_clock().now().to_msg()
        x, y, yaw = (float(v) for v in self._layout)
        msg = PoseStamped()
        msg.header.frame_id, msg.header.stamp = 'map', stamp
        msg.pose.position.x, msg.pose.position.y = x, y
        msg.pose.orientation.z, msg.pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
        self._layout_pub.publish(msg)
        markers = MarkerArray()
        for index, sign in enumerate((-1, 1)):
            marker = Marker(ns='skidpad_layout', id=index, type=Marker.LINE_STRIP,
                            action=Marker.ADD)
            marker.header = msg.header
            marker.pose.orientation.w = 1.0
            marker.scale.x = 0.1
            marker.color.g = marker.color.a = 1.0
            for angle in np.linspace(0, 2 * math.pi, 121):
                px, py = from_layout(sign * CENTER_SEPARATION / 2 + MID_RADIUS * math.cos(angle),
                                     MID_RADIUS * math.sin(angle), self._layout)
                marker.points.append(Point(x=px, y=py, z=0.05))
            markers.markers.append(marker)
        self._markers_pub.publish(markers)


def main():
    """Run the skidpad planner."""
    rclpy.init()
    node = SkidpadPlanner()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    node.destroy_node()
    rclpy.try_shutdown()
