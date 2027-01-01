import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from bobsim.vehicle.vehicle_io import tire_templates_root

from tools import bundle as vb
from tools import private_tire as pt

SIM = Path(__file__).resolve().parents[1]
REPO = SIM.parent
EXAMPLE = SIM / "bobsim/bobsim/vehicle/tires/16x7p5_10_12psi.tir"


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "vehicle/private").mkdir(parents=True)
    for name in ("vehicle.yml", "bundle.yml"):
        shutil.copyfile(REPO / "vehicle" / name, tmp_path / "vehicle" / name)
    (tmp_path / "vehicle/private/Team Fit v2.tir").write_bytes(EXAMPLE.read_bytes() + b"! private\n")
    return tmp_path


def _read(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _dry_run(private, *args):
    """The commands of a make target, with or without a file in vehicle/private/."""
    text = (SIM / "Makefile").read_text(encoding="utf-8")
    pattern = "$(wildcard ../vehicle/private/*.tir)"
    assert text.count(pattern) == 1
    makefile = text.replace(pattern, "fit.tir" if private else "")
    return subprocess.run(
        ["make", "-n", "-f", "-", *args], cwd=SIM, input=makefile, capture_output=True, text=True, check=False
    )


def test_the_candidate_passes_the_checks_that_make_car_runs(repo, monkeypatch):
    (repo / "simulation/bobsim").mkdir(parents=True)
    (repo / "simulation/bobsim/bobsim").symlink_to(SIM / "bobsim/bobsim", target_is_directory=True)
    monkeypatch.setenv("BOBSIM_RUN_ROOT", str(repo / "simulation/bobsim"))
    vehicle = pt.write_candidate(repo, repo / "simulation/out/private-tire")
    bundle = vb.load_bundle(vehicle.parent / "bundle.yml")
    assert vb.check_bundle(bundle, vehicle, root=repo) == []
    assert vb.check_immutable(vb.load_bundle(repo / "vehicle/bundle.yml"), bundle) == []
    assert bundle.restricted_files() == ["vehicle/private/Team Fit v2.tir"]


def test_the_candidate_changes_only_the_tire(repo):
    committed, private = _read(repo / "vehicle/vehicle.yml"), _read(pt.write_candidate(repo, repo / "out"))
    assert tire_templates_root(private).resolve() == REPO / "vehicle/private"
    committed["paths"]["tire_templates"] = private["paths"]["tire_templates"]
    for block, key in ((committed["front"]["tire"], "template"), (committed["rear"]["tire"], "template"),
                       (committed["aero"], "tire_template")):
        block[key] = "Team Fit v2"
    assert private == committed


def test_a_new_private_file_gets_a_new_bundle_id(repo):
    first = _read(pt.write_candidate(repo, repo / "out").parent / "bundle.yml")["bundle_id"]
    with pt.find_tire(repo / "vehicle/private").open("ab") as handle:
        handle.write(b"! changed\n")
    assert _read(pt.write_candidate(repo, repo / "out").parent / "bundle.yml")["bundle_id"] != first


@pytest.mark.parametrize("names", [[], ["a.tir", "b.tir"]], ids=["none", "two"])
def test_there_must_be_one_private_file(tmp_path, names):
    for name in names:
        (tmp_path / name).touch()
    with pytest.raises(ValueError, match="must hold one .tir file"):
        pt.find_tire(tmp_path)


def test_a_private_tire_cannot_have_the_name_of_a_bobsim_tire(repo):
    # BobSim's Lite targets find a tire by its name in BobSim's own folder, so they would run on the example tire.
    pt.find_tire(repo / "vehicle/private").rename(repo / "vehicle/private" / EXAMPLE.name)
    with pytest.raises(ValueError, match="Rename the file"):
        pt.write_candidate(repo, repo / "out")
    assert not (repo / "out").exists()


def test_the_committed_car_may_use_the_name_of_its_own_tire():
    pt.check_names(REPO / "vehicle/vehicle.yml")


def test_each_run_says_which_tire_it_loads(repo):
    private = pt.write_candidate(repo, repo / "out")
    assert "private, do not share" in pt.describe(private)
    assert "synthetic placeholder" in pt.describe(REPO / "vehicle/vehicle.yml")


@pytest.mark.parametrize(
    ("private", "args", "uses_it"),
    [
        (True, ["car", "T=ggv"], True),
        (False, ["car", "T=ggv"], False),
        (True, ["car", "T=ggv", "TIRE=synthetic"], False),
        (True, ["car", "T=ggv", "VEHICLE=out/soft/vehicle.yml"], False),
        (True, ["study", "S=front-ackermann", "V=team"], True),
        (True, ["study", "S=front-ackermann"], False),
        (True, ["study", "S=front-ackermann", "TIRE=private"], False),
        (True, ["fmu"], False),
    ],
)
def test_only_local_runs_take_the_private_tire(private, args, uses_it):
    run = _dry_run(private, *args)
    assert run.returncode == 0, run.stderr
    assert ("tools/private_tire.py" in run.stdout) is uses_it
    assert ("out/private-tire/vehicle.yml" in run.stdout) is uses_it
    if uses_it and args[0] == "car":
        assert "--private-tire" in run.stdout
    if uses_it and args[0] == "study":
        # BobSim resolves a relative path from its own root, and Git Bash changes an absolute one on the command line.
        command = run.stdout.split("sh -c '", 1)[1]
        assert command.startswith('export BOBSIM_VEHICLE="$PWD/out/private-tire/vehicle.yml" && ')


def test_an_unknown_tire_name_stops_make():
    run = _dry_run(False, "car", "T=ggv", "TIRE=real")
    assert run.returncode != 0 and "TIRE=real is not private or synthetic" in run.stderr


def test_git_ignores_a_private_tire_and_lhre_tracks_no_tire_file():
    ignored = subprocess.run(["git", "check-ignore", "-q", "vehicle/private/fit.tir"], cwd=REPO, check=False)
    tracked = subprocess.run(["git", "ls-files", "*.tir"], cwd=REPO, capture_output=True, text=True, check=False)
    if tracked.returncode != 0:
        pytest.skip("no git checkout")
    assert ignored.returncode == 0
    assert not re.search(r"\S", tracked.stdout), tracked.stdout


@pytest.mark.parametrize("peak", [1.05, 2.0])
def test_the_ackermann_study_gives_each_tire_the_friction_of_the_road(monkeypatch, peak):
    study = SIM / "studies/front-ackermann"
    monkeypatch.syspath_prepend(str(study))
    spec = importlib.util.spec_from_file_location("front_ackermann_run", study / "run.py")
    run = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, run)
    spec.loader.exec_module(run)
    inputs = run.load_inputs(study / "study.yml", _read(REPO / "vehicle/vehicle.yml"), {"PDY1": -peak})
    assert (inputs.mu * peak, inputs.mu_sensitivity * peak) == pytest.approx((1.50, 1.80), rel=1e-3)
