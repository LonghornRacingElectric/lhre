"""apply_review of build.py, without the review page or Pillow. No video needed."""

import math
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

from cone_map import build, calibrate, classify
from cone_map import camera as cam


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


def layout(count=80, seed=0, min_sep_m=1.3):
    """Random cones in a 40 m x 25 m lot, at least min_sep_m apart."""
    rng = np.random.default_rng(seed)
    pts = []
    while len(pts) < count:
        p = rng.uniform((0, 0), (40, 25))
        if all(np.hypot(*(p - q)) >= min_sep_m for q in pts):
            pts.append(p)
    return np.array(pts)


def session(cones, gps, seed=1, per_cone=6):
    """Sightings of each cone (6 each, 3 cm noise) as build.measure gives them, for align_sessions."""
    rng = np.random.default_rng(seed)
    xy = np.repeat(cones, per_cone, axis=0) + rng.normal(0, 0.03, (len(cones) * per_cone, 2))
    m = {"e": xy[:, 0], "n": xy[:, 1], "height_m": np.full(len(xy), 0.3), "ant_e": xy[:, 0] - 5, "ant_n": xy[:, 1]}
    return {"m": m, "w": np.ones(len(xy)), "gps": gps, "shift": (0.0, 0.0)}


class ReviewShapeTest(unittest.TestCase):
    def test_the_role_follows_the_reviewed_shape(self):
        tipped = {"id": 0, "e": 10.0, "n": 0.0, "shape": "tipped", "side": 1, "passes": 3}
        answer = {"0": {"type": "standing", "side": "left", "role": "slalom", "pointer_rel": "none", "checked": True}}
        out = build.apply_review([tipped], answer)
        self.assertEqual((out[0]["shape"], out[0]["role"], out[0]["review"]), ("standing", "slalom", "fixed"))
        standing = {"id": 0, "e": 10.0, "n": 0.0, "shape": "standing", "side": 1, "role": "boundary", "passes": 3}
        answer = {"0": {"type": "tipped", "side": "left", "role": "boundary", "pointer_rel": "none", "checked": True}}
        out = build.apply_review([standing], answer)
        self.assertEqual(out[0]["shape"], "tipped")
        self.assertNotIn("role", out[0])

    def test_a_pointer_made_standing_loses_its_direction_and_its_tipped_cone(self):
        pointer = {"id": 0, "e": 10.0, "n": 0.0, "shape": "pointer", "side": 1, "role": "boundary", "passes": 3,
                   "pointer_dir": 1.0, "pointer_source": "separate tipped cone",
                   "review_frame": {"lens_e": 0.0, "lens_n": 0.0}}
        tipped = {"id": 1, "e": 10.3, "n": 0.0, "shape": "tipped", "side": 1, "passes": 3, "pointer_of": 0,
                  "pointer_dir": 1.0}
        # The page leaves the pointer radio on its default.
        answer = {"0": {"type": "standing", "side": "left", "role": "boundary", "pointer_rel": "left",
                        "checked": True}}
        out = build.apply_review([pointer, tipped], answer)
        self.assertNotIn("pointer_dir", out[0])
        self.assertNotIn("pointer_source", out[0])
        self.assertNotIn("pointer_of", out[1])
        self.assertNotIn("pointer_dir", out[1])
        # A confirmed pair keeps both directions and the link.
        answer = {"0": {"type": "pointer", "side": "left", "role": "boundary", "pointer_rel": "none",
                        "checked": True},
                  "1": {"type": "tipped", "side": "left", "role": "single", "pointer_rel": "none", "checked": True}}
        out = build.apply_review([pointer, tipped], answer)
        self.assertEqual(out[0]["pointer_dir"], 1.0)
        self.assertEqual((out[1]["pointer_of"], out[1]["pointer_dir"]), (0, 1.0))
        # A tipped cone made standing points at nothing.
        answer = {"1": {"type": "standing", "side": "left", "role": "boundary", "pointer_rel": "none",
                        "checked": True}}
        out = build.apply_review([pointer, tipped], answer)
        self.assertNotIn("pointer_of", out[1])
        self.assertNotIn("pointer_dir", out[1])


    def test_a_pointer_whose_tipped_cone_was_rejected_or_made_standing_is_standing(self):
        pointer = {"id": 0, "e": 10.0, "n": 0.0, "shape": "pointer", "side": 1, "role": "boundary", "passes": 3,
                   "pointer_dir": 1.0, "pointer_source": "separate tipped cone",
                   "review_frame": {"lens_e": 0.0, "lens_n": 0.0}}
        tipped = {"id": 1, "e": 10.3, "n": 0.0, "shape": "tipped", "side": 1, "passes": 3, "pointer_of": 0,
                  "pointer_dir": 1.0}
        for answer in ({"1": {"type": "not a cone", "checked": True}},
                       {"1": {"type": "standing", "side": "left", "role": "boundary", "pointer_rel": "none",
                              "checked": True}}):
            out = build.apply_review([pointer, tipped], answer)
            self.assertEqual(out[0]["shape"], "standing")
            self.assertNotIn("pointer_dir", out[0])
            self.assertNotIn("pointer_source", out[0])
        # A direction that the reviewer gave keeps the cone a pointer.
        reviewed = dict(pointer, pointer_source="review")
        out = build.apply_review([reviewed, tipped], {"1": {"type": "not a cone", "checked": True}})
        self.assertEqual((out[0]["shape"], out[0]["pointer_dir"]), ("pointer", 1.0))

    def test_a_wide_base_pointer_stays_a_pointer_when_its_tipped_cone_is_rejected(self):
        # The base is wide, so the cone was a pointer before any pairing. A second, separate tipped detection
        # beside it is a copy that the reviewer rejects.
        cones = [{"id": 0, "e": 10.0, "n": 0.0, "shape": "pointer", "side": 1, "role": "boundary", "passes": 3},
                 {"id": 1, "e": 10.4, "n": 0.0, "shape": "tipped", "side": 1, "passes": 3}]
        classify.pair_tipped(cones)
        cones[1]["pointer_of"] = 0                       # ids, as build writes them
        answer = {"0": {"type": "pointer", "side": "left", "role": "boundary", "pointer_rel": "none", "checked": True},
                  "1": {"type": "not a cone", "checked": True}}
        out = build.apply_review(cones, answer)
        self.assertEqual([c["id"] for c in out], [0])
        self.assertEqual((out[0]["shape"], out[0]["review"]), ("pointer", "confirmed"))


class AlignEmptyTest(unittest.TestCase):
    def test_car_gps_sessions_with_no_cones_raise_a_clear_error(self):
        m = {"e": np.array([1.0, 2.0]), "n": np.array([0.0, 0.0]), "height_m": np.array([0.3, 0.3]),
             "ant_e": np.zeros(2), "ant_n": np.zeros(2)}
        per = {"car1": {"gps": "car", "m": m, "w": np.zeros(2)},
               "gopro1": {"gps": "gopro", "m": dict(m), "w": np.ones(2)}}
        with self.assertRaisesRegex(ValueError, "give no cones"):
            build.align_sessions(per, log=lambda *_: None)

    def test_shift_to_an_empty_set_matches_nothing(self):
        self.assertEqual(build.shift_to(np.array([]), np.array([]), np.array([1.0]), np.array([1.0])), (0.0, 0.0, 0))


class BuildInputTest(unittest.TestCase):
    def test_two_sessions_with_one_name_are_refused(self):
        with self.assertRaisesRegex(ValueError, "more than once"):
            build.build([("a", "x.det.npz", "car"), ("a", "y.det.npz", "car")], "no.yaml", "out")

    def test_no_full_lap_is_refused(self):
        t = np.linspace(0, 10, 101)
        track = (t, 5.0 + 0.0 * t, 0.0 * t)    # never crosses x = 6 m (bearing 90 deg: x is east)
        with self.assertRaisesRegex(ValueError, "no session gives a full lap"):
            build.reference_lap([track], 90.0)
        loop = np.linspace(0.1, 0.1 + 4 * np.pi, 401)     # two forward crossings of x = 6 m, at 2 pi and 4 pi
        lap = (loop, 6.0 + 2.0 * np.sin(loop), -2.0 + 2.0 * np.cos(loop))
        e, n = build.reference_lap([lap], 90.0)
        self.assertLess(len(e), len(loop))


class WideBaseReviewTest(unittest.TestCase):
    def test_a_wide_base_pointer_drops_the_direction_of_a_rejected_tipped_cone(self):
        pointer = {"id": 0, "e": 0.0, "n": 0.0, "shape": "pointer", "side": 1, "passes": 3,
                   "pointer_dir": math.pi, "pointer_source": "wide base, direction from a separate tipped cone",
                   "low_offset": (0.0, 0.0)}
        tipped = {"id": 1, "e": 0.4, "n": 0.0, "shape": "tipped", "side": 1, "passes": 3, "pointer_of": 0,
                  "pointer_dir": math.pi}
        out = build.apply_review([pointer, tipped], {"1": {"type": "not a cone", "checked": True}})
        self.assertEqual(out[0]["shape"], "pointer")
        self.assertNotIn("pointer_dir", out[0])
        # With a clear low-centroid offset, the blob gives the direction instead.
        out = build.apply_review([dict(pointer, low_offset=(0.0, 0.2)), tipped],
                                 {"1": {"type": "not a cone", "checked": True}})
        self.assertAlmostEqual(out[0]["pointer_dir"], -math.pi / 2)    # from the low centroid north toward the cone
        self.assertEqual(out[0]["pointer_source"], "base offset of the merged blob")


class FitCacheKeyTest(unittest.TestCase):
    def test_the_key_changes_with_the_lens_and_the_focal_length(self):
        from cone_map import camera as cam
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.det.npz")
            open(path, "wb").close()
            base = cam.Camera(up_cam=(0.0, 1.0, 0.0))
            moved = cam.Camera(up_cam=(0.0, 1.0, 0.0), lens_xyz=(0.0, 0.0, 1.5))
            refocused = cam.Camera(up_cam=(0.0, 1.0, 0.0), focal_px=base.focal_px + 10)
            keys = {build.fit_cache_key(path, c) for c in (base, moved, refocused)}
        self.assertEqual(len(keys), 3)


class WriteCourseTest(unittest.TestCase):
    def test_a_cone_of_unknown_shape_is_written_as_standing(self):
        import yaml
        old = {"lhr_georeference": {"origin_lat_deg": 30.0, "origin_lon_deg": -97.0, "x_axis_bearing_deg": 90.0}}
        cone = {"id": 0, "x": 1.0, "y": 2.0, "e": 1.0, "n": 2.0, "shape": "unknown", "side": 1,
                "spread_m": float("nan"), "passes": 2, "sessions": 1, "confidence": "medium"}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "course.yaml")
            build.write_course([cone], old, path, {"s1": {"gps": "car"}})
            with open(path, encoding="utf-8") as f:
                data = yaml.safe_load(f)
        rec = data["lhr_cones"][0]
        self.assertEqual(rec["type"], "standing")
        self.assertIsNone(rec.get("size"))
        self.assertEqual(len(data["cones_left"]), 1)


class MeasureTest(unittest.TestCase):
    def test_height_width_and_base_offset_of_a_known_cone(self):
        # The car stands still, facing east. A cone 0.45 m high with a 0.30 m base stands 7 m ahead and 0.5 m left,
        # and a tipped cone beside it moves the low centroid 0.1 m east of the base centre.
        c = cam.Camera(up_cam=(0.0, math.cos(math.radians(21.5)), math.sin(math.radians(21.5))), size=(1352, 760),
                       lens_xyz=(-1.0, 0.0, 1.2), antenna_xy=(-1.2, 0.0))
        tt = np.arange(0.0, 2.0, 0.1)
        track = (tt, 0 * tt, 0 * tt, tt, 0 * tt)
        pose, p0 = (0.0, 0.0, 0.0), calibrate.Params()
        le, ln = c.lens_world(pose)
        be, bn = le + 7.0, ln + 0.5
        across = np.array([-0.5, 7.0]) / math.hypot(0.5, 7.0)     # across the line of sight
        pts = {"": (be, bn, 0.0), "top_": (be, bn, 0.45), "low_": (be + 0.1, bn, 0.0),
               "left_": (be + 0.15 * across[0], bn + 0.15 * across[1], 0.0),
               "right_": (be - 0.15 * across[0], bn - 0.15 * across[1], 0.0)}
        sight = {"t": np.array([1.0]), "ax": np.zeros(1), "ay": np.zeros(1)}
        for k, (e, n, z) in pts.items():
            u, v, inside = calibrate.pixels(c, p0, pose, 0.0, 0.0, np.array([e]), np.array([n]), z)
            self.assertTrue(inside[0], k)
            sight[k + "u" if k else "u"], sight[k + "v" if k else "v"] = u, v
        m = build.measure(c, sight, track, p0)
        self.assertAlmostEqual(float(m["e"][0]), be, delta=0.01)
        self.assertAlmostEqual(float(m["n"][0]), bn, delta=0.01)
        self.assertAlmostEqual(float(m["height_m"][0]), 0.45, delta=0.01)
        self.assertAlmostEqual(float(m["width_m"][0]), 0.30, delta=0.01)
        self.assertAlmostEqual(float(m["low_de"][0]), 0.1, delta=0.01)
        self.assertAlmostEqual(float(m["low_dn"][0]), 0.0, delta=0.01)


class ConfidenceTest(unittest.TestCase):
    def test_a_two_session_build_still_finds_copies(self):
        self.assertEqual([build.strong_sessions(n) for n in (1, 2, 3, 5)], [1, 2, 3, 3])
        # Two sessions: a cone that both saw is high, and a cone 1.5 m from it that one saw is a likely copy.
        got = classify.confidence([0, 1.5, 20], [0, 0, 0], [["a", "b"], ["a"], ["b"]],
                                  strong_sessions=build.strong_sessions(2))
        self.assertEqual(got, ["high", "low", "medium"])


class ReviewPointerTest(unittest.TestCase):
    def test_an_unchanged_pointer_side_keeps_the_measured_direction(self):
        # The page shows the side nearest to the measured 30 deg. Sending it back unchanged must not round the
        # direction to one of the four sides 90 deg apart.
        frame = {"lens_e": 0.0, "lens_n": 0.0}
        pointer = {"id": 0, "e": 10.0, "n": 0.0, "shape": "pointer", "side": 1, "role": "boundary", "passes": 3,
                   "pointer_dir": math.radians(30), "pointer_source": "separate tipped cone", "review_frame": frame}
        shown = classify.nearest_rel(pointer, frame)
        answer = {"0": {"type": "pointer", "side": "left", "role": "boundary", "pointer_rel": shown, "checked": True}}
        out = build.apply_review([pointer], answer)
        self.assertAlmostEqual(out[0]["pointer_dir"], math.radians(30))
        self.assertEqual(out[0]["pointer_source"], "separate tipped cone")
        self.assertEqual(out[0]["review"], "confirmed")
        # Another side is an answer.
        other = next(r for r in ("left", "right", "nearer", "farther") if r != shown)
        answer["0"]["pointer_rel"] = other
        out = build.apply_review([pointer], answer)
        self.assertAlmostEqual(out[0]["pointer_dir"], classify.relative_to_world(other, 10.0, 0.0, 0.0, 0.0))
        self.assertEqual(out[0]["pointer_source"], "review")
        self.assertEqual(out[0]["review"], "fixed")


class AlignTest(unittest.TestCase):
    def test_shift_to_finds_an_offset_of_several_metres(self):
        # Cones stand 1.3 m or more apart. From 5 m off, nearest neighbours alone lock onto the wrong cones.
        ref = layout()
        moved = ref[10:] + (5.0, -2.0)
        de, dn, matched = build.shift_to(ref[:, 0], ref[:, 1], moved[:, 0], moved[:, 1])
        self.assertAlmostEqual(de, -5.0, delta=0.01)
        self.assertAlmostEqual(dn, 2.0, delta=0.01)
        self.assertEqual(matched, 70)
        # No offset: the result stays where nearest neighbours put it.
        self.assertEqual(build.shift_to(ref[:, 0], ref[:, 1], ref[:, 0], ref[:, 1]), (0.0, 0.0, 80))

    def test_a_gopro_session_is_moved_onto_the_car_gps_cones(self):
        ref = layout()
        per = {"car": session(ref, "car"), "gopro": session(ref[5:] + (4.0, 3.0), "gopro", seed=2)}
        build.align_sessions(per, log=lambda *a: None)
        de, dn = per["gopro"]["shift"]
        self.assertAlmostEqual(de, -4.0, delta=0.05)
        self.assertAlmostEqual(dn, -3.0, delta=0.05)
        self.assertAlmostEqual(float(np.median(per["gopro"]["m"]["e"])), float(np.median(np.repeat(ref[5:, 0], 6))),
                               delta=0.05)
        self.assertEqual(per["car"]["shift"], (0.0, 0.0))

    def test_a_session_that_matches_too_few_cones_is_refused(self):
        ref = layout()
        other = layout(seed=7)                                  # another cone layout: few cones match by chance
        per = {"car": session(ref, "car"), "gopro": session(other, "gopro", seed=2)}
        with self.assertRaises(ValueError) as e:
            build.align_sessions(per, log=lambda *a: None)
        self.assertIn("gopro: only", str(e.exception))
        self.assertEqual(per["gopro"]["shift"], (0.0, 0.0))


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
