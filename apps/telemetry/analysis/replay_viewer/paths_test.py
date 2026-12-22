import math
import unittest

import numpy as np

from replay_viewer import paths


class PathsTest(unittest.TestCase):
    def test_unique_fixes_drops_repeats_and_gaps(self):
        t, lat, lon = paths.unique_fixes([2, 1, 1, np.nan, 3], [30.2, 30.1, 30.1, 30.0, np.nan], [-97] * 5)
        np.testing.assert_array_equal(t, [1, 2])
        np.testing.assert_array_equal(lat, [30.1, 30.2])

    def test_resample_is_nan_outside(self):
        np.testing.assert_allclose(paths.resample([0, 1], [0, 10], [-1, 0.5, 2]), [np.nan, 5, np.nan])
        self.assertTrue(np.isnan(paths.resample([0, 1], [np.nan, 1], [0.5])).all())

    def test_resample_known_keeps_an_unknown_stretch(self):
        x = np.array([1.0, 2.0, np.nan, np.nan, 5.0, 6.0])
        got = paths.resample_known(np.arange(6.0), x, [0.5, 1.5, 2.5, 3.0, 4.5, 6.5])
        np.testing.assert_allclose(got[[0, 4]], [1.5, 5.5])
        self.assertTrue(np.isnan(got[[1, 2, 3, 5]]).all())

    def test_course_of_a_circle(self):
        t = np.linspace(0, 6, 601)
        crs = paths.course(t, 10 * np.cos(t), 10 * np.sin(t))     # counterclockwise, 1 rad/s
        k = (t > 1) & (t < 5)
        np.testing.assert_allclose(crs[k], t[k] + math.pi / 2, atol=2e-3)

    def test_offset_point_is_fixed_to_the_car(self):
        x, y = paths.offset_point([0.0, 1.0], [0.0, 0.0], [0.0, math.pi / 2], -0.1, 0.11)
        np.testing.assert_allclose(x, [-0.1, 1.0 - 0.11])
        np.testing.assert_allclose(y, [0.11, -0.1])

    def test_gyro_heading_fills_the_unknown_sideslip_with_the_yaw_rate(self):
        t = np.linspace(0, 10, 1001)
        heading = 0.4 + 0.3 * t + 0.2 * np.sin(t)
        crs = heading - np.radians(5.0)
        beta = np.where((t > 3) & (t < 6), np.nan, 5.0)      # no sideslip at low speed
        # The gyro reads 0.02 rad/s low. The known samples on each side of the gap take the bias out.
        rate = 0.3 + 0.2 * np.cos(t) - 0.02
        got = paths.gyro_heading(t, rate, t[::10], crs[::10], beta[::10])
        np.testing.assert_allclose(got, heading[::10], atol=1e-3)
        np.testing.assert_allclose(paths.gyro_heading(t, rate, t, crs, np.nan * t), crs)

    def test_gyro_heading_does_not_spin_across_a_stop(self):
        # While the car is stopped, the course comes from GPS noise, and its unwrap can gain whole turns. Here the
        # course after the stop is 3 turns off. The heading must not sweep those turns across the stop.
        t = np.linspace(0, 10, 1001)
        heading = 0.4 + 0.3 * t + 0.2 * np.sin(t)
        crs = heading - np.radians(5.0) + np.where(t >= 6, 6 * np.pi, 0.0)
        beta = np.where((t > 3) & (t < 6), np.nan, 5.0)
        rate = 0.3 + 0.2 * np.cos(t)
        got = paths.gyro_heading(t, rate, t[::10], crs[::10], beta[::10])
        np.testing.assert_allclose(np.angle(np.exp(1j * (got - heading[::10]))), 0.0, atol=1e-3)
        self.assertLess(np.abs(np.diff(got)).max(), 0.1)

    def test_rigid_moves_the_start_to_the_pose(self):
        x, y, h = paths.rigid([5, 6, 7], [5, 5, 5], [0, 0, 0], 1.0, 2.0, math.pi / 2)
        np.testing.assert_allclose(x, [1, 1, 1], atol=1e-12)          # east turned to north
        np.testing.assert_allclose(y, [2, 3, 4])
        np.testing.assert_allclose(h, [math.pi / 2] * 3)

    def test_dead_reckon_straight_left_and_circle(self):
        t = np.linspace(0, 2, 201)
        x, y, h = paths.dead_reckon(t, 10 + 0 * t, 0 * t, 0 * t, 1, 2, math.pi / 2)
        self.assertAlmostEqual(x[-1], 1, places=9)
        self.assertAlmostEqual(y[-1], 22, places=9)
        x, y, _ = paths.dead_reckon(t, 0 * t, 1 + 0 * t, 0 * t)        # vy is to the left
        self.assertAlmostEqual(y[-1], 2, places=9)
        t = np.linspace(0, 2 * math.pi, 20001)
        x, y, h = paths.dead_reckon(t, 5 + 0 * t, 0 * t, 1 + 0 * t)    # radius 5 m, counterclockwise
        np.testing.assert_allclose(np.hypot(x, y - 5), 5, atol=1e-6)
        self.assertAlmostEqual(h[-1], 2 * math.pi, places=9)

    def test_gap_and_first_above(self):
        t = np.linspace(0, 3, 31)
        g = paths.gap(t, t, 0 * t, t, t, 0.5 * t, [0, 2, 5])
        np.testing.assert_allclose(g, [0, 1, np.nan])
        self.assertAlmostEqual(paths.first_above(t, 0.5 * t, 1.0), 2.1)
        self.assertTrue(math.isnan(paths.first_above(t, 0 * t, 1.0)))

    def test_model_sideslip(self):
        self.assertAlmostEqual(float(paths.model_sideslip_deg(10, 1)), -math.degrees(math.atan(0.1)))
        self.assertAlmostEqual(abs(float(paths.model_sideslip_deg(-3, 0))), 180)     # a spin passes 90 deg

    def test_course_frame_to_enu(self):
        np.testing.assert_allclose(paths.course_frame_to_enu([1, 0], [0, 1], 0), ([0, -1], [1, 0]), atol=1e-12)
        np.testing.assert_allclose(paths.course_frame_to_enu([1, 0], [0, 1], 90), ([1, 0], [0, 1]), atol=1e-12)


if __name__ == "__main__":
    unittest.main()
