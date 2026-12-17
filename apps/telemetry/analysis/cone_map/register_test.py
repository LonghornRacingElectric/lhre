import unittest

import numpy as np

from cone_map import register


def texture(h, w, seed=0):
    rng = np.random.default_rng(seed)
    a = rng.random((h // 4 + 2, w // 4 + 2))
    return np.kron(a, np.ones((4, 4)))[:h, :w] * 200 + rng.random((h, w)) * 10


class RegisterTest(unittest.TestCase):
    def test_finds_a_whole_pixel_shift(self):
        img = texture(200, 300)
        tpl = img[60:120, 80:200]
        m = 20
        for du, dv in ((0, 0), (7, -5), (-13, 11)):
            patch = img[60 - m - dv:120 + m - dv, 80 - m - du:200 + m - du]
            # The template content sits du, dv from the patch centre... in the opposite sense of the cut.
            u, v, s = register.ncc_shift(patch, tpl)
            self.assertAlmostEqual(u, du, delta=0.2)
            self.assertAlmostEqual(v, dv, delta=0.2)
            self.assertGreater(s, 0.99)

    def test_sub_pixel(self):
        img = texture(200, 300, seed=3)
        xs = np.arange(300) + 0.4                                    # shift the image 0.4 px left
        shifted = np.array([np.interp(xs, np.arange(300), r) for r in img])
        tpl = img[60:120, 80:200]
        patch = shifted[40:140, 60:220]
        u, v, _ = register.ncc_shift(patch, tpl)
        self.assertAlmostEqual(u, -0.4, delta=0.15)
        self.assertAlmostEqual(v, 0.0, delta=0.15)

    def test_flat_template_scores_zero(self):
        self.assertEqual(register.ncc_shift(np.ones((30, 30)), np.ones((10, 10))), (0.0, 0.0, 0.0))

    def test_warp_gray_identity_and_shift(self):
        rgb = np.zeros((50, 60, 3), np.uint8)
        rgb[..., 1] = np.arange(60)[None, :]
        g = register.warp_gray(rgb, np.eye(3), 10, 5, 20, 8)
        np.testing.assert_allclose(g[0], 0.587 * np.arange(10, 30), atol=1e-3)
        shift = np.array([[1, 0, 2.5], [0, 1, 0], [0, 0, 1.0]])           # sample 2.5 px to the right
        g2 = register.warp_gray(rgb, shift, 10, 5, 20, 8)
        np.testing.assert_allclose(g2[0], 0.587 * (np.arange(10, 30) + 2.5), atol=1e-3)


if __name__ == "__main__":
    unittest.main()
