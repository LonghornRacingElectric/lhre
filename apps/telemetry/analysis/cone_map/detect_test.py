import unittest

import numpy as np

from cone_map import detect

ORANGE = (240, 110, 30)
RED_PAINT = (200, 30, 35)
COPPER = (170, 110, 80)        # the car's livery: orange hue, low saturation
GREY = (120, 120, 118)


def cone(img, x, y_top, y_base, half_base, color=ORANGE):
    """A filled triangle with its tip at (x, y_top) and its base on row y_base."""
    for y in range(y_top, y_base + 1):
        half = int(round(half_base * (y - y_top) / max(y_base - y_top, 1)))
        img[y, x - half:x + half + 1] = color


class DetectTest(unittest.TestCase):
    def frame(self):
        img = np.zeros((120, 200, 3), np.uint8)
        img[:] = GREY
        cone(img, 40, 20, 70, 12)
        cone(img, 140, 50, 90, 9)
        img[100:110, 10:60] = RED_PAINT
        img[100:115, 120:180] = COPPER
        return img

    def test_mask_keeps_cone_orange_only(self):
        m = detect.orange_mask(self.frame())
        self.assertTrue(m[60, 40] and m[85, 140])
        self.assertFalse(m[105, 30])          # red paint
        self.assertFalse(m[105, 150])         # copper livery
        self.assertFalse(m[5, 5])

    def test_blobs_give_base_and_top(self):
        found = sorted(detect.blobs(detect.orange_mask(self.frame())), key=lambda b: b.x0)
        self.assertEqual(len(found), 2)
        a, b = found
        self.assertEqual((a.y0, a.y1), (20, 70))
        self.assertAlmostEqual(a.base_u, 40.0, places=6)
        self.assertAlmostEqual(a.top_u, 40.0, places=6)
        self.assertEqual(a.width, 25)
        self.assertEqual((b.y0, b.y1), (50, 90))

    def test_a_band_does_not_split_a_cone(self):
        img = self.frame()
        img[40:43, 20:60] = (250, 250, 250)                # a white reflective band across the first cone
        found = detect.blobs(detect.orange_mask(img))
        self.assertEqual(len(found), 2)

    def test_a_band_that_leaves_a_small_tip_does_not_lose_it(self):
        # A far cone 10 rows high: the band on rows 103 to 105 leaves a tip of 5 px, under min_area. Without the
        # tip, the base alone is 5 rows high, too low for process.MIN_PX_H.
        img = np.zeros((130, 200, 3), np.uint8)
        img[:] = GREY
        cone(img, 100, 100, 110, 3)
        img[103:106, 90:110] = (250, 250, 250)
        (b,) = detect.blobs(detect.orange_mask(img))
        self.assertEqual((b.y0, b.y1), (100, 110))
        # A small part with no large part next to it is still dropped.
        img[20:22, 20:22] = ORANGE
        self.assertEqual(len(detect.blobs(detect.orange_mask(img))), 1)

    def test_low_centroid_leans_toward_a_tipped_cone(self):
        img = np.zeros((120, 200, 3), np.uint8)
        img[:] = GREY
        cone(img, 100, 30, 90, 14)
        img[80:91, 114:150] = ORANGE                        # a tipped cone to the right of the base
        (b,) = detect.blobs(detect.orange_mask(img))
        self.assertGreater(b.low_u, b.top_u + 5)

    def test_runs_are_four_connected(self):
        m = np.zeros((4, 4), bool)
        m[0, 0] = m[1, 1] = True                            # touch only at a corner
        row, c0, c1 = detect.runs(m)
        self.assertEqual(len(set(detect.label_runs(row, c0, c1))), 2)
        m[0, 1] = True
        row, c0, c1 = detect.runs(m)
        self.assertEqual(len(set(detect.label_runs(row, c0, c1))), 1)

    def test_small_blobs_are_dropped(self):
        m = np.zeros((10, 10), bool)
        m[2:4, 2:4] = True
        self.assertEqual(detect.blobs(m, min_area=5), [])
        self.assertEqual(len(detect.blobs(m, min_area=4)), 1)

    def test_inside_polygon(self):
        sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
        np.testing.assert_array_equal(detect.inside_polygon([5, 15, -1, 9.9], [5, 5, 5, 0.1], sq),
                                      [True, False, False, True])


    def test_colour_and_paint(self):
        rgb = np.zeros((40, 60, 3), np.uint8)
        rgb[5:25, 5:15] = (250, 100, 20)       # cone orange: hue about 18 deg, value 0.98
        rgb[30:34, 20:58] = (140, 40, 30)      # ground paint: hue about 5.5 deg, value 0.55
        hue, sat, val, red = detect.hsv(rgb)
        mask = detect.orange_mask(rgb, hsv_=(hue, sat, val, red))
        found = sorted(detect.blobs(mask), key=lambda b: b.y0)
        self.assertEqual(len(found), 2)
        h0, v0 = detect.colour(hue, val, mask, found[0])
        h1, v1 = detect.colour(hue, val, mask, found[1])
        self.assertAlmostEqual(v0, 250 / 255, places=3)
        self.assertFalse(detect.paint_like(h0, v0))
        self.assertTrue(detect.paint_like(h1, v1))
        np.testing.assert_array_equal(detect.paint_like([12.0, 12.0, 6.0], [0.9, 0.6, 0.9]), [False, True, True])


if __name__ == "__main__":
    unittest.main()
