import copy
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from apps.BEVO.updater.oci import Registry, SafeRedirect, verify
from apps.BEVO.updater.updater import EXECUTABLES, METADATA_FILES, PLAN_FILE, Updater, identity_release, main, startup, synchronize, unpack
from lib.telemetry.contract import canonical_json, content_id, seal_manifest
from lib.telemetry.testing import fixture_schema


def digest(data):
    return hashlib.sha256(data).hexdigest()


def archive(files):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return output.getvalue()


def release(schema, marker=b"release", projection=True):
    executable = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00" + marker
    files = {"bin/" + name: executable + name.encode() for name in EXECUTABLES}
    files.update({"schema_contract.json": canonical_json(schema.manifest).encode(), "schema_descriptor.pb": schema.descriptor_set, "can.json": b"[]"})
    metadata = {
        "format_version": 1, "platform": "linux/arm64", "schema_id": schema.schema_id,
        "executables": {name: {"sha256": digest(files["bin/" + name])} for name in EXECUTABLES},
        "schema_contract_sha256": digest(files["schema_contract.json"]),
        "schema_descriptor_sha256": digest(files["schema_descriptor.pb"]), "can_json_sha256": digest(files["can.json"]),
    }
    if projection:
        metadata["projection_version"] = 2
        metadata["wire_format"] = "artemis_updates_v1"
    files["pi_core_manifest.json"] = canonical_json(metadata).encode()
    return identity_release(files) if projection else files


class FakeRegistry:
    repository = "ghcr.io/org/bevo"

    def __init__(self, versions):
        self.versions = versions
        self.requested = []
        self.layers = []

    def manifest(self, reference):
        self.requested.append(reference)
        self.files = self.versions[reference]
        return {"layers": [0, 1]}

    def blob(self, layer, limit):
        self.layers.append(layer)
        return archive({name: data for name, data in self.files.items() if name in (METADATA_FILES if layer == 0 else {"bin/" + binary for binary in EXECUTABLES})})


class UpdaterTest(unittest.TestCase):
    def test_prefers_matching_deployed_build_then_keeps_identical_executables(self):
        with tempfile.TemporaryDirectory() as directory:
            schema = fixture_schema(car="Artemis")
            old = release(schema, b"old")
            new = release(schema, b"new")
            registry = FakeRegistry({"new": new})
            updater = Updater(directory, registry)
            updater.activate(old)
            profile = {"format_version": 1, "schema": schema.manifest, "releases": ["new"],
                       "selection_policy": "prefer_deployed", "can_json_sha256": digest(new["can.json"])}
            selected = updater.choose(profile)
            self.assertEqual(selected["action"], "install")
            updater.install(selected)
            self.assertEqual(updater.choose(profile)["action"], "keep")

    def test_same_protobuf_with_wrong_can_definitions_is_not_installed(self):
        with tempfile.TemporaryDirectory() as directory:
            schema = fixture_schema(car="Artemis")
            current = release(schema)
            updater = Updater(directory, FakeRegistry({"wrong": release(schema, b"wrong")}))
            activation = updater.activate(current)
            selected = updater.choose({"format_version": 1, "schema": schema.manifest, "releases": ["wrong"],
                                       "selection_policy": "prefer_deployed", "can_json_sha256": "0" * 64})
            self.assertEqual(selected["action"], "keep")
            self.assertEqual((Path(directory) / "current").resolve(), activation)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.schema = fixture_schema(car="Artemis")

    def test_current_release_is_reconciled_without_registry_download(self):
        registry = FakeRegistry({})
        updater = Updater(self.root, registry)
        updater.activate(release(self.schema))
        profile = {"format_version": 1, "schema": fixture_schema(extra=True, car="Artemis").manifest, "releases": []}
        selection = updater.choose(profile)
        self.assertEqual(selection["action"], "reconcile")
        original = (self.root / "current/bin/publishd").read_bytes()
        updater.install(selection)
        self.assertEqual((self.root / "current/bin/publishd").read_bytes(), original)
        self.assertEqual(updater.choose(profile)["action"], "keep")
        self.assertEqual(registry.requested, [])

    def test_selects_compatible_prebuilt_release_and_activates_all_core_files_together(self):
        registry = FakeRegistry({"bad": release(self.schema, projection=False), "good": release(self.schema)})
        updater = Updater(self.root, registry)
        profile = {"format_version": 1, "schema": self.schema.manifest, "releases": ["bad", "good"]}
        selected = updater.choose(profile)
        self.assertEqual(selected["reference"], "good")
        destination = updater.install(selected)
        self.assertEqual((self.root / "current").resolve(), destination)
        self.assertEqual(updater.installed().schema_id, self.schema.schema_id)
        self.assertTrue((destination / "bin/cand").stat().st_mode & 0o111)

    def test_incompatible_registry_does_not_replace_installed_release(self):
        updater = Updater(self.root, FakeRegistry({"bad": release(fixture_schema(value_type="string", car="Artemis"))}))
        original = updater.activate(release(self.schema))
        incompatible = copy.deepcopy(self.schema.manifest)
        for field in incompatible["fields"]:
            if len(field["path"]) == 2:
                field["names"][0] = "another_group"
        profile = {"format_version": 1, "schema": seal_manifest(incompatible), "releases": ["bad"]}
        with self.assertRaises(ValueError):
            updater.choose(profile)
        self.assertEqual((self.root / "current").resolve(), original)

    def test_partial_intersection_keeps_the_actual_installed_release(self):
        updater = Updater(self.root, FakeRegistry({}))
        updater.activate(release(self.schema))
        server = fixture_schema(value_type="string", car="Artemis")
        selection = updater.choose({"format_version": 1, "schema": server.manifest, "releases": []})
        self.assertEqual(selection["action"], "reconcile")
        self.assertEqual(selection["schema_id"], self.schema.schema_id)
        self.assertEqual(selection["excluded"][0]["path"], [3, 1])
        updater.install(selection)
        plan = json.loads((self.root / "current" / PLAN_FILE).read_bytes())
        self.assertIn([3, 2], [entry["path"] for entry in plan["accepted"]])
        self.assertEqual(plan["server"]["schema_id"], server.schema_id)

    def approved(self, producer, server):
        reference = FakeRegistry.repository + "@sha256:" + "a" * 64
        metadata = json.loads(producer["pi_core_manifest.json"])
        profile = {
            "format_version": 1, "selection_policy": "approved_producer", "schema": server.manifest,
            "schema_descriptor_sha256": digest(server.descriptor_set), "releases": [reference],
            "producer_release_id": content_id(metadata), "producer_schema_id": metadata["schema_id"],
            "producer_can_sha256": metadata["can_json_sha256"], "can_json_sha256": "b" * 64,
            "reference": "ghcr.io/org/telemetry@sha256:" + "c" * 64,
        }
        return Updater(self.root, FakeRegistry({reference: producer}), reference, metadata["can_json_sha256"]), profile

    def test_approved_producer_uses_local_can_binding_and_keeps_verified_binary(self):
        producer = release(self.schema)
        updater, profile = self.approved(producer, fixture_schema(extra=True, car="Artemis"))
        original = updater.activate(producer)
        changed = updater.choose(profile)
        self.assertEqual(changed["action"], "reconcile")
        self.assertEqual(changed["schema_id"], self.schema.schema_id)
        self.assertNotEqual(changed["server_schema_id"], self.schema.schema_id)
        self.assertEqual(updater.registry.requested, [])
        activation = updater.install(changed)
        self.assertNotEqual(activation, original)
        for name in EXECUTABLES:
            self.assertEqual((activation / "bin" / name).read_bytes(), producer["bin/" + name])
        plan = (activation / PLAN_FILE).read_bytes()
        self.assertEqual(updater.choose(profile)["action"], "keep")
        for configured in (None, profile["can_json_sha256"]):
            with self.subTest(configured=configured):
                updater.producer_can_sha256 = configured
                with self.assertRaisesRegex(ValueError, "BEVO_CAN_SHA256"):
                    updater.choose(profile)
                self.assertEqual((self.root / "current").resolve(), activation)
                self.assertEqual((activation / PLAN_FILE).read_bytes(), plan)
        self.assertEqual(updater.registry.requested, [])

    def test_unapproved_download_preserves_the_installed_release_and_plan(self):
        approved = release(self.schema, b"approved")
        updater, profile = self.approved(approved, fixture_schema(extra=True, car="Artemis"))
        original = updater.activate(release(self.schema))
        plan = (original / PLAN_FILE).read_bytes()
        updater.registry.versions[profile["releases"][0]] = release(self.schema, b"different")
        with self.assertRaisesRegex(ValueError, "differs from the approved producer"):
            updater.choose(profile)
        self.assert_active_release_unchanged(updater, original)
        self.assertEqual((original / PLAN_FILE).read_bytes(), plan)

    def test_pending_startup_prepares_local_release_before_activation(self):
        for confirmed in (False, True):
            with self.subTest(confirmed=confirmed):
                self.check_pending_activation(confirmed)

    def check_pending_activation(self, confirmed):
        server = fixture_schema(extra=True, car="Artemis")
        updater, pending = self.approved(release(self.schema, b"next"), server)
        original = updater.activate(release(self.schema))
        active = dict(pending, deployment={"consumers": []})
        if not confirmed:
            active["reference"] = pending["reference"][:-1] + "d"
        args = SimpleNamespace(command="startup", server_url="http://localhost/schema/profile.json",
                               network_wait=1, activation_wait=2, active_only=False, upgrade=False)
        headers = {"Authorization": "Bearer fixture"}
        requests = []

        def fetch_request(url, limit, request_headers, timeout=30, *, data=None):
            self.assertEqual(request_headers["Authorization"], headers["Authorization"])
            self.assertEqual((self.root / "current").resolve(), original)
            name = url.removeprefix("http://localhost/schema/")
            requests.append(name)
            if name == "activate":
                self.assertEqual(request_headers["Content-Type"], "application/json")
                self.assertEqual(json.loads(data), {"reference": pending["reference"]})
                self.assertEqual(updater.registry.layers, [0, 1])
                self.assertEqual(timeout, args.activation_wait)
                self.assertTrue(any((self.root / "releases").glob(".staging-*/release/bin/publishd")))
                return b"{}"
            if name == "pending_descriptor.pb":
                return server.descriptor_set
            return canonical_json(pending if name == "pending.json" else active).encode()

        with patch("apps.BEVO.updater.updater.fetch", side_effect=fetch_request):
            if confirmed:
                self.assertTrue(startup(updater, args, headers)["restart_required"])
                current = (self.root / "current").resolve()
                self.assertNotEqual(current, original)
                plan = json.loads((current / PLAN_FILE).read_bytes())
                self.assertEqual(plan["server"]["schema_id"], server.schema_id)
                for name in EXECUTABLES:
                    self.assertEqual((current / "bin" / name).read_bytes(), release(self.schema, b"next")["bin/" + name])
            else:
                with self.assertRaisesRegex(ValueError, "active server profile differs"):
                    startup(updater, args, headers)
                self.assert_active_release_unchanged(updater, original)
        self.assertEqual(requests, ["pending.json", "pending_descriptor.pb", "activate", "profile.json"])

    def test_check_reads_only_active_and_startup_accepts_legacy_404(self):
        files = release(self.schema)
        updater = Updater(self.root, FakeRegistry({}))
        updater.activate(files)
        profile = {"format_version": 1, "schema": self.schema.manifest, "releases": [],
                   "schema_descriptor_sha256": digest(self.schema.descriptor_set)}
        args = SimpleNamespace(command="check", server_url="http://localhost/profile.json", network_wait=1,
                               active_only=False, upgrade=False)
        missing = urllib.error.HTTPError("http://localhost/pending.json", 404, "missing", {}, None)
        reads = [canonical_json(profile).encode(), self.schema.descriptor_set, canonical_json(profile).encode()]
        with patch("apps.BEVO.updater.updater.fetch", side_effect=reads) as fetch:
            self.assertEqual(synchronize(updater, args, {})["action"], "keep")
            self.assertEqual([call.args[0] for call in fetch.call_args_list], [args.server_url, "http://localhost/schema_descriptor.pb", args.server_url])
        args.command = "startup"
        with patch("apps.BEVO.updater.updater.fetch", side_effect=[missing, *reads]):
            self.assertEqual(startup(updater, args, {})["action"], "keep")
        args.active_only = True
        with patch("apps.BEVO.updater.updater.fetch", side_effect=reads) as fetch:
            self.assertEqual(startup(updater, args, {})["action"], "keep")
            self.assertEqual(fetch.call_args_list[0].args[0], args.server_url)

    def test_check_does_not_create_a_local_release_directory(self):
        unused_root = self.root / "unused"
        with patch("sys.argv", ["updater", "check", "--root", str(unused_root)]):
            with self.assertRaisesRegex(ValueError, "server URL is not configured"):
                main()
        self.assertFalse(unused_root.exists())

    def test_projection_for_another_release_cannot_activate(self):
        updater = Updater(self.root, FakeRegistry({}))
        original = updater.activate(release(self.schema))
        changed = release(self.schema, b"next")
        changed[PLAN_FILE] = release(self.schema)[PLAN_FILE]
        with self.assertRaises(ValueError):
            updater.activate(changed)
        self.assertEqual((self.root / "current").resolve(), original)

    def test_tampered_binary_never_activates(self):
        updater = Updater(self.root, FakeRegistry({}))
        original = updater.activate(release(self.schema))
        tampered = release(self.schema, b"next")
        tampered["bin/cand"] += b"tampered"
        with self.assertRaises(ValueError):
            updater.activate(tampered)
        self.assertEqual((self.root / "current").resolve(), original)

    def test_interrupted_executable_download_preserves_the_active_release(self):
        registry = FakeRegistry({"next": release(self.schema, b"next")})
        updater = Updater(self.root, registry)
        original = updater.activate(release(self.schema))
        selection = updater.choose({"format_version": 1, "schema": self.schema.manifest, "releases": ["next"]}, upgrade=True)
        with patch.object(registry, "blob", side_effect=urllib.error.URLError("download interrupted")):
            with self.assertRaises(urllib.error.URLError):
                updater.install(selection)
        self.assert_active_release_unchanged(updater, original)
        self.assertEqual(set((self.root / "releases").iterdir()), {original})

    def test_staging_write_failure_preserves_the_active_release_and_cleans_staging(self):
        updater = Updater(self.root, FakeRegistry({}))
        original = updater.activate(release(self.schema))
        with patch("apps.BEVO.updater.updater.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                updater.activate(release(self.schema, b"next"))
        self.assert_active_release_unchanged(updater, original)
        self.assertEqual(set((self.root / "releases").iterdir()), {original})

    def test_failed_activation_preserves_the_active_release_and_can_be_retried(self):
        updater = Updater(self.root, FakeRegistry({}))
        original = updater.activate(release(self.schema))
        with patch("apps.BEVO.updater.updater.os.replace", side_effect=PermissionError("activation denied")):
            with self.assertRaises(PermissionError):
                updater.activate(release(self.schema, b"next"))
        self.assert_active_release_unchanged(updater, original)
        self.assertFalse(any(path.name.startswith(".staging-") for path in (self.root / "releases").iterdir()))
        destination = updater.activate(release(self.schema, b"next"))
        self.assertEqual((self.root / "current").resolve(), destination)
        self.assertNotEqual(destination, original)
        for name in EXECUTABLES:
            self.assertEqual((self.root / "current" / "bin" / name).read_bytes(), release(self.schema, b"next")["bin/" + name])

    def assert_active_release_unchanged(self, updater, original):
        self.assertEqual((self.root / "current").resolve(), original)
        self.assertEqual(updater.installed().schema_id, self.schema.schema_id)
        for name in EXECUTABLES:
            self.assertEqual((self.root / "current" / "bin" / name).read_bytes(), release(self.schema)["bin/" + name])

    def test_storage_retains_only_current_and_previous_release(self):
        updater = Updater(self.root, FakeRegistry({}))
        paths = [updater.activate(release(self.schema, str(version).encode())) for version in range(4)]
        self.assertEqual(set((self.root / "releases").iterdir()), set(paths[-2:]))

    def test_admin_override_is_persistent_and_never_contacts_server(self):
        source = self.root / "manual"
        (source / "bin").mkdir(parents=True)
        for name, data in release(self.schema).items():
            (source / name).write_bytes(data)
        with patch("sys.argv", ["updater", "override", "--root", str(self.root), "--release", str(source)]), patch("sys.stdout", new_callable=io.StringIO):
            main()
        with patch("sys.argv", ["updater", "update", "--root", str(self.root)]), patch("apps.BEVO.updater.updater.fetch") as reader, patch("sys.stdout", new_callable=io.StringIO) as output:
            main()
            reader.assert_not_called()
            self.assertEqual(json.loads(output.getvalue())["action"], "admin-override-active")
        with patch("sys.argv", ["updater", "clear-override", "--root", str(self.root)]), patch("sys.stdout", new_callable=io.StringIO):
            main()
        self.assertFalse((self.root / "override.json").exists())

    def test_archive_traversal_and_missing_files_are_rejected(self):
        for files in ({"../outside": b"bad"}, {"can.json": b"[]"}):
            with self.assertRaises(ValueError):
                unpack(archive(files), METADATA_FILES, 1024)

    def test_oci_requires_pinned_repository_and_valid_digests(self):
        registry = Registry("ghcr.io/org/bevo", reader=lambda *args: self.fail("must not download"))
        for reference in ("ghcr.io/org/bevo:latest", "ghcr.io/other/bevo@sha256:" + "a" * 64):
            with self.assertRaises(ValueError):
                registry.manifest(reference)
        with self.assertRaises(ValueError):
            verify(b"tampered", "sha256:" + "a" * 64)

    def test_oci_manifest_and_layers_are_verified_before_use(self):
        config = canonical_json({"os": "linux", "architecture": "arm64"}).encode()
        image = canonical_json({"schemaVersion": 2, "config": {"digest": "sha256:" + digest(config), "size": len(config)}, "layers": [0, 1]}).encode()
        registry = Registry("ghcr.io/org/bevo", reader=lambda url, *args: image if "/manifests/" in url else config)
        self.assertEqual(len(registry.manifest("ghcr.io/org/bevo@sha256:" + digest(image))["layers"]), 2)

    def test_redirects_do_not_leak_registry_credentials(self):
        request = urllib.request.Request("https://ghcr.io/blob", headers={"Authorization": "Bearer secret"})
        redirected = SafeRedirect().redirect_request(request, None, 302, "", {}, "https://cdn.example/blob")
        self.assertFalse(redirected.has_header("Authorization"))
        with self.assertRaises(ValueError):
            SafeRedirect().redirect_request(request, None, 302, "", {}, "http://cdn.example/blob")


if __name__ == "__main__":
    unittest.main()
