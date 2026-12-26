import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tools import readme

SIM = Path(__file__).resolve().parents[1]
REPO = SIM.parent


@pytest.fixture
def tree(tmp_path):
    sim = tmp_path / "simulation"
    shutil.copytree(SIM / "tools" / "study_template", sim / "tools" / "study_template")
    shutil.copy(SIM / "Makefile", sim / "Makefile")
    (sim / "studies").mkdir()
    (tmp_path / "vehicle").mkdir()
    for name in ("vehicle.yml", "bundle.yml"):
        shutil.copy(REPO / "vehicle" / name, tmp_path / "vehicle" / name)
    return sim


def _new_study(sim, name):
    return subprocess.run(["make", "new-study", f"S={name}"], cwd=sim, capture_output=True, text=True)  # noqa: PLW1510 pre-existing when the lint gate went on


@pytest.mark.parametrize("leftover", [False, True])
def test_make_init_names_what_an_old_pin_left_in_bobsim(tree, leftover):
    bobsim = tree / "bobsim"
    subprocess.run(["git", "init", "-q", str(bobsim)], check=True)
    if leftover:
        # Git leaves the folder of a nested submodule that moved.
        subprocess.run(["git", "init", "-q", str(bobsim / "old" / "nested")], check=True)
        (bobsim / "old" / "nested" / "model.mo").write_text("", encoding="utf-8")
    done = subprocess.run(
        ["make", "init", "GIT_LF=true", "COMPOSE=true"], cwd=tree, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    assert ("?? old/" in done.stdout) == leftover
    assert ("git submodule deinit -f bobsim" in done.stdout) == leftover


@pytest.fixture
def run_study(tree, tmp_path):
    assert _new_study(tree, "demo-study").returncode == 0
    out = tmp_path / "out"
    out.mkdir()
    record = {
        "study": "demo-study", "utc": "2026-12-25T10:00:00+00:00", "bundle": {"bundle_id": "demo-1"},
        "vehicle": {"sha256": "a" * 64}, "bobsim": {"sha": "b" * 40}, "boblib": {"sha": "c" * 40},
    }
    (out / "provenance.json").write_text(json.dumps(record), encoding="utf-8")
    env = {**os.environ, "OUT_DIR": str(out), "BOBSIM_VEHICLE": str(tmp_path / "vehicle/vehicle.yml")}
    study = tree / "studies" / "demo-study"

    def run():
        result = subprocess.run([sys.executable, str(study / "run.py")], env=env, capture_output=True, text=True, check=False)
        return result, readme.fill(study, out) if result.returncode == 0 else None

    return study, run


def _edit_study(study, change):
    path = study / "study.yml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_new_study_copies_a_template_that_runs_and_fills_its_record(run_study):
    study, run = run_study
    assert sorted(p.name for p in study.iterdir()) == ["README.md", "run.py", "study.yml"]
    result, verdict = run()
    assert result.returncode == 0, result.stderr
    assert verdict.startswith("First answer: ")
    text = (study / "README.md").read_text(encoding="utf-8")
    question = yaml.safe_load((study / "study.yml").read_text(encoding="utf-8"))["question"]
    assert text.startswith(f"# <!-- out:readme.json#question -->{question}<!-- /out -->\n")
    assert "TODO<!-- /out -->" not in text
    assert "2026-12-25<!-- /out -->" in text and f"{'b' * 12}<!-- /out -->" in text
    assert (study / "provenance.json").is_file()


def test_a_rerun_of_the_template_says_if_the_answer_changed(run_study):
    study, run = run_study
    _edit_study(study, lambda d: d.update(max_mass_kg=1.0))
    assert run()[1] == "First answer: too high"
    assert run()[1] == "Same answer: too high"
    _edit_study(study, lambda d: d.update(max_mass_kg=900.0))
    assert "THE ANSWER CHANGED" in run()[1]


@pytest.mark.parametrize(("over_kg", "expected"), [(5.1, "too high"), (4.9, "too close to call"), (-5.1, "low enough")])
def test_the_template_rule_uses_the_smallest_difference_that_counts(run_study, over_kg, expected):
    study, run = run_study
    run()
    heaviest = json.loads((study.parents[2] / "out/readme.json").read_text(encoding="utf-8"))["max_mass_kg"]
    _edit_study(study, lambda d: d.update(max_mass_kg=heaviest - over_kg))
    assert run()[1].splitlines()[-1].endswith(expected)


def test_a_failed_check_stops_the_template_and_keeps_the_record(run_study):
    study, run = run_study
    run()
    before = (study / "README.md").read_bytes()
    _edit_study(study, lambda d: d["sweep"].update(scale=[1.0, 50.0]))
    result, _ = run()
    assert result.returncode != 0
    assert "Checks failed: each mass is that of a car in kg" in result.stderr
    assert (study / "README.md").read_bytes() == before


@pytest.mark.parametrize("name", ["", "Rear-Stabar", "rear_stabar", "-rear", "rear/stabar", "taken"])
def test_new_study_refuses_a_bad_or_existing_name(tree, name):
    (tree / "studies" / "taken").mkdir()
    before = sorted(p.name for p in (tree / "studies").iterdir())
    result = _new_study(tree, name)
    assert result.returncode != 0
    assert sorted(p.name for p in (tree / "studies").iterdir()) == before
