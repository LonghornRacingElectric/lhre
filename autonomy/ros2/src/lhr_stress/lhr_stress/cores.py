"""
The C++ cores of the stack with the values of the Gazebo launch.

The harness also runs against other versions of the stack (compare_refs.sh). A
binding can have an argument there that it does not have here. So each call
that may change goes through this file.
"""

import inspect
import math

from lhr_camera_lidar_fusion_core import ColorEvidence, resolve_cone_namespace
from lhr_control_core import PursuitConfig, PursuitCore
from lhr_lidar_cone_detector.config import detector_config
from lhr_lidar_cone_detector_core import DetectorCore
from lhr_mission_manager_core import MissionConfig, MissionCore
from lhr_safety_core import SafetyConfig, SafetyCore
from lhr_state_estimation_core import EkfConfig, EkfCore
from lhr_track_builder_core import LEFT, RIGHT, TrackBuilderConfig, TrackBuilderCore, UNKNOWN

NS = 1_000_000_000
SIDES = {'left_cones': LEFT, 'right_cones': RIGHT, 'cones': UNKNOWN}

# The values of lhr_gazebo/launch/gazebo_demo.launch.py.
DETECTOR = {
    'max_range': 20.0, 'min_range': 0.8, 'cluster_radius': 0.5, 'ground_z_min': 0.15,
    'ground_z_max': 1.05, 'min_cluster_points': 1, 'dedup_radius': 1.5,
    'min_cone_sightings': 2, 'max_empty_scans': 10, 'max_cluster_points': 50,
    'stack_window_sec': 0.0, 'stack_max_frames': 10}
PLANNER = {
    'pairing_strategy': 'boundary', 'chaining_alg': 'constrained_greedy', 'min_step_m': 0.3,
    'max_step_m': 4.0, 'max_turn_deg': 70.0, 'distance_weight': 1.0, 'heading_weight': 1.0,
    'beam_width': 3, 'beam_depth': 10, 'track_width_tolerance': 1.0}
PURSUIT = {
    'lookahead_dist': 5.0, 'lookahead_min': 2.0, 'lookahead_curvature_gain': 9.0,
    'a_lat_max': 3.0, 'v_min': 1.0, 'v_max': 5.0, 'max_accel': 1.0, 'max_decel': 2.0,
    'path_timeout_sec': 1.0}
MISSION = {
    'auto_go': True, 'ready_hold_sec': 5.0, 'safety_settle_s': 2.0, 'autocross_finish_m': 10.0}
PLANNER_HZ = 5.0


def arguments(method):
    """Return the count of arguments of a bound method, without self."""
    return (method.__doc__ or '').split(') ->')[0].count(': ') - 1


def _known(kind, values):
    """Return the values that this version of a config has."""
    fields = {name for name, _ in inspect.getmembers(kind) if not name.startswith('_')}
    return {name: value for name, value in values.items() if name in fields}


def _quaternion(yaw):
    return 0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0)


class Stack:
    """Every core of the car, wired as the nodes wire them."""

    def __init__(self, vehicle, track_width, camera, mission):
        # The ground here is flat, so the band finds the same cones as the fitted plane,
        # and it needs no ground points.
        self.detector = DetectorCore(detector_config(
            {**DETECTOR, 'ground_model': 'band', 'classify_sides': camera}, vehicle))
        self._camera = camera
        self._evidence = ColorEvidence(5, 3, 0.7, 0.5)
        planner = TrackBuilderConfig()
        for name, value in _known(TrackBuilderConfig, {
                **PLANNER, 'boundary_use_color': camera, 'track_width': track_width}).items():
            setattr(planner, name, value)
        self.planner = TrackBuilderCore(planner)
        self.pursuit = PursuitCore(PursuitConfig(**{
            **PURSUIT, 'max_steer': vehicle.max_steer_rad, 'wheelbase': vehicle.wheelbase_m,
            'closed_path': False, 'wait_for_mission': True}))
        # x, y and the four numbers of the quaternion. Versions before #663 take no speed.
        self._pursuit_extra = arguments(PursuitCore.odom) - 6
        self.mission = MissionCore(MissionConfig(
            mission=mission, require_safety_heartbeat=True, **MISSION))
        # The cones at the start correct the finish. Versions before that do not read them.
        self._mission_cones = getattr(self.mission, 'on_cones', lambda cones: None)
        self.safety = SafetyCore(SafetyConfig(
            wheelbase_m=vehicle.wheelbase_m, max_speed_mps=vehicle.max_speed_mps,
            max_steer_rate_rad_s=vehicle.max_steer_rate_rad_s,
            max_steer_rad=vehicle.max_steer_rad), 0.0)
        # The safety node sees from the path that the planner runs. Versions before #664 do not.
        self._safety_path = getattr(self.safety.monitor, 'on_path', lambda now: None)
        ekf = EkfConfig()
        ekf.wheel_radius = vehicle.wheel_radius_m
        self.ekf = EkfCore(ekf, 0)

    def odom(self, now_ns, pose, speed, yaw_rate, variance):
        """Give one odometry message to every core that reads it."""
        x, y, yaw = pose
        q = _quaternion(yaw)
        self.detector.observe_odometry(
            stamp_ns=now_ns, x=x, y=y, yaw=yaw, speed=speed, yaw_rate=yaw_rate)
        self.planner.odom(x, y, yaw)
        self.pursuit.odom(x, y, *q, *[speed][:self._pursuit_extra])
        self.mission.on_odom(x, y, *q, speed, 0.0)
        self.safety.monitor.on_odom(
            now_ns / NS, x, y, speed, 0.0, yaw_rate, variance[0], variance[1])

    def cones(self, cones):
        """Give one cone map to every core that reads it."""
        self.planner.cones(cones)
        self._mission_cones([(x, y) for _, _, x, y in cones])

    def plan(self, now_ns):
        """Let the planner run once and give its path to every core that reads it."""
        path = self.planner.tick()
        self.pursuit.centerline(path, now_ns)
        self.mission.on_centerline(len(path))
        self._safety_path(now_ns / NS)
        return path

    def color_map(self, stamp_ns, observed):
        """
        Return the planner's cones after one scan and one camera image.

        ``observed`` maps a cone id to the color that the image shows.
        """
        ids, cones = list(self.detector.cone_ids), list(self.detector.cone_map)
        sides = list(self.detector.cone_sides or []) or [0] * len(ids)
        lidar = [{1: 'left_cones', -1: 'right_cones'}.get(side, 'cones') for side in sides]
        labels = {}
        if self._camera:
            generations = self._evidence.update_map(
                {i: (x, y, 0.0) for i, (x, y, _) in zip(ids, cones)})
            self._evidence.observe(observed, stamp_ns, generations)
            labels = self._evidence.visible_labels(stamp_ns, 0.5e9)
        return [(SIDES[resolve_cone_namespace(labels.get(i), side)], i, x, y)
                for i, (x, y, _), side in zip(ids, cones, lidar)]
