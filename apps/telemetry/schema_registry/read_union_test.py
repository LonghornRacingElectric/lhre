import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from apps.telemetry.schema_registry.read_union import REPOSITORY, read_previous


class ReadUnionTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.destination = Path(temporary.name) / "previous.json"

    def test_existing_union_remains_the_baseline_during_initialization(self):
        digest = "sha256:" + "a" * 64
        reference = REPOSITORY + "@" + digest
        previous = {"main_revision": "b" * 40, "provenance": {"3.7": ["firmware"]}}

        def oras(command, **kwargs):
            if command == ["oras", "resolve", REPOSITORY + ":deployment"]:
                return subprocess.CompletedProcess(command, 0, stdout=digest + "\n", stderr="")
            self.assertEqual(command[:3], ["oras", "pull", reference])
            self.assertEqual(command[3], "--output")
            body = json.dumps(previous).encode()
            with tarfile.open(Path(command[4]) / "union.tar.gz", "w:gz") as archive:
                member = tarfile.TarInfo("union.json")
                member.size = len(body)
                archive.addfile(member, io.BytesIO(body))
            return subprocess.CompletedProcess(command, 0)

        with patch("apps.telemetry.schema_registry.read_union.subprocess.run", side_effect=oras):
            read_previous(self.destination, initialize=True)
        self.assertEqual(json.loads(self.destination.read_text()), dict(previous, reference=reference))

    def test_missing_union_requires_explicit_initialization(self):
        failure = subprocess.CompletedProcess([], 1, stdout="", stderr="MANIFEST_UNKNOWN: manifest unknown")
        empty = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch("apps.telemetry.schema_registry.read_union.subprocess.run", side_effect=[failure, failure, empty]):
            with self.assertRaises(RuntimeError):
                read_previous(self.destination)
            self.assertFalse(self.destination.exists())
            read_previous(self.destination, initialize=True)
            self.assertIsNone(json.loads(self.destination.read_text()))

    def test_missing_deployment_tag_cannot_discard_published_releases(self):
        missing = subprocess.CompletedProcess([], 1, stdout="", stderr="MANIFEST_UNKNOWN: manifest unknown")
        tags = subprocess.CompletedProcess([], 0, stdout="union-existing\n", stderr="")
        with patch("apps.telemetry.schema_registry.read_union.subprocess.run", side_effect=[missing, tags]):
            with self.assertRaises(ValueError):
                read_previous(self.destination, initialize=True)
        self.assertFalse(self.destination.exists())

    def test_initialization_checks_repository_access(self):
        for error in ("NAME_UNKNOWN: repository not found", "403 Forbidden", "connection timed out"):
            with self.subTest(error=error):
                missing = subprocess.CompletedProcess([], 1, stdout="", stderr="MANIFEST_UNKNOWN: manifest unknown")
                tags = subprocess.CompletedProcess([], 1, stdout="", stderr=error)
                with patch("apps.telemetry.schema_registry.read_union.subprocess.run", side_effect=[missing, tags]):
                    if error.startswith("NAME_UNKNOWN"):
                        read_previous(self.destination, initialize=True)
                        self.assertIsNone(json.loads(self.destination.read_text()))
                        self.destination.unlink()
                    else:
                        with self.assertRaises(RuntimeError):
                            read_previous(self.destination, initialize=True)
                        self.assertFalse(self.destination.exists())

    def test_registry_failures_never_become_an_empty_baseline(self):
        self.destination.write_text('{"main_revision":"existing"}\n')
        for error in ("401 Unauthorized", "403 Forbidden", "404 Not Found", "connection timed out",
                      "MANIFEST_UNKNOWN: authorization denied"):
            with self.subTest(error=error):
                failure = subprocess.CompletedProcess([], 1, stdout="", stderr=error)
                with patch("apps.telemetry.schema_registry.read_union.subprocess.run", return_value=failure):
                    with self.assertRaises(RuntimeError):
                        read_previous(self.destination, initialize=True)
                self.assertEqual(json.loads(self.destination.read_text()), {"main_revision": "existing"})

    def test_failed_download_preserves_the_previous_document(self):
        self.destination.write_text('{"main_revision":"existing"}\n')
        resolved = subprocess.CompletedProcess([], 0, stdout="sha256:" + "a" * 64, stderr="")
        with patch("apps.telemetry.schema_registry.read_union.subprocess.run",
                   side_effect=[resolved, subprocess.CalledProcessError(1, ["oras", "pull"])]):
            with self.assertRaises(subprocess.CalledProcessError):
                read_previous(self.destination, initialize=True)
        self.assertEqual(json.loads(self.destination.read_text()), {"main_revision": "existing"})


if __name__ == "__main__":
    unittest.main()
