import math
import unittest

import numpy as np
import yaml

from cone_map import course

GEO = {"origin_lat_deg": 30.1391189, "origin_lon_deg": -97.6345131, "x_axis_bearing_deg": 90.0}


class CourseTest(unittest.TestCase):
    def test_enu_to_course(self):
        np.testing.assert_allclose(course.enu_to_course([1, 0], [0, 1], 90.0), ([1, 0], [0, 1]), atol=1e-12)
        x, y = course.enu_to_course([0, -1], [1, 0], 0.0)          # bearing 0: x north, y west
        np.testing.assert_allclose(x, [1, 0], atol=1e-12)
        np.testing.assert_allclose(y, [0, 1], atol=1e-12)

    def test_course_yaw(self):
        self.assertAlmostEqual(course.course_yaw(0.0, 90.0), 0.0)            # east is the x axis
        self.assertAlmostEqual(course.course_yaw(math.pi / 2, 0.0), 0.0)     # north is the x axis
        self.assertAlmostEqual(course.course_yaw(math.pi, 0.0), math.pi / 2)

    def test_likely_copies_stay_out_of_the_fssim_keys_until_reviewed(self):
        cones = [
            {"x": 1.0, "y": 2.0, "type": "standing", "side": "left", "confidence": "high"},
            {"x": 2.0, "y": 2.0, "type": "standing", "side": "left", "confidence": "low"},
            {"x": 3.0, "y": 2.0, "type": "standing", "side": "left", "confidence": "low", "review": "confirmed"},
        ]
        d = yaml.safe_load(course.to_yaml(cones, GEO, [0.0, 0.0, 0.0], [], ""))
        self.assertEqual(d["cones_left"], [[1.0, 2.0], [3.0, 2.0]])
        self.assertEqual([c["confidence"] for c in d["lhr_cones"]], ["high", "low", "low"])

    def test_yaml_keeps_the_fssim_keys_and_every_cone(self):
        cones = [
            {"x": 1.0, "y": 2.0, "type": "standing", "side": "left", "role": "boundary", "sigma_m": 0.12, "passes": 4},
            {"x": 5.0, "y": -2.0, "type": "pointer", "side": "right", "yaw_rad": 0.5},
            {"x": 5.4, "y": -2.1, "type": "tipped", "yaw_rad": math.pi, "points_at": 1},
            {"x": 9.0, "y": 0.0, "type": "standing", "side": None, "role": "single"},
        ]
        text = course.to_yaml(cones, GEO, [3.0, 0.0, 0.0], ["first line", "", "second"], "a note")
        self.assertTrue(text.startswith("# first line\n#\n# second\n"))
        d = yaml.safe_load(text)
        self.assertEqual(d["cones_left"], [[1.0, 2.0]])
        self.assertEqual(d["cones_right"], [[5.0, -2.0]])           # the pointer's standing cone
        self.assertEqual(d["cones_orange"], [[9.0, 0.0]])
        self.assertEqual(d["starting_pose_front_wing"], [3.0, 0.0, 0.0])
        self.assertEqual(len(d["lhr_cones"]), 4)
        tip = d["lhr_cones"][2]
        self.assertTrue(tip["tipped"])
        self.assertEqual(tip["points_at"], 1)
        self.assertAlmostEqual(tip["yaw_deg"], 180.0)
        self.assertNotIn([5.4, -2.1], d["cones_left"] + d["cones_right"])


if __name__ == "__main__":
    unittest.main()
