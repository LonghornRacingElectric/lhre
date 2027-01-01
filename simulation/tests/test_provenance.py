import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from study_tree import build_tree, git

from tools import invalidation, provenance, readme
from tools.invalidation import Layout

SIM = Path(__file__).resolve().parents[1]
ARGV = ["studies/demo/run.py", "--quick"]


@pytest.fixture
def tree(tmp_path):
    return build_tree(tmp_path, bundle=True)


def _env(repo, **extra):
    return {
        "STUDY": "demo",
        "BOBSIM_VEHICLE": str(repo / "vehicle/vehicle.yml"),
        "LHRE_IMAGE_ID": "sha256:feed",
        **extra,
    }


def _build(repo, **extra):
    return provenance.build(ARGV, _env(repo, **extra), Layout(repo))


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_record_has_every_v2_field(tree):
    record = _build(tree, STUDY_VARIANT="quick")
    assert record["schema"] == "lhre.provenance.v2"
    assert record["study"] == "demo" and record["variant"] == "quick"
    assert record["argv"] == ARGV
    assert record["lhre"] == {"sha": git(tree, "rev-parse", "HEAD"), "dirty": False, "source": "git"}
    assert record["bobsim"]["sha"] == git(tree / "simulation/bobsim", "rev-parse", "HEAD")
    assert record["bobsim"]["dirty"] is False
    boblib = tree / "simulation/bobsim/external/BobLib"
    assert record["boblib"]["sha"] == git(boblib, "rev-parse", "HEAD")
    assert record["boblib"]["gitlink"] == record["boblib"]["sha"]
    assert record["boblib"]["dirty"] is False
    assert record["image"] == {"id": "sha256:feed"}
    assert record["vehicle"] == {
        "path": "vehicle/vehicle.yml",
        "sha256": _sha(tree / "vehicle/vehicle.yml"),
        "stored": "checkout",
    }
    assert record["bundle"]["bundle_id"] == "demo-2027-a"
    assert record["bundle"]["sha256"] == _sha(tree / "vehicle/bundle.yml")
    assert record["bundle"]["status"] == "candidate" and record["bundle"]["describes_vehicle"] is True
    tires = {tire["id"]: tire for tire in record["tires"]}
    assert tires["demo_front"]["sha256"] == _sha(tree / "vehicle/tires/demo_front.tir")
    assert tires["demo_front"]["path"] == "vehicle/tires/demo_front.tir"
    code = record["study_code"]
    assert code["files"]["simulation/studies/demo/run.py"] == _sha(tree / "simulation/studies/demo/run.py")
    assert code["files"]["simulation/tools/helper.py"] == _sha(tree / "simulation/tools/helper.py")
    assert len(code["sha256"]) == 64
    keys = invalidation.dependency_keys("demo", tree / "vehicle/vehicle.yml", Layout(tree))
    assert record["invalidation"]["keys"] == keys.values
    assert record["invalidation"]["unavailable"] == {}
    assert record["utc"].endswith("+00:00")


def test_the_record_names_the_candidate_that_the_study_ran_on(tree):
    candidate = tree / "simulation/out/stiff/vehicle.yml"
    candidate.parent.mkdir(parents=True)
    candidate.write_text((tree / "vehicle/vehicle.yml").read_text().replace("280.0", "290.0"))
    record = _build(tree, BOBSIM_VEHICLE=str(candidate))
    assert record["vehicle"]["path"] == "simulation/out/stiff/vehicle.yml"
    assert record["vehicle"]["sha256"] == _sha(candidate) != _sha(tree / "vehicle/vehicle.yml")


def test_record_never_contains_tire_content(tree):
    text = json.dumps(_build(tree))
    assert "FNOMIN" not in text


def test_dirty_trees_are_recorded(tree):
    (tree / "simulation/bobsim/bobsim/vehicle/vehicle_io.py").write_text("def load():\n    return 2\n")
    (tree / "simulation/bobsim/external/BobLib/BobLib/Records/DemoRecord.mo").write_text("record R end R;\n")
    (tree / "simulation/tools/helper.py").write_text("def scale(x):\n    return 4 * x\n")
    record = _build(tree)
    assert record["bobsim"]["dirty"] is True
    assert record["boblib"]["dirty"] is True
    assert record["lhre"]["dirty"] is True


def test_a_changed_tire_byte_changes_the_record(tree):
    before = _build(tree)
    with (tree / "vehicle/tires/demo_rear.tir").open("ab") as handle:
        handle.write(b" ")
    after = _build(tree)
    tires = lambda r: {t["id"]: t["sha256"] for t in r["tires"]}  # noqa: E731
    assert tires(before)["demo_rear"] != tires(after)["demo_rear"]
    assert tires(before)["demo_front"] == tires(after)["demo_front"]


def test_git_failure_is_recorded_as_null_never_guessed(tree):
    shutil.rmtree(tree / "simulation/bobsim/.git")
    record = _build(tree, BOBSIM_SHA="abc123")
    assert record["bobsim"]["sha"] == "abc123"
    assert record["bobsim"]["source"] == "env:BOBSIM_SHA"
    assert record["bobsim"]["dirty"] is None
    assert record["bobsim"]["error"]
    assert record["invalidation"]["keys"]["bobsim:bobsim/vehicle"] is None
    assert "bobsim:bobsim/vehicle" in record["invalidation"]["unavailable"]


def test_missing_image_id_is_null(tree):
    record = provenance.build(ARGV, {**_env(tree), "LHRE_IMAGE_ID": ""}, Layout(tree))
    assert record["image"] == {"id": None}


def test_main_writes_provenance_json(tree, tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"
    for name, value in {**_env(tree), "OUT_DIR": str(out)}.items():
        monkeypatch.setenv(name, value)
    assert provenance.main(ARGV, layout=Layout(tree)) == 0
    text = (out / "provenance.json").read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert json.loads(text)["schema"] == provenance.SCHEMA
    assert "Tire: demo_front, demo_rear (from " in capsys.readouterr().out


def _set_bundle(repo, change):
    path = repo / "vehicle/bundle.yml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")


def _run_main(repo, out, monkeypatch, capsys):
    monkeypatch.delenv("LHRE_REQUIRE_GIT", raising=False)
    for name, value in {**_env(repo), "OUT_DIR": str(out)}.items():
        monkeypatch.setenv(name, value)
    code = provenance.main(ARGV, layout=Layout(repo))
    return code, capsys.readouterr().err


@pytest.mark.parametrize(
    ("change", "warning"),
    [
        (lambda d: d.update(status="superseded", superseded_by="demo-2027-b"), "demo-2027-a is superseded"),
        (lambda d: d["members"]["vehicle"].update(sha256="0" * 64), "does not describe"),
        (lambda d: d["members"]["vehicle"].pop("sha256"), "does not describe"),
    ],
    ids=["superseded", "names another vehicle", "names no vehicle hash"],
)
def test_main_warns_when_the_bundle_cannot_back_the_result(tree, tmp_path, monkeypatch, capsys, change, warning):
    _set_bundle(tree, change)
    code, err = _run_main(tree, tmp_path / "out", monkeypatch, capsys)
    assert code == 0
    assert "warning" in err and warning in err
    assert (tmp_path / "out/provenance.json").is_file()


def test_main_does_not_warn_for_a_bundle_that_describes_the_vehicle(tree, tmp_path, monkeypatch, capsys):
    code, err = _run_main(tree, tmp_path / "out", monkeypatch, capsys)
    assert code == 0 and "warning" not in err


def test_main_fails_when_git_is_required_and_unavailable(tree, tmp_path, monkeypatch, capsys):
    shutil.rmtree(tree / "simulation/bobsim/.git")
    for name, value in {**_env(tree), "OUT_DIR": str(tmp_path / "out"), "LHRE_REQUIRE_GIT": "1"}.items():
        monkeypatch.setenv(name, value)
    assert provenance.main(ARGV, layout=Layout(tree)) == 1
    assert "bobsim" in capsys.readouterr().err
    assert not (tmp_path / "out/provenance.json").exists()


def test_main_stops_before_a_run_that_could_not_name_its_versions(tree, tmp_path, monkeypatch, capsys):
    shutil.rmtree(tree / "simulation/bobsim/external/BobLib/.git")
    code, err = _run_main(tree, tmp_path / "out", monkeypatch, capsys)
    assert code == 1 and "no commit for boblib" in err and "BOBLIB_SHA" in err


def test_a_worktree_record_names_the_commits_that_the_host_gives(tree, tmp_path, monkeypatch, capsys):
    for repo in ("", "simulation/bobsim", "simulation/bobsim/external/BobLib"):
        shutil.rmtree(tree / repo / ".git")
    shas = {"LHRE_SHA": "a" * 40, "BOBSIM_SHA": "b" * 40, "BOBLIB_SHA": "c" * 40}
    for name, value in shas.items():
        monkeypatch.setenv(name, value)
    code, err = _run_main(tree, tmp_path / "out", monkeypatch, capsys)
    assert code == 0, err
    study = tree / "simulation/studies/demo"
    (study / "README.md").write_text("<!-- out:provenance.json#boblib/sha|.12 --><!-- /out -->\n", encoding="utf-8")
    readme.fill(study, tmp_path / "out")
    assert "c" * 12 in (study / "README.md").read_text(encoding="utf-8")


def _dry_run(*args):
    result = subprocess.run(  # noqa: PLW1510 pre-existing when the lint gate went on
        ["make", "-n", "study", "COMPOSE=compose", *args], cwd=SIM, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_make_study_records_argv_variant_image_and_git_policy():
    commands = _dry_run("S=front-ackermann", "ARGS=--quick", "V=smoke")
    assert "python tools/provenance.py studies/front-ackermann/run.py --quick &&" in commands
    assert "python studies/front-ackermann/run.py --quick" in commands
    for name in ("STUDY_VARIANT=smoke", "LHRE_IMAGE_ID=", "LHRE_SHA=", "BOBSIM_SHA=", "BOBLIB_SHA=", "LHRE_REQUIRE_GIT="):
        assert name in commands
    assert "readme.py" not in commands
    assert commands.index("tools/provenance.py") < commands.index("python studies/front-ackermann/run.py")


FAKE_COMPOSE = """\
#!/bin/sh
[ "$1" = config ] && exit
while [ "$1" != sim ]; do
  if [ "$1" = -e ]; then export "$2"; shift; fi
  shift
done
shift
exec "$@"
"""
STUDY_RUN = """\
import json, os, pathlib
answer = pathlib.Path("answer.txt").read_text()
out = pathlib.Path(os.environ["OUT_DIR"])
(out / "readme.json").write_text(json.dumps({"answer": answer}))
if answer == "wrong":
    raise SystemExit("a check failed")
"""


@pytest.fixture
def make_study(tree, tmp_path):
    sim = tree / "simulation"
    shutil.copy(SIM / "Makefile", sim)
    shutil.copytree(SIM / "tools", sim / "tools", dirs_exist_ok=True)
    (sim / "studies/demo/run.py").write_text(STUDY_RUN)
    (sim / "studies/demo/README.md").write_text("<!-- out:readme.json#answer -->TODO<!-- /out -->\n")
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, text in {"python": f'#!/bin/sh\nexec {sys.executable} "$@"\n', "compose": FAKE_COMPOSE}.items():
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    env = {
        **os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "PYTHONPATH": f"{SIM / 'bobsim'}{os.pathsep}{sim}",
        "BOBSIM_VEHICLE": str(tree / "vehicle/vehicle.yml"),
    }

    def run(answer):
        (sim / "answer.txt").write_text(answer)
        return subprocess.run(
            ["make", "study", "S=demo", "COMPOSE=compose"], cwd=sim, env=env, capture_output=True, text=True, check=False
        )

    return sim, run


def test_a_failed_study_run_keeps_the_last_result_and_the_record(make_study):
    sim, run = make_study
    result = run("softer")
    assert result.returncode == 0, result.stderr
    record = (sim / "studies/demo/README.md").read_text()
    assert "softer" in record
    assert run("wrong").returncode != 0
    assert (sim / "studies/demo/README.md").read_text() == record
    assert json.loads((sim / "out/demo/readme.json").read_text()) == {"answer": "softer"}


def test_a_study_result_holds_no_file_of_a_run_that_stopped(make_study):
    sim, run = make_study
    left = sim / "out/.staging/demo/laps.csv"
    left.parent.mkdir(parents=True)
    left.write_text("of another car")
    assert run("softer").returncode == 0
    assert sorted(path.name for path in (sim / "out/demo").iterdir()) == ["provenance.json", "readme.json"]


def test_make_study_gives_no_boblib_commit_when_boblib_is_not_checked_out(tree):
    shutil.copy(SIM / "Makefile", tree / "simulation/Makefile")
    boblib = tree / "simulation/bobsim/external/BobLib"

    def commands():
        result = subprocess.run(
            ["make", "-n", "study", "S=demo", "COMPOSE=compose"], cwd=tree / "simulation", capture_output=True, text=True, check=True
        )
        return result.stdout

    assert f"-e BOBLIB_SHA={git(boblib, 'rev-parse', 'HEAD')} " in commands()
    shutil.rmtree(boblib / ".git")
    assert "-e BOBLIB_SHA= " in commands()


def test_make_study_without_a_variant_updates_the_record():
    assert "&& python tools/readme.py studies/front-ackermann out/front-ackermann" in _dry_run("S=front-ackermann")
