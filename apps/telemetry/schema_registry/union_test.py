from copy import deepcopy
import unittest

from apps.telemetry.schema_registry.union import resolve
from lib.codegen.telemetry import catalog
from lib.telemetry.contract import content_id, seal_manifest


def candidate(branch, entries, *, table="controls_10hz", value_type="float"):
    unit = "m" if value_type == "float" else ""
    schema = seal_manifest({
        "format_version": 1, "root": "artemis.ArtemisSensorData",
        "groups": [{"name": "Controls", "id": 3, "reserved_ids": [], "reserved_names": []}],
        "reserved_root_ids": [2], "reserved_root_names": ["packet_id"], "enums": [],
        "fields": [{"path": [1], "names": ["time"], "type": "int64", "repeated": False,
                    "unit": "ms", "layout": [], "enum": {}}] + [
            {"path": [3, number], "names": ["controls", name], "type": value_type, "repeated": False,
             "unit": unit, "layout": [], "enum": {}} for number, name in entries
        ],
    })
    storage = {
        "format_version": 3, "sample_precision": "ns", "car": "Artemis", "read_bucket_ms": 100,
        "bucket_aggregates": ["avg", "min", "max", "last"],
        "pools": [{"table": table, "group": "controls", "frequency_hz": 10, "fields": [
            {"name": name, "path": [3, number], "sql_type": {"float": "double precision", "bool": "boolean"}[value_type],
             "aggregate": "avg" if value_type == "float" else "last"}
            for number, name in entries
        ]}],
    }
    signals = catalog.build("artemis", [
        {"signal": f"controls.{name}", "group": "controls", "value_type": value_type, "repeated": False,
         "module": "vcu", "unit": unit, "rate_hz": 10, "channel_type": "telemetry"}
        for _, name in entries
    ])
    wire_lock = "\n".join([
        "[Root]", "Root.time 1 int64", "Root.packet_id 2 int64", "Root.Controls 3 message Controls", "",
        f"[Controls] snapshot_id=3 next_free_id={max(number for number, _ in entries) + 1}",
        *[f"Controls.{name} {number} {value_type}" for number, name in entries], "",
    ])
    return {
        "branch": branch, "revision": "a" * 40, "bevo_release": "bevo:" + branch,
        "producer_release_id": "b" * 64, "can_json_sha256": "c" * 64,
        "schema": schema, "storage": dict(storage, storage_id=content_id(storage)),
        "signals": signals, "wire_lock": wire_lock,
        "can_json": [{
            "packet_id": 512 + number, "bus": "Critical", "from": ["VCU"],
            "data_length": 8, "frequency": 10, "quantity": 1,
            "bytes": [{"start_byte": 0, "length": 2, "conv_type": "uint16", "precision": 1,
                       "name": name, "protobuf": {"field": name, "proto_id": number, "type": value_type,
                                                  "repeated": False, "field_index": None}}],
        } for number, name in entries],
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

    def test_main_cannot_silently_stop_recording_a_can_measurement(self):
        main = candidate("main", [(1, "speed")])
        previous = resolve(None, [main], "main")
        del main["can_json"][0]["bytes"][0]["protobuf"]
        with self.assertRaisesRegex(ValueError, "Main removed a published CAN measurement"):
            resolve(previous, [main], "main")

    def test_changed_can_measurement_holds_a_wire_compatible_branch(self):
        main = candidate("main", [(1, "speed")])
        for key, value in (("start_byte", 2), ("precision", 0.1), ("conv_type", "int16")):
            with self.subTest(change=key):
                branch = candidate("other", [(1, "speed")])
                branch["can_json"][0]["bytes"][0][key] = value
                report = resolve(None, [main, branch], "other")
                self.assertIsNone(report["selected"])
                self.assertIn("definition changed for 3.1", report["held"][0]["reason"])

    def test_bitfield_reassignment_requires_resolution(self):
        main = candidate("main", [(1, "fault")], value_type="bool")
        signal = main["can_json"][0]["bytes"][0]
        del signal["protobuf"]
        signal.update(conv_type="bitfield", bitfield_encoding=[
            {"protobuf_field": "fault", "proto_id": 1, "bit_index": 0},
        ])
        branch = deepcopy(main)
        branch["branch"] = "other"
        branch["can_json"][0]["bytes"][0]["bitfield_encoding"][0]["bit_index"] = 1
        report = resolve(None, [main, branch], "other")
        self.assertIsNone(report["selected"])
        self.assertIn("definition changed for 3.1", report["held"][0]["reason"])

    def test_additions_can_share_a_frame_without_replacing_existing_signals(self):
        main = candidate("main", [(1, "speed")])
        branch = candidate("other", [(1, "speed"), (2, "distance")])
        added = branch["can_json"].pop()["bytes"][0]
        added["start_byte"] = 2
        branch["can_json"][0]["bytes"].append(added)
        branch["can_json"][0]["bytes"][0]["name"] = "Updated display label"
        report = resolve(None, [main, branch], "other")
        self.assertEqual(report["held"], [])
        self.assertEqual(report["selected"]["branch"], "other")
        self.assertEqual([field["name"] for field in report["storage"]["pools"][0]["fields"]], ["speed", "distance"])

    def test_different_fields_cannot_claim_overlapping_can_bytes(self):
        main = candidate("main", [(1, "speed")])
        left = candidate("left", [(1, "speed"), (2, "distance")])
        right = candidate("right", [(1, "speed"), (3, "steering")])
        right["can_json"][1]["packet_id"] = left["can_json"][1]["packet_id"]
        right["can_json"][1]["bytes"][0]["start_byte"] = 1
        report = resolve(None, [main, left, right], "main")
        self.assertEqual({item["branch"] for item in report["held"]}, {"left", "right"})
        self.assertTrue(all("CAN bit" in item["reason"] for item in report["held"]))
        self.assertEqual(report["schema"], main["schema"])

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
