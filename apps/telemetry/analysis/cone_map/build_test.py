"""apply_review of build.py, without the review page or Pillow. No video needed."""

import math
import sys
import unittest
from unittest import mock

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


if __name__ == "__main__":
    unittest.main()
