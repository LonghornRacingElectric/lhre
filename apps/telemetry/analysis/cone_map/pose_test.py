import math
import unittest

import numpy as np

from cone_map import pose


def drive(slip_rad=0.0):
    """A car at 10 m/s: straight east for 10 s, a left turn of 90 deg over 3 s, then straight north.

    slip_rad: a sideslip in the turn, so the GPS course runs ahead of the heading there.
    """
    t = np.arange(0.0, 30.0, 0.01)
    rate = np.where((t >= 10) & (t < 13), math.pi / 2 / 3, 0.0)
    heading = np.r_[0.0, np.cumsum(0.5 * (rate[1:] + rate[:-1]) * np.diff(t))]
    course = heading + np.where(rate > 0, slip_rad, 0.0)
    e = np.r_[0.0, np.cumsum(10 * np.cos(course[:-1]) * np.diff(t))]
    n = np.r_[0.0, np.cumsum(10 * np.sin(course[:-1]) * np.diff(t))]
    return t, rate, heading, e, n


class PoseTest(unittest.TestCase):
    def test_track_course_and_speed(self):
        t, _, heading, e, n = drive()
        course, speed = pose.track_course(t[::5], e[::5], n[::5])
        np.testing.assert_allclose(speed[20:-20], 10.0, atol=0.05)
        self.assertAlmostEqual(course[100], 0.0, places=3)
        self.assertAlmostEqual(course[-100], math.pi / 2, places=2)

    def test_fused_heading_takes_the_offset_from_calm_samples(self):
        t, rate, heading, e, n = drive(slip_rad=math.radians(8))
        # The gyro has a bias, and its integral starts at 0 while the car heads east + 0.3 rad.
        rot = 0.3
        ee, nn = e * math.cos(rot) - n * math.sin(rot), e * math.sin(rot) + n * math.cos(rot)
        fused, weight = pose.fused_heading(t, rate + 0.002, t[::5], ee[::5], nn[::5])
        err = np.degrees(fused - (heading + rot))
        # The 8 deg slip in the turn does not reach the heading: those samples turn too fast to count.
        self.assertLess(np.max(np.abs(err)), 0.5)
        self.assertGreater(weight.min(), 0.0)

    def test_no_calm_samples(self):
        t = np.arange(0, 5, 0.1)
        with self.assertRaises(ValueError):
            pose.fused_heading(t, np.zeros_like(t), t, np.zeros_like(t), np.zeros_like(t))


if __name__ == "__main__":
    unittest.main()
