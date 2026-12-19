import math
import unittest

import numpy as np

from overlay_video import stabilize

SIZE = (1280, 720)
F = 734.0


def about(axis, deg):
    """A (w, x, y, z) quaternion that turns by deg about a unit axis."""
    a = math.radians(deg) / 2
    return np.r_[math.cos(a), math.sin(a) * np.asarray(axis, float)]


def apply(m, x, y):
    p = m @ np.array([x, y, 1.0])
    return p[0] / p[2], p[1] / p[2]


class StabilizeTest(unittest.TestCase):
    def test_identity_leaves_the_frame(self):
        m = stabilize.undo_homography([1, 0, 0, 0], F, SIZE)
        np.testing.assert_allclose(m, np.eye(3), atol=1e-12)

    def test_rotation_matches_the_quaternion(self):
        r = stabilize.rotation(about([0, 1, 0], 90))
        np.testing.assert_allclose(r @ [0, 0, -1], [-1, 0, 0], atol=1e-12)   # forward turns to the left
        np.testing.assert_allclose(stabilize.rotation([2, 0, 0, 0]), np.eye(3))

    def test_view_turned_left_shows_the_nose_right_of_centre(self):
        # IORI turns the image 10 deg left about the camera's up axis. The car's
        # forward direction then shows f * tan(10 deg) right of the centre.
        m = stabilize.undo_homography(about([0, 1, 0], 10), F, SIZE)
        x, y = apply(m, 640, 360)
        self.assertAlmostEqual(x, 640 + F * math.tan(math.radians(10)), places=6)
        self.assertAlmostEqual(y, 360, places=6)

    def test_view_pitched_up_shows_the_nose_low(self):
        m = stabilize.undo_homography(about([1, 0, 0], 5), F, SIZE)
        x, y = apply(m, 640, 360)
        self.assertAlmostEqual(x, 640, places=6)
        self.assertAlmostEqual(y, 360 + F * math.tan(math.radians(5)), places=6)

    def test_roll_turns_about_the_centre(self):
        m = stabilize.undo_homography(about([0, 0, -1], 3), F, SIZE)
        self.assertEqual(tuple(round(v, 6) for v in apply(m, 640, 360)), (640.0, 360.0))
        x, y = apply(m, 640 + 100, 360)
        self.assertAlmostEqual(math.hypot(x - 640, y - 360), 100, places=6)
        self.assertAlmostEqual(abs(math.degrees(math.atan2(y - 360, x - 640))), 3, places=6)

    def test_inverse_rotation_undoes_the_map(self):
        q = about(np.array([0.3, 0.9, 0.2]) / np.linalg.norm([0.3, 0.9, 0.2]), 14)
        qi = q * [1, -1, -1, -1]
        both = stabilize.undo_homography(q, F, SIZE) @ stabilize.undo_homography(qi, F, SIZE)
        np.testing.assert_allclose(both / both[2, 2], np.eye(3), atol=1e-9)

    def test_pil_coeffs_are_the_first_eight(self):
        m = np.arange(9, dtype=float).reshape(3, 3)
        self.assertEqual(stabilize.pil_coeffs(m), (0, 1, 2, 3, 4, 5, 6, 7))

    def test_angle(self):
        self.assertAlmostEqual(stabilize.angle_deg(about([0, 0, 1], 18)), 18, places=9)
        self.assertEqual(stabilize.angle_deg([1, 0, 0, 0]), 0.0)

    def test_sample_index_picks_the_frame_sample(self):
        fps = 60000 / 1001
        t = (np.arange(100) + 0.5) / fps          # gopro.parse puts samples mid-frame
        for n in (0, 1, 37, 99):
            self.assertEqual(stabilize.sample_index(t, n / fps), n)
        self.assertEqual(stabilize.sample_index(t, 1000.0), 99)
        self.assertEqual(stabilize.sample_index(t, -5.0), 0)


if __name__ == "__main__":
    unittest.main()
