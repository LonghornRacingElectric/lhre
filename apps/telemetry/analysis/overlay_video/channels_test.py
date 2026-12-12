"""Channel map, export SQL and the CSV reader."""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import numpy as np

from overlay_video import channels, export


class ChannelMapTest(unittest.TestCase):
    def test_export_sql_is_bounded_to_one_day(self):
        sql = channels.export_sql(93)
        self.assertIn("dd.day_id = 93 AND dd.car_id = 5", sql)
        self.assertIn("BETWEEN dd.packet_start AND dd.packet_end", sql)
        self.assertIn("d.accel_pedal_travel AS throttle_frac", sql)
        self.assertIn("c.brake_pressure_rbll AS brake_rear_psi", sql)
        self.assertIn("d.gps_precise[1] AS lat", sql)
        self.assertIn("LEFT JOIN controls c ON c.packet_id = d.packet_id", sql)
        self.assertTrue(sql.rstrip().endswith("ORDER BY p.time"))

    def test_dynamics_only_export_needs_no_join(self):
        self.assertNotIn("controls", channels.export_sql(99, ["steer_col_angle", "gps_speed_kn"]))

    def test_channels_without_data_are_refused(self):
        for name in ("brake_rear_after_lock_psi", "fl_wheel_speed", "torque_command_nm"):
            with self.assertRaises(ValueError):
                channels.export_sql(93, [name])
        self.assertIn("rall", channels.export_sql(93, ["brake_rear_after_lock_psi"], allow_unusable=True))
        with self.assertRaises(KeyError):
            channels.export_sql(93, ["no_such_channel"])

    def test_find_days(self):
        self.assertIn("dd.date = '2026-12-08' AND dd.car_id = 5", channels.find_days_sql("2026-12-08"))
        for bad in ("12/08/2026", "2026-12-8", "2026-12-08'; --"):
            with self.assertRaises(ValueError):
                channels.find_days_sql(bad)

    def test_units(self):
        d = channels.derived({"throttle_frac": np.array([0.0, 0.5, 0.953]), "gps_speed_kn": np.array([0.0, 20.0])})
        np.testing.assert_allclose(d["throttle_pct"], [0.0, 50.0, 95.3])
        np.testing.assert_allclose(d["speed_mps"], [0.0, 10.28888], atol=1e-4)
        np.testing.assert_allclose(d["speed_kmh"], [0.0, 37.04], atol=1e-2)


class ExportTest(unittest.TestCase):
    def test_load_export_sorts_and_reads_blanks_and_booleans(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            path = os.path.join(d, "x.csv")
            with open(path, "w") as f:
                f.write("time_ms,throttle_frac,gps_speed_kn,flag\n2000,0.5,,t\n1000,0,10,f\n")
            data = export.load_export(path)
        np.testing.assert_array_equal(data["time_ms"], [1000, 2000])
        np.testing.assert_array_equal(data["t_logger_s"], [1.0, 2.0])
        np.testing.assert_array_equal(data["flag"], [0.0, 1.0])
        self.assertTrue(np.isnan(data["speed_mps"][1]))
        np.testing.assert_allclose(data["throttle_pct"], [0.0, 50.0])

    def test_cli_prints_sql(self):
        out = io.StringIO()
        with redirect_stdout(out):
            export.main(["sql", "--day", "93", "--channels", "steer_col_angle,brake_front_psi"])
            export.main(["days", "--date", "2026-12-08"])
            export.main(["list"])
        text = out.getvalue()
        self.assertIn("c.brake_pressure_f AS brake_front_psi", text)
        self.assertIn("FROM drive_day dd", text)
        self.assertIn("[no data]", text)


if __name__ == "__main__":
    unittest.main()
