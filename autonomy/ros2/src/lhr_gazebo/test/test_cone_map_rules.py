"""Drive simulated Mid-360 scans through the detector's cone map with Gazebo's settings."""

import math

from lhr_lidar_cone_detector.config import configured_mount, detector_config
from lhr_lidar_cone_detector_core import DetectorCore
from lhr_lidar_sim.mid360 import Mid360Config
from lhr_lidar_sim.sensor import Mid360Sensor
from lhr_track_builder_core import TrackBuilderConfig, TrackBuilderCore, UNKNOWN
from lhr_vehicle import load_vehicle
import numpy as np
import pytest

# The detector settings of gazebo_demo.launch.py. The map rules are the node's defaults.
DETECTOR = {'classify_sides': False, 'sensor_transform_source': 'vehicle_config',
            'min_range': 0.8, 'cluster_radius': 0.5, 'ground_z_min': 0.15, 'ground_z_max': 1.05,
            'min_cluster_points': 1, 'dedup_radius': 1.5, 'max_cluster_points': 50,
            'stack_window_sec': 0.0}
GATES = np.array([(x, y) for x in np.arange(3., 60., 3.) for y in (1.75, -1.75)])


# A round lane of 157 m.
RADIUS = 25.
RING = np.array([(r * math.sin(a), RADIUS - r * math.cos(a))
                 for a in np.arange(0., 2. * math.pi, 2. * math.pi / 52)
                 for r in (RADIUS - 1.75, RADIUS + 1.75)])


class Course:
    """The car on a course, with one scan every 0.1 s."""

    def __init__(self, cones=GATES, **config):
        self.core = DetectorCore(detector_config(DETECTOR))
        self.sensor = Mid360Sensor(Mid360Config(**config), seed=609)
        self.mount = configured_mount(load_vehicle())
        self.cones, self.x, self.y, self.yaw, self.frame = cones, 0., 0., 0., 0
        self.error = np.zeros(2)

    def scan(self, boxes=None, stray=None, pitch=0.):
        """Cast one frame, with a return at stray (in base_link) if it is given."""
        self.frame += 1
        points, _ = self.sensor.frame_labeled(
            self.frame / 10., self.x, self.y, self.yaw, self.cones, boxes=boxes,
            vehicle_pitch=pitch)
        if stray is not None:
            points = np.vstack((points, (stray - self.mount[:3, 3]) @ self.mount[:3, :3]))
        pose = np.eye(4)
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        pose[:2, :2] = (c, -s), (s, c)
        pose[:2, 3] = self.x + self.error[0], self.y + self.error[1]
        self.core.process(np.ascontiguousarray(points, np.float32), 10**12 + self.frame * 10**8,
                          self.mount, pose)

    def drive_ring(self, laps, error=(0., 0.)):
        """Drive the round lane. The error of the pose grows with the distance."""
        for angle in np.arange(0., 2. * math.pi * laps, .03):
            self.x, self.y = RADIUS * math.sin(angle), RADIUS * (1. - math.cos(angle))
            self.yaw = angle
            self.error = np.array(error) * angle / (2. * math.pi)
            self.scan()

    def path(self):
        """Return the planned path as the car sees it, in the frame of the course."""
        config = TrackBuilderConfig()
        config.pairing_strategy, config.boundary_use_color = 'boundary', False
        planner = TrackBuilderCore(config)
        planner.cones([(UNKNOWN, i, x, y) for i, (x, y, _) in
                       zip(self.core.cone_ids, self.core.cone_map)])
        planner.odom(self.x + self.error[0], self.y + self.error[1], self.yaw)
        return np.array(planner.tick()).reshape(-1, 2) - self.error

    def false_cones(self):
        """Return the map cones that are over 0.5 m from every real one."""
        found = np.array(self.core.cone_map).reshape(-1, 3)[:, :2]
        away = np.linalg.norm(found[:, None] - self.cones, axis=2).min(axis=1)
        return found[away > .5]


def person(x, y):
    """Return the boxes of two legs and a body at a place, in map."""
    return np.array([(x - .07, y - .17, 0., x + .07, y - .03, .8),
                     (x - .07, y + .03, 0., x + .07, y + .17, .8),
                     (x - .12, y - .21, .8, x + .12, y + .21, 1.75)])


def test_a_stray_return_never_reaches_the_map():
    course = Course()
    for _ in range(10):
        course.scan()
    course.scan(stray=(8.5, 0.3, 0.5))
    assert not len(course.false_cones())
    for _ in range(20):
        course.scan()
        assert not len(course.false_cones())


@pytest.mark.parametrize('x', [6.5, 9.5, 12.5])
def test_a_person_who_leaves_the_lane_leaves_no_cone(x):
    """A person crosses the lane at 1.4 m/s in front of the standing car."""
    course = Course()
    most = 0
    for step in range(50):
        course.scan(person(x, -3.5 + .14 * step))
        most = max(most, len(course.false_cones()))
    assert most > 0, 'The person must be in the map while they are in the lane'
    for _ in range(30):
        course.scan()
    assert not len(course.false_cones())


def test_a_drive_past_every_cone_loses_none():
    """At 5 m/s the cones hide each other, go below the scans and pass behind the car."""
    course = Course(range_noise_std_m=.04, dropout_rate=.2)
    known = {}
    for step in range(140):
        course.x = .5 * step
        course.scan(pitch=.014 * math.sin(.9 * step))
        now = dict(zip(course.core.cone_ids, course.core.cone_map))
        assert known.keys() <= now.keys(), f'A real cone left the map at x = {course.x}'
        known = now
    found = np.array(list(known.values()))[:, :2]
    assert len(found) == len(GATES)
    assert np.linalg.norm(found[:, None] - GATES, axis=2).min(axis=0).max() < .2


@pytest.mark.parametrize('error', [(0., 1.), (0., -2.), (-4., 0.), (4., 0.)])
def test_the_path_follows_the_new_start_cones_after_a_drifted_lap(error):
    """At the end of the lap the map has the start cones twice, a few metres apart (#630)."""
    course = Course(RING)
    course.drive_ring(1., error)
    path = course.path()
    # The first 10 m of the path are in the middle of the lane that the car sees now.
    steps = np.linalg.norm(np.diff(path, axis=0), axis=1)
    near = path[:np.searchsorted(np.cumsum(steps), 10.) + 1]
    assert np.cumsum(steps)[-1] > 10.
    assert np.abs(np.hypot(near[:, 0], near[:, 1] - RADIUS) - RADIUS).max() < .3


def test_a_clean_second_lap_keeps_the_map_and_the_closed_path():
    course = Course(RING)
    course.drive_ring(1.)
    ids = list(course.core.cone_ids)
    course.drive_ring(.5)
    # The colors belong to the ids. One cone stands behind others for more than 30 m, so it
    # leaves and comes back.
    assert len(set(ids) - set(course.core.cone_ids)) <= 1
    assert len(course.core.cone_map) == len(RING)
    assert not len(course.false_cones())
    path = course.path()
    assert np.linalg.norm(np.diff(path, axis=0), axis=1).sum() > .9 * 2. * math.pi * RADIUS
