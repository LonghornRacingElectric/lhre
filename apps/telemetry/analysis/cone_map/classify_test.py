import math
import unittest

import numpy as np

from cone_map import classify


class ClassifyTest(unittest.TestCase):
    def test_shape_and_size(self):
        self.assertEqual(classify.shape(0.48, 0.38), "standing")
        self.assertEqual(classify.size(0.48), "large")
        self.assertEqual(classify.shape(0.32, 0.23), "standing")
        self.assertEqual(classify.size(0.32), "small")
        self.assertEqual(classify.shape(0.48, 0.80), "pointer")
        self.assertEqual(classify.shape(0.32, 0.45), "pointer")         # wide for a small cone
        self.assertEqual(classify.shape(0.20, 0.45), "tipped")
        self.assertEqual(classify.shape(float("nan"), 0.3), "unknown")

    def test_a_tipped_cone_makes_a_pointer_toward_its_standing_cone(self):
        cones = [{"e": 0.0, "n": 0.0, "shape": "standing"}, {"e": 0.5, "n": 0.0, "shape": "tipped"},
                 {"e": 9.0, "n": 0.0, "shape": "tipped"}]
        classify.pair_tipped(cones)
        self.assertEqual(cones[0]["shape"], "pointer")
        self.assertEqual(cones[1]["pointer_of"], 0)
        self.assertAlmostEqual(cones[1]["pointer_dir"], math.pi)        # tip points west, at the standing cone
        self.assertNotIn("pointer_of", cones[2])

    def test_path_side(self):
        t = np.arange(0, 20, 0.1)
        e, n = 2.0 * t, 0.0 * t                                           # the car drives east, twice
        tt = np.r_[t, t + 100]
        ee, nn = np.r_[e, e], np.r_[n, n]
        lat = classify.path_sides(10.0, 1.5, tt, ee, nn)
        np.testing.assert_allclose(lat, [1.5, 1.5], atol=1e-9)           # north of an eastbound car is left
        self.assertLess(classify.path_sides(10.0, -2.0, tt, ee, nn)[0], 0)
        self.assertEqual(len(classify.path_sides(10.0, 20.0, tt, ee, nn)), 0)

    def test_roles(self):
        #        gate pair at 10 m | slalom 30, 40, 50 m | one lone cone at 80 m
        s = [10, 10.5, 30, 40, 50, 80]
        side = [1, -1, 1, -1, 1, -1]
        lateral = [2.0, -2.0, 0.8, -0.9, 0.7, -3.0]
        self.assertEqual(classify.roles(s, side, lateral),
                         ["boundary", "boundary", "slalom", "slalom", "slalom", "single"])

    def test_a_slalom_between_boundary_lines(self):
        # Boundary lines at +-3 m every 5 m, and a slalom of four cones near the path from 20 m to 44 m.
        s = list(np.arange(0, 70, 5.0)) * 2 + [20, 28, 36, 44]
        side = [1] * 14 + [-1] * 14 + [1, -1, 1, -1]
        lateral = [3.0] * 14 + [-3.0] * 14 + [1.1, -1.2, 1.0, -1.1]
        r = classify.roles(s, side, lateral)
        self.assertEqual(r[-4:], ["slalom"] * 4)
        self.assertEqual(set(r[:-4]), {"boundary"})

    def test_a_staggered_lane_is_not_a_slalom(self):
        # Cones on alternate sides of a 4 m lane: too far apart across for a slalom.
        r = classify.roles([0, 6, 12, 18], [1, -1, 1, -1], [1.9, -2.0, 1.9, -2.0])
        self.assertNotIn("slalom", r)

    def test_lines_on_one_side_are_boundaries(self):
        self.assertEqual(classify.roles([0, 4, 8, 30], [1, 1, 1, -1], [2, 2, 2, -2]),
                         ["boundary", "boundary", "boundary", "single"])

    def test_confidence(self):
        three = ["a", "b", "c"]
        got = classify.confidence([0, 1.5, 10, 20], [0, 0, 0, 0], [three, ["a"], ["b"], ["a", "b"]])
        self.assertEqual(got, ["high", "low", "medium", "medium"])
        self.assertEqual(classify.confidence([0], [0], [["a"]]), ["medium"])

    def test_arc_length(self):
        np.testing.assert_allclose(classify.arc_length([0, 3, 3], [0, 4, 6]), [0, 5, 7])


class PointerSideTest(unittest.TestCase):
    """Moved from review_test with the functions, so that they also run where Pillow does not load."""

    def test_relative_to_world(self):
        # Looking east at a cone: a tipped cone on its left (north) points south, at the standing cone.
        self.assertAlmostEqual(classify.relative_to_world("left", 10, 0, 0, 0), -math.pi / 2)
        self.assertAlmostEqual(classify.relative_to_world("nearer", 10, 0, 0, 0), 0.0)
        self.assertAlmostEqual(abs(classify.relative_to_world("farther", 10, 0, 0, 0)), math.pi)

    def test_nearest_rel_inverts_relative_to_world(self):
        frame = {"lens_e": 0.0, "lens_n": 0.0}
        for rel in ("left", "right", "nearer", "farther"):
            c = {"e": 10.0, "n": 3.0, "pointer_dir": classify.relative_to_world(rel, 10.0, 3.0, 0.0, 0.0)}
            self.assertEqual(classify.nearest_rel(c, frame), rel)


if __name__ == "__main__":
    unittest.main()
