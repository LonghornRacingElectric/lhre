import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import study_gate

from tools import readme

SIM = Path(__file__).resolve().parents[1]
TEMPLATE = SIM / "tools" / "study_template"
STUDIES = sorted(path for path in (SIM / "studies").iterdir() if path.is_dir() and {p.name for p in path.iterdir()} - {"__pycache__"})


@pytest.mark.parametrize("study", STUDIES, ids=lambda p: p.name)
def test_every_study_passes_the_gate(study):
    assert study_gate.problems(study) == []


@pytest.fixture
def study(tmp_path):
    folder, out = tmp_path / "demo", tmp_path / "out"
    shutil.copytree(TEMPLATE, folder)
    out.mkdir()
    for path in folder.iterdir():
        path.write_text(path.read_text(encoding="utf-8").replace("TODO", "Text"), encoding="utf-8")
    vehicle = tmp_path / "vehicle.yml"
    vehicle.write_text("sprung_mass: {mass_kg: 250.0}\ndriver_mass: {mass_kg: 70.0}\n", encoding="utf-8")
    record = {
        "study": "demo", "utc": "2026-12-25T10:00:00+00:00", "bundle": {"bundle_id": "demo-1"}, "vehicle": {"sha256": "a" * 64},
        "bobsim": {"sha": "b" * 40}, "boblib": {"sha": "c" * 40},
    }
    (out / "provenance.json").write_text(json.dumps(record), encoding="utf-8")
    env = {**os.environ, "OUT_DIR": str(out), "BOBSIM_VEHICLE": str(vehicle)}
    subprocess.run([sys.executable, str(folder / "run.py")], env=env, check=True)
    readme.fill(folder, out)
    return folder


def _edit(name, old, new):
    def edit(study):
        path = study / name
        text = path.read_text(encoding="utf-8")
        assert old in text, f"{old!r} is not in {name}"
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    return edit


BAD = {
    "never ran": (lambda s: (s / "provenance.json").unlink(), "provenance.json is missing"),
    "no answer": (_edit("README.md", "readme.json#answer", "readme.json#max_mass_kg"), "does not show readme.json#answer"),
    "no checks": (_edit("README.md", "readme.json#checks", "readme.json#max_mass_kg"), "does not show readme.json#checks"),
    "typed version": (_edit("README.md", "bbbbbbbbbbbb", "dddddddddddd"), "do not agree on provenance.json#bobsim/sha"),
    "record of another run": (_edit("provenance.json", "2026-12-25", "2026-12-26"), "do not agree on provenance.json#utc"),
    "copy of another study": (_edit("provenance.json", '"study": "demo"', '"study": "other"'), "is the record of another study"),
    "long record": (lambda s: _edit("README.md", "## Why", "## Why\n" + "word " * 700)(s), "more than the 700"),
    "no rule": (_edit("study.yml", "rule: >-", "note: >-"), "study.yml has no rule"),
    "new question, old answer": (_edit("study.yml", "question: ", "question: Another "), "asks another question"),
    "assumption with no source": (_edit("study.yml", "source: ", "note: "), "assumptions/ballast_kg has no status or no source"),
    "assumption with a bare number": (lambda s: _edit("study.yml", "assumptions:", "assumptions:\n  grip: 0.6")(s), "assumptions/grip is not {value, status, source}"),
    "car number in code": (_edit("run.py", "* car_mass_kg(vehicle)", "* 263.1"), "263.1 is data"),
    "import of a study": (_edit("run.py", "import argparse", "import argparse\nimport studies.other.run"), "must not import a study"),
    "template text": (_edit("study.yml", "decision: Text", "decision: TODO"), "study.yml has a TODO"),
}


def test_a_filled_study_passes(study):
    assert study_gate.problems(study) == []


@pytest.mark.parametrize(("edit", "expected"), BAD.values(), ids=BAD.keys())
def test_the_gate_names_each_problem(study, edit, expected):
    edit(study)
    found = study_gate.problems(study)
    assert len(found) == 1, found
    assert expected in found[0]


@pytest.mark.parametrize(
    ("name", "text"),
    [("study.yml", "a: [1"), ("study.yml", "- a"), ("study.yml", "question: a\nassumptions: [0.6]"), ("provenance.json", "{"), ("run.py", "def main(:\n"), ("run.py", "x = (")],
)
def test_a_file_that_does_not_parse_is_a_message_and_not_a_traceback(study, name, text):
    (study / name).write_text(text, encoding="utf-8")
    assert study_gate.problems(study)


def test_an_unfilled_template_does_not_pass():
    assert "provenance.json is missing" in study_gate.problems(TEMPLATE)[0]


@pytest.mark.parametrize(("number", "digits"), [("0.0254", 3), ("280.0", 2), ("1e-6", 1), ("1_000.5", 5), ("1.5494", 5), ("263.1e-3", 4), ("0x1c5cab", 0), ("12345", 0), ("2.5j", 0)])
def test_digits_that_count(number, digits):
    assert study_gate._digits(number) == digits
