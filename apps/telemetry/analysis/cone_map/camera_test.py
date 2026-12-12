import math
import unittest

import numpy as np

from cone_map import camera as cam

PITCH = 21.5
UP = (0.0, math.cos(math.radians(PITCH)), math.sin(math.radians(PITCH)))     # camera looks 21.5 deg down


def make(**kw):
    return cam.Camera(up_cam=UP, size=(1352, 760), **kw)


class CameraTest(unittest.TestCase):
    def test_mount_rotation_points_the_lens_down(self):
        rot = cam.mount_rotation(UP)
        fwd_car = rot @ np.array([0.0, 0.0, -1.0])
        np.testing.assert_allclose(fwd_car, [math.cos(math.radians(PITCH)), 0, -math.sin(math.radians(PITCH))],
                                   atol=1e-12)
        np.testing.assert_allclose(rot @ rot.T, np.eye(3), atol=1e-12)

    def test_centre_pixel_lands_ahead_at_the_pitch_range(self):
        c = make()
        e, n, rng = c.to_ground(676.0, 380.0, (0.0, 0.0, 0.0))
        expect = c.lens_xyz[2] / math.tan(math.radians(PITCH))
        self.assertAlmostEqual(float(rng), expect, places=9)
        self.assertAlmostEqual(float(e), c.lens_xyz[0] - c.antenna_xy[0] + expect, places=9)
        self.assertAlmostEqual(float(n), c.lens_xyz[1] - c.antenna_xy[1], places=9)

    def test_heading_turns_the_ground_point(self):
        c = make(lens_xyz=(0.0, 0.0, 1.2), antenna_xy=(0.0, 0.0))
        e, n, _ = c.to_ground(676.0, 380.0, (10.0, 5.0, math.pi / 2))     # car faces north
        self.assertAlmostEqual(float(e), 10.0, places=9)
        self.assertGreater(float(n), 5.0)

    def test_pixels_and_ground_round_trip(self):
        c = make()
        pose = (3.0, -2.0, 0.7)
        u = np.array([200.0, 676.0, 1200.0, 900.0])
        v = np.array([500.0, 420.0, 700.0, 300.0])
        e, n, _ = c.to_ground(u, v, pose)
        u2, v2, inside = c.to_pixels(e, n, pose)
        np.testing.assert_allclose(u2, u, atol=1e-6)
        np.testing.assert_allclose(v2, v, atol=1e-6)
        self.assertTrue(inside.all())

    def test_above_the_horizon_is_nan(self):
        e, n, rng = make().to_ground(676.0, 10.0, (0.0, 0.0, 0.0))
        self.assertTrue(np.isnan(e) and np.isnan(rng))

    def test_height_of_an_upright_cone(self):
        c = make(lens_xyz=(0.0, 0.0, 1.2), antenna_xy=(0.0, 0.0))
        pose = (0.0, 0.0, 0.0)
        ub, vb, _ = c.to_pixels(6.0, 1.0, pose)
        ut, vt, _ = c.to_pixels(6.0, 1.0, pose, z=0.45)
        self.assertAlmostEqual(float(c.height_above(ub, vb, ut, vt)), 0.45, places=6)

    def test_yaw_moves_straight_ahead_to_the_right(self):
        c = make(lens_xyz=(0.0, 0.0, 1.2), antenna_xy=(0.0, 0.0), yaw_deg=5.0)
        u, _, _ = c.to_pixels(20.0, 0.0, (0.0, 0.0, 0.0))
        self.assertAlmostEqual(float(u), 676 + c.f * math.tan(math.radians(5.0)), delta=c.f * 0.02)


if __name__ == "__main__":
    unittest.main()
