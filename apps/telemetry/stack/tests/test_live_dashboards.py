"""Check the settings that decide if a live Orion dashboard keeps up with the car."""

import json
from pathlib import Path
import re
import unittest

from runfiles import Runfiles

# The intervals that Grafana offers when a dashboard has no list of its own.
GRAFANA_INTERVALS = ["5s", "10s", "30s", "1m", "5m", "15m", "30m", "1h", "2h", "1d"]
# The bridge calculates these. They are not columns in the schema.
BRIDGE_FIELDS = {"avg_cell_v_stat", "avg_cell_temp_stat", "max_cell_temp", "min_cell_temp"}


class LiveDashboardsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runfiles = Runfiles.Create()
        schema = Path(runfiles.Rlocation("_main/lib/codegen/telemetry/orion_db_init.sql")).read_text()
        columns = re.findall(r"^    (\w+) +(?:real|double|smallint|integer|boolean|bigint)", schema, re.M)
        cls.fields = set(columns) | BRIDGE_FIELDS
        folder = Path(runfiles.Rlocation(
            "_main/apps/telemetry/analysis/database/dashboards/orion/real-time/board_status.json")).parent
        cls.dashboards = {path.stem: json.loads(path.read_text()) for path in sorted(folder.glob("*.json"))}

    def test_grafana_accepts_the_refresh_interval(self):
        # Grafana ignores an interval that is not in the list, and then the dashboard never refreshes.
        refreshed = {name: board for name, board in self.dashboards.items() if board.get("refresh")}
        self.assertGreaterEqual(len(refreshed), 4)
        for name, board in refreshed.items():
            with self.subTest(dashboard=name):
                self.assertIn(board["refresh"], board["timepicker"].get("refresh_intervals", GRAFANA_INTERVALS))

    def test_each_kafka_panel_asks_only_for_the_fields_it_shows(self):
        # With no list, each panel gets every field of each message, and the browser cannot keep up.
        panels = [(name, panel, target) for name, board in self.dashboards.items()
                  for panel in board["panels"] for target in panel.get("targets", [])
                  if target.get("topicName") == "grafana_data_orion"]
        self.assertGreaterEqual(len(panels), 22)
        for name, panel, target in panels:
            with self.subTest(dashboard=name, panel=panel["title"]):
                selected = set(target.get("selectedFields", []))
                self.assertTrue(selected)
                self.assertLessEqual(selected, self.fields)
                # A rule that hides the other fields compares display names, so it also hides a renamed field.
                hidden = [override["matcher"] for override in panel["fieldConfig"]["overrides"]
                          for item in override["properties"] if item["id"] == "custom.hideFrom"]
                self.assertEqual(hidden, [])


if __name__ == "__main__":
    unittest.main()
