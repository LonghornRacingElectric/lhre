import contextlib
import io
import json
import math
import os
import re
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image

from cone_map import build, calibrate, process, refine, review
from cone_map import camera as cam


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
    def test_to_frame_undoes_the_correction(self):
        x = np.array([[math.radians(1.5), 0.2, -0.3]])
        pose = (1.0, 2.0, 0.0)
        e1, n1 = refine.correct(np.array([7.0]), np.array([4.0]), np.array([1.5]), np.array([2.5]), x)
        e0, n0 = review.to_frame(float(e1[0]), float(n1[0]), x[0], pose, (0.5, 0.5))
        self.assertAlmostEqual(e0, 7.0 - 0.5, delta=0.01)
        self.assertAlmostEqual(n0, 4.0 - 0.5, delta=0.01)

    def test_page_has_a_form_for_each_cone_and_no_network(self):
        cs = cones()
        text = review.page(cs, [{"summary": "s", "img": "img/a.jpg"}, {"summary": "s"}, {"summary": "s"}],
                           {"origin_lat_deg": 30.0}, review.map_svg(cs, [0, 40], [0, 0]))
        self.assertEqual(len(re.findall(r'<section class="cone"', text)), 3)
        self.assertIn('name="type0" value="standing" checked', text)
        self.assertIn('name="side1" value="right" checked', text)
        self.assertNotRegex(text, r"(src|href)=\"https?:")

    def test_a_picture_comes_from_a_session_with_video(self):
        # Two sightings of cone 0: the one in d93 is the best, but only d100 has a video for the picture.
        sight = {"cone": np.array([0, 0]), "range_m": np.array([5.0, 6.0]), "session": np.array([0, 1]),
                 "u": np.array([676.0, 676.0])}
        cs = [dict(cones()[0], src=0)]
        names = ["d93", "d100"]
        self.assertEqual(review.pick_sightings(sight, cs, names, names), {0: 0})
        self.assertEqual(review.pick_sightings(sight, cs, names, names, available={"d100"}), {0: 1})
        self.assertEqual(review.pick_sightings(sight, cs, names, names, available=set()), {})

    def test_loaded_answers_are_kept_in_the_browser(self):
        # A load sets the controls with no change event. The handler must store the answers itself.
        text = review.page(cones(), [{"summary": "s"}] * 3, {}, "")
        load = text[text.index('getElementById("load").onchange'):]
        load = load[:load.index("};")]
        self.assertIn("localStorage.setItem(KEY", load)
        self.assertLess(load.index("build_id !== BUILD"), load.index("localStorage.setItem(KEY"))

    def test_run_draws_the_cones_and_records_the_frame(self):
        # A build folder with one session and three cones, and stand-ins for the decoder and the .det.npz. The
        # car stands at the origin facing east, so the cones 10 m to 30 m east are in view.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            cs = [dict(c, src=i) for i, c in enumerate(cones())]
            for c in cs:
                c.pop("review_frame", None)
            with open(os.path.join(d, "cones.json"), "w") as f:
                json.dump({"georeference": {"origin_lat_deg": 30.0}, "build_id": build.build_id(cs), "cones": cs}, f)
            with open(os.path.join(d, "sessions.json"), "w") as f:
                json.dump({"d93": {"gps": "car", "params": vars(calibrate.Params()), "shift_m": [0.0, 0.0]}}, f)
            np.savez(os.path.join(d, "sightings.npz"), names=np.array(["d93"]), label=np.array([0, 1, 2]),
                     range_m=np.array([5.0, 5.0, 5.0]), session=np.zeros(3, int), u=np.full(3, 676.0),
                     t=np.array([5.0, 5.0, 5.0]), lap_e=np.array([0.0, 40.0]), lap_n=np.array([0.0, 0.0]))
            gp = os.path.join(d, "gopro.npz")
            np.savez(gp, IORI_t=np.arange(0, 10, 0.1), IORI=np.tile([1.0, 0, 0, 0], (100, 1)))
            camera = cam.Camera(up_cam=(0.0, math.cos(math.radians(21.5)), math.sin(math.radians(21.5))),
                                size=process.WORK_SIZE)
            tt = np.arange(0, 10, 0.1)
            loaded = ({}, (tt, 0 * tt, 0 * tt, tt, 0 * tt), camera, {"nose": np.array([[5.0, 0.0, 0.0, 0.9]])})
            grey = np.full((process.WORK_SIZE[1], process.WORK_SIZE[0], 3), 90, np.uint8)
            out = os.path.join(d, "review")
            with mock.patch.object(review.cbuild, "load_session", return_value=loaded), \
                    mock.patch.object(review.process, "frames", lambda *a: iter([(5.0, grey)])), \
                    contextlib.redirect_stdout(io.StringIO()):
                review.main(["--build", d, "--out", out, "--session", f"d93=clip.MP4,det.npz,{gp}"])
            with open(os.path.join(d, "cones.json")) as f:
                frame = json.load(f)["cones"][0]["review_frame"]
            self.assertEqual((frame["session"], frame["t"]), ("d93", 5.0))
            lens = camera.lens_world((0.0, 0.0, 0.0))
            self.assertAlmostEqual(frame["lens_e"], float(lens[0]))
            with Image.open(os.path.join(out, "img", "cone_000.jpg")) as im:
                px = np.asarray(im.convert("RGB")).reshape(-1, 3).astype(int)
            # The marks of the cones are drawn on the grey frame.
            self.assertGreater(int((np.abs(px - 90).max(axis=1) > 60).sum()), 50)
            self.assertTrue(os.path.exists(os.path.join(out, "index.html")))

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
