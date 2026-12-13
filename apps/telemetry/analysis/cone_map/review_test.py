import math
import re
import unittest

import numpy as np

from cone_map import build, refine, review


def cones():
    return [
        {"id": 0, "e": 10.0, "n": 0.0, "shape": "standing", "side": 1, "role": "boundary", "passes": 3,
         "spread_m": 0.1, "height_m": 0.45, "width_m": 0.33, "sessions": ["d93"],
         "review_frame": {"lens_e": 0.0, "lens_n": 0.0}},
        {"id": 1, "e": 20.0, "n": 0.0, "shape": "standing", "side": -1, "role": "single", "passes": 2,
         "spread_m": 0.2, "height_m": 0.44, "width_m": 0.35, "sessions": ["d93"],
         "review_frame": {"lens_e": 0.0, "lens_n": 0.0}},
        {"id": 2, "e": 30.0, "n": 0.0, "shape": "standing", "side": 1, "role": "single", "passes": 1,
         "spread_m": float("nan"), "height_m": 0.4, "width_m": 0.3, "sessions": ["d93"]},
    ]


class ReviewTest(unittest.TestCase):
    def test_relative_to_world(self):
        # Looking east at a cone: a tipped cone on its left (north) points south, at the standing cone.
        self.assertAlmostEqual(review.relative_to_world("left", 10, 0, 0, 0), -math.pi / 2)
        self.assertAlmostEqual(review.relative_to_world("nearer", 10, 0, 0, 0), 0.0)
        self.assertAlmostEqual(abs(review.relative_to_world("farther", 10, 0, 0, 0)), math.pi)

    def test_to_frame_undoes_the_correction(self):
        x = np.array([[math.radians(1.5), 0.2, -0.3]])
        pose = (1.0, 2.0, 0.0)
        e1, n1 = refine.correct(np.array([7.0]), np.array([4.0]), np.array([1.5]), np.array([2.5]), x)
        e0, n0 = review.to_frame(float(e1[0]), float(n1[0]), x[0], pose, (0.5, 0.5))
        self.assertAlmostEqual(e0, 7.0 - 0.5, delta=0.01)
        self.assertAlmostEqual(n0, 4.0 - 0.5, delta=0.01)

    def test_nearest_rel_inverts_relative_to_world(self):
        frame = {"lens_e": 0.0, "lens_n": 0.0}
        for rel in ("left", "right", "nearer", "farther"):
            c = {"e": 10.0, "n": 3.0, "pointer_dir": review.relative_to_world(rel, 10.0, 3.0, 0.0, 0.0)}
            self.assertEqual(review.nearest_rel(c, frame), rel)

    def test_page_has_a_form_for_each_cone_and_no_network(self):
        cs = cones()
        text = review.page(cs, [{"summary": "s", "img": "img/a.jpg"}, {"summary": "s"}, {"summary": "s"}],
                           {"origin_lat_deg": 30.0}, review.map_svg(cs, [0, 40], [0, 0]))
        self.assertEqual(len(re.findall(r'<section class="cone"', text)), 3)
        self.assertIn('name="type0" value="standing" checked', text)
        self.assertIn('name="side1" value="right" checked', text)
        self.assertNotRegex(text, r"(src|href)=\"https?:")

    def test_cones_that_need_a_look_come_first(self):
        cs = cones()
        cs[2]["shape"] = "pointer"
        cs[1]["passes"], cs[1]["sessions"] = 5, ["d93", "d100"]
        text = review.page(cs, [{"summary": "s"}] * 3, {}, "")
        ids = [int(x) for x in re.findall(r'<section class="cone" id="c(\d+)"', text)]
        self.assertEqual(ids, [2, 0, 1])
        self.assertIn(f'const BUILD = "{build.build_id(cs)}"', text)      # answers are kept for this build only
        self.assertEqual([review.priority(c) for c in cs], [3, 4, 1])
        self.assertEqual(review.priority(dict(cs[1], confidence="low")), 0)

    def test_apply_review(self):
        out = build.apply_review(cones(), {
            "0": {"type": "pointer", "side": "left", "role": "boundary", "pointer_rel": "left", "checked": True},
            "1": {"type": "not a cone", "checked": True},
            "2": {"type": "standing", "side": "left", "role": "single", "pointer_rel": "none", "checked": True,
                  "note": "ok"},
        })
        self.assertEqual([c["id"] for c in out], [0, 2])
        self.assertEqual(out[0]["shape"], "pointer")
        self.assertEqual(out[0]["review"], "fixed")
        self.assertAlmostEqual(out[0]["pointer_dir"], -math.pi / 2)
        self.assertEqual(out[1]["review"], "confirmed")
        self.assertEqual(out[1]["review_note"], "ok")


if __name__ == "__main__":
    unittest.main()
