import unittest

from apps.telemetry.schema_registry.union import resolve
from lib.codegen.telemetry import catalog
from lib.telemetry.contract import content_id, seal_manifest


def candidate(branch, entries, *, table="controls_10hz"):
    schema = seal_manifest({
        "format_version": 1, "root": "artemis.ArtemisSensorData",
        "groups": [{"name": "Controls", "id": 3, "reserved_ids": [], "reserved_names": []}],
        "reserved_root_ids": [2], "reserved_root_names": ["packet_id"], "enums": [],
        "fields": [{"path": [1], "names": ["time"], "type": "int64", "repeated": False,
                    "unit": "ms", "layout": [], "enum": {}}] + [
            {"path": [3, number], "names": ["controls", name], "type": "float", "repeated": False,
             "unit": "m", "layout": [], "enum": {}} for number, name in entries
        ],
    })
    storage = {
        "format_version": 3, "sample_precision": "ns", "car": "Artemis", "read_bucket_ms": 100,
        "bucket_aggregates": ["avg", "min", "max", "last"],
        "pools": [{"table": table, "group": "controls", "frequency_hz": 10, "fields": [
            {"name": name, "path": [3, number], "sql_type": "double precision", "aggregate": "avg"}
            for number, name in entries
        ]}],
    }
    signals = catalog.build("artemis", [
        {"signal": f"controls.{name}", "group": "controls", "value_type": "float", "repeated": False,
         "module": "vcu", "unit": "m", "rate_hz": 10, "channel_type": "telemetry"}
        for _, name in entries
    ])
    wire_lock = "\n".join([
        "[Root]", "Root.time 1 int64", "Root.packet_id 2 int64", "Root.Controls 3 message Controls", "",
        f"[Controls] snapshot_id=3 next_free_id={max(number for number, _ in entries) + 1}",
        *[f"Controls.{name} {number} float" for number, name in entries], "",
    ])
    return {
        "branch": branch, "revision": "a" * 40, "bevo_release": "bevo:" + branch,
        "producer_release_id": "b" * 64, "can_json_sha256": "c" * 64,
        "schema": schema, "storage": dict(storage, storage_id=content_id(storage)),
        "signals": signals, "wire_lock": wire_lock,
    }


class UnionTest(unittest.TestCase):
    def test_additions_survive_branch_withdrawal(self):
        main = candidate("main", [(1, "speed")])
        branch = candidate("other", [(1, "speed"), (2, "distance")])
        first = resolve(None, [branch, main], "other")
        self.assertEqual(first["selected"]["branch"], "other")
        self.assertNotEqual(first["schema"]["schema_id"], main["schema"]["schema_id"])
        self.assertEqual(first["storage"]["pools"][0]["fields"][1]["name"], "distance")
        self.assertIn("Controls.distance 2 float", first["wire_lock"])
        self.assertEqual([row["signal"] for row in first["signals"]["signals"]], ["controls.distance", "controls.speed"])
        after = resolve(first, [main], "main")
        for key in ("schema", "storage", "signals", "wire_lock"):
            self.assertEqual(after[key], first[key])
        self.assertEqual([entry["branch"] for entry in after["accepted"]], ["main"])
        self.assertEqual(after["provenance"]["3.2"], ["other"])

    def test_sibling_assignments_hold_both_branches(self):
        main = candidate("main", [(1, "speed")])
        left = candidate("left", [(1, "speed"), (2, "distance")])
        right = candidate("right", [(1, "speed"), (2, "steering")])
        union = resolve(None, [main, left, right], "left")
        self.assertEqual(union, resolve(None, [right, left, main], "left"))
        self.assertEqual([item["branch"] for item in union["held"]], ["left", "right"])
        self.assertIsNone(union["selected"])
        self.assertEqual(union["schema"], main["schema"])

    def test_main_cannot_remove_a_published_definition(self):
        main = candidate("main", [(1, "speed"), (2, "distance")])
        previous = resolve(None, [main], "main")
        with self.assertRaisesRegex(ValueError, "Main removed a field"):
            resolve(previous, [candidate("main", [(1, "speed")])], "main")

    def test_changed_can_measurement_holds_a_wire_compatible_branch(self):
        main = candidate("main", [(1, "speed")])
        branch = candidate("other", [(1, "speed")])
        for fixture, meaning in ((main, "Wheel speed"), (branch, "Vehicle speed estimate")):
            fixture["can_json"] = [{"bytes": [{"name": meaning, "conv_type": "uint", "precision": 1,
                                               "protobuf": {"field": "speed"}}]}]
        report = resolve(None, [main, branch], "other")
        self.assertIsNone(report["selected"])
        self.assertIn("definition changed for speed", report["held"][0]["reason"])

    def test_published_number_and_pool_are_protected(self):
        main = candidate("main", [(1, "speed")])
        branch = candidate("other", [(1, "speed"), (2, "distance")])
        previous = resolve(None, [main, branch], "main")
        conflict = candidate("conflict", [(1, "speed"), (2, "new_field")])
        pool_change = candidate("pool_change", [(1, "speed")], table="controls_20hz")
        union = resolve(previous, [main, conflict, pool_change], "main")
        held = {item["branch"]: item["reason"] for item in union["held"]}
        self.assertIn("wire number", held["conflict"])
        self.assertIn("requires a migration", held["pool_change"])
        self.assertEqual(union["schema"], previous["schema"])


if __name__ == "__main__":
    unittest.main()
