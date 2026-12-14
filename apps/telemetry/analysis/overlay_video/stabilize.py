"""Undo GoPro HyperSmooth with the IORI stream, for a view that stays fixed to the car.

GoPro writes two quaternion streams, one sample per video frame:

- CORI, the camera orientation: the gyro integrated from the start of the
  clip. It drifts about 0.16 deg/s when the camera is still.
- IORI, the image orientation against the camera body. It is the rotation
  that HyperSmooth applied to the frame. It is the identity when the
  camera does not move.

Both are (w, x, y, z) in the camera axes: x right, y up and z back, so the
lens looks along -z. A frame turned back by IORI shows the car's nose at
one place, as a camera with no stabilization would. On 12/08 (HERO10 Black,
Linear lens, 2704 x 1520 px) the nose then stays within about 2 deg of its
place. The stabilized frame moves it up to 20 deg.

The frame keeps its size. The parts of the view that HyperSmooth cropped
away come out black.
"""

import numpy as np

# OpenCV camera axes (x right, y down, z forward) to GoPro camera axes
# (x right, y up, z back). The matrix is its own inverse.
_FLIP = np.diag([1.0, -1.0, -1.0])


def rotation(q):
    """The 3 x 3 rotation matrix of a (w, x, y, z) quaternion. The quaternion need not be unit length."""
    w, x, y, z = np.asarray(q, float) / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                     [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                     [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


def angle_deg(q):
    """The total rotation angle of a quaternion, in deg."""
    q = np.asarray(q, float) / np.linalg.norm(q)
    return float(np.degrees(2 * np.arcsin(min(1.0, float(np.linalg.norm(q[1:]))))))


def undo_homography(q, focal_px, size):
    """The 3 x 3 map from a pixel of the car-fixed view to the pixel of the stabilized frame that shows it.

    q: the IORI quaternion of the frame. focal_px: the focal length at this frame size, in px.
    size: (width, height) of the frame in px. The pinhole model fits only a GoPro Linear lens.
    """
    w, h = size
    k = np.array([[focal_px, 0.0, w / 2], [0.0, focal_px, h / 2], [0.0, 0.0, 1.0]])
    m = k @ _FLIP @ rotation(q).T @ _FLIP @ np.linalg.inv(k)
    return m / m[2, 2]


def pil_coeffs(m):
    """The 8 coefficients of PIL's Image.transform(..., Image.PERSPECTIVE, ...) for an output-to-input map."""
    return tuple(float(v) for v in np.asarray(m, float).ravel()[:8])


def sample_index(sample_t, t):
    """The index of the IORI sample for a frame that starts at clip time t.

    gopro.parse puts each sample at the middle of its frame. So the sample of
    a frame sits half a sample period after the frame's start.
    """
    sample_t = np.asarray(sample_t, float)
    half = 0.5 * float(np.median(np.diff(sample_t))) if len(sample_t) > 1 else 0.0
    k = int(np.searchsorted(sample_t, t + half))
    if k >= len(sample_t):
        return len(sample_t) - 1
    if k > 0 and abs(sample_t[k - 1] - (t + half)) <= abs(sample_t[k] - (t + half)):
        return k - 1
    return k
