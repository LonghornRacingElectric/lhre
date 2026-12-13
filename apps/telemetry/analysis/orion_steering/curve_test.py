import math
import unittest

import numpy as np

from orion_steering import curve

L = curve.ORION_WHEELBASE_M


class CurveTest(unittest.TestCase):
    def test_wheel_from_yaw_is_the_kinematic_angle(self):
        # A 10 deg wheel angle: R = L / tan(10 deg). At 3 m/s, r = v / R.
        r_turn = L / math.tan(math.radians(10))
        self.assertAlmostEqual(float(curve.wheel_from_yaw(3.0 / r_turn, 3.0)), 10.0, places=6)
        self.assertAlmostEqual(float(curve.wheel_from_yaw(-3.0 / r_turn, 3.0)), -10.0, places=6)

    def test_rear_speed_takes_out_the_antenna_lever(self):
        # The antenna sits ahead of the rear axle and left of the centre line. It moves faster than the axle
        # centre in a right turn and slower in a tight left turn.
        v_rear = 2.0
        for r in (0.8, -0.8):
            v_ant = math.hypot(v_rear - curve.ANTENNA_LEFT_M * r, curve.ANTENNA_AHEAD_M * r)
            self.assertAlmostEqual(float(curve.rear_speed(v_ant, r)), v_rear, places=9)
        self.assertLess(math.hypot(v_rear - curve.ANTENNA_LEFT_M * 0.8, curve.ANTENNA_AHEAD_M * 0.8), v_rear)
        self.assertAlmostEqual(float(curve.rear_speed(3.0, 0.0)), 3.0, places=9)

    def test_wheel_from_curvature_matches_the_yaw_route(self):
        for wheel in (-25.0, -8.0, 3.0, 20.0):
            rr = L / math.tan(math.radians(wheel))              # rear axle centre radius, signed
            ra = math.copysign(math.hypot(rr - curve.ANTENNA_LEFT_M, curve.ANTENNA_AHEAD_M), rr)
            self.assertAlmostEqual(float(curve.wheel_from_curvature(1.0 / ra)), wheel, places=6)
        self.assertEqual(float(curve.wheel_from_curvature(0.0)), 0.0)

    def test_path_curvature_of_a_circle(self):
        t = np.arange(0.0, 10.0, 0.06)
        radius, speed = 5.0, 3.0
        a = speed * t / radius
        e, n = radius * np.sin(a), radius * (1 - np.cos(a))         # a left turn
        rng = np.random.default_rng(1)
        v, k = curve.path_curvature(t, e + rng.normal(0, 0.01, len(t)), n + rng.normal(0, 0.01, len(t)), t[20:-20])
        self.assertAlmostEqual(float(np.median(k)), 1 / radius, delta=0.005)
        self.assertAlmostEqual(float(np.median(v)), speed, delta=0.05)

    def test_predicted_lateral_g(self):
        self.assertAlmostEqual(float(curve.predicted_lateral_g(0.0, 5.0)), 0.0)
        g = float(curve.predicted_lateral_g(49.0, 4.0, ratio=4.9))
        self.assertAlmostEqual(g, 16 * math.tan(math.radians(10)) / L / 9.81, places=9)

    def test_steer_range(self):
        t = np.arange(0, 3, 0.05)
        h = np.where(t < 1.5, 10.0, 30.0)
        r = curve.steer_range(t, h, 0.4)
        self.assertEqual(r[0], 0.0)
        self.assertEqual(r[np.argmin(np.abs(t - 1.5))], 20.0)

    def test_bins_and_block_bootstrap(self):
        rng = np.random.default_rng(2)
        hand = rng.uniform(-100, 100, 4000)
        wheel = hand / 5 + rng.normal(0, 0.3, len(hand))
        blocks = np.arange(len(hand)) // 10
        b = curve.bins(hand, wheel, blocks, np.arange(-100, 101, 20), n_boot=100)
        self.assertEqual(len(b), 10)
        np.testing.assert_allclose(b[:, 1], b[:, 0] / 5, atol=0.15)
        self.assertTrue(np.all((b[:, 2] <= b[:, 1]) & (b[:, 1] <= b[:, 3])))
        self.assertTrue(np.all(b[:, 5] <= b[:, 4]))

    def test_fit_cubic_takes_out_session_zeros_and_understeer(self):
        rng = np.random.default_rng(3)
        hand = rng.uniform(-110, 110, 3000)
        ay = rng.uniform(-0.3, 0.3, len(hand))
        session = rng.integers(0, 3, len(hand))
        zero = np.array([0.4, -0.3, 0.0])
        wheel = hand / 4.8 + zero[session] - 1.5 * ay + rng.normal(0, 0.2, len(hand))
        f = curve.fit_cubic(hand, wheel, ay, session)
        self.assertAlmostEqual(1 / f["a1"], 4.8, delta=0.02)
        self.assertAlmostEqual(f["K"], 1.5, delta=0.1)
        np.testing.assert_allclose([f["offsets"][s] for s in (0, 1, 2)], zero, atol=0.05)

    def test_model_has_lash_ratio_and_lock(self):
        self.assertEqual(float(curve.model(2.0, 3.0, 4.4, 24.0)), 0.0)            # inside the lash
        self.assertAlmostEqual(float(curve.model(120.8, 3.0, 4.4, 24.0)), 24.0, places=9)
        self.assertAlmostEqual(float(curve.model(-120.8, 3.0, 4.4, 24.0)), -24.0, places=9)
        local = (curve.model(13.1, 3.0, 4.4, 24.0) - curve.model(12.9, 3.0, 4.4, 24.0)) / 0.2
        self.assertAlmostEqual(1 / float(local), 4.4, delta=0.05)

    def test_fit_model_recovers_its_parameters(self):
        h = np.r_[-115:-5:10, 10:125:10].astype(float)
        y = curve.model(h, 3.0, 4.5, 23.0)
        np.testing.assert_allclose(curve.fit_model(h, y, np.ones(len(h))), (3.0, 4.5, 23.0), atol=1e-9)

    def test_orion_curve_by_side(self):
        self.assertAlmostEqual(float(curve.orion_wheel_angle(120.8)), curve.ORION_CURVE["left"][2], places=6)
        self.assertAlmostEqual(float(curve.orion_wheel_angle(-120.8)), -curve.ORION_CURVE["right"][2], places=6)
        both = float(curve.orion_wheel_angle(120.8, by_side=False))
        self.assertAlmostEqual(both, curve.ORION_CURVE["both"][2], places=6)


if __name__ == "__main__":
    unittest.main()
