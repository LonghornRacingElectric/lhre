#!/usr/bin/env python3
"""
Compare three ground estimates for lidar_cone_detector (#464).

- plane: the production fit (#463), and the fixed band after a rejected fit.
- imu: the level plane from the IMU's roll and pitch. No fit.
- hybrid: the production fit in the IMU-levelled frame. The IMU plane
  centres the candidate window, a tilt limit on the fit's difference from
  the IMU checks the fit, and after a rejected fit the IMU plane replaces
  the band. The IMU's level error (accelerometer bias, road grade) is
  learned from accepted fits. Until SETTLE_FITS fits have set it, a
  rejected fit uses the band, as the production node does.
- band and truth are references: the fixed base_link band, and the true
  ground (sim) or the floor fitted to the whole recording (bench).

Each estimate replaces only the detector's ground step, so the car crop,
range filter, stacking, clustering and cone test are the node's own C++ core.

Sim: lhr_lidar_sim's Mid-360 caster with #462's body roll and pitch inputs
and self-occlusion 'surface', on a scripted drive. Bench: the 10/4 tripod
recordings. Run inside the autonomy image with the workspace sourced:

    python3 ground_estimates.py --bags <folder with the three .mcap files>
"""

import argparse
import csv
from dataclasses import dataclass, replace
import math
from pathlib import Path
import time

from geometry_msgs.msg import TransformStamped
from lhr_lidar_cone_detector.config import car_box, detector_config
from lhr_lidar_cone_detector.ground_plane import (
    fit_ground_plane, GroundFitConfig, GroundPlane, OK)
from lhr_lidar_cone_detector_core import DetectorCore
from lhr_lidar_sim.self_occlusion import car_triangles
from lhr_lidar_sim.sensor import Mid360Sensor, rotation_zyx
from lhr_vehicle import load_vehicle
import numpy as np
from rclpy.serialization import deserialize_message
import rosbag2_py
from rosidl_runtime_py.utilities import get_message
from scipy.spatial.transform import Rotation
from sensor_msgs_py import point_cloud2

G = 9.80665
# A detection further than this from every real cone is a false cone (#462).
MATCH_M = 0.5
FRAME_HZ = 10.0
START_NS = 10_000_000_000
STILL_S = 2.0
# Body attitude over the ground. #463: about 1.5 deg of braking pitch, here
# at the 6 m/s^2 EBS floor. #462: a roll gradient of about 1 deg/g.
PITCH_PER_MPS2 = math.radians(1.5) / 6.0
ROLL_PER_MPS2 = math.radians(1.0) / G
SUSPENSION_TAU_S = 0.1  # ASSUMED
# Complementary filter: the accelerometer pulls with this time constant,
# only while the motion-compensated specific force is within GATE of 1 g.
FILTER_TAU_S = 1.0
GATE = 0.05
# Hybrid: the fit may differ from the learned IMU level by at most
# CHECK_DEG. The first SETTLE_FITS accepted fits set the level offset at
# their mean, with the production tilt limit. Later fits move it by
# LEARN_GAIN each, about 5 s at 10 Hz.
CHECK_DEG = 1.5
SETTLE_FITS = 10
LEARN_GAIN = 0.02

VEHICLE = load_vehicle()
CONFIG = GroundFitConfig()
BOX = car_box(VEHICLE)
ACCEPTANCE = Path(__file__).resolve().parent.parent / '2026-10-04-mid360-acceptance'


def level_plane(roll, pitch, height=0.0):
    """Return the level ground in base_link for a body at this roll and pitch."""
    return GroundPlane(math.tan(pitch) / math.cos(roll), -math.tan(roll), height, 0, 0, OK)


def tilt_error_deg(plane, truth):
    """Return the angle between two planes, degrees. None is the band, z = 0."""
    plane = plane or GroundPlane(0.0, 0.0, 0.0, 0, 0, OK)
    a = np.array([-plane.slope_x, -plane.slope_y, 1.0])
    b = np.array([-truth.slope_x, -truth.slope_y, 1.0])
    cosine = a @ b / np.linalg.norm(a) / np.linalg.norm(b)
    return math.degrees(math.acos(min(1.0, cosine)))


class AttitudeFilter:
    """
    Estimate base_link roll and pitch from the IMU.

    The gyro carries the attitude. The accelerometer, less the car's own
    acceleration from odometry, pulls it toward gravity. The gyro bias is
    the mean rate over the still start.
    """

    def __init__(self, gyro_bias):
        self.gyro_bias = np.asarray(gyro_bias, dtype=float)
        self.roll = self.pitch = None

    def update(self, dt, gyro, accel, motion=(0.0, 0.0)):
        """Add one sample. ``motion`` is the car's (forward, left) acceleration, level."""
        level = rotation_zyx(self.roll or 0.0, self.pitch or 0.0, 0.0)
        force = np.asarray(accel) - level.T @ np.array([motion[0], motion[1], 0.0])
        roll = math.atan2(force[1], force[2])
        pitch = math.atan2(-force[0], math.hypot(force[1], force[2]))
        if self.roll is None:
            self.roll, self.pitch = roll, pitch
            return
        p, q, r = np.asarray(gyro) - self.gyro_bias
        sin_r, cos_r = math.sin(self.roll), math.cos(self.roll)
        self.roll += dt * (p + (q * sin_r + r * cos_r) * math.tan(self.pitch))
        self.pitch += dt * (q * cos_r - r * sin_r)
        if abs(np.linalg.norm(force) - G) < GATE * G:
            gain = dt / FILTER_TAU_S
            self.roll += gain * (roll - self.roll)
            self.pitch += gain * (pitch - self.pitch)


class Hybrid:
    """The production fit, seeded and checked by the IMU, with the IMU as fallback."""

    def __init__(self):
        self.tight = replace(CONFIG, max_tilt_deg=CHECK_DEG)
        self.offset = np.zeros(2)
        self.height = 0.0
        self.fits = 0

    def __call__(self, points, sensor_xy, frame):
        roll, pitch = frame.imu
        prior = level_plane(roll + self.offset[0], pitch + self.offset[1], self.height)
        residual = points.copy()
        residual[:, 2] -= (prior.slope_x * points[:, 0] + prior.slope_y * points[:, 1]
                           + prior.height)
        fit = fit_ground_plane(
            residual, sensor_xy, self.tight if self.fits >= SETTLE_FITS else CONFIG, BOX)
        if not fit.valid:
            # The raw IMU level is off by its accelerometer bias, so it is
            # worse than the band until fits have learned the offset.
            return (prior if self.fits >= SETTLE_FITS else None), fit.reason
        plane = GroundPlane(prior.slope_x + fit.slope_x, prior.slope_y + fit.slope_y,
                            prior.height + fit.height, fit.candidates, fit.inliers, OK)
        self.fits += 1
        gain = 1.0 / self.fits if self.fits <= SETTLE_FITS else LEARN_GAIN
        self.offset += gain * (np.array([plane.roll - roll, plane.pitch - pitch]) - self.offset)
        self.height = plane.height
        return plane, OK


def plane_only(points, sensor_xy, frame):
    fit = fit_ground_plane(points, sensor_xy, CONFIG, BOX)
    return (fit if fit.valid else None), fit.reason


ESTIMATES = {
    'band': lambda points, sensor_xy, frame: (None, 'band'),
    'truth': lambda points, sensor_xy, frame: (frame.truth, OK),
    'plane': plane_only,
    'imu': lambda points, sensor_xy, frame: (level_plane(*frame.imu), OK),
    'hybrid': None,  # stateful: a new Hybrid per run
}


@dataclass(frozen=True)
class Frame:
    """One scan: the cloud in the sensor frame, the planar pose and the true ground."""

    stamp_ns: int
    cloud: np.ndarray
    pose: tuple
    truth: GroundPlane
    ground: np.ndarray  # which returns are ground, for thinning
    imu: tuple = (0.0, 0.0)


class Detector:
    """
    The production detector core with its ground step swapped for one estimate.

    Only the height band reads z. So the core runs its fixed band on points
    whose z is already the height above the estimated ground.
    """

    def __init__(self, estimate, mount):
        self.core = DetectorCore(detector_config({'ground_model': 'band'}, VEHICLE))
        self.estimate = estimate
        self.rotation = Rotation.from_quat(
            [getattr(mount.transform.rotation, k) for k in 'xyzw'])
        self.offset = np.array([getattr(mount.transform.translation, k) for k in 'xyz'])
        # The points are in base_link's axes, about the sensor's place on the
        # ground, because the core measures the range from the sensor.
        self.sensor_to_base = np.eye(4)
        self.sensor_to_base[:2, 3] = self.offset[:2]
        self.ground_cpu, self.reasons, self.used = [], [], []

    def process(self, frame):
        """Run one scan. Return its detections in the map frame."""
        points = self.rotation.apply(frame.cloud) + self.offset
        start = time.thread_time()
        plane, reason = self.estimate(points, tuple(self.offset[:2]), frame)
        heights = points[:, 2] if plane is None else plane.heights(points)
        self.ground_cpu.append(time.thread_time() - start)
        self.reasons.append(reason)
        self.used.append(plane)
        x, y, yaw = frame.pose
        base_to_map = np.eye(4)
        base_to_map[:2, :2] = [[math.cos(yaw), -math.sin(yaw)], [math.sin(yaw), math.cos(yaw)]]
        base_to_map[:2, 3] = x, y
        cloud = np.column_stack([points[:, :2] - self.offset[:2], heights])
        self.core.process(np.ascontiguousarray(cloud, dtype=np.float32), frame.stamp_ns,
                          self.sensor_to_base, base_to_map)
        return self.core.last_scan


def replay(frames, name, mount, cones):
    """Run one estimate over the frames and score each scan's detections."""
    detector = Detector(Hybrid() if name == 'hybrid' else ESTIMATES[name], mount)
    false, hits, scan_cpu = [], np.zeros(len(cones), dtype=int), []
    for frame in frames:
        start = time.thread_time()
        scan = detector.process(frame)
        scan_cpu.append(time.thread_time() - start)
        if scan is None or scan[0] != frame.stamp_ns:
            raise RuntimeError(f'Detector did not process the scan at {frame.stamp_ns}')
        found = np.asarray(scan[1]).reshape(-1, 2)
        distance = np.linalg.norm(found[:, None] - cones[None], axis=2)
        false.append(int((distance.min(axis=1) > MATCH_M).sum()) if len(found) else 0)
        if len(found):
            hits += distance.min(axis=0) <= MATCH_M
    mapped = np.array([entry[:2] for entry in detector.core.cone_map]).reshape(-1, 2)
    map_false = int((np.linalg.norm(mapped[:, None] - cones[None], axis=2).min(axis=1)
                     > MATCH_M).sum()) if len(mapped) else 0
    errors = [tilt_error_deg(plane, frame.truth) for plane, frame in zip(detector.used, frames)]
    result = {
        'scans': len(frames),
        'false_per_scan': float(np.mean(false)),
        'scans_with_false_pct': 100.0 * float(np.mean(np.array(false) > 0)),
        'cone_hits': int(hits.sum()),
        # Bench: one cone, so this is the share of scans that detect it.
        'detected_pct': 100.0 * float(hits.sum()) / (len(frames) * len(cones)),
        'map_false_end': map_false,
        'fallback_pct': 100.0 * float(np.mean([r != OK for r in detector.reasons])),
        'reasons': ' '.join(sorted({r for r in detector.reasons if r != OK})),
        'tilt_err_p95_deg': float(np.percentile(errors, 95)),
        'ground_cpu_ms_median': 1e3 * float(np.median(detector.ground_cpu)),
        'scan_cpu_ms_median': 1e3 * float(np.median(scan_cpu)),
    }
    return result


def mount_transform(frame_id, xyz, quat_xyzw):
    mount = TransformStamped()
    mount.header.frame_id, mount.child_frame_id = 'base_link', frame_id
    t = mount.transform.translation
    t.x, t.y, t.z = map(float, xyz)
    r = mount.transform.rotation
    r.x, r.y, r.z, r.w = map(float, quat_xyzw)
    return mount


# ---------------------------------------------------------------- sim

@dataclass(frozen=True)
class Drive:
    """A scripted drive: (duration s, acceleration m/s^2) phases on a constant curvature."""

    phases: tuple
    curvature: float = 0.0
    grade: float = 0.0  # uphill along the path, rise over run
    tilt_deg: tuple = (0.0, 0.0)  # held roll and pitch over the ground


def lag(target, dt):
    out = np.empty_like(target)
    out[0] = target[0]
    for i in range(1, len(target)):
        out[i] = out[i - 1] + dt / SUSPENSION_TAU_S * (target[i] - out[i - 1])
    return out


def trajectory(drive, rate_hz):
    """Return the drive sampled at the IMU rate as a dict of arrays."""
    dt = 1.0 / rate_hz
    accel = np.concatenate([np.full(round(d * rate_hz), a) for d, a in drive.phases])
    speed = np.maximum(np.cumsum(accel) * dt, 0.0)
    accel = np.where((speed <= 0.0) & (accel < 0.0), 0.0, accel)
    yaw_rate = speed * drive.curvature
    yaw = np.cumsum(yaw_rate) * dt
    roll = lag(ROLL_PER_MPS2 * speed * yaw_rate + math.radians(drive.tilt_deg[0]), dt)
    pitch = lag(-PITCH_PER_MPS2 * accel + math.radians(drive.tilt_deg[1]), dt)
    return {'t': np.arange(len(accel)) * dt, 'x': np.cumsum(speed * np.cos(yaw)) * dt,
            'y': np.cumsum(speed * np.sin(yaw)) * dt, 'yaw': yaw, 'speed': speed,
            'accel': accel, 'yaw_rate': yaw_rate, 'roll': roll, 'pitch': pitch,
            # The IMU's attitude is over gravity: the grade adds to the pitch.
            'imu_pitch': pitch - math.atan(drive.grade)}


def imu_attitudes(path, rate_hz, frame_index, rng=None):
    """
    Simulate the IMU and run the filter. Return (roll, pitch) at each frame.

    Errors from autonomy.yml's IMU block. ``rng`` None gives a perfect IMU.
    """
    imu = VEHICLE.imu
    roll, pitch, dt = path['roll'], path['imu_pitch'], 1.0 / rate_hz
    roll_rate, pitch_rate = np.gradient(roll, dt), np.gradient(pitch, dt)
    yaw_rate = path['yaw_rate']
    gyro = np.column_stack([
        roll_rate - yaw_rate * np.sin(pitch),
        pitch_rate * np.cos(roll) + yaw_rate * np.sin(roll) * np.cos(pitch),
        -pitch_rate * np.sin(roll) + yaw_rate * np.cos(roll) * np.cos(pitch)])
    lateral = path['speed'] * yaw_rate
    accel = np.array([rotation_zyx(r, p, 0.0).T @ [a, b, G]
                      for r, p, a, b in zip(roll, pitch, path['accel'], lateral)])
    if rng is not None:
        gyro += rng.normal(0.0, imu.gyro_bias_stddev_rad_s, 3)
        gyro += rng.normal(0.0, imu.gyro_stddev_rad_s, gyro.shape)
        accel += rng.normal(0.0, imu.accel_bias_stddev_m_s2, 3)
        accel += rng.normal(0.0, imu.accel_stddev_m_s2, accel.shape)
    attitude_filter = AttitudeFilter(gyro[:round(STILL_S * rate_hz)].mean(axis=0))
    out, frames = [], set(frame_index)
    for i in range(len(roll)):
        attitude_filter.update(dt, gyro[i], accel[i], (path['accel'][i], lateral[i]))
        if i in frames:
            out.append((attitude_filter.roll, attitude_filter.pitch))
    return out


# FSAE skidpad: centre line radius 9.125 m, 16 inner and 13 outer cones.
SKIDPAD_R = 9.125
SKIDPAD_CONES = np.concatenate([
    [(r * math.cos(a), SKIDPAD_R + r * math.sin(a))
     for r, n in ((7.625, 16), (10.625, 13))
     for a in np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)]])
# A straight: edges 3 m apart every 5 m, and cones 6 m out every 10 m,
# where roll and pitch lift the ground most inside the 20 m range.
STRAIGHT_CONES = np.array(
    [(x, y) for x in range(5, 125, 5) for y in (-1.5, 1.5)]
    + [(x, y) for x in range(10, 125, 10) for y in (-6.0, 6.0)], dtype=float)

SCENARIOS = {
    # Accelerate to 12 m/s, then stop at the 6 m/s^2 EBS floor.
    'braking': (Drive(((STILL_S, 0.0), (4.0, 3.0), (2.0, 0.0), (2.0, -6.0), (2.0, 0.0))),
                STRAIGHT_CONES),
    # Skidpad at 10.4 m/s, 1.2 g.
    'cornering': (Drive(((STILL_S, 0.0), (5.2, 2.0), (5.0, 0.0), (3.6, -3.0), (1.0, 0.0)),
                        curvature=1.0 / SKIDPAD_R), SKIDPAD_CONES),
    # #463's stuck FMU tilt: 1 deg roll and 0.75 deg pitch at rest.
    'stuck_tilt': (Drive(((STILL_S + 3.0, 0.0),), tilt_deg=(1.0, 0.75)), STRAIGHT_CONES),
    # A 2 % uphill grade: the ground is level to the body but not to gravity.
    'grade_2pct': (Drive(((STILL_S, 0.0), (3.0, 3.0), (4.0, 0.0), (2.0, -4.5), (1.0, 0.0)),
                         grade=0.02), STRAIGHT_CONES),
}


def sim_frames(sensor, drive, cones, rate_hz):
    path = trajectory(drive, rate_hz)
    step = round(rate_hz / FRAME_HZ)
    index = list(range(0, len(path['t']), step))
    mount = sensor.mount
    mount_rotation = mount.rotation()
    frames = []
    for i in index:
        points, on_cone = sensor.frame_labeled(
            path['t'][i], path['x'][i], path['y'][i], path['yaw'][i], cones,
            vehicle_roll=path['roll'][i], vehicle_pitch=path['pitch'][i])
        base = points @ mount_rotation.T + [mount.x_m, mount.y_m, mount.z_m]
        world_z = (base @ rotation_zyx(path['roll'][i], path['pitch'][i], 0.0).T)[:, 2]
        frames.append(Frame(
            START_NS + round(path['t'][i] * 1e9), points.astype(np.float32),
            (path['x'][i], path['y'][i], path['yaw'][i]),
            level_plane(path['roll'][i], path['pitch'][i]),
            ~on_cone & (np.abs(world_z) < 0.05)))
    return path, index, frames


def thin(frames, mode, mount, seed=7):
    """
    Drop ground returns after the still start: keep a fraction, or a strip along the car.

    The ground stays whole while the car waits at the start, as at an event,
    so the hybrid has fits to learn the IMU offset from.
    """
    rng = np.random.default_rng(seed)
    rotation = Rotation.from_quat([getattr(mount.transform.rotation, k) for k in 'xyzw'])
    out = []
    for frame in frames:
        if frame.stamp_ns < frames[0].stamp_ns + STILL_S * 1e9:
            out.append(frame)
            continue
        if mode == 'strip':
            base_y = rotation.apply(frame.cloud)[:, 1] + mount.transform.translation.y
            keep = np.abs(base_y) < 0.75
        else:
            keep = rng.random(len(frame.cloud)) < mode
        mask = ~frame.ground | keep
        out.append(replace(frame, cloud=frame.cloud[mask], ground=frame.ground[mask]))
    return out


# ---------------------------------------------------------------- bench

def read_bag(path):
    reader = rosbag2_py.SequentialReader()
    reader.open(rosbag2_py.StorageOptions(uri=str(path), storage_id='mcap'),
                rosbag2_py.ConverterOptions('', ''))
    types = {topic.name: topic.type for topic in reader.get_all_topics_and_types()}
    clouds, imu, mount = [], [], None
    while reader.has_next():
        topic, data, _ = reader.read_next()
        msg = deserialize_message(data, get_message(types[topic]))
        if topic == '/lhr/lidar/points':
            xyz = point_cloud2.read_points_numpy(
                msg, field_names=('x', 'y', 'z'), skip_nans=True).reshape(-1, 3)
            clouds.append((msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec,
                           xyz[np.isfinite(xyz).all(axis=1)]))
        elif topic == '/livox/imu':
            imu.append([msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9,
                        msg.angular_velocity.x, msg.angular_velocity.y, msg.angular_velocity.z,
                        msg.linear_acceleration.x, msg.linear_acceleration.y,
                        msg.linear_acceleration.z])
        elif topic == '/tf_static':
            mount = msg.transforms[0]
    return clouds, np.array(imu), mount


def floor_plane(points, sensor_xy):
    """
    Fit the floor to a whole recording: the lowest return in each 0.5 m cell.

    The tripod sensor looks up from 0.58 m and sees the floor only past
    about 4.7 m, so walls and clutter crowd the production fit's window.
    The fit starts from the lowest 30 % of the cells and trims to 5 cm.
    """
    r = np.hypot(*(points[:, :2] - sensor_xy).T)
    points = points[(r > 2.0) & (r < 20.0) & (np.abs(points[:, 2]) < 1.0)]
    cell = np.floor(points[:, :2] / 0.5).astype(np.int64)
    key = cell[:, 0] * 100_000 + cell[:, 1]
    order = np.lexsort((points[:, 2], key))
    low = points[order][np.r_[True, key[order][1:] != key[order][:-1]]]
    design = np.column_stack([low[:, :2], np.ones(len(low))])
    keep = low[:, 2] <= np.percentile(low[:, 2], 30)
    for threshold in (0.3, 0.15, 0.08, 0.05, 0.05):
        coef = np.linalg.lstsq(design[keep], low[keep, 2], rcond=None)[0]
        keep = np.abs(low[:, 2] - design @ coef) < threshold
    return GroundPlane(*coef, len(low), int(keep.sum()), OK)


def bench_frames(path):
    clouds, imu, mount = read_bag(path)
    rotation = Rotation.from_quat([getattr(mount.transform.rotation, k) for k in 'xyzw'])
    offset = np.array([getattr(mount.transform.translation, k) for k in 'xyz'])
    base = [rotation.apply(cloud) + offset for _, cloud in clouds]
    sensor_xy = offset[:2]
    floor = floor_plane(np.concatenate(base), sensor_xy)
    attitude_filter = AttitudeFilter(imu[imu[:, 0] < imu[0, 0] + STILL_S, 1:4].mean(axis=0))
    frames, sample, start = [], 0, time.thread_time()
    for (stamp_ns, cloud), points in zip(clouds, base):
        while sample < len(imu) and imu[sample, 0] <= stamp_ns * 1e-9:
            dt = imu[sample, 0] - imu[sample - 1, 0] if sample else 0.0
            attitude_filter.update(dt, imu[sample, 1:4], imu[sample, 4:7])
            sample += 1
        if attitude_filter.roll is None:
            continue  # before the first IMU sample
        frames.append(Frame(stamp_ns, cloud.astype(np.float32), (0.0, 0.0, 0.0), floor,
                            np.abs(floor.heights(points)) < 0.08,
                            (attitude_filter.roll, attitude_filter.pitch)))
    filter_ms = 1e3 * (time.thread_time() - start) / len(frames)
    gravity = imu[:, 4:7].mean(axis=0)
    level = level_plane(math.atan2(gravity[1], gravity[2]),
                        math.atan2(-gravity[0], math.hypot(gravity[1], gravity[2])))
    with open(ACCEPTANCE / 'results.csv') as f:
        row = next(r for r in csv.DictReader(f) if r['run'] == path.stem)
    bearing = math.radians(float(row['bearing_deg']))
    cone = sensor_xy + float(row['range_center_m']) * np.array([math.cos(bearing),
                                                                math.sin(bearing)])

    def z_at_cone(plane):
        return plane.slope_x * cone[0] + plane.slope_y * cone[1] + plane.height

    # The band is z = 0 in base_link, so these say where each ground sits against it.
    return frames, mount, cone[None], {
        'imu_vs_floor_deg': tilt_error_deg(level, floor),
        'floor_z_at_cone_m': z_at_cone(floor), 'imu_z_at_cone_m': z_at_cone(level),
        'imu_filter_ms_per_frame': filter_ms,
        'floor_roll_deg': math.degrees(floor.roll), 'floor_pitch_deg': math.degrees(floor.pitch),
        'floor_offset_m': floor.offset, 'floor_cells': floor.candidates,
        'floor_inlier_cells': floor.inliers}


# ---------------------------------------------------------------- main

def summarize(path):
    """Print one Markdown row per case and estimate: the median over IMU seeds, and the worst."""
    with open(path) as f:
        rows = list(csv.DictReader(f))
    print('| Source | Case | Estimate | False cones per scan | Cone recall % | '
          'Map false cones | Fallback % | Tilt error p95, deg | Ground CPU, ms | '
          'Scan CPU, ms |')
    print('| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |')
    groups = dict.fromkeys((r['source'], r['case'], r['estimate']) for r in rows)
    for key in groups:
        group = [r for r in rows if (r['source'], r['case'], r['estimate']) == key]

        def cell(name, worst, digits=1):
            values = np.array([float(r[name]) for r in group])
            median = f'{np.median(values):.{digits}f}'
            return median if len(values) == 1 else f'{median} ({worst(values):.{digits}f})'
        recall = 'recall_pct' if key[0] == 'sim' else 'detected_pct'
        print(f'| {key[0]} | {key[1]} | {key[2]} | {cell("false_per_scan", np.max, 2)} | '
              f'{cell(recall, np.min, 0)} | {cell("map_false_end", np.max, 0)} | '
              f'{cell("fallback_pct", np.max, 0)} | {cell("tilt_err_p95_deg", np.max, 2)} | '
              f'{cell("ground_cpu_ms_median", np.max, 2)} | '
              f'{cell("scan_cpu_ms_median", np.max, 1)} |')


def self_check():
    """Check the attitude conventions and the filter against a perfect IMU."""
    plane = level_plane(0.02, -0.03, 0.1)
    assert math.isclose(plane.roll, 0.02) and math.isclose(plane.pitch, -0.03)
    rate = VEHICLE.imu.update_rate_hz
    drive = Drive(((STILL_S, 0.0), (3.0, 3.0), (2.0, -6.0)), curvature=0.05, tilt_deg=(1.0, -0.5))
    path = trajectory(drive, rate)
    roll, pitch = imu_attitudes(path, rate, [len(path['t']) - 1])[-1]
    # 0.05 deg: Euler steps over the brake release, far below the errors measured.
    assert abs(roll - path['roll'][-1]) < math.radians(0.05), roll
    assert abs(pitch - path['pitch'][-1]) < math.radians(0.05), pitch


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    parser.add_argument('--bags', type=Path, help='folder with the bench .mcap files')
    parser.add_argument('--summary', action='store_true',
                        help='only print the table from an existing --out file')
    parser.add_argument('--seeds', type=int, default=10, help='IMU error seeds per sim case')
    parser.add_argument('--out', type=Path, default=Path(__file__).with_name('results.csv'))
    args = parser.parse_args()
    if args.summary:
        summarize(args.out)
        return
    if args.bags is None:
        parser.error('--bags is required unless --summary')
    self_check()
    rows = []

    def run(source, case, frames, mount, cones, seed='', **extra):
        names = ['truth', 'band', 'plane'] if seed in ('', 1) else []
        for name in names + ['imu', 'hybrid']:
            result = replay(frames, name, mount, cones)
            rows.append({'source': source, 'case': case, 'estimate': name,
                         'seed': seed if name in ('imu', 'hybrid') else '', **result, **extra})
            truth = next(r for r in rows if (r['source'], r['case'], r['estimate'])
                         == (source, case, 'truth'))
            rows[-1]['recall_pct'] = 100.0 * result['cone_hits'] / max(truth['cone_hits'], 1)
            print(source, case, name, seed, {k: rows[-1][k] for k in (
                'false_per_scan', 'recall_pct', 'map_false_end', 'fallback_pct',
                'tilt_err_p95_deg', 'ground_cpu_ms_median')}, flush=True)

    for bag in sorted(args.bags.glob('*.mcap')):
        frames, mount, cone, extra = bench_frames(bag)
        print(bag.stem, extra, flush=True)
        for mode in (1.0, 0.1, 0.03, 0.01, 'strip'):
            case = bag.stem if mode == 1.0 else f'{bag.stem}_ground_{mode}'
            run('bench', case, frames if mode == 1.0 else thin(frames, mode, mount), mount,
                cone, **extra)

    sensor = Mid360Sensor(self_occlusion='surface', car_triangles=car_triangles())
    sensor.warm_self_occlusion()
    mount = mount_transform('lidar', VEHICLE.lidar_position_m,
                            Rotation.from_matrix(sensor.mount.rotation()).as_quat())
    rate = VEHICLE.imu.update_rate_hz
    for case, (drive, cones) in SCENARIOS.items():
        path, index, frames = sim_frames(sensor, drive, cones, rate)
        cases = [(case, frames)]
        if case == 'braking':
            cases += [(f'braking_ground_{mode}', thin(frames, mode, mount))
                      for mode in (0.1, 0.03, 0.01, 'strip')]
        for seed in range(1, args.seeds + 1):
            start = time.thread_time()
            attitudes = imu_attitudes(path, rate, index, np.random.default_rng(seed))
            filter_ms = 1e3 * (time.thread_time() - start) / len(index)
            for name, scans in cases:
                scans = [replace(f, imu=a) for f, a in zip(scans, attitudes)]
                run('sim', name, scans, mount, cones, seed, imu_filter_ms_per_frame=filter_ms)

    fields = list(dict.fromkeys(key for row in rows for key in row))
    with open(args.out, 'w', newline='') as f:
        writer = csv.DictWriter(f, fields, lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k: f'{v:.4g}' if isinstance(v, float) else v
                             for k, v in row.items()})
    summarize(args.out)


if __name__ == '__main__':
    main()
