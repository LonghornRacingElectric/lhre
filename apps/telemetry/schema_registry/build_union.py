"""Build and publish the CI-verified Artemis union."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from apps.BEVO.updater.package import archive
from apps.telemetry.schema_registry.union import resolve
from lib.telemetry.contract import canonical_json, content_id

ORGANIZATION = "ghcr.io/longhornracingelectric/"
UNION_REPOSITORY = ORGANIZATION + "telemetry-union"
PRODUCER_REPOSITORY = ORGANIZATION + "bevo-core"
POLICY = Path("apps/telemetry/schema_registry/enrollment.json")
CODEGEN = Path("lib/codegen/telemetry")
IMAGES = {
    "ingest": ("ingest", "ingest", "telemetry-ingest"),
    "db-writer": ("processors/db_writer", "db_writer", "telemetry-db-writer"),
    "kafka-bridge": ("kafka", "kafka_bridge", "telemetry-kafka-bridge"),
    "query_gateway": ("kafka", "query_gateway", "telemetry-query-gateway"),
    "field_enricher_processor": ("processors/field_enricher", "field_enricher", "telemetry-field-enricher"),
    "board_health_processor": ("processors/board_health", "board_health", "telemetry-board-health"),
    "events_faults_processor": ("processors/events_faults", "events_faults", "telemetry-events-faults"),
    "car_status_processor": ("processors/car_status", "car_status", "telemetry-car-status"),
    "gps_classifier_processor": ("processors/gps_classifier", "gps_classifier", "telemetry-gps-classifier"),
    "lap_timer_processor": ("processors/lap_timer", "lap_timer", "telemetry-lap-timer"),
    "kafka_processor_track_mapper": ("processors/track_mapper", "track_mapper", "telemetry-track-mapper"),
    "kafka_processor_gg_plot": ("processors/gg_plot", "gg_plot", "telemetry-gg-plot"),
}


def output(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


def bazel(*args, cwd=None):
    environment = {key: value for key, value in os.environ.items()
                   if key not in {"GH_TOKEN", "GITHUB_TOKEN", "ACTIONS_RUNTIME_TOKEN"}}
    subprocess.run(["bazel", *args, "--config=local", "--config=ci"], cwd=cwd, env=environment, check=True)


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    path.write_text(canonical_json(value) + "\n")


def digest(layout):
    manifests = read(layout / "index.json")["manifests"]
    if len(manifests) != 1 or not re.fullmatch(r"sha256:[0-9a-f]{64}", manifests[0]["digest"]):
        raise ValueError("Expected one OCI image manifest")
    return manifests[0]["digest"]


def validated_heads(policy, repository):
    if policy["format_version"] != 1:
        raise ValueError("Invalid union enrollment version")
    branches = dict(policy["branches"], main={"mode": "track"})
    if policy["selected_branch"] not in branches:
        raise ValueError("Enroll the selected BEVO branch")
    for branch, rule in sorted(branches.items()):
        mode = rule["mode"]
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.\/-]*", branch) or ".." in branch:
            raise ValueError("Invalid enrolled branch name")
        if mode == "hold":
            continue
        try:
            revision = output("git", "rev-parse", "--verify", f"refs/remotes/origin/{branch}^{{commit}}")
        except subprocess.CalledProcessError:
            if branch == "main":
                raise
            yield branch, "", "The enrolled branch no longer exists"
            continue
        if mode == "pin":
            pinned = rule["revision"]
            if not re.fullmatch(r"[0-9a-f]{40}", pinned):
                raise ValueError("Pin the full branch commit SHA")
            subprocess.run(["git", "merge-base", "--is-ancestor", pinned, revision], check=True)
            revision = pinned
        elif mode != "track":
            raise ValueError("Unknown union enrollment mode")
        runs = json.loads(output("gh", "api", f"repos/{repository}/actions/workflows/ci.yml/runs",
                                 "--method", "GET", "-f", f"head_sha={revision}", "-f", "status=success"))["workflow_runs"]
        if not any(run["head_branch"] == branch and run["head_repository"]["full_name"] == repository for run in runs):
            if branch == "main":
                raise ValueError("Current main needs a successful CI run")
            yield branch, revision, "No successful CI run for the enrolled commit"
        else:
            yield branch, revision, None


def candidate(branch, revision, worktree, destination):
    targets = ["//apps/BEVO:pi_core_image", "//lib/codegen/telemetry:signals_json", "//lib/codegen/telemetry:storage_contract"]
    bazel("test", "//lib/spec/...", "//apps/BEVO:release_metadata_test", cwd=worktree)
    bazel("build", *targets, cwd=worktree)
    generated = worktree / "bazel-bin"
    core = generated / "apps/BEVO"
    descriptor = generated / CODEGEN
    layout = core / "pi_core_image"
    reference = PRODUCER_REPOSITORY + "@" + digest(layout)
    destination.mkdir()
    shutil.copytree(layout, destination / "image")
    metadata = read(core / "pi_core_manifest.json")
    return {
        "branch": branch, "revision": revision, "bevo_release": reference,
        "producer_release_id": content_id(metadata),
        "target_schema_fingerprint": metadata.get("target_schema_fingerprint", False),
        "can_json_sha256": metadata["can_json_sha256"],
        "schema": read(descriptor / "artemis_schema_contract.json"),
        "storage": read(descriptor / "storage_contract.json"),
        "signals": read(descriptor / "signals.json"),
        "wire_lock": (worktree / "lib/spec/wire.lock").read_text(),
        "can_json": read(descriptor / "can.json"),
        "layout": str(destination.relative_to(destination.parent.parent) / "image"),
    }


def collect(previous, destination, repository):
    policy = read(POLICY)
    candidates, held = [], []
    for branch, revision, problem in validated_heads(policy, repository):
        if problem:
            held.append({"branch": branch, "revision": revision, "reason": problem})
            continue
        image_dir = destination / "producers" / hashlib.sha256(branch.encode()).hexdigest()[:16]
        image_dir.parent.mkdir(exist_ok=True)
        if branch == "main":
            candidates.append(candidate(branch, revision, Path.cwd(), image_dir))
            continue
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary) / "source"
            subprocess.run(["git", "worktree", "add", "--detach", str(checkout), revision], check=True)
            try:
                candidates.append(candidate(branch, revision, checkout, image_dir))
            except (OSError, subprocess.CalledProcessError, ValueError) as error:
                held.append({"branch": branch, "revision": revision, "reason": f"Candidate build failed: {error}"})
            finally:
                subprocess.run(["git", "worktree", "remove", str(checkout)], check=True)
    union = resolve(previous, candidates, policy["selected_branch"])
    union["held"] += held
    union["held"].sort(key=lambda item: item["branch"])
    union["can_by_branch"] = {item["branch"]: item["can_json"] for item in candidates}
    by_branch = {item["branch"]: item for item in candidates}
    union["main_revision"] = by_branch["main"]["revision"]
    if previous and previous.get("reference"):
        union["previous_reference"] = previous["reference"]
    selected = union["selected"]
    if selected and not next((item["target_schema_fingerprint"] for item in candidates
                              if item["bevo_release"] == selected["bevo_release"]), False):
        union["held"].append({"branch": selected["branch"], "reason": "Rebuild this producer with schema fingerprint support"})
        union["selected"] = None
    write(destination / "union-report.json", union)
    return union, by_branch


def build(destination, previous):
    destination.mkdir(parents=True, exist_ok=True)
    union, candidates = collect(previous, destination, os.environ["GITHUB_REPOSITORY"])
    require_publishable(union)
    revision = candidates["main"]["revision"]
    if previous and previous.get("main_revision") == revision:
        keys = ("schema", "storage", "signals", "wire_lock", "accepted", "selected")
        if all(previous.get(key) == union.get(key) for key in keys):
            print("The deployed union inputs and outputs have no changes.")
            write(destination / "publish.json", {"images": [], "revision": revision, "unchanged": True})
            return
    write(destination / "union.json", {key: value for key, value in union.items() if key != "can_by_branch"})
    generated = CODEGEN / "server_union_input.json"
    original = generated.read_bytes()
    try:
        write(generated, union)
        targets = [f"//apps/telemetry/stack/{directory}:{name}_image" for directory, name, _ in IMAGES.values()]
        bazel("build", "--define", "TELEMETRY_SERVER_UNION=1", *targets, "//lib/codegen/telemetry:artemis_schema")
    finally:
        generated.write_bytes(original)
    images = {}
    publish = []
    for name, (directory, target, package) in IMAGES.items():
        layout = Path("bazel-bin/apps/telemetry/stack") / directory / (target + "_image")
        target_dir = destination / "images" / package
        shutil.copytree(layout, target_dir)
        images[name] = ORGANIZATION + package + "@" + digest(target_dir)
        publish.append({"layout": str(target_dir.relative_to(destination)), "reference": images[name]})
    for producer in union["accepted"]:
        item = candidates.get(producer["branch"])
        if item and item["bevo_release"] == producer["bevo_release"]:
            publish.append({"layout": item["layout"], "reference": item["bevo_release"]})
    generated = Path("bazel-bin") / CODEGEN
    assets = {
        "schema_descriptor.pb": generated / "artemis_schema_descriptor.pb",
        "storage.sql": generated / "storage_update.sql",
        "artemis.prisma": generated / "artemis.prisma",
        "union.json": destination / "union.json",
    }
    manifest = {
        "format_version": 1, "revision": revision, "images": images,
        "files": {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in assets.items()},
    }
    assets["deployment.json"] = destination / "deployment.json"
    write(assets["deployment.json"], manifest)
    archive(destination / "union.tar.gz", assets)
    write(destination / "publish.json", {"images": publish, "revision": revision})


def require_publishable(union):
    if union["held"]:
        reasons = "\n".join(f"{item['branch']}: {item['reason']}" for item in union["held"])
        raise ValueError(f"Resolve held branches before publication:\n{reasons}")
    if not union["selected"] or union["selected"]["branch"] != read(POLICY)["selected_branch"]:
        raise ValueError("The selected producer is unavailable. Retain the published union")


def publish(directory):
    require_publishable(read(directory / "union-report.json"))
    plan = read(directory / "publish.json")
    if plan.get("unchanged"):
        return
    for item in plan["images"]:
        image, sha = item["reference"].rsplit("@", 1)
        if not image.startswith(ORGANIZATION) or not re.fullmatch(r"sha256:[0-9a-f]{64}", sha):
            raise ValueError("Invalid image publication reference")
        layout = (directory / item["layout"]).resolve()
        if not layout.is_relative_to(directory.resolve()) or digest(layout) != sha:
            raise ValueError("The staged image does not match its immutable reference")
        subprocess.run(["oras", "cp", "--from-oci-layout", f"{layout}@{sha}", f"{image}:{sha.replace(':', '-')}"], check=True)
    repository = os.environ["GITHUB_REPOSITORY"]
    current_main = output("gh", "api", f"repos/{repository}/git/ref/heads/main", "--jq", ".object.sha")
    if current_main != plan["revision"]:
        print("Main advanced. Leave the deployment channel unchanged.")
        return
    tag = UNION_REPOSITORY + ":union-" + hashlib.sha256((directory / "union.tar.gz").read_bytes()).hexdigest()
    subprocess.run(["oras", "push", "--image-spec", "v1.0", tag, "union.tar.gz:application/vnd.lhre.telemetry-union.v1+gzip"],
                   check=True, cwd=directory)
    reference = UNION_REPOSITORY + "@" + output("oras", "resolve", tag)
    subprocess.run(["oras", "tag", reference, "deployment"], check=True)
    report = read(directory / "union-report.json")
    report["reference"] = reference
    write(directory / "union-report.json", report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "publish"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    if args.command == "build":
        previous = read(args.previous) if args.previous else None
        build(args.directory.resolve(), previous)
    else:
        publish(args.directory.resolve())


if __name__ == "__main__":
    main()
