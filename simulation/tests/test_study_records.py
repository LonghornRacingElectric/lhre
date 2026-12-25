import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from study_tree import build_tree

from tools import invalidation, provenance, readme
from tools.invalidation import Layout

SIM = Path(__file__).resolve().parents[1]
REAL = Layout(SIM.parent)
STUDY = "simulation/studies/demo"


def _studies(layout: Layout) -> list[Path]:
    return sorted(path.parent for path in (layout.sim / "studies").glob("*/run.py"))


def names_what_it_ran_on(study: Path) -> bool:
    record = invalidation.load_record(study / invalidation.RECORD)
    return record["study"] == study.name and all(record[key]["sha"] for key in ("bobsim", "boblib"))


@pytest.mark.parametrize("study", _studies(REAL), ids=lambda p: p.name)
def test_every_study_names_what_it_ran_on(study):
    assert names_what_it_ran_on(study)


@pytest.fixture
def tree(tmp_path):
    return build_tree(tmp_path, bundle=True)


def _commit_result(repo: Path, tmp_path: Path) -> Path:
    env = {"STUDY": "demo", "BOBSIM_VEHICLE": str(repo / "vehicle/vehicle.yml")}
    record = provenance.build(["studies/demo/run.py"], env, Layout(repo))
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    (out / "provenance.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    readme.fill(repo / STUDY, out)
    return repo / STUDY


def _change_vehicle(repo: Path) -> None:
    vehicle = repo / "vehicle/vehicle.yml"
    vehicle.write_bytes(vehicle.read_bytes().replace(b"mass_kg: 280.0", b"mass_kg: 281.0"))
    bundle = repo / "vehicle/bundle.yml"
    data = yaml.safe_load(bundle.read_text(encoding="utf-8"))
    data["members"]["vehicle"]["sha256"] = invalidation.sha256_file(vehicle)
    bundle.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")


def _stale(repo, capsys, *target):
    argv = ["stale", *target, "--vehicle", str(repo / "vehicle/vehicle.yml")]
    code = invalidation.main(argv, layout=Layout(repo))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_a_run_replaces_the_record_in_the_study_folder(tree, tmp_path):
    study = _commit_result(tree, tmp_path)
    assert (study / "provenance.json").read_bytes() == (tmp_path / "out/provenance.json").read_bytes()
    first = invalidation.load_record(study / "provenance.json")
    _change_vehicle(tree)
    _commit_result(tree, tmp_path)
    assert invalidation.load_record(study / "provenance.json")["vehicle"] != first["vehicle"]


def test_stale_check_reads_a_study_name(tree, tmp_path, capsys):
    _commit_result(tree, tmp_path)
    code, out, err = _stale(tree, capsys, "demo")
    assert (code, out.splitlines()[0]) == (0, "CURRENT demo"), err
    _change_vehicle(tree)
    code, out, _ = _stale(tree, capsys, "demo")
    assert code == 1
    assert out.splitlines()[0] == "STALE demo"
    assert any(line.split()[0] == "vehicle" for line in out.splitlines()[1:])


def test_a_bobsim_boblib_or_vehicle_change_is_stale_but_never_a_failure(tree, tmp_path, capsys):
    study = _commit_result(tree, tmp_path)
    shutil.rmtree(tree / "simulation/bobsim/app")
    (tree / "simulation/bobsim/engines/boblib/BobLib/package.mo").write_text("package BobLib\n  type T = Real;\nend BobLib;\n")
    _change_vehicle(tree)
    code, out, _ = _stale(tree, capsys, "demo")
    assert (code, out.splitlines()[0]) == (1, "STALE demo")
    assert names_what_it_ran_on(study)


def test_stale_check_without_a_target_checks_every_study(tree, tmp_path, capsys):
    _commit_result(tree, tmp_path)
    code, out, _ = _stale(tree, capsys)
    assert (code, out.splitlines()[0]) == (0, "CURRENT demo")
    other = tree / "simulation/studies/other"
    other.mkdir()
    (other / "run.py").write_text("", encoding="utf-8")
    _change_vehicle(tree)
    code, out, err = _stale(tree, capsys)
    assert code == 2
    assert "STALE demo" in out.splitlines()
    assert "other" in err and "provenance" in err


def test_stale_check_cannot_read_a_broken_record(tree, capsys):
    (tree / STUDY / "provenance.json").write_text("not json", encoding="utf-8")
    code, _, err = _stale(tree, capsys, "demo")
    assert code == 2
    assert "Cannot read" in err


def test_stale_check_rejects_a_name_that_is_not_a_study(tree, capsys):
    code, _, err = _stale(tree, capsys, "no-such-study")
    assert code == 2 and "no-such-study" in err


def _dry_run(*args):
    result = subprocess.run(["make", "-n", "stale", "COMPOSE=compose", *args], cwd=SIM, capture_output=True, text=True)  # noqa: PLW1510 pre-existing when the lint gate went on
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_make_stale_checks_one_study_or_every_study():
    assert "sim python tools/invalidation.py stale front-ackermann" in _dry_run("S=front-ackermann")
    assert _dry_run().strip().endswith("sim python tools/invalidation.py stale")
