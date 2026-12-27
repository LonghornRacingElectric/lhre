"""Hermetic tests: synthetic steering traces through the forward model."""

import csv
import io
import os
import re
import tempfile
import unittest
from contextlib import redirect_stdout

import numpy as np

from orion_steering import cli, steering as st

DT = 0.05                                   # the logger stores 20 Hz
ELECTRICAL_ZERO = st.CLAMP_LOGGED + st.SENSOR_TURN_DEG   # theta where the sensor jumps 4.5 V <-> 0.5 V
TOL = 0.01                                  # quantization is 0.004 deg


def drive_trace(seed, seconds=120.0):
    """Lock-to-lock steering with rates up to about 700 deg/s, clipped at lock."""
    rng = np.random.default_rng(seed)
    t = np.arange(0, seconds, DT)
    th = np.full(len(t), 245.0)
    for _ in range(8):
        f = rng.uniform(0.05, 0.6)
        th += rng.uniform(10, 45) * np.sin(2 * np.pi * f * t + rng.uniform(0, 2 * np.pi))
    return t, np.clip(th, *st.ORION_LOCK_DEG)


def clamp_at_electrical_zero(theta, logged):
    """The sensor leaves 0.5-4.5 V as it passes its own zero, so the VCU logs the clamp code."""
    out = logged.copy()
    cross = np.flatnonzero(np.diff(np.sign(theta - ELECTRICAL_ZERO)) != 0)
    out[cross + 1] = st.CLAMP_LOGGED
    return out


class ForwardModelTest(unittest.TestCase):
    def test_constants_match_the_logged_data(self):
        self.assertAlmostEqual(st.CLAMP_LOGGED, -115.416, places=6)
        self.assertAlmostEqual(st.SPAN16_DEG, 262.144)
        self.assertAlmostEqual(st.SENSOR_TURN_DEG, 370.9677, places=3)
        # Logged values jump between these edges when the sensor turn wraps.
        self.assertAlmostEqual(float(st.logged_from_theta(st.ANGLE_HI - 1e-3)), -80.792, places=2)
        self.assertAlmostEqual(float(st.logged_from_theta(st.ANGLE_HI + 1e-3)), 72.532, places=2)

    def test_forward_model_is_periodic_in_one_sensor_turn(self):
        th = np.linspace(0, 400, 4001)
        np.testing.assert_allclose(st.logged_from_theta(th), st.logged_from_theta(th + st.SENSOR_TURN_DEG), atol=TOL)

    def test_every_logged_value_lists_its_angle(self):
        for th in np.linspace(st.WINDOW_LO_DEG, st.WINDOW_LO_DEG + st.SENSOR_TURN_DEG - 0.01, 2000):
            c = st.candidates(float(st.logged_from_theta(th)), st.WINDOW_LO_DEG, st.WINDOW_LO_DEG + st.SENSOR_TURN_DEG)
            self.assertLess(np.min(np.abs(c - th)), TOL, th)
            # The other candidates are a full int16 wrap or the 108.8 deg difference away.
            others = np.sort(np.abs(c - th))[1:]
            self.assertTrue(np.all(others > 100), (th, c))


class UnwrapTest(unittest.TestCase):
    def check(self, t, theta, logged, **kw):
        u = st.unwrap(t, logged, **kw)
        ok = u.status == "ok"
        err = np.abs(u.theta[ok] - theta[ok])
        self.assertLess(err.max(), TOL, f"worst at t={t[ok][np.argmax(err)]:.2f} s")
        return u

    def test_random_drives_are_recovered(self):
        for seed in (1, 2, 3, 4):
            t, th = drive_trace(seed)
            logged = clamp_at_electrical_zero(th, st.logged_from_theta(th))
            u = self.check(t, th, logged)
            self.assertGreater(np.mean(u.status == "ok"), 0.9)
            self.assertEqual(np.sum(u.status == "glitch"), 0)

    def test_fast_steps_near_the_limit(self):
        # The candidates sit 108.8 deg apart, so one step may be up to about
        # half that: 54 deg in 50 ms is 1080 deg/s.
        levels = np.arange(125.0, 366.0, 54.0)
        th = np.repeat(np.r_[levels, levels[::-1]], 10)
        self.check(np.arange(len(th)) * DT, th, st.logged_from_theta(th))

    def test_fast_sweeps_through_every_wrap(self):
        # A sustained sweep at 35 deg per sample (700 deg/s), lock to lock and back.
        up = np.arange(125.0, 366.0, 35.0)
        th = np.r_[up, up[::-1], up, up[::-1]]
        self.check(np.arange(len(th)) * DT, th, st.logged_from_theta(th))

    def test_faster_sweeps_can_pick_the_other_branch(self):
        # Pins the documented limit: at 50 deg per sample sustained, skipping
        # samples as glitches is cheaper than the true path.
        up = np.arange(125.0, 366.0, 50.0)
        th = np.r_[up, up[::-1], up, up[::-1]]
        u = st.unwrap(np.arange(len(th)) * DT, st.logged_from_theta(th))
        ok = u.status == "ok"
        self.assertGreater(np.abs(u.theta[ok] - th[ok]).max(), 100)

    def test_clamp_runs(self):
        # Hold near the sensor zero with 1 s clamp runs while the column moves 30 deg.
        t = np.arange(0, 30, DT)
        th = 245 + 30 * np.sin(2 * np.pi * 0.1 * t)
        logged = st.logged_from_theta(th)
        for start in (60, 200, 400):
            logged[start:start + 20] = st.CLAMP_LOGGED
        u = self.check(t, th, logged)
        self.assertEqual(np.sum(u.status == "clamp"), 60)

    def test_wraps_at_full_lock(self):
        # Right lock (theta 119) sits 12 deg below the int16 wrap at 131.07.
        # Left lock (theta 371) logs near 0. Jitter at each lock, then swing across.
        rng = np.random.default_rng(7)
        seg = [np.full(40, 371.0) - np.abs(rng.normal(0, 1.5, 40)),
               np.linspace(371, 119, 12),
               119 + np.abs(rng.normal(0, 8, 60)),
               np.linspace(119, 371, 12),
               np.full(40, 371.0) - np.abs(rng.normal(0, 1.5, 40))]
        th = np.concatenate(seg)
        t = np.arange(len(th)) * DT
        logged = st.logged_from_theta(th)
        self.assertGreater(np.sum(np.abs(np.diff(logged)) > 131), 10)   # many int16 wraps at right lock
        self.check(t, th, logged)

    def test_single_glitches_are_skipped(self):
        t, th = drive_trace(11, 40)
        logged = st.logged_from_theta(th)
        bad = [100, 333, 517]
        # Every candidate of these values is at least 70 deg from the truth.
        logged[bad] = st.logged_from_theta(th[bad] + 185.0)
        u = self.check(t, th, logged)
        self.assertTrue(all(u.status[i] == "glitch" for i in bad), u.status[bad])

    def test_a_glitch_with_one_candidate_does_not_read_as_zero(self):
        # Samples can have one or two candidates. Here 0 deg is the true angle, and the glitch at 60 deg has
        # one candidate only. The path must leave the glitch out, not give it a second candidate at 0 deg.
        theta = np.r_[np.linspace(100, 0, 100), np.zeros(100)]
        logged = st.logged_from_theta(theta)
        logged[150] = 60.0
        u = st.unwrap(np.arange(200) * 0.05, logged, window_lo=-180.0)
        self.assertEqual(u.status[150], "glitch")
        self.assertTrue(np.isnan(u.theta[150]))
        good = np.arange(200) != 150
        np.testing.assert_allclose(u.theta[good], theta[good], atol=0.01)

    def test_long_parked_clamp_is_reported_unsure(self):
        # 60 s of clamp code while parked, and the column moved 95 deg meanwhile.
        th = np.r_[np.full(40, 245.0), np.full(1200, 245.0), np.full(40, 150.0)]
        t = np.arange(len(th)) * DT
        logged = st.logged_from_theta(th)
        logged[40:1240] = st.CLAMP_LOGGED
        u = st.unwrap(t, logged)
        # Continuity cannot carry over 60 s. Both candidates (150 and 258.8)
        # cost about the same, and the margin says so.
        self.assertTrue(np.min(np.abs(u.theta[1240] - np.array([150.0, 258.82]))) < 0.05, u.theta[1240])
        self.assertLess(u.margin[1240], 1.0)


class FitTest(unittest.TestCase):
    def synth(self, theta0=246.2, ratio=4.7, us_deg_per_g=2.0, lag=0.1, seed=5):
        rng = np.random.default_rng(seed)
        t = np.arange(0, 200, DT)
        v = 11 + 3 * np.sin(2 * np.pi * t / 37)
        r = 0.8 * np.sin(2 * np.pi * 0.23 * t) * np.cos(2 * np.pi * 0.05 * t)
        r_now = np.interp(t + lag, t, r)            # steering leads the yaw rate
        rw = np.degrees(np.arctan(st.ORION_WHEELBASE_M * r_now / v)) + us_deg_per_g / 9.81 * v * r_now
        th = theta0 + ratio * st.SENSOR_TURN_DEG / 360 * rw + rng.normal(0, 2, len(t))
        return t, th, r, v

    def test_fit_recovers_zero_ratio_and_lag(self):
        t, th, r, v = self.synth()
        f = st.fit_reference(t, th, r, v)
        self.assertAlmostEqual(f.theta0, 246.2, delta=0.5)
        self.assertAlmostEqual(f.ratio, 4.7, delta=0.1)
        self.assertAlmostEqual(f.understeer_deg_per_g, 2.0, delta=0.4)
        self.assertAlmostEqual(f.lag_s, 0.1, delta=0.03)
        self.assertGreater(f.within_20_deg, 0.99)

    def test_fit_counts_the_samples_it_kept(self):
        t, th, r, v = self.synth()
        off = np.random.default_rng(8).random(len(t)) < 0.2
        th = th + np.where(off, 60.0, 0.0)                 # outliers past the 40 deg trim
        f = st.fit_reference(t, th, r, v)
        self.assertAlmostEqual(f.theta0, 246.2, delta=0.5)
        self.assertAlmostEqual(f.n / f.n_in_range, 0.8, delta=0.03)
        self.assertAlmostEqual(f.within_20_deg, 0.8, delta=0.03)   # the dropped samples count against it

    def test_fit_needs_samples(self):
        t = np.arange(0, 5, DT)
        with self.assertRaises(ValueError):
            st.fit_reference(t, np.full(len(t), 246.0), np.zeros(len(t)), np.zeros(len(t)))

    def test_fit_needs_spread_in_speed_and_yaw_rate(self):
        # One constant circle gives one equation for three unknowns. lstsq would
        # return its minimum-norm answer (theta0 about 6 deg) as the zero.
        t = np.arange(12) * DT
        theta = 246.2 + 4.7 * st.SENSOR_TURN_DEG / 360 * (
            np.degrees(np.arctan(st.ORION_WHEELBASE_M * 0.5 / 10)) + 2.0 / 9.81 * 10 * 0.5)
        with self.assertRaises(ValueError):
            st.fit_reference(t, np.full(12, theta), np.full(12, 0.5), np.full(12, 10.0), lags_s=[0.0])

    def test_fit_rejects_a_lag_that_trims_every_sample(self):
        # The first fit leaves every residual at +/-100 deg, so the 40 deg trim
        # keeps nothing. That lag must not give a zero.
        v, r = np.meshgrid([8.0, 12.0], [-0.5, 0.0, 0.5])
        v, r = np.repeat(v.ravel(), 2), np.repeat(r.ravel(), 2)
        theta = np.tile([150.0, 350.0], 6)
        with self.assertRaises(ValueError):
            st.fit_reference(np.arange(12) * DT, theta, r, v, lags_s=[0.0])


class CliTest(unittest.TestCase):
    def test_round_trip_with_fit(self):
        t, th, r, v = FitTest().synth(seed=9)
        th = np.clip(th, *st.ORION_LOCK_DEG)
        logged = clamp_at_electrical_zero(th, st.logged_from_theta(th))
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            src, dst = os.path.join(d, "in.csv"), os.path.join(d, "out.csv")
            with open(src, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["time_ms", "steer_col_angle", "gps_speed_kn", "yaw_rate_rad_s"])
                for row in zip(t * 1000, logged, v / cli.KNOT_MPS, r, strict=True):
                    w.writerow([f"{x:.6f}" for x in row])
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.main([src, dst, "--fit"]), 0)
            self.assertIn("fit: theta0 246.", out.getvalue())
            with open(dst, newline="") as f:
                rows = list(csv.DictReader(f))
        ok = [i for i, row in enumerate(rows) if row["status"] == "ok"]
        got = np.array([float(rows[i]["theta_deg"]) for i in ok])
        np.testing.assert_allclose(got, th[ok], atol=TOL)
        self.assertTrue(all(rows[i]["status"] == "clamp" for i in range(len(rows)) if logged[i] == st.CLAMP_LOGGED))

    def test_without_fit_the_column_angle_uses_the_zero(self):
        t, th = drive_trace(seed=4, seconds=30.0)
        logged = clamp_at_electrical_zero(th, st.logged_from_theta(th))
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            src = os.path.join(d, "in.csv")
            with open(src, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["time_ms", "steer_col_angle"])
                for row in zip(t * 1000, logged, strict=True):
                    w.writerow([f"{x:.6f}" for x in row])
            for args, theta0 in (([], st.ORION_THETA0_DEG), (["--theta0", "240"], 240.0)):
                dst = os.path.join(d, "out.csv")
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main([src, dst, *args]), 0)
                with open(dst, newline="") as f:
                    rows = list(csv.DictReader(f))
                ok = [i for i, row in enumerate(rows) if row["status"] == "ok"]
                got = np.array([float(rows[i]["column_deg"]) for i in ok])
                want = (th[ok] - theta0) * 360 / st.SENSOR_TURN_DEG
                self.assertTrue((want > 30).any() and (want < -30).any())
                np.testing.assert_allclose(got, want, atol=0.01)

    def test_column_angle_sign_and_scale(self):
        quarter = st.SENSOR_TURN_DEG / 4
        np.testing.assert_allclose(st.column_angle([246.2 + quarter, 246.2 - quarter / 2, 246.2], 246.2),
                                   [90.0, -45.0, 0.0])

    def test_blank_time_is_an_error(self):
        # A blank time sorts last and cuts the clean samples off from the end,
        # so the unwrap would call them all glitches and still exit 0.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            src = os.path.join(d, "in.csv")
            with open(src, "w") as f:
                f.write("time_ms,steer_col_angle\n")
                f.writelines(f"{50 * i},-125.0\n" for i in range(6))
                f.writelines(",-125.0\n" for _ in range(6))
            with self.assertRaises(SystemExit) as e:
                cli.main([src, os.path.join(d, "out.csv")])
            self.assertIn("line 8", str(e.exception))
            # DictReader skips a blank line, but the error still names the file line.
            with open(src, "w") as f:
                f.write("time_ms,steer_col_angle\n\n0,-125.0\n,-125.0\n")
            with self.assertRaises(SystemExit) as e:
                cli.main([src, os.path.join(d, "out.csv")])
            self.assertIn("line 4", str(e.exception))

    def test_fit_summary_counts_the_trimmed_samples(self):
        t, th, r, v = FitTest().synth(seed=9)
        # 40 s of countersteer: the steering sits 60 deg off the yaw rate, past the 40 deg trim.
        th = np.clip(th + 60 * np.clip(np.minimum(t - 40, 80 - t), 0, 1), *st.ORION_LOCK_DEG)
        logged = clamp_at_electrical_zero(th, st.logged_from_theta(th))
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            src = os.path.join(d, "in.csv")
            with open(src, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["time_ms", "steer_col_angle", "speed_mps", "yaw_rate_rad_s"])
                for row in zip(t * 1000, logged, v, r, strict=True):
                    w.writerow([f"{x:.6f}" for x in row])
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.main([src, os.path.join(d, "out.csv"), "--fit"]), 0)
        m = re.search(r"(\d+) of (\d+) samples kept after the trim", out.getvalue())
        self.assertIsNotNone(m, out.getvalue())
        kept, total = int(m.group(1)), int(m.group(2))
        self.assertLess(kept, 0.9 * total)
        self.assertGreater(kept, 0.6 * total)

    def test_missing_column_is_an_error(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            src = os.path.join(d, "in.csv")
            with open(src, "w") as f:
                f.write("time_ms,angle\n0,1\n")
            with self.assertRaises(SystemExit):
                cli.main([src, os.path.join(d, "out.csv")])


if __name__ == "__main__":
    unittest.main()
