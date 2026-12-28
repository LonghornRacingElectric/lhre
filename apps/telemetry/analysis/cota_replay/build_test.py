"""Pin the separation of stops, short reversals and stationary checks."""

import unittest
import pandas as pd
from build import run_spans, stamp


class RunTest(unittest.TestCase):
    def spans(self, rows):
        group = pd.DataFrame(rows, columns=["time_ms", "motor_speed_rpm", "enable"])
        return list(run_spans(group))

    def test_minimum_duration_and_rpm(self):
        self.assertEqual(self.spans([(0, 101, 1), (15000, 101, 1)]), [(0, 15000)])
        self.assertEqual(self.spans([(0, 101, 1), (14999, 101, 1)]), [])
        self.assertEqual(self.spans([(0, 100, 1), (15000, 100, 1)]), [])

    def test_long_stop_splits_runs(self):
        self.assertEqual(
            self.spans(
                [(0, 150, 1), (15000, 150, 1), (35001, 170, 1), (50001, 170, 1)]
            ),
            [(0, 15000), (35001, 50001)],
        )

    def test_disabled_after_forward_motion_but_keep_reverse_recovery(self):
        rows = [
            (0, 150, 1),
            (15000, 150, 1),
            (16000, 0, 0),
            (26000, 130, 1),
            (41000, 130, 1),
        ]
        self.assertEqual(self.spans(rows), [(0, 15000), (26000, 41000)])
        rows[1] = (15000, -150, 1)
        self.assertEqual(self.spans(rows), [(0, 41000)])

    def test_session_clock_uses_central_standard_time(self):
        self.assertEqual(stamp(1796751008533), "11:30:08")


if __name__ == "__main__":
    unittest.main()
