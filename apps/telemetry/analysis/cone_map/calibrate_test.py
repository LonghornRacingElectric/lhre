"""The fit on a synthetic drive with a known camera error: pitch, yaw or lens height."""

import math
import unittest

import numpy as np

from cone_map import calibrate
from cone_map import camera as cam

UP = (0.0, math.cos(math.radians(21.5)), math.sin(math.radians(21.5)))


def synthetic(true_params, rng):
    c = cam.Camera(up_cam=UP, size=(1352, 760), lens_xyz=(-1.0, 0.0, 1.2), antenna_xy=(-1.2, 0.0))
    t = np.arange(0, 30, 0.05)
    # The car weaves east at 10 m/s between two rows of cones.
    track_e, track_n = 10 * t, 2.0 * np.sin(2 * np.pi * t / 6)
    head = np.arctan2(np.gradient(track_n, t), np.gradient(track_e, t))
    track = (t, track_e, track_n, t, head)
    cones = np.array([[x, y] for x in np.arange(20, 290, 7.0) for y in (-3.5, 3.5)])
    cols = {k: [] for k in ("u", "v", "t", "ax", "ay")}
    for ti in t[::3]:
        pose = (np.interp(ti, t, track_e), np.interp(ti, t, track_n), np.interp(ti, t, head))
        u, v, inside = calibrate.pixels(c, true_params, pose, 0.0, 0.0, cones[:, 0], cones[:, 1])
        sel = inside & (np.abs(u - 676) < 600)
        for k, val in (("u", u[sel]), ("v", v[sel])):
            cols[k].append(val + 0.3 * rng.standard_normal(sel.sum()))
        for k in ("t", "ax", "ay"):
            cols[k].append(np.full(sel.sum(), ti if k == "t" else 0.0))
    return c, {k: np.concatenate(v) for k, v in cols.items()}, track, cones


class CalibrateTest(unittest.TestCase):
    def test_pixels_and_project_agree(self):
        p = calibrate.Params(pitch_deg=1.0, roll_deg=-0.5, yaw_deg=0.7)
        c, sight, track, cones = synthetic(p, np.random.default_rng(0))
        e, n, rng = calibrate.project(c, sight, track, p)
        d = np.min(np.hypot(e[:, None] - cones[None, :, 0], n[:, None] - cones[None, :, 1]), axis=1)
        near = rng < 9
        self.assertLess(np.median(d[near]), 0.05)

    def test_fit_recovers_a_pitch_error(self):
        truth = calibrate.Params(pitch_deg=1.5)
        c, sight, track, _ = synthetic(truth, np.random.default_rng(1))
        fitted, best = calibrate.fit(c, sight, track, fixed=("roll_deg", "pitch_per_mps2", "roll_per_mps2", "dt_s"))
        self.assertAlmostEqual(fitted.pitch_deg, 1.5, delta=0.25)
        e0, n0, r0 = calibrate.project(c, sight, track, calibrate.Params())
        self.assertGreater(best, calibrate.sharpness(e0, n0, calibrate.weights_for(r0)))

    def test_fit_recovers_the_lens_height(self):
        truth = calibrate.Params(height_m=1.32)
        c, sight, track, _ = synthetic(truth, np.random.default_rng(2))
        fitted, _ = calibrate.fit(c, sight, track, fixed=("pitch_deg", "roll_deg", "pitch_per_mps2", "roll_per_mps2",
                                                          "dt_s", "focal_scale"))
        self.assertAlmostEqual(fitted.height_m, 1.32, delta=0.04)

    def test_fit_recovers_a_yaw_error(self):
        truth = calibrate.Params(yaw_deg=-1.5)
        c, sight, track, _ = synthetic(truth, np.random.default_rng(3))
        fitted, _ = calibrate.fit(c, sight, track, fixed=("pitch_deg", "roll_deg", "pitch_per_mps2", "roll_per_mps2",
                                                          "dt_s", "height_m", "focal_scale"))
        self.assertAlmostEqual(fitted.yaw_deg, -1.5, delta=0.25)

    def test_acceleration_terms_and_the_time_shift(self):
        c = cam.Camera(up_cam=UP, size=(1352, 760), lens_xyz=(-1.0, 0.0, 1.2), antenna_xy=(-1.2, 0.0))
        u, v = np.array([300.0, 676.0, 1000.0]), np.array([500.0, 600.0, 450.0])
        moving = {"u": u, "v": v, "ax": np.full(3, 2.0), "ay": np.full(3, -3.0), "t": np.full(3, 4.0)}
        still = dict(moving, ax=np.zeros(3), ay=np.zeros(3))
        # 0.2 deg per m/s^2 at 2 m/s^2 is a pitch of 0.4 deg. 0.1 deg per m/s^2 at -3 m/s^2 is a roll of -0.3 deg.
        got = calibrate.rays(c, moving, calibrate.Params(pitch_per_mps2=0.2, roll_per_mps2=0.1))
        want = calibrate.rays(c, still, calibrate.Params(pitch_deg=0.4, roll_deg=-0.3))
        np.testing.assert_allclose(got, want, atol=1e-12)
        self.assertGreater(np.abs(got - calibrate.rays(c, still, calibrate.Params())).max(), 1e-4)
        # dt_s reads the pose dt_s later.
        tt = np.arange(0, 10, 0.1)
        track = (tt, 10 * tt, 0.5 * tt ** 2, tt, 0.05 * tt)
        pe, pn, ph = calibrate.poses(moving, track, calibrate.Params(dt_s=0.15))
        np.testing.assert_allclose([pe[0], pn[0], ph[0]], [41.5, 0.5 * 4.15 ** 2, 0.2075], atol=0.01)

    def test_motion_on_a_short_track(self):
        # A track of 2 fixes: the 0.3 s smoothing must not make the speed longer than the track.
        ax, ay = calibrate.motion([0.0, 0.1], [0.0, 1.0], [0.0, 0.0], [0.0, 0.1], [0.0, 0.0], [0.05])
        self.assertTrue(np.isfinite(ax).all() and np.isfinite(ay).all())
        ax, ay = calibrate.motion([0.0], [0.0], [0.0], [0.0], [0.0], [0.0, 1.0])
        np.testing.assert_array_equal(ax, [0.0, 0.0])
        # 3 fixes at a constant 10 m/s: the smoothing must keep the speed constant at both ends.
        ax, ay = calibrate.motion([0.0, 0.1, 0.2], [0.0, 1.0, 2.0], [0.0] * 3, [0.0, 0.1, 0.2], [0.0] * 3,
                                  [0.0, 0.1, 0.2])
        np.testing.assert_allclose(ax, [0.0, 0.0, 0.0], atol=1e-9)
        # A long track: 1 m/s^2 east in a straight line.
        t = np.arange(0, 20, 0.1)
        ax, ay = calibrate.motion(t, 0.5 * t ** 2 + 5 * t, 0 * t, t, 0 * t, [10.0])
        self.assertAlmostEqual(float(ax[0]), 1.0, delta=0.05)
        self.assertAlmostEqual(float(ay[0]), 0.0, delta=1e-9)

    def test_weights(self):
        np.testing.assert_allclose(calibrate.weights_for([1.0, 3.0, 8.0, 12.0]), [0, 1, 0.25, 0])


if __name__ == "__main__":
    unittest.main()
