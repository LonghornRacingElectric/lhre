#!/usr/bin/env python3
"""
A Mid-360 bolted to the car: mount pose, scan, cast, noise. Still no ROS.

The default mount pose, position and orientation, comes from
``lhr_vehicle`` because vehicle numbers live in one file. It holds the
11/8 mount study's design (upside down inside the main hoop, 7 degrees
nose down) until the bracket is built and measured.
"""

from dataclasses import dataclass, field, replace
import math
from typing import Optional

from lhr_lidar_sim.mid360 import (
    apply_range_model, beam_angles, Mid360Config, table_directions, table_length, table_rows,
    unit_directions)
from lhr_lidar_sim.return_profile import thin_small_cones
from lhr_lidar_sim.scene import cast
from lhr_lidar_sim.self_occlusion import SelfOcclusion
from lhr_vehicle import load_vehicle
import numpy as np

# What a beam that meets the car does first: comes back off the car's
# surface, as on the real sensor; comes back with nothing; or passes
# through, as if the car were not there (the model before #460).
SELF_OCCLUSION_MODES = ('surface', 'drop', 'none')


def rotation_zyx(roll: float, pitch: float, yaw: float) -> np.ndarray:
    """
    Build the ROS yaw-pitch-roll rotation matrix.

    Positive pitch tilts the sensor's x axis downward, so pitching a
    Mid-360 down to put cones in its field of view is a positive
    number. That is worth stating, because the sensor sees from -7 to
    +52 degrees and the sign decides whether it sees the track or the
    sky.
    """
    cr, sr = math.cos(roll), math.sin(roll)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cy, sy = math.cos(yaw), math.sin(yaw)
    return np.array([
        [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
        [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
        [-sp, cp * sr, cp * cr],
    ])


@dataclass
class MountPose:
    """Where the sensor sits on the car, in base_link."""

    x_m: float = field(default_factory=lambda: load_vehicle().lidar_position_m[0])
    y_m: float = field(default_factory=lambda: load_vehicle().lidar_position_m[1])
    z_m: float = field(default_factory=lambda: load_vehicle().lidar_position_m[2])
    roll_rad: float = field(default_factory=lambda: load_vehicle().lidar_rpy_rad[0])
    pitch_rad: float = field(default_factory=lambda: load_vehicle().lidar_rpy_rad[1])
    yaw_rad: float = field(default_factory=lambda: load_vehicle().lidar_rpy_rad[2])

    def rotation(self) -> np.ndarray:
        """Return the sensor-to-base_link rotation."""
        return rotation_zyx(self.roll_rad, self.pitch_rad, self.yaw_rad)


@dataclass
class Mid360Sensor:
    """Produces one frame of points for a vehicle pose and a cone set."""

    config: Mid360Config = field(default_factory=Mid360Config)
    mount: MountPose = field(default_factory=MountPose)
    seed: int = 1
    self_occlusion: str = 'none'
    # The car at rest in base_link, (N, 3, 3) triangles, unless the mode is none.
    car_triangles: Optional[np.ndarray] = field(default=None, repr=False)

    def __post_init__(self):
        if self.self_occlusion not in SELF_OCCLUSION_MODES:
            raise ValueError(f'self_occlusion must be one of {", ".join(SELF_OCCLUSION_MODES)}')
        if self.self_occlusion != 'none' and self.car_triangles is None:
            raise ValueError('self_occlusion needs the car_triangles to occlude with')
        # Node-local, like the sensor sim's: drawing from the process
        # global stream means no run ever repeats.
        self._rng = np.random.default_rng(self.seed)
        self._occluder = self._occluder_mount = None

    def _occluder_for_mount(self):
        # The mask belongs to one mount; a marker-mode slider starts a new one.
        if self._occluder is None or self._occluder_mount != self.mount:
            livox = self.config.elevation_profile == 'livox'
            self._occluder = SelfOcclusion(
                self.car_triangles, self.mount.rotation(),
                (self.mount.x_m, self.mount.y_m, self.mount.z_m),
                table_rows=table_length() if livox else 0)
            self._occluder_mount = replace(self.mount)
        return self._occluder

    def warm_self_occlusion(self):
        """
        Cast the whole mask now, for a run that keeps its mount.

        Otherwise each vendor-table row is cast the first frame it appears
        in, about four seconds of frames at 200 kHz, which suits a mount
        that a slider keeps moving.
        """
        if self.self_occlusion != 'none' and self.config.elevation_profile == 'livox':
            self._occluder_for_mount().fill_table(table_directions())

    def _car_ranges(self, rows, dirs_sensor):
        """Return the car's range along each beam, or None when the car is not modeled."""
        if self.self_occlusion == 'none':
            return None
        occluder = self._occluder_for_mount()
        if rows is None:
            return occluder.ranges(dirs_sensor)
        return occluder.table_ranges(rows, dirs_sensor)

    def frame(self, t: float, vehicle_x: float, vehicle_y: float,
              vehicle_yaw: float, cones_xy: np.ndarray) -> np.ndarray:
        """Return an (N, 3) point cloud in the sensor frame."""
        points, _ = self.frame_labeled(
            t, vehicle_x, vehicle_y, vehicle_yaw, cones_xy)
        return points

    def frame_labeled(self, t: float, vehicle_x: float, vehicle_y: float,
                      vehicle_yaw: float,
                      cones_xy: np.ndarray, boxes=None, poses=None, *,
                      vehicle_z=0.0, vehicle_roll=0.0, vehicle_pitch=0.0, times=None) -> tuple:
        """
        Return (points, on_cone) for one frame, in the sensor frame.

        N is not the beam count: beams that reach nothing, fall outside
        the range window or drop out are absent, exactly as a real
        sensor reports only its returns. A caller counting points is
        therefore counting returns, which is what the mount study
        wants.

        With poses, times may give one acquisition time per pose. The
        return is then (points, on_cone, point_times): each point has the
        time of the pose that cast it.
        """
        az, el = beam_angles(self.config, t)
        dirs_sensor = unit_directions(az, el)
        car = self._car_ranges(table_rows(self.config, t), dirs_sensor)
        attitude = {'vehicle_z': vehicle_z, 'vehicle_roll': vehicle_roll,
                    'vehicle_pitch': vehicle_pitch}

        if poses is None:
            return self._cast_beams(dirs_sensor, vehicle_x, vehicle_y, vehicle_yaw,
                                    cones_xy, boxes, car_ranges=car, **attitude)
        chunks, labels, groups = [], [], []
        cars = np.array_split(car, len(poses)) if car is not None else [None] * len(poses)
        for group, (directions, pose, car_chunk) in enumerate(zip(
                np.array_split(dirs_sensor, len(poses)), poses, cars)):
            points, on_cone = self._cast_beams(
                directions, *pose, cones_xy, boxes, car_ranges=car_chunk, **attitude)
            chunks.append(points)
            labels.append(on_cone)
            groups.append(np.full(len(points), group))
        points, labels = np.concatenate(chunks), np.concatenate(labels)
        if times is None:
            return points, labels
        return points, labels, np.asarray(times)[np.concatenate(groups)]

    def _cast_beams(self, dirs_sensor, vehicle_x, vehicle_y, vehicle_yaw, cones_xy, boxes,
                    *, vehicle_z=0.0, vehicle_roll=0.0, vehicle_pitch=0.0, car_ranges=None):
        """Cast a chronological beam chunk from its acquisition pose."""
        # Each chunk returns coordinates in the sensor frame at acquisition time.
        world_from_vehicle = rotation_zyx(vehicle_roll, vehicle_pitch, vehicle_yaw)
        world_from_sensor = world_from_vehicle @ self.mount.rotation()
        dirs_world = dirs_sensor @ world_from_sensor.T

        mount_offset = np.array(
            [self.mount.x_m, self.mount.y_m, self.mount.z_m])
        origin = (np.array([vehicle_x, vehicle_y, vehicle_z])
                  + world_from_vehicle @ mount_offset)

        cones = np.asarray(cones_xy, dtype=np.float64)
        if cones.size:
            cones = cones.copy()
            cones[:, :2] -= origin[:2]
        else:
            cones = np.empty((0, 2))

        local_boxes = None
        if boxes is not None:
            local_boxes = np.asarray(boxes, dtype=float).copy().reshape(-1, 6)
            local_boxes[:, [0, 3]] -= origin[0]
            local_boxes[:, [1, 4]] -= origin[1]
        ranges, hit, on_cone = cast(dirs_world, cones, float(origin[2]),
                                    max_range=self.config.max_range_m, boxes=local_boxes)
        if car_ranges is not None:
            # The car rides with the sensor, so its range along a beam is fixed;
            # whichever of the car and the scene is nearer wins.
            car = car_ranges < ranges
            on_cone = on_cone & ~car
            if self.self_occlusion == 'surface':
                ranges = np.where(car, car_ranges, ranges)
                hit = hit | car
            else:
                hit = hit & ~car
        # cast leaves misses at infinity, which would poison the noise
        # draw and the comparisons in the range model.
        ranges = np.where(hit, ranges, 0.0)
        hit = thin_small_cones(ranges, hit, on_cone, dirs_world, cones,
                               self._rng, self.config.return_profile)
        hit = apply_range_model(ranges, hit, self.config, self._rng)

        if not np.any(hit):
            return np.empty((0, 3)), np.zeros(0, dtype=bool)

        points_world = dirs_world[hit] * ranges[hit, None]
        # Back into the sensor frame, which is what frame_id promises.
        return points_world @ world_from_sensor, on_cone[hit]


def points_on_cone(sensor: Mid360Sensor, t: float, distance_m: float,
                   frames: int = 1) -> int:
    """
    Count returns landing on a single cone straight ahead.

    This is the mount study's measurement, kept here so the study and
    the simulator cannot drift apart. Returns use the caster's surface
    labels so ground points near a cone base do not inflate the count.

    ``distance_m`` is measured from the *sensor*, not from base_link.
    The mount sits 1.8 m ahead of the rear axle, and measuring from the
    axle quietly shortens every range by that much, which near the
    field of view floor is the difference between seeing a cone and
    seeing nothing at all.
    """
    cones = np.array([[sensor.mount.x_m + distance_m, 0.0]])
    total = 0
    period = 1.0 / sensor.config.frame_rate_hz
    for k in range(frames):
        _, on_cone = sensor.frame_labeled(
            t + k * period, 0.0, 0.0, 0.0, cones)
        total += int(np.count_nonzero(on_cone))
    return total
