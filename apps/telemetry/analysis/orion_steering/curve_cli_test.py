"""The steering-curve CLI on a synthetic drive with a known curve: files in a temp dir, no real data."""

import csv
import json
import math
import os
import tempfile
import unittest

import numpy as np

from orion_steering import curve, curve_cli, steering

TRUE = (3.0, 4.5, 24.0)          # lash, ratio, lock


def drive(seed=0):
    """A drive: parked 10 s, straight at 8 m/s for 10 s, then slow weaving with steering from -115 to +115 deg."""
    rng = np.random.default_rng(seed)
    t = np.arange(0.0, 220.0, 0.05)
    hand = np.where(t < 20, 0.0, 115 * np.sin(2 * np.pi * (t - 20) / 50))
    v = np.where(t < 10, 0.0, np.where(t < 20, 8.0, 3.0 + np.sin(t / 7)))
    wheel = curve.model(hand, *TRUE)
    r = v * np.tan(np.radians(wheel)) / curve.ORION_WHEELBASE_M
    v_ant = np.hypot(v - curve.ANTENNA_LEFT_M * r, curve.ANTENNA_AHEAD_M * r)
    theta = steering.ORION_THETA0_DEG + hand * steering.SENSOR_TURN_DEG / 360.0
    logged = steering.logged_from_theta(theta) + rng.normal(0, 0.01, len(t))
    return t, logged, v_ant, r, v


class CurveCliTest(unittest.TestCase):
    def test_recovers_a_known_curve(self):
        t, logged, v_ant, r, v = drive()
        t0 = 1_800_000_000.0
        with tempfile.TemporaryDirectory() as d:
            ex = os.path.join(d, "day.csv")
            with open(ex, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["time_ms", "steer_col_angle", "gps_speed_kn", "motor_speed_rpm"])
                for row in zip((t0 + t) * 1000, logged, v_ant / curve_cli.KNOT_MPS, v / 0.0063, strict=True):
                    w.writerow([f"{x:.4f}" for x in row])
            tg = np.arange(0.0, 220.0, 0.005)
            up = np.array([0.0, math.cos(0.3), math.sin(0.3)])          # GoPro pitched 0.3 rad
            gyro = np.interp(tg, t, r)[:, None] * up[None] + 0.004 * up  # plus a gyro bias
            np.savez(os.path.join(d, "gopro.npz"), GYRO=gyro, GYRO_t=tg, ACCL=np.tile(9.81 * up, (len(tg), 1)))
            with open(os.path.join(d, "sync.json"), "w") as f:
                json.dump({"clip_t0_logger_s": t0, "yaw_sign": 1.0}, f)
            out = os.path.join(d, "out")
            curve_cli.main(["--gyro", f"a={ex},{d}/gopro.npz,{d}/sync.json", "--out", out])
            with open(os.path.join(out, "curve.json")) as f:
                res = json.load(f)
        m = res["gyro"]["model"]["both"]
        self.assertAlmostEqual(m["ratio"], TRUE[1], delta=0.05)
        self.assertAlmostEqual(m["lock_deg"], TRUE[2], delta=0.3)
        self.assertAlmostEqual(m["lash_deg"], TRUE[0], delta=0.5)
        # The antenna is off the centre line. Each side must still give the true lock angle.
        for side in ("left", "right"):
            self.assertAlmostEqual(res["gyro"]["model"][side]["lock_deg"], TRUE[2], delta=0.3, msg=side)
        self.assertEqual(res["lags_s"]["a"], 0.0)

    def test_needs_a_gyro_clip(self):
        with self.assertRaises(SystemExit):
            curve_cli.main(["--out", "unused"])


if __name__ == "__main__":
    unittest.main()
