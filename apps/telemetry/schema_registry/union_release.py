"""Validate and deploy an immutable Artemis server union."""

import hashlib
import json
import logging
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import threading
import time
from urllib.request import urlopen

from apps.BEVO.updater.oci import Registry
from apps.BEVO.updater.updater import unpack
from apps.telemetry.schema_registry.catalog import atomic_json
from lib.telemetry.contract import Manifest, Schema, compare
from telemetry.scripts.apply_storage import apply, database_session

REPOSITORY = "ghcr.io/longhornracingelectric/telemetry-union"
LIMIT = 8 * 1024 * 1024
FILES = {"union.json", "deployment.json", "schema_descriptor.pb", "storage.sql", "artemis.prisma"}
CORE = {"ingest", "db-writer", "kafka-bridge", "field_enricher_processor"}
SERVICES = {
    "ingest": ("telemetry-ingest", "TELEMETRY_INGEST_IMAGE"),
    "db-writer": ("telemetry-db-writer", "TELEMETRY_DB_WRITER_IMAGE"),
    "kafka-bridge": ("telemetry-kafka-bridge", "TELEMETRY_KAFKA_BRIDGE_IMAGE"),
    "query_gateway": ("telemetry-query-gateway", "TELEMETRY_QUERY_GATEWAY_IMAGE"),
    "field_enricher_processor": ("telemetry-field-enricher", "TELEMETRY_FIELD_ENRICHER_IMAGE"),
    "board_health_processor": ("telemetry-board-health", "TELEMETRY_BOARD_HEALTH_IMAGE"),
    "events_faults_processor": ("telemetry-events-faults", "TELEMETRY_EVENTS_FAULTS_IMAGE"),
    "car_status_processor": ("telemetry-car-status", "TELEMETRY_CAR_STATUS_IMAGE"),
    "gps_classifier_processor": ("telemetry-gps-classifier", "TELEMETRY_GPS_CLASSIFIER_IMAGE"),
    "lap_timer_processor": ("telemetry-lap-timer", "TELEMETRY_LAP_TIMER_IMAGE"),
    "kafka_processor_track_mapper": ("telemetry-track-mapper", "TELEMETRY_TRACK_MAPPER_IMAGE"),
    "kafka_processor_gg_plot": ("telemetry-gg-plot", "TELEMETRY_GG_PLOT_IMAGE"),
}


def service_key(name):
    if re.fullmatch(r"[^/]+[-_]query_gateway[-_]1", name):
        return "query_gateway"
    return name


def digest_ref(reference, package):
    return isinstance(reference, str) and bool(re.fullmatch(r"ghcr\.io/longhornracingelectric/" + re.escape(package) + r"@sha256:[0-9a-f]{64}", reference))


def previous_wire(previous, current):
    """Build a presence and enum allowlist for a previously deployed subset."""
    accepted, rejected = compare(previous, current)
    if rejected:
        raise ValueError("The candidate changes a deployed field")
    for path, field in previous.fields.items():
        if set(field.get("enum", {}).items()) - set(current.fields[path].get("enum", {}).items()):
            raise ValueError("The candidate removes a deployed enum value")
    return {
        "schema_id": previous.schema_id,
        "fields": {f"{path[0]}.{path[1]}": values for path, values in accepted.items() if len(path) == 2},
    }


class UnionRelease:
    def __init__(self, reference, files):
        if not digest_ref(reference, "telemetry-union") or set(files) != FILES:
            raise ValueError("Invalid Artemis union release")
        self.reference = reference
        self.files = files
        self.union = json.loads(files["union.json"])
        self.metadata = json.loads(files["deployment.json"])
        self.schema = Schema(self.union["schema"], files["schema_descriptor.pb"])
        self.storage = self.union["storage"]
        selected = self.union["selected"]
        if self.schema.manifest["root"] != "artemis.ArtemisSensorData" or self.storage.get("car") != "Artemis":
            raise ValueError("Unexpected car in union release")
        image_map = self.metadata["images"]
        if self.metadata["format_version"] != 1 or not re.fullmatch(r"[0-9a-f]{40}", self.metadata["revision"]):
            raise ValueError("Invalid union release provenance")
        if self.metadata["files"] != {name: hashlib.sha256(value).hexdigest() for name, value in files.items() if name != "deployment.json"}:
            raise ValueError("Union release checksum mismatch")
        if not CORE <= image_map.keys() or any(name not in SERVICES or not digest_ref(ref, SERVICES[name][0]) for name, ref in image_map.items()):
            raise ValueError("Invalid union service images")
        if not selected or selected not in self.union["accepted"] or not digest_ref(selected["bevo_release"], "bevo-core"):
            raise ValueError("The union has no approved BEVO release")
        for name in ("schema_id", "can_json_sha256", "producer_release_id"):
            if not re.fullmatch(r"[0-9a-f]{64}", selected[name]):
                raise ValueError("Invalid producer identity")
        storage = dict(self.storage)
        storage_id = storage.pop("storage_id")
        value = json.dumps(storage, sort_keys=True, separators=(",", ":")).encode()
        if storage_id != hashlib.sha256(value).hexdigest():
            raise ValueError("Invalid union storage identity")

    def profile(self):
        selected = self.union["selected"]
        return {
            "format_version": 1,
            "schema": self.schema.manifest,
            "schema_descriptor_sha256": hashlib.sha256(self.schema.descriptor_set).hexdigest(),
            "storage_id": self.storage["storage_id"],
            "reference": self.reference,
            "selection_policy": "approved_producer",
            "releases": [selected["bevo_release"]],
            "producer_schema_id": selected["schema_id"],
            "producer_can_sha256": selected["can_json_sha256"],
            "producer_release_id": selected["producer_release_id"],
        }, self.schema.descriptor_set


class UnionDeployment:
    """Keep stages separate from active releases on a single server."""

    def __init__(self, config, deployment, storage_ready):
        self.root = Path(config["cache"]).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.repository_root = Path(config["repository_root"]).resolve()
        self.deployment = deployment
        self.storage_ready = storage_ready
        self.bridge_port = int(config.get("bridge_port", 50051))
        self.gateway_port = int(config.get("gateway_port", 8090))
        self.token = os.environ["TELEMETRY_ACTIVATION_TOKEN"]
        if not self.token:
            raise ValueError("Set TELEMETRY_ACTIVATION_TOKEN")
        self.registry = Registry(REPOSITORY, os.getenv("BEVO_REGISTRY_USER", ""), os.getenv("BEVO_REGISTRY_TOKEN", ""))
        self.lock = threading.RLock()

    def state(self):
        marker = self.root / "state.json"
        return json.loads(marker.read_bytes()) if marker.exists() else {}

    def load(self, reference):
        if not digest_ref(reference, "telemetry-union"):
            raise ValueError("Expected an immutable union reference")
        directory = self.root / reference.rsplit(":", 1)[1]
        return UnionRelease(reference, {name: (directory / name).read_bytes() for name in FILES})

    def docker(self, *args, timeout=90, env=None):
        return subprocess.run(self.deployment.command + list(args), env=env, check=True, capture_output=True,
                              text=True, timeout=timeout).stdout

    def enabled(self):
        names = tuple(sorted(set(self.deployment.names())))
        if {service_key(name) for name in names} - SERVICES.keys():
            raise ValueError("An enabled schema consumer has no union image mapping")
        return names

    def verify_images(self, release, enabled):
        images = {}
        for name in enabled:
            reference = release.metadata["images"][service_key(name)]
            self.docker("pull", reference, timeout=180)
            images[name] = self.docker("image", "inspect", "--format", "{{.Id}}", reference).strip()
            container = self.docker("create", reference).strip()
            try:
                with tempfile.TemporaryDirectory() as temporary:
                    directory = Path(temporary)
                    for asset in ("schema_contract.json", "schema_descriptor.pb", "storage_contract.json"):
                        self.docker("cp", container + ":/schema/" + asset, str(directory / asset))
                    schema = Schema((directory / "schema_contract.json").read_bytes(), (directory / "schema_descriptor.pb").read_bytes())
                    if schema.schema_id != release.schema.schema_id or schema.descriptor_set != release.schema.descriptor_set:
                        raise ValueError(f"{name}: image protobuf differs from the union")
                    if json.loads((directory / "storage_contract.json").read_bytes()) != release.storage:
                        raise ValueError(f"{name}: image storage differs from the union")
            finally:
                self.docker("rm", container)
        return images

    def stage(self):
        with self.lock:
            state = self.state()
            if "transition" in state:
                return
            reference, manifest = self.registry.document(REPOSITORY + ":deployment")
            if reference in (state.get("active"), state.get("pending")):
                return
            if len(manifest.get("layers", [])) != 1:
                raise ValueError("Expected one union release archive")
            files = unpack(self.registry.blob(manifest["layers"][0], LIMIT), FILES, LIMIT)
            release = UnionRelease(reference, files)
            enabled = self.enabled()
            images = self.verify_images(release, enabled)
            directory = self.root / reference.rsplit(":", 1)[1]
            with tempfile.TemporaryDirectory(dir=self.root) as temporary:
                pending = Path(temporary) / "release"
                pending.mkdir()
                for name, value in files.items():
                    (pending / name).write_bytes(value)
                if not directory.exists():
                    pending.rename(directory)
            state.update(pending=reference, pending_images=images)
            atomic_json(self.root / "state.json", state)

    def pending(self):
        state = self.state()
        reference = state.get("pending")
        return self.load(reference).profile() if reference else None

    def active(self, observed, descriptor):
        state = self.state()
        if "transition" in state:
            raise ValueError("A union deployment is in progress")
        if not state.get("active"):
            return observed, descriptor
        release = self.load(state["active"])
        self.verify_running(release, state["images"], observed, descriptor)
        result, descriptor = release.profile()
        return {**observed, **result}, descriptor

    def verify_running(self, release, images, result, descriptor):
        deployed = {item["name"]: item["image_id"] for item in result["deployment"]["consumers"]}
        if deployed != images or result["schema"]["schema_id"] != release.schema.schema_id or descriptor != release.schema.descriptor_set:
            raise ValueError("Running images differ from the union")
        if result["storage_id"] != release.storage["storage_id"]:
            raise ValueError("Running storage differs from the union")
        self.storage_ready(release.storage["storage_id"])

    def wait_ready(self, release, enabled):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", self.bridge_port), timeout=2):
                    pass
                if any(service_key(name) == "query_gateway" for name in enabled):
                    with urlopen(f"http://127.0.0.1:{self.gateway_port}/healthz", timeout=2) as response:
                        health = json.load(response)
                    if health.get("storage_id") != release.storage["storage_id"]:
                        raise ValueError("The gateway does not serve the union")
            except (OSError, ValueError):
                time.sleep(1)
                continue
            self.drain_writer()
            return
        raise ValueError("The Artemis bridge or gateway did not become ready")

    def compose_projects(self, enabled):
        projects, previous = {}, {}
        for name in enabled:
            format_string = '{{json .Config.Labels}}'
            labels = json.loads(self.docker("inspect", "--format", format_string, name))
            cwd = Path(labels["com.docker.compose.project.working_dir"])
            configs = labels["com.docker.compose.project.config_files"].split(",")
            if not cwd.is_relative_to(self.repository_root) or any(not Path(path).is_relative_to(self.repository_root) for path in configs):
                raise ValueError("Compose project is outside the configured main checkout")
            key = (str(cwd), labels["com.docker.compose.project"], *configs)
            projects.setdefault(key, {})[name] = labels["com.docker.compose.service"]
            previous[name] = self.docker("inspect", "--format", "{{.Image}}", name).strip()
        return projects, previous

    def replace(self, projects, images, previous_schema):
        for (cwd, name, *files), services in projects.items():
            command = ["compose", "--project-directory", cwd, "--project-name", name,
                       "--env-file", str(self.repository_root / ".env")]
            for location in files:
                command += ["-f", location]
            init_sql = str(self.repository_root / "bazel-bin/lib/codegen/telemetry/artemis_db_init.sql")
            environment = dict(os.environ, TELEMETRY_PREVIOUS_SCHEMA=json.dumps(previous_schema, separators=(",", ":")),
                               ARTEMIS_DB_INIT_SQL=os.getenv("ARTEMIS_DB_INIT_SQL", init_sql))
            for service in services:
                environment[SERVICES[service_key(service)][1]] = images[service]
            if self.deployment.command[0] == "sudo":
                overrides = [f"{key}={value}" for key, value in environment.items()
                             if key in ("ARTEMIS_DB_INIT_SQL", "TELEMETRY_PREVIOUS_SCHEMA") or key in {item[1] for item in SERVICES.values()}]
                subprocess.run(["sudo", "env", *overrides, "docker", *command, "up", "--no-deps",
                                "--no-build", "--pull", "never", "-d", "--wait", "--wait-timeout", "30", *services.values()],
                               check=True, timeout=65, capture_output=True)
            else:
                self.docker(*command, "up", "--no-deps", "--no-build", "--pull", "never", "-d", "--wait",
                            "--wait-timeout", "30", *services.values(), timeout=65, env=environment)

    def drain_writer(self):
        command = ("exec", "kafka", "/opt/kafka/bin/kafka-consumer-groups.sh", "--bootstrap-server", "localhost:9092",
                   "--describe", "--group", "telemetry-db-writer-v1")
        end = time.monotonic() + 30
        last = None
        while time.monotonic() < end:
            offsets = []
            for line in self.docker(*command, timeout=10).splitlines():
                parts = line.split()
                if len(parts) >= 6 and parts[1] == "sensor_data":
                    empty = parts[3:6] == ["-", "0", "-"]
                    if not empty and not (parts[3].isdigit() and parts[4].isdigit() and parts[5] == "0"):
                        offsets = []
                        break
                    offsets.append((parts[2], parts[4]))
            if offsets and offsets == last:
                return
            last = offsets
            time.sleep(1)
        raise ValueError("The Artemis database writer has uncommitted telemetry")

    def promote(self, release, state, observed, descriptor, prior_wire):
        active = {
            "active": release.reference,
            "images": state["pending_images"],
            "previous": state.get("active"),
            "previous_wire": prior_wire,
        }
        atomic_json(self.root / "state.json", active)
        logging.info("Activated Artemis union %s", release.reference)
        return self.active(observed, descriptor)[0]

    def restore(self, state, projects, previous):
        self.replace(projects, previous, state.get("previous_wire"))
        restored, _ = self.deployment.snapshot({"releases": []})
        if {item["name"]: item["image_id"] for item in restored["deployment"]["consumers"]} != previous:
            raise ValueError("The previous images could not be restored")

    def recover(self, release, state):
        transition = state["transition"]
        try:
            observed, descriptor = self.deployment.snapshot({"releases": []})
            self.verify_running(release, state["pending_images"], observed, descriptor)
            self.wait_ready(release, state["pending_images"])
        except (ValueError, RuntimeError, subprocess.SubprocessError):
            projects = {tuple(key): services for key, services in transition["projects"]}
            self.restore(state, projects, transition["previous_images"])
            del state["transition"]
            atomic_json(self.root / "state.json", state)
            return None
        return self.promote(release, state, observed, descriptor, transition["previous_wire"])

    def activate(self, reference):
        with self.lock:
            state = self.state()
            if state.get("active") == reference and "transition" not in state:
                observed, descriptor = self.deployment.snapshot({"releases": []})
                return self.active(observed, descriptor)[0]
            if not reference or reference != state.get("pending"):
                raise ValueError("The requested release is no longer pending")
            release = self.load(reference)
            if "transition" in state:
                recovered = self.recover(release, state)
                if recovered is not None:
                    return recovered
            enabled = self.enabled()
            if set(enabled) != state["pending_images"].keys():
                raise ValueError("Enabled consumers changed after image verification")
            before, _ = self.deployment.snapshot({"releases": []})
            prior_wire = previous_wire(Manifest(before["schema"]), release.schema)
            projects, previous = self.compose_projects(enabled)
            self.drain_writer()
            state["transition"] = {
                "projects": list(projects.items()),
                "previous_images": previous,
                "previous_wire": prior_wire,
            }
            atomic_json(self.root / "state.json", state)
            replaced = False
            try:
                with database_session() as session, session.begin():
                    apply(session, release.storage, release.files["storage.sql"].decode())
                replaced = True
                self.replace(projects, {name: release.metadata["images"][service_key(name)] for name in enabled}, prior_wire)
                self.wait_ready(release, enabled)
                observed, descriptor = self.deployment.snapshot({"releases": []})
                self.verify_running(release, state["pending_images"], observed, descriptor)
            except Exception:
                if replaced:
                    self.restore(state, projects, previous)
                del state["transition"]
                atomic_json(self.root / "state.json", state)
                raise
            return self.promote(release, state, observed, descriptor, prior_wire)
