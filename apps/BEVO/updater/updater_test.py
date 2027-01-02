import copy
import hashlib
import io
import json
from pathlib import Path
import os
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from apps.BEVO.updater import sign_release, signature
from apps.BEVO.updater.oci import Registry, SafeRedirect, verify
from apps.BEVO.updater.testing import TEST_KEY, SigningKey
from apps.BEVO.updater.updater import EXECUTABLES, METADATA_FILES, PLAN_FILE, Updater, identity_release, main, unpack
from lib.telemetry.contract import canonical_json, seal_manifest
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
        metadata["projection_version"] = 1
    files["pi_core_manifest.json"] = canonical_json(metadata).encode()
    return identity_release(files) if projection else files


class FakeRegistry:
    def __init__(self, versions, sign=TEST_KEY.sign):
        self.versions = versions
        self.sign = sign
        self.requested = []
        self.layers = []

    def signature(self, manifest):
        self.requested.append("signature")
        if self.sign is None:
            raise urllib.error.HTTPError("https://ghcr.io/v2/", 404, "not found", {}, None)
        return self.sign(manifest).hex()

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
            schema = fixture_schema()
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
            schema = fixture_schema()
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
        self.schema = fixture_schema()
        trust = patch.object(signature, "TRUSTED_KEYS", (TEST_KEY.public.hex(),))
        trust.start()
        self.addCleanup(trust.stop)

    def store_signature(self, files):
        manifest = files["pi_core_manifest.json"]
        stored = self.root / "signatures" / signature.tag(manifest)
        stored.parent.mkdir(exist_ok=True)
        stored.write_text(TEST_KEY.sign(manifest).hex())

    def test_current_release_is_reconciled_without_registry_download(self):
        registry = FakeRegistry({})
        updater = Updater(self.root, registry)
        updater.activate(release(self.schema))
        self.store_signature(release(self.schema))
        profile = {"format_version": 1, "schema": fixture_schema(extra=True).manifest, "releases": []}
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
        updater = Updater(self.root, FakeRegistry({"bad": release(fixture_schema(value_type="string"))}))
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
        server = fixture_schema(value_type="string")
        selection = updater.choose({"format_version": 1, "schema": server.manifest, "releases": []})
        self.assertEqual(selection["action"], "reconcile")
        self.assertEqual(selection["schema_id"], self.schema.schema_id)
        self.assertEqual(selection["excluded"][0]["path"], [3, 1])
        updater.install(selection)
        plan = json.loads((self.root / "current" / PLAN_FILE).read_bytes())
        self.assertIn([3, 2], [entry["path"] for entry in plan["accepted"]])
        self.assertEqual(plan["server"]["schema_id"], server.schema_id)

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

    def installed_then_offered(self, files, sign):
        """Install a signed release, then offer `files` with the signature from `sign`."""
        registry = FakeRegistry({"first": release(self.schema), "next": files})
        updater = Updater(self.root, registry)
        active = updater.install(updater.choose(self.profile("first")))
        registry.sign, registry.layers = sign, []
        return updater, updater.choose(self.profile("next"), upgrade=True), active

    def profile(self, *releases, schema=None):
        return {"format_version": 1, "schema": (schema or self.schema).manifest, "releases": list(releases),
                "schema_descriptor_sha256": digest(self.schema.descriptor_set)}

    def run_main(self, command, profile, registry):
        def serve(url, *_, **__):
            return self.schema.descriptor_set if url.endswith(".pb") else json.dumps(profile).encode()
        arguments = ["updater", command, "--root", str(self.root), "--server-url", "https://server/profile.json"]
        with patch("sys.argv", arguments), patch("apps.BEVO.updater.updater.fetch", side_effect=serve), \
                patch("apps.BEVO.updater.updater.Registry", return_value=registry), \
                patch("sys.stdout", new_callable=io.StringIO) as output, patch("sys.stderr", new_callable=io.StringIO):
            main()
        return json.loads(output.getvalue())

    def test_signed_release_installs_and_reconciles_later_without_the_registry(self):
        registry = FakeRegistry({"next": release(self.schema)})
        updater = Updater(self.root, registry)
        updater.install(updater.choose(self.profile("next")))
        updater.registry = None
        selection = updater.choose(self.profile(schema=fixture_schema(extra=True)))
        self.assertEqual(selection["action"], "reconcile")
        self.assertEqual(updater.install(selection), (self.root / "current").resolve())
        self.assertEqual(updater.choose(self.profile(schema=fixture_schema(extra=True)))["action"], "keep")

    def test_release_without_a_signature_is_refused_before_its_executables_download(self):
        updater, selection, active = self.installed_then_offered(release(self.schema, b"next"), None)
        with self.assertRaisesRegex(ValueError, "has no signature.*did not change.*CI signed on main"):
            updater.install(selection)
        self.assertEqual(updater.registry.layers, [0])
        self.assert_active_release_unchanged(updater, active)

    def test_release_signed_by_another_key_is_refused(self):
        other = SigningKey(b"a key that the updater does not know")
        updater, selection, active = self.installed_then_offered(release(self.schema, b"next"), other.sign)
        with self.assertRaisesRegex(ValueError, "not valid for a key that this updater trusts"):
            updater.install(selection)
        self.assert_active_release_unchanged(updater, active)

    def test_signature_of_another_release_is_refused(self):
        genuine = TEST_KEY.sign(release(self.schema)["pi_core_manifest.json"])
        # The attacker changes an executable and writes its new sha256 into the manifest.
        updater, selection, active = self.installed_then_offered(release(self.schema, b"evil"), lambda _: genuine)
        with self.assertRaisesRegex(ValueError, "not valid for a key"):
            updater.install(selection)
        self.assert_active_release_unchanged(updater, active)

    def test_changed_files_under_a_signed_manifest_are_refused(self):
        # The signature covers only the manifest. The sha256 values in the
        # manifest extend it to every other file. This test pins that chain.
        for name in ("bin/cand", "can.json", "schema_descriptor.pb", "schema_contract.json"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as root:
                files = release(self.schema)
                files[name] += b" "
                updater = Updater(root, FakeRegistry({"next": files}))
                with self.assertRaisesRegex(ValueError, "digest mismatch"):
                    updater.install(updater.choose(self.profile("next")))
                self.assertFalse((Path(root) / "current").exists())

    def test_damaged_stored_signature_is_downloaded_again_or_refused(self):
        updater = Updater(self.root, FakeRegistry({}))
        active = updater.activate(release(self.schema))
        self.store_signature(release(self.schema))
        stored = next((self.root / "signatures").iterdir())
        genuine = stored.read_text()
        stored.write_bytes(b"\xff\x00")
        selection = updater.choose(self.profile(schema=fixture_schema(extra=True)))
        with patch.object(updater.registry, "signature", side_effect=urllib.error.URLError("no network")):
            with self.assertRaisesRegex(ValueError, "could not download its signature.*no network"):
                updater.install(selection)
        self.assert_active_release_unchanged(updater, active)
        updater.install(selection)
        self.assertEqual(stored.read_text(), genuine)

    def test_old_unsigned_release_keeps_running_but_is_not_activated_again(self):
        unsigned = FakeRegistry({}, sign=None)
        active = Updater(self.root, unsigned).activate(release(self.schema))
        self.assertEqual(self.run_main("startup", self.profile(), unsigned)["action"], "keep")
        changed = self.profile(schema=fixture_schema(extra=True))
        with self.assertRaisesRegex(ValueError, "has no signature"):
            self.run_main("update", changed, unsigned)
        result = self.run_main("startup", changed, unsigned)
        self.assertEqual(result["action"], "offline-keep")
        self.assertIn("has no signature", result["warning"])
        self.assert_active_release_unchanged(Updater(self.root, unsigned), active)
        # A signed release then replaces it with no manual step.
        signed = FakeRegistry({"next": release(self.schema, b"next")})
        preferred = dict(self.profile("next"), selection_policy="prefer_deployed", can_json_sha256=digest(b"[]"))
        result = self.run_main("startup", preferred, signed)
        self.assertEqual((result["action"], result["signature"]), ("install", "valid"))
        self.assertNotEqual((self.root / "current").resolve(), active)

    def test_check_reports_the_signature_and_installs_nothing(self):
        files = {"next": release(self.schema)}
        self.assertEqual(self.run_main("check", self.profile("next"), FakeRegistry(files))["signature"], "valid")
        with tempfile.TemporaryDirectory() as directory:
            self.root = Path(directory).resolve()
            result = self.run_main("check", self.profile("next"), FakeRegistry(files, sign=None))
            self.assertIn("has no signature", result["signature"])
        self.assertFalse((self.root / "current").exists())

    def test_kept_release_gets_its_signature_before_it_is_needed(self):
        # An older updater installs a signed release but stores no signature.
        registry = FakeRegistry({})
        updater = Updater(self.root, registry)
        updater.activate(release(self.schema))
        self.assertEqual(self.run_main("startup", self.profile(), registry)["action"], "keep")
        self.assertEqual(registry.requested, [])
        result = self.run_main("update", self.profile(), registry)
        self.assertEqual((result["action"], result["signature"]), ("keep", "valid"))
        updater.registry = None
        updater.install(updater.choose(self.profile(schema=fixture_schema(extra=True))))

    def test_unsigned_kept_release_is_reported_and_stays_installed(self):
        registry = FakeRegistry({}, sign=None)
        active = Updater(self.root, registry).activate(release(self.schema))
        result = self.run_main("update", self.profile(), registry)
        self.assertEqual(result["action"], "keep")
        self.assertIn("has no signature", result["signature"])
        self.assert_active_release_unchanged(Updater(self.root, registry), active)

    def test_updater_without_a_pinned_key_refuses_every_install(self):
        updater = Updater(self.root, FakeRegistry({"next": release(self.schema)}))
        with patch.object(signature, "TRUSTED_KEYS", ()), self.assertRaisesRegex(ValueError, "refused release"):
            updater.install(updater.choose(self.profile("next")))
        self.assertFalse((self.root / "current").exists())

    def test_admin_override_warns_that_it_does_not_check_the_signature(self):
        source = self.root / "manual"
        (source / "bin").mkdir(parents=True)
        for name, data in release(self.schema).items():
            (source / name).write_bytes(data)
        arguments = ["updater", "override", "--root", str(self.root), "--release", str(source)]
        with patch.object(signature, "TRUSTED_KEYS", ()), patch("sys.argv", arguments), \
                patch("sys.stdout", new_callable=io.StringIO), patch("sys.stderr", new_callable=io.StringIO) as warning:
            main()
        self.assertIn("does not check the release signature", warning.getvalue())
        self.assertTrue((self.root / "current").exists())

    def test_published_signature_is_the_one_that_the_updater_reads(self):
        files = release(self.schema)
        layout = self.root / "layout"
        (layout / "blobs/sha256").mkdir(parents=True)
        def blob(data):
            (layout / "blobs/sha256" / digest(data)).write_bytes(data)
            return {"digest": "sha256:" + digest(data), "size": len(data)}
        metadata = blob(archive({name: files[name] for name in METADATA_FILES}))
        image = blob(json.dumps({"schemaVersion": 2, "layers": [metadata, metadata]}).encode())
        (layout / "index.json").write_text(json.dumps({"manifests": [image]}))
        published = {}
        def tool(command, **options):
            if command[0] == "openssl":
                self.assertEqual(options["input"], b"private key")
                return subprocess.CompletedProcess(command, 0, TEST_KEY.sign(Path(command[-1]).read_bytes()))
            name, value = command[command.index("--annotation") + 1].removeprefix("index:").split("=", 1)
            self.assertEqual(command[-1], "ghcr.io/org/bevo@" + image["digest"])
            published[command[command.index("--tag") + 1]] = {"schemaVersion": 2, "annotations": {name: value}}
        def reader(url, *_):
            return json.dumps(published["ghcr.io/org/bevo:" + url.rsplit("/", 1)[1]]).encode()
        registry = Registry("ghcr.io/org/bevo", reader=reader)
        environment = {"BEVO_RELEASE_SIGNING_KEY": "private key", "BEVO_REGISTRY_USER": "", "BEVO_REGISTRY_TOKEN": ""}
        arguments = ["sign_release", "--image", str(layout), "--repository", "ghcr.io/org/bevo"]
        with patch("sys.argv", arguments), patch.dict(os.environ, environment), \
                patch.object(sign_release.subprocess, "run", side_effect=tool), \
                patch.object(sign_release, "Registry", return_value=registry), patch("sys.stdout", new_callable=io.StringIO):
            with patch.object(signature, "TRUSTED_KEYS", ()), self.assertRaisesRegex(SystemExit, "does not match a key"):
                sign_release.main()
            self.assertEqual(published, {})
            sign_release.main()
        self.assertTrue(signature.trusted(files["pi_core_manifest.json"], registry.signature(files["pi_core_manifest.json"])))


class Ed25519Test(unittest.TestCase):
    # (public key, message, signature). The first three are from RFC 8032, section 7.1.
    # OpenSSL 3.6.3 made the last one (openssl pkeyutl -sign -rawin).
    VECTORS = (
        ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
         "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
        ("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
         "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
        ("fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
         "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"),
        ("e59cc0f1873b63c5b5d4776f154e76e8b2aef0e9a5e4007e98b5e1fc25b55072", "7b22666f726d61745f76657273696f6e223a317d",
         "fcb8905dcaca409e6354c949eed38bd19a104d8e4c3576f9cdb8118b0e8e60812ccaab00ee44af6676cd7936828e6c941fb76e6f50bc29a1f0485ab40e434f0e"),
    )

    def test_known_signatures_verify_and_changed_ones_do_not(self):
        for key, message, value in self.VECTORS:
            key, message, value = map(bytes.fromhex, (key, message, value))
            with self.subTest(key=key.hex()):
                self.assertTrue(signature.verify(key, message, value))
                self.assertFalse(signature.verify(key, message + b"x", value))
                for position in (0, 31, 32, 63):
                    changed = bytearray(value)
                    changed[position] ^= 1
                    self.assertFalse(signature.verify(key, message, bytes(changed)))

    def test_malformed_signatures_and_keys_are_refused(self):
        key, message, value = map(bytes.fromhex, self.VECTORS[1])
        scalar = int.from_bytes(value[32:], "little") + signature.L
        self.assertFalse(signature.verify(key, message, value[:32] + scalar.to_bytes(32, "little")))
        self.assertFalse(signature.verify(key, message, value[:-1]))
        self.assertFalse(signature.verify(key[:-1], message, value))
        self.assertFalse(signature.verify(b"\xff" * 32, message, value))
        with patch.object(signature, "TRUSTED_KEYS", (key.hex(),)):
            self.assertTrue(signature.trusted(message, value.hex() + "\n"))
            for text in ("", "not hex", None, ["x"], value.hex()[:-2]):
                self.assertFalse(signature.trusted(message, text))

    def test_pinned_keys_are_real_public_keys(self):
        for key in signature.TRUSTED_KEYS:
            self.assertRegex(key, r"\A[0-9a-f]{64}\Z")
            self.assertIsNotNone(signature.decompress(bytes.fromhex(key)))
            self.assertNotEqual(key, TEST_KEY.public.hex())


if __name__ == "__main__":
    unittest.main()
