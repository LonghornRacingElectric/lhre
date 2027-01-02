import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from apps.telemetry.schema_registry import build_union


class PublicationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        policy = self.root / "enrollment.json"
        policy.write_text(json.dumps({"selected_branch": "main"}))
        self.enterContext(patch.object(build_union, "POLICY", policy))
        self.enterContext(patch.dict(os.environ, GITHUB_REPOSITORY="LonghornRacingElectric/lhre"))
        self.external = self.enterContext(patch.object(build_union.subprocess, "run", side_effect=AssertionError("Unexpected registry or build command")))

    def test_conflicting_enrolled_branch_blocks_build_and_registry_writes(self):
        for selected in ({"branch": "main"}, None):
            with self.subTest(selected=selected):
                report = {"selected": selected, "held": [
                    {"branch": "vcu", "reason": "Conflicting wire number in Controls 23"},
                ]}
                (self.root / "union-report.json").write_text(json.dumps(report))
                with patch.object(build_union, "collect", return_value=(report, {})):
                    with self.assertRaisesRegex(ValueError, "vcu: Conflicting wire number"):
                        build_union.build(self.root, None)
                self.assertFalse((self.root / "publish.json").exists())
                (self.root / "publish.json").write_text(json.dumps({"images": [{"reference": "must-not-publish"}]}))
                with self.assertRaisesRegex(ValueError, "vcu: Conflicting wire number"):
                    build_union.publish(self.root)
                (self.root / "publish.json").unlink()
        self.external.assert_not_called()

    def test_unchanged_union_succeeds_without_registry_writes(self):
        report = {"selected": {"branch": "main"}, "held": [], "main_revision": "a" * 40}
        candidates = {"main": {"revision": "a" * 40}}
        (self.root / "union-report.json").write_text(json.dumps(report))
        with patch.object(build_union, "collect", return_value=(report, candidates)):
            build_union.build(self.root, report)
        build_union.publish(self.root)
        self.external.assert_not_called()

    def test_missing_build_plan_is_an_error(self):
        (self.root / "union-report.json").write_text(json.dumps({"selected": {"branch": "main"}, "held": []}))
        with self.assertRaises(FileNotFoundError):
            build_union.publish(self.root)
        self.external.assert_not_called()

    def test_missing_requested_baseline_does_not_initialize(self):
        args = ["build_union", "build", str(self.root), "--previous", str(self.root / "missing.json")]
        with patch("sys.argv", args), patch.object(build_union, "build") as build:
            with self.assertRaises(FileNotFoundError):
                build_union.main()
        build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
