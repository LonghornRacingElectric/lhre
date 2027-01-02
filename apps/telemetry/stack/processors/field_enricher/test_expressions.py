"""Pin the value of each shipped expression, and refuse all other Python.

The expected values come from the eval() code that `expressions` replaced.
"""

import unittest
from pathlib import Path

import yaml
from expressions import compile_fields, enrich

CONFIG = yaml.safe_load((Path(__file__).parent / "config/orion.yaml").read_text())
SIGNALS = (
    "hv_pack_v hv_c lv_batt_v lv_batt_c max_cell_v min_cell_v avg_cell_v_stat cells_temps torque_feedback "
    "torque_request fl_wheel_speed fr_wheel_speed bl_wheel_speed br_wheel_speed gps_imu"
).split()
DERIVED = (
    "power_kw regen_active lv_power_w cell_v_delta cell_v_spread_pct max_cell_temp min_cell_temp cell_temp_delta "
    "torque_efficiency_pct wheel_speed_avg wheel_speed_lr_delta total_g long_g lat_g"
).split()


def derive(expr, msg):
    return enrich(msg, compile_fields([{"name": "out", "expr": expr}]))


class ShippedExpressionsTest(unittest.TestCase):
    def check(self, msg, expected):
        # repr() also sees the difference between 0, 0.0 and False.
        out = enrich(msg, compile_fields(CONFIG["fields"]))
        self.assertEqual(repr(out), repr({**msg, **expected}))

    def test_this_file_covers_every_expression(self):
        self.assertEqual([field["name"] for field in CONFIG["fields"]], DERIVED)

    def test_driving(self):
        signals = [402.5, -31.25, 13.2, 4, 4.11, 4.02, 4.07, [31, 28.5, 44.25, 30], -52.0, 60, 71.5, 73, 70.25, 74.5]
        derived = [-12.578125, 1, 52.8, 0.09000000000000075, 2.21130221130223, 44.25, 28.5, 15.75,
                   86.66666666666667, 72.3125, -2.875, 5.0, 3, -4]
        self.check(dict(zip(SIGNALS, [*signals, [3, -4, 9.81]], strict=True)), dict(zip(DERIVED, derived, strict=True)))

    def test_zeros_and_short_lists(self):
        signals = [400, 0, 0, 3.5, 0, 0, 0, [], 5, -1, 0, 0, 0, 0, [0.5]]
        derived = [0.0, 0, 0, 0, 0, 0, 0, 0, 0, 0.0, 0.0, 0, 0.5, 0]
        self.check(dict(zip(SIGNALS, signals, strict=True)), dict(zip(DERIVED, derived, strict=True)))

    def test_null_signals(self):
        # None * None and None < 0 fail, so the first two fields are left out.
        self.check(dict.fromkeys(SIGNALS), dict.fromkeys(DERIVED[2:], 0))

    def test_text_and_missing_signals_leave_the_field_out(self):
        self.check({"hv_pack_v": "402.5", "hv_c": 12.0, "cells_temps": {"0": 31}}, {"regen_active": 0})
        self.check({}, {})


class RefusedExpressionsTest(unittest.TestCase):
    def test_refused_when_the_file_loads(self):
        for expr in (
            "().__class__.__mro__[1].__subclasses__()",
            "hv_c.real",
            "math.pi",
            "math.sqrt.__self__",
            "__import__('os').system('true')",
            "__builtins__",
            "_private",
            "open('/etc/passwd')",
            "unknown(hv_c)",
            "math.factorial(hv_c)",
            "abs(hv_c)(hv_c)",
            "max(*cells_temps)",
            "max(cells_temps, key=abs)",
            "[x for x in cells_temps]",
            "max(x for x in cells_temps)",
            "{x: x for x in cells_temps}",
            "(lambda: 1)()",
            "(x := 1)",
            "9**9**9",
            "hv_c**hv_c",
            "hv_c**1000000",
            "1 << 1000000000",
            "'a' * 1000000000",
            "[0] * 1000000000",
            "f'{hv_c}'",
            "cells_temps[hv_c]",
            "cells_temps[0:2]",
            "import os",
            "hv_c +",
            "",
        ):
            with self.subTest(expr), self.assertRaisesRegex(ValueError, "derived field .*'bad'"):
                compile_fields([{"name": "good", "expr": "hv_c"}, {"name": "bad", "expr": expr}])

    def test_error_names_the_part_that_is_refused(self):
        with self.assertRaisesRegex(ValueError, r"'hv_c\.real' is not allowed"):
            compile_fields([{"name": "bad", "expr": "1 if hv_c.real else 0"}])

    def test_values_cannot_fill_the_memory(self):
        msg = {"cells_temps": [1], "count": 10**6, "wide": 2**1024, "ok": 2**1023}
        for expr in ("cells_temps * count", "count * cells_temps", "wide * wide", "wide ** 2", "wide + 1"):
            with self.subTest(expr):
                self.assertEqual(derive(expr, msg), msg)
        self.assertEqual(derive("ok ** 2", msg)["out"], 2**2046)


if __name__ == "__main__":
    unittest.main()
