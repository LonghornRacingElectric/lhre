"""apply_review of build.py, without the review page or Pillow. No video needed."""

import math
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

from cone_map import build


class ApplyReviewTest(unittest.TestCase):
    def test_a_pointer_answer_needs_neither_the_review_page_nor_pillow(self):
        # build --review must run where review.py and Pillow do not load, for example under Bazel on Windows.
        cone = {"id": 0, "e": 10.0, "n": 0.0, "shape": "standing", "side": 1, "role": "boundary", "passes": 3,
                "review_frame": {"lens_e": 0.0, "lens_n": 0.0}}
        answer = {"0": {"type": "pointer", "side": "left", "role": "boundary", "pointer_rel": "left", "checked": True}}
        with mock.patch.dict(sys.modules, {"cone_map.review": None, "PIL": None}):
            out = build.apply_review([cone], answer)
        self.assertEqual(out[0]["shape"], "pointer")
        self.assertAlmostEqual(out[0]["pointer_dir"], -math.pi / 2)

    def test_a_tipped_cone_keeps_no_role_and_stays_confirmed(self):
        tipped = {"id": 0, "e": 10.0, "n": 0.0, "shape": "tipped", "side": 1, "passes": 3}
        answer = {"0": {"type": "tipped", "side": "left", "role": "single", "pointer_rel": "none", "checked": True}}
        out = build.apply_review([tipped], answer)
        self.assertNotIn("role", out[0])
        self.assertEqual(out[0]["review"], "confirmed")

    def test_a_pointer_whose_standing_cone_goes_points_at_nothing(self):
        standing = {"id": 0, "e": 10.0, "n": 0.0, "shape": "pointer", "side": 1, "role": "boundary", "passes": 3}
        tipped = {"id": 1, "e": 10.3, "n": 0.0, "shape": "tipped", "side": 1, "passes": 3, "pointer_of": 0}
        out = build.apply_review([standing, tipped], {"0": {"type": "not a cone", "checked": True}})
        self.assertEqual([c["id"] for c in out], [1])
        self.assertNotIn("pointer_of", out[0])


class OriginTest(unittest.TestCase):
    def test_a_session_with_another_origin_is_refused(self):
        geo = {"origin_lat_deg": 30.1391189, "origin_lon_deg": -97.6345131}
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            path = os.path.join(d, "s.det.npz")
            np.savez(path, origin=np.array([30.1391189, -97.6345131]))
            build.check_origin(np.load(path), geo, path)
            np.savez(path, origin=np.array([30.1392, -97.6345131]))
            with self.assertRaises(ValueError) as e:
                build.check_origin(np.load(path), geo, path)
            self.assertIn("--origin 30.1391189 -97.6345131", str(e.exception))


class ReviewBuildTest(unittest.TestCase):
    def cones(self):
        return [{"id": 0, "e": 10.0, "n": 0.0}, {"id": 1, "e": 20.0, "n": 1.5}]

    def test_the_build_id_changes_when_the_cones_change(self):
        a = build.build_id(self.cones())
        self.assertEqual(a, build.build_id(self.cones()))
        renumbered = [dict(c, id=1 - c["id"]) for c in self.cones()]
        self.assertNotEqual(a, build.build_id(renumbered))

    def test_a_review_of_another_build_is_refused(self):
        cones = self.cones()
        self.assertIsNone(build.check_review_build(cones, {"build_id": build.build_id(cones), "cones": {}}))
        with self.assertRaises(ValueError):
            build.check_review_build(cones, {"build_id": "0123456789ab", "cones": {}})
        self.assertIn("no build_id", build.check_review_build(cones, {"cones": {}}))


class SessionGpsTest(unittest.TestCase):
    def test_a_gopro_session_without_the_suffix_is_refused(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            path = os.path.join(d, "d99.det.npz")
            np.savez(path, gps=np.array("gopro"))
            with self.assertRaises(ValueError) as e:
                build.load_session(path, "car")
            self.assertIn(":gopro", str(e.exception))


if __name__ == "__main__":
    unittest.main()
