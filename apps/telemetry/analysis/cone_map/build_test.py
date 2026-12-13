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
