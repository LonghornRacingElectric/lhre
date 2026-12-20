import csv
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

TARGETS = {
    "steady-state": "standard-eval-steady-state",
    "step-steer": "standard-eval-transient",
    "ramp-steer": "standard-eval-ramp-steer",
}
RESULT_SUFFIX = "_res.csv"


def _number(text):
    text = text.strip()
    if not text:
        return math.nan
    if text.lower().lstrip("+-").startswith("nan"):
        return math.nan
    try:
        return float(text)
    except ValueError:
        return None


def read_table(path):
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    if not rows:
        raise ValueError(f"{path} is empty.")
    header = [name.strip() for name in rows[0]]
    body = [row for row in rows[1:] if any(cell.strip() for cell in row)]
    table = {}
    for i, name in enumerate(header):
        cells = [row[i] if i < len(row) else "" for row in body]
        numbers = [_number(cell) for cell in cells]
        if all(n is not None for n in numbers):
            table[name] = np.asarray(numbers, dtype=float)
        else:
            table[name] = [cell.strip() for cell in cells]
    return table


@dataclass
class BeamngRun:
    id: str
    maneuver: str
    params: dict
    status: dict
    source: dict
    table: dict
    path: Path


def load_beamng_runs(folder):
    runs = []
    for sidecar in sorted(Path(folder).glob("*.json")):
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
        if not isinstance(meta, dict) or "params" not in meta or "maneuver" not in meta:
            continue
        csv_path = sidecar.with_suffix(".csv")
        if not csv_path.is_file():
            continue
        runs.append(BeamngRun(
            meta.get("id", sidecar.stem), meta["maneuver"], meta["params"],
            meta.get("status") or {}, meta.get("source") or {}, read_table(csv_path), csv_path,
        ))
    return runs


def read_metrics(path):
    metrics = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            value = _number(row.get("value") or "")
            key = ((row.get("group") or "").strip(), row["metric"].strip())
            metrics[key] = (row.get("value") if value is None else value, (row.get("units") or "").strip())
    return metrics


@dataclass
class BobsimTarget:
    name: str
    folder: Path
    identity: dict
    metrics: dict
    runs: list = field(default_factory=list)

    def metric(self, name, group=""):
        value = self.metrics.get((group, name), (math.nan, ""))[0]
        return value if isinstance(value, float) else math.nan


def load_bobsim_target(folder):
    folder = Path(folder)
    if not folder.is_dir():
        return None
    identity_path = folder / "identity.json"
    identity = json.loads(identity_path.read_text(encoding="utf-8")) if identity_path.is_file() else {}
    metrics = {}
    for path in sorted((folder / "generated_results").glob("*_metrics.csv")):
        metrics.update(read_metrics(path))
    runs = []
    for manifest_path in sorted(folder.glob("runs/*/*/manifest.json")):
        results = sorted(manifest_path.parent.glob(f"*{RESULT_SUFFIX}"))
        if not results:
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        runs.append((manifest.get("case") or {}, read_table(results[0])))
    return BobsimTarget(folder.name, folder, identity, metrics, runs)


def case_speed(case):
    for key in ("_testVel", "targetVel", "initialVel"):
        if case.get(key) is not None:
            return float(case[key])
    return math.nan
