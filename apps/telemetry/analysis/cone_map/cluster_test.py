import unittest

import numpy as np

from cone_map import cluster

CONES = np.array([[0.0, 0.0], [0.45, 0.0], [5.0, 3.0]])     # the first two are a pointer pair, 0.45 m apart


def sightings(rng, per_pass=20, passes=3, noise=0.07):
    e, n, t = [], [], []
    for p in range(passes):
        for c in CONES:
            e.append(c[0] + noise * rng.standard_normal(per_pass))
            n.append(c[1] + noise * rng.standard_normal(per_pass))
            t.append(100.0 * p + np.linspace(0, 1, per_pass))
    return np.concatenate(e), np.concatenate(n), np.concatenate(t)


class ClusterTest(unittest.TestCase):
    def test_no_points_give_no_peaks(self):
        pe, pn, pw = cluster.peaks(np.array([]), np.array([]), np.array([]))
        self.assertEqual((len(pe), len(pn), len(pw)), (0, 0, 0))

    def test_peaks_split_close_cones(self):
        e, n, _ = sightings(np.random.default_rng(1))
        pe, pn, pw = cluster.peaks(e, n, min_weight=5)
        found = sorted(zip(pe.round(1), pn.round(1), strict=True))
        self.assertEqual(len(found), 3)
        for (x, y), c in zip(found, sorted(map(tuple, CONES)), strict=True):
            self.assertLess(np.hypot(x - c[0], y - c[1]), 0.08)
        self.assertTrue((pw > 20).all())

    def test_noise_below_the_threshold_is_not_a_cone(self):
        pe, _, _ = cluster.peaks(np.array([10.0, 20.0]), np.array([0.0, 0.0]), min_weight=3)
        self.assertEqual(len(pe), 0)

    def test_assign_and_summarize(self):
        e, n, t = sightings(np.random.default_rng(2))
        pe, pn = CONES[:, 0], CONES[:, 1]
        lab = cluster.assign(np.r_[e, 50.0], np.r_[n, 50.0], pe, pn, radius=0.3)
        self.assertEqual(lab[-1], -1)
        st = cluster.summarize(e, n, t, lab[:-1], 3)
        for s, c in zip(st, CONES, strict=True):
            self.assertEqual(s["passes"], 3)
            self.assertEqual(s["sightings"], 60)
            self.assertLess(np.hypot(s["e"] - c[0], s["n"] - c[1]), 0.05)
            self.assertLess(s["spread_m"], 0.06)

    def test_passes_split_at_gaps(self):
        np.testing.assert_array_equal(cluster.passes([0.0, 0.5, 9.0, 1.0, 9.2]), [0, 0, 1, 0, 1])

    def test_blur_keeps_the_sum(self):
        g = np.zeros((30, 30))
        g[15, 15] = 1.0
        b = cluster.blur(g, 2.0)
        self.assertAlmostEqual(b.sum(), 1.0, places=9)
        self.assertEqual(np.unravel_index(np.argmax(b), b.shape), (15, 15))


if __name__ == "__main__":
    unittest.main()
