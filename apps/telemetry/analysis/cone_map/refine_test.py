import math
import unittest

import numpy as np

from cone_map import cluster, refine


def peaks(e, n, w):
    pe, pn, _ = cluster.peaks(e, n, w, sigma=0.2, min_weight=3, min_sep=0.8)
    return pe, pn


def laps(rng, n_laps=4, jump=None):
    """Sightings of a row of cones on each side of a straight road, from laps with their own pose error.

    jump: (lap, shift e, shift n), a lap whose GPS jumps by much more.
    """
    cones = np.array([[x, y] for x in np.arange(0.0, 200.0, 6.0) for y in (-2.5, 2.5)])
    cols = {k: [] for k in ("e", "n", "ae", "an", "t")}
    for lap in range(n_laps):
        # Each lap: a GPS shift of up to 0.4 m and a heading error of up to 2 deg, changing slowly.
        shift = rng.normal(0, 0.25, 2)
        turn = math.radians(rng.normal(0, 1.2))
        if jump and jump[0] == lap:
            shift = np.array(jump[1:], float)
        for t in np.arange(0.0, 20.0, 0.1):
            x = 10.0 * t - 5.0
            car = np.array([x, 0.0])
            ahead = cones[(cones[:, 0] > x + 2.5) & (cones[:, 0] < x + 9.0)]
            rel = ahead - car
            c, s = math.cos(turn), math.sin(turn)
            seen = car + shift + rel @ np.array([[c, s], [-s, c]]) + rng.normal(0, 0.05, rel.shape)
            cols["e"].append(seen[:, 0])
            cols["n"].append(seen[:, 1])
            cols["ae"].append(np.full(len(rel), car[0] + shift[0]))
            cols["an"].append(np.full(len(rel), car[1] + shift[1]))
            cols["t"].append(np.full(len(rel), 1000.0 * lap + t))
    return cones, {k: np.concatenate(v) for k, v in cols.items()}


def sighting_error(cones, e, n):
    """RMS distance (m) from each sighting to its true cone, after taking out the mean offset of all sightings."""
    d = np.hypot(e[:, None] - cones[None, :, 0], n[:, None] - cones[None, :, 1])
    k = d.argmin(1)
    off = np.c_[e - cones[k, 0], n - cones[k, 1]]
    return float(np.sqrt(np.mean(np.sum((off - off.mean(0)) ** 2, 1))))


def mean_offset(cones, e, n):
    """The mean offset (m) of the sightings from their true cones."""
    k = np.hypot(e[:, None] - cones[None, :, 0], n[:, None] - cones[None, :, 1]).argmin(1)
    return np.array([np.mean(e - cones[k, 0]), np.mean(n - cones[k, 1])])


class RefineTest(unittest.TestCase):
    def test_refine_pulls_the_laps_together(self):
        rng = np.random.default_rng(4)
        cones, s = laps(rng)
        w = np.ones(len(s["e"]))
        before = sighting_error(cones, s["e"], s["n"])
        e, n, _ = refine.refine(s["e"], s["n"], s["ae"], s["an"], s["t"], w)
        after = sighting_error(cones, e, n)
        self.assertGreater(before, 0.15)
        self.assertLess(after, 0.09)                 # the noise floor is 0.05 m on each axis: 0.071 m
        self.assertEqual(len(peaks(e, n, w)[0]), len(cones))
        # The map stays where the mean pose error put it: no drift of its own.
        np.testing.assert_allclose(mean_offset(cones, e, n), mean_offset(cones, s["e"], s["n"]), atol=0.05)

    def test_a_lap_with_a_gps_jump_joins_the_others(self):
        rng = np.random.default_rng(5)
        cones, s = laps(rng, n_laps=5, jump=(0, 0.6, 1.6))
        w = np.ones(len(s["e"]))
        self.assertGreater(len(peaks(s["e"], s["n"], w)[0]), 1.5 * len(cones))      # the jump lap makes copies
        e, n, x = refine.refine(s["e"], s["n"], s["ae"], s["an"], s["t"], w)
        self.assertEqual(len(peaks(e, n, w)[0]), len(cones))
        self.assertLess(sighting_error(cones, e, n), 0.12)
        # The jump lap moves back, by about its jump less the mean.
        lap0 = s["t"] < 1000
        np.testing.assert_allclose(x[lap0, 1:].mean(0), [-0.6, -1.6], atol=0.4)

    def test_a_session_offset_joins_the_others(self):
        # Two laps of one session sit 1.2 m off the other three laps: two passes is not one bad lap.
        rng = np.random.default_rng(6)
        cones, s = laps(rng, n_laps=5)
        bad = s["t"] >= 3000
        for k, v in (("e", 0.9), ("n", 0.8), ("ae", 0.9), ("an", 0.8)):
            s[k] = np.where(bad, s[k] + v, s[k])
        w = np.ones(len(s["e"]))
        e, n, _ = refine.refine(s["e"], s["n"], s["ae"], s["an"], s["t"], w)
        self.assertEqual(len(peaks(e, n, w)[0]), len(cones))
        self.assertLess(sighting_error(cones, e, n), 0.12)

    def test_no_weighted_sighting_gives_no_correction(self):
        e, n = np.array([1.0, 2.0, 3.0]), np.array([0.0, 1.0, 0.0])
        ec, nc, x = refine.refine(e, n, e - 5, n, np.array([0.0, 1.0, 2.0]), np.zeros(3))
        np.testing.assert_array_equal(ec, e)
        np.testing.assert_array_equal(nc, n)
        np.testing.assert_array_equal(x, np.zeros((3, 3)))

    def test_pass_count(self):
        k = np.array([0, 0, 0, 1, 1, -1, 0])
        t = np.array([0.0, 0.1, 5.0, 0.0, 9.0, 3.0, 5.1])
        np.testing.assert_array_equal(refine.pass_count(k, t, 3), [2, 2, 0])

    def test_correct_turns_about_the_antenna(self):
        e, n = refine.correct(np.array([5.0]), np.array([0.0]), np.array([0.0]), np.array([0.0]),
                              np.array([[math.radians(10), 0.0, 0.0]]))
        self.assertAlmostEqual(float(n[0]), 5 * math.radians(10), places=6)     # linear in the turn
        e, n = refine.correct(np.array([5.0]), np.array([0.0]), np.array([0.0]), np.array([0.0]),
                              np.array([[0.0, 0.3, -0.2]]))
        self.assertAlmostEqual(float(e[0]), 5.3)
        self.assertAlmostEqual(float(n[0]), -0.2)

    def test_window_shift(self):
        t = np.array([0.0, 1.0, 50.0])
        x = np.array([[0, 0.2, 0.0], [0, 0.4, 0.0], [0, 1.0, 1.0]])
        de, dn = refine.window_shift(t, x, np.array([0.5, 20.0, 50.0]))
        np.testing.assert_allclose(de, [0.3, 0.0, 1.0])
        np.testing.assert_allclose(dn, [0.0, 0.0, 1.0])


if __name__ == "__main__":
    unittest.main()
