"""Orange cone blobs in a video frame, with numpy only.

A cone is a connected region of saturated orange pixels. The detector
thresholds hue, saturation and value, joins the pixel runs of each row into
regions, and joins regions that one bright or dark band splits. It reports
the lowest pixel of each region as the cone's base, because the cone stands
on the ground there.
"""

from dataclasses import dataclass

import numpy as np

# Traffic-cone orange on 12/08/2026 under cloud: hue 5 to 35 deg, saturation 0.55 or more, value 0.40 or more.
# The car's copper livery is below 0.55 saturation.
HUE_DEG = (5.0, 35.0)
SAT_MIN = 0.55
VAL_MIN = 0.40
# The red ground paint passes the pixel rule. Its blobs are darker and redder than a cone: on 12/08/2026 their
# median value was 0.47 to 0.63 and their median hue 5.5 to 9 deg. A cone's was 0.81 to 1.0 and 8.9 to 14 deg.
PAINT_VAL_MAX = 0.70
PAINT_HUE_MAX = 7.5


@dataclass
class Blob:
    area: int
    x0: int
    x1: int          # inclusive
    y0: int          # top row
    y1: int          # bottom row (the base)
    base_u: float    # mean column of the bottom rows
    top_u: float     # mean column of the top rows
    low_u: float = float("nan")    # mean column of the pixels in the bottom quarter of the blob

    @property
    def width(self):
        return self.x1 - self.x0 + 1

    @property
    def height(self):
        return self.y1 - self.y0 + 1


def hsv(rgb):
    """Hue (deg), saturation and value of an RGB uint8 image, and a flag for red as the largest channel over blue.

    The hue is right only where the flag is set: 0 deg to 60 deg, red to yellow.
    """
    a = np.asarray(rgb, np.float32) / 255.0
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    mx, mn = a.max(-1), a.min(-1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    hue = 60.0 * (g - b) / np.maximum(mx - mn, 1e-6)
    return hue, sat, mx, (r >= mx) & (g > b)


def orange_mask(rgb, hue_deg=HUE_DEG, sat_min=SAT_MIN, val_min=VAL_MIN, hsv_=None):
    """Boolean mask of orange pixels in an (h, w, 3) RGB uint8 image. hsv_: the hsv() of rgb, if known."""
    hue, sat, val, red = hsv(rgb) if hsv_ is None else hsv_
    return red & (hue >= hue_deg[0]) & (hue <= hue_deg[1]) & (sat >= sat_min) & (val >= val_min)


def colour(hue, val, mask, blob):
    """The median hue (deg) and value of the mask pixels in a blob's box."""
    sl = (slice(blob.y0, blob.y1 + 1), slice(blob.x0, blob.x1 + 1))
    m = mask[sl]
    if not m.any():
        return float("nan"), float("nan")
    return float(np.median(hue[sl][m])), float(np.median(val[sl][m]))


def paint_like(hue_med, val_med):
    """True for blobs with the colour of the red ground paint, not of a cone."""
    hue_med, val_med = np.asarray(hue_med, float), np.asarray(val_med, float)
    return (val_med < PAINT_VAL_MAX) | (hue_med < PAINT_HUE_MAX)


def runs(mask):
    """Horizontal runs of True: arrays (row, first column, last column)."""
    m = np.asarray(mask, bool)
    pad = np.zeros((m.shape[0], m.shape[1] + 2), np.int8)
    pad[:, 1:-1] = m
    d = np.diff(pad, axis=1)
    rs, cs = np.nonzero(d == 1)
    re, ce = np.nonzero(d == -1)
    return rs, cs, ce - 1        # np.nonzero is row-major, so starts and ends pair up in order


def _find(parent, i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def label_runs(row, c0, c1):
    """A component label for each run. Runs in adjacent rows that share a column join (4-connected)."""
    n = len(row)
    parent = list(range(n))
    starts = np.searchsorted(row, np.arange(row.max() + 2)) if n else np.zeros(1, int)
    for i in range(n):
        r = row[i]
        if r == 0:
            continue
        a, b = starts[r - 1], starts[r]
        for j in range(a, b):
            if c0[j] <= c1[i] and c0[i] <= c1[j]:
                ri, rj = _find(parent, i), _find(parent, j)
                if ri != rj:
                    parent[max(ri, rj)] = min(ri, rj)
    return np.array([_find(parent, i) for i in range(n)], int)


def blobs(mask, min_area=12, edge_rows=2):
    """The orange regions of a mask as Blobs. edge_rows: how many rows at the top and bottom give the column."""
    row, c0, c1 = runs(mask)
    if not len(row):
        return []
    lab = label_runs(row, c0, c1)
    out = []
    for k in np.unique(lab):
        sel = lab == k
        rr, a, b = row[sel], c0[sel], c1[sel]
        length = b - a + 1
        area = int(length.sum())
        mid = (a + b) / 2.0
        y0, y1 = int(rr.min()), int(rr.max())
        bot, top = rr >= y1 - edge_rows + 1, rr <= y0 + edge_rows - 1
        low = rr >= y1 - max(edge_rows, (y1 - y0 + 1) // 4) + 1
        out.append(Blob(area, int(a.min()), int(b.max()), y0, y1,
                        float(np.average(mid[bot], weights=length[bot])),
                        float(np.average(mid[top], weights=length[top])),
                        float(np.average(mid[low], weights=length[low]))))
    # A band across a small cone can leave a tip under min_area. Keep a small part only where it can join a
    # large one, merge, and then drop what is still small.
    big = [b for b in out if b.area >= min_area]
    small = [b for b in out if b.area < min_area and any(_touches(b, c) for c in big)]
    return [b for b in merge_split(big + small) if b.area >= min_area]


def _touches(a, b, gap_rows=4):
    """True when merge_split could join a and b: one just above the other, with columns that overlap."""
    upper, lower = (a, b) if a.y0 <= b.y0 else (b, a)
    return 0 <= lower.y0 - upper.y1 <= gap_rows and lower.x0 <= upper.x1 and upper.x0 <= lower.x1


def merge_split(found, gap_rows=4):
    """Join a blob with the blob just below it when their columns overlap, as a cone that a band splits."""
    found = sorted(found, key=lambda b: b.y0)
    merged = True
    while merged:
        merged = False
        for i, a in enumerate(found):
            for j in range(i + 1, len(found)):
                b = found[j]
                if 0 <= b.y0 - a.y1 <= gap_rows and b.x0 <= a.x1 and a.x0 <= b.x1:
                    found[i] = Blob(a.area + b.area, min(a.x0, b.x0), max(a.x1, b.x1), a.y0, b.y1, b.base_u, a.top_u,
                                    b.low_u)
                    del found[j]
                    merged = True
                    break
            if merged:
                break
    return found


def inside_polygon(x, y, poly):
    """True for points (x, y) inside a polygon [(x, y), ...] (even-odd rule)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    px, py = np.asarray(poly, float).T
    inside = np.zeros(np.broadcast(x, y).shape, bool)
    j = len(px) - 1
    for i in range(len(px)):
        cross = (py[i] > y) != (py[j] > y)
        xint = (px[j] - px[i]) * (y - py[i]) / np.where(py[j] != py[i], py[j] - py[i], 1) + px[i]
        inside ^= cross & (x < xint)
        j = i
    return inside
