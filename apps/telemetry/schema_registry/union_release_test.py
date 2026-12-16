import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from apps.telemetry.schema_registry.catalog import atomic_json
from apps.telemetry.schema_registry.union_release import UnionDeployment
from lib.telemetry.testing import fixture_schema


class UnionActivationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.reference = "ghcr.io/longhornracingelectric/telemetry-union@sha256:" + "a" * 64
        self.before, self.after = fixture_schema(car="Artemis"), fixture_schema(extra=True, car="Artemis")
        self.old_images, self.new_images = {"ingest": "old-image"}, {"ingest": "new-image"}
        self.current_images = self.old_images
        self.release = SimpleNamespace(
            reference=self.reference, schema=self.after, storage={"storage_id": "new-storage"},
            files={"storage.sql": b"add a nullable field"}, metadata={"images": self.new_images},
            profile=lambda: ({"reference": self.reference, "releases": []}, self.after.descriptor_set),
        )
        self.storage = MagicMock()
        deployment = SimpleNamespace(snapshot=self.snapshot)
        with patch.dict("os.environ", TELEMETRY_ACTIVATION_TOKEN="pi-token"):
            self.server = UnionDeployment({"cache": self.root, "repository_root": self.root}, deployment, self.storage)
        self.server.load = MagicMock(return_value=self.release)
        self.server.enabled = MagicMock(return_value=("ingest",))
        self.server.compose_projects = MagicMock(return_value=({("cwd", "project", "compose"): {"ingest": "ingest"}}, self.old_images))
        self.server.replace = MagicMock(side_effect=self.replace)
        self.server.drain_writer = MagicMock()
        self.server.wait_ready = MagicMock()
        atomic_json(self.root / "state.json", {"pending": self.reference, "pending_images": self.new_images})

    def replace(self, projects, images, previous):
        self.current_images = images

    def snapshot(self, configuration):
        schema = self.after if self.current_images == self.new_images else self.before
        result = {
            "schema": schema.manifest,
            "storage_id": "new-storage" if schema == self.after else "old-storage",
            "deployment": {"consumers": [{"name": "ingest", "image_id": self.current_images["ingest"]}]},
        }
        return result, schema.descriptor_set

    @patch("apps.telemetry.schema_registry.union_release.apply")
    @patch("apps.telemetry.schema_registry.union_release.database_session")
    def test_duplicate_startup_keeps_the_same_activation(self, session, apply):
        result = self.server.activate(self.reference)
        self.assertEqual(result["reference"], self.reference)
        self.assertEqual(self.server.activate(self.reference), result)
        self.server.drain_writer.assert_called_once()
        self.server.replace.assert_called_once()
        apply.assert_called_once()
        state = json.loads((self.root / "state.json").read_bytes())
        self.assertNotIn("pending", state)
        self.assertEqual(state["previous_wire"]["schema_id"], self.before.schema_id)

    @patch("apps.telemetry.schema_registry.union_release.apply")
    @patch("apps.telemetry.schema_registry.union_release.database_session")
    def test_failed_storage_gate_restores_previous_consumers_and_retains_pending(self, session, apply):
        self.storage.side_effect = ValueError("missing storage migration")
        with self.assertRaisesRegex(ValueError, "missing storage migration"):
            self.server.activate(self.reference)
        self.assertEqual(self.current_images, self.old_images)
        state = self.server.state()
        self.assertEqual(state["pending"], self.reference)
        self.assertNotIn("active", state)
        self.assertNotIn("transition", state)

    def test_retry_recovers_a_completed_cutover_after_lost_reply(self):
        state = self.server.state()
        state["transition"] = {"previous_wire": {"schema_id": self.before.schema_id}}
        atomic_json(self.root / "state.json", state)
        self.current_images = self.new_images
        self.assertEqual(self.server.activate(self.reference)["reference"], self.reference)
        self.server.replace.assert_not_called()
        self.server.drain_writer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
