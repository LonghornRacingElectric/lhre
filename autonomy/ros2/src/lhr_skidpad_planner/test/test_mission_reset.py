"""The planner and the mission manager start together, and again after a reset and a selection."""

import itertools
import math

from lhr_mission_manager_core import (
    MissionConfig, MissionCore, STATE_DRIVING, STATE_EMERGENCY, STATE_FINISHED, STATE_OFF,
    STATE_READY)
from lhr_skidpad_planner.parity import nose_m
from lhr_skidpad_planner_core import SkidpadCore
from lhr_trackgen.skidpad_geometry import from_layout, route_points, skidpad_cones, staging_y
from lhr_vehicle import load_vehicle
import numpy as np

LAYOUT = (30.0, -12.0, 0.6)
NOSE = nose_m(load_vehicle())
STAGED = (0.0, staging_y(NOSE), math.pi / 2)
CONES = np.array([from_layout(x, y, LAYOUT)
                  for points in skidpad_cones().values() for x, y in points])


class _Car:
    """Both cores, and the messages between them, for a car that somebody puts at each pose."""

    def __init__(self):
        self.planner = SkidpadCore({'nose_m': NOSE})
        self.mission = MissionCore(MissionConfig(mission='skidpad', ready_hold_sec=0.0))
        self.now = 0.0
        self.path = []
        self.at(STAGED)

    def at(self, pose, speed=0.0):
        """Put the car at a pose of the layout, and run each node for 0.1 s."""
        x, y = from_layout(pose[0], pose[1], LAYOUT)
        yaw = pose[2] + LAYOUT[2]
        self.now += 0.1
        self.planner.odom((x, y, yaw), self.now)
        self.mission.on_odom(x, y, 0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2), speed, 0.0)
        layout = self.planner.cones(CONES)
        if layout is not None:
            self.mission.on_layout(layout[0], layout[1], 0.0, 0.0,
                                   math.sin(layout[2] / 2), math.cos(layout[2] / 2))
        self.path, emergency, _ = self.planner.tick(self.now)
        self.mission.on_centerline(len(self.path))
        if emergency:
            self.mission.on_emergency(True)
        self.mission.tick(int(self.now * 1e9))
        self.planner.mission(self.mission.state)
        return self.mission.state

    def wait(self, pose, seconds=2.0):
        """Return the states while the car stands still."""
        return {self.at(pose) for _ in range(round(10 * seconds))}

    def go(self):
        self.mission.on_go(True)

    def select(self):
        """Turn the mission selector away and back."""
        for mission in ('', 'skidpad'):
            self.mission.on_select(mission, int(self.now * 1e9))

    def drive(self, meters=math.inf):
        """Follow the route from the staging spot for a distance, or to its end."""
        points, _ = route_points(STAGED[1], 15.0, spacing=0.5)
        for a, b in itertools.islice(itertools.pairwise(points), round(min(meters, 1e4) / 0.5)):
            pose = (*b, math.atan2(b[1] - a[1], b[0] - a[0]))
            self.at(pose, speed=5.0)
        return pose


def _complete_run(car):
    """Give the go, drive the complete route and stop."""
    car.go()
    assert car.at(STAGED) == STATE_DRIVING
    # The emergency brake comes on after 3 s of standstill, and FINISHED after it.
    car.wait(car.drive(), seconds=5.0)
    assert car.mission.complete and car.mission.state == STATE_FINISHED
    assert list(car.mission.skidpad_laps.laps) == ['right', 'right', 'left', 'left']


def test_a_car_that_the_crew_pushes_to_the_line_after_the_start_drives_the_run():
    car = _Car()
    paddock = (-6.0, STAGED[1] - 12.0, 0.3)
    assert car.wait(paddock) == {STATE_OFF}
    for step in range(1, 100):
        pose = [a + (b - a) * step / 100 for a, b in zip(paddock, STAGED)]
        assert car.at(pose) == STATE_OFF, 'the car rolls'
    assert car.wait(STAGED) == {STATE_OFF, STATE_READY}
    _complete_run(car)


def test_a_reset_in_the_laps_never_starts_the_car_where_it_stopped():
    car = _Car()
    car.wait(STAGED)
    car.go()
    # Stop at many places of the route: in the entry lane, on each circle and at the line.
    for meters in (5.0, 17.5, 40.0, 75.0, 100.0, 132.0, 190.0, 240.0):
        assert car.at(STAGED) == STATE_DRIVING
        stopped = car.drive(meters)
        car.mission.on_emergency(True)
        assert car.wait(stopped) == {STATE_EMERGENCY}
        # A go that the crew sends too early must not wait for a path either.
        car.mission.on_reset(True)
        assert car.at(stopped) == STATE_OFF
        car.select()
        car.go()
        assert car.wait(stopped) == {STATE_OFF}, meters
        assert car.path == [] and not car.mission.skidpad_laps.started
        # At the staging spot, the car waits for a new go.
        assert car.wait(STAGED) == {STATE_OFF, STATE_READY}
        car.go()
    _complete_run(car)


def test_a_planner_fault_clears_with_the_reset_and_the_counts_agree():
    car = _Car()
    car.wait(STAGED)
    car.go()
    car.at(STAGED)
    car.drive(90.0)
    x, y, yaw = STAGED
    # Somebody pushes the car off the route.
    assert car.wait((x + 5.0, y - 5.0, yaw)) >= {STATE_EMERGENCY}
    car.mission.on_reset(True)
    assert car.wait((x + 5.0, y - 5.0, yaw)) == {STATE_OFF}
    # The planner sends its layout before the crew selects the mission again.
    assert car.wait(STAGED) == {STATE_OFF} and car.path
    car.select()
    assert car.wait(STAGED) == {STATE_OFF, STATE_READY}
    _complete_run(car)


def test_the_next_run_starts_after_the_finish_with_a_reset_and_a_selection():
    car = _Car()
    car.wait(STAGED)
    _complete_run(car)
    end = (0.0, 15.0, math.pi / 2)
    car.go()
    assert car.wait(end) == {STATE_FINISHED}
    car.mission.on_reset(True)
    assert car.wait(end) == {STATE_OFF}
    assert not car.mission.complete and not car.mission.hold_brake
    assert car.wait(STAGED) == {STATE_OFF}
    car.select()
    assert car.wait(STAGED) == {STATE_OFF, STATE_READY}
    _complete_run(car)
