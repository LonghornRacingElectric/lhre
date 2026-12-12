"""Config parsing, defaults, layout and errors."""

import copy
import os
import unittest

from overlay_video import config

EXAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples", "day93_v2.yaml")


def minimal():
    return {
        "video": {"path": "clip.mp4", "start_s": 10, "duration_s": 5},
        "inputs": {"telemetry_csv": "day.csv", "clip_t0_logger_s": 100.0},
        "panels": [{"type": "wheel", "pos": [-20, -20], "size": [330, 400]}],
    }


class ConfigTest(unittest.TestCase):
    def test_shipped_example_loads(self):
        cfg = config.load(EXAMPLE)
        self.assertEqual([p["type"] for p in cfg["panels"]], ["strip", "map", "bars", "text", "wheel"])
        self.assertEqual(cfg["panels"][1]["xy"], (1920 - 20 - 520, 20))       # map, top right
        self.assertEqual(cfg["panels"][4]["xy"], (1920 - 20 - 330, 1080 - 20 - 400))
        self.assertAlmostEqual(cfg["video"]["fps_value"], 29.97, places=2)
        self.assertTrue(os.path.isabs(cfg["inputs"]["telemetry_csv"]))
        self.assertEqual(cfg["outputs"]["small"]["max_mb"], 30)
        strip = cfg["panels"][0]
        self.assertEqual(strip["rows"][1]["series"][0]["rgba"], (10, 172, 35, 255))

    def test_defaults_and_relative_paths(self):
        cfg = config.check(minimal(), base="/work")
        self.assertEqual(cfg["video"]["size"], [1920, 1080])
        self.assertEqual(os.path.normpath(cfg["video"]["path"]), os.path.normpath("/work/clip.mp4"))
        self.assertEqual(cfg["clock"]["label"], "UTC")
        self.assertEqual(cfg["panels"][0]["channel"], "steer_column_deg")

    def test_stabilization(self):
        self.assertEqual(config.check(minimal())["video"]["stabilization"], "keep")
        c = minimal()
        c["video"].update(stabilization="undo", focal_px=1550, source_width=2704)
        c["inputs"]["gopro_npz"] = "work/gopro.npz"
        self.assertEqual(config.check(c)["video"]["focal_px"], 1550)

    def test_colors(self):
        self.assertEqual(config.color("#ff8000", "x"), (255, 128, 0, 255))
        self.assertEqual(config.color("#ff800080", "x"), (255, 128, 0, 128))
        self.assertEqual(config.color([1, 2, 3], "x"), (1, 2, 3, 255))
        for bad in ("red", "#12345", "#gg0000", [1, 2]):
            with self.assertRaises(config.ConfigError):
                config.color(bad, "x")

    def test_mistakes_are_reported(self):
        cases = [
            (lambda c: c.pop("video"), "missing 'video'"),
            (lambda c: c["video"].update(duration_s=0), "duration_s"),
            (lambda c: c["inputs"].pop("clip_t0_logger_s"), "sync_json or clip_t0_logger_s"),
            (lambda c: c["panels"][0].update(type="gauge"), "type must be"),
            (lambda c: c["panels"][0].update(pos=[1700, 0]), "does not fit"),
            (lambda c: c.update(outputs={"small": {"path": "s.mp4"}}), "small is made from full"),
            (lambda c: c["video"].update(stabilization="smooth"), "stabilization must be"),
            (lambda c: c["video"].update(stabilization="undo"), "focal_px must be"),
            (lambda c: c["video"].update(stabilization="undo", focal_px=1550), "source_width must be"),
            (lambda c: c["video"].update(stabilization="undo", focal_px=1550, source_width=2704), "gopro_npz is required"),
            (lambda c: c["panels"].append({"type": "strip", "pos": [0, 0], "size": [10, 10],
                                           "rows": [{"height": 5, "range": [0, 1],
                                                     "series": [{"channel": "x", "style": "bars"}]}]}), "style"),
        ]
        for change, message in cases:
            c = copy.deepcopy(minimal())
            change(c)
            with self.assertRaises(config.ConfigError) as e:
                config.check(c)
            self.assertIn(message, str(e.exception))


if __name__ == "__main__":
    unittest.main()
