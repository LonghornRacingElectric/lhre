import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

SIM = Path(__file__).resolve().parents[1]
NAME = "TestCar"
BOBLIB = "engines/boblib/BobLib"
METRICS = "four_post_eval_report_metrics.csv"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}

OUR_VEHICLE = f"""\
schema: boblib.vehicle.v1
vehicle:
  name: {NAME}
paths:
  boblib: {BOBLIB}
  tire_templates: ../../vehicle/tires
sprung_mass:
  mass_kg: 160.0
front:
  tire:
    template: fake_tire
rear:
  tire:
    template: fake_tire
"""
BOBSIM_VEHICLE = OUR_VEHICLE.replace("mass_kg: 160.0", "mass_kg: 999.0")
FOUR_POST_CONFIG = "simulations/response/mbd/four_post/four_post_eval_config.yml"
BUNDLE = """\
schema: lhre.vehicle-bundle.v1
bundle_id: test-car-1
status: candidate
members:
  vehicle:
    path: vehicle/vehicle.yml
    sha256: {sha256}
"""

FAKE_VEHICLE_IO = '''\
from pathlib import Path

import yaml


def repo_root():
    return Path(__file__).resolve().parents[1]


def load_yaml(path):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def require_side(data, side):
    return data[side]


def tire_template_name(data, side):
    return side["tire"]["template"]


def tire_templates_root(data):
    return repo_root() / data["paths"]["tire_templates"]
'''

# Stands in for BobSim's makefile: it reads the car from BOBSIM_VEHICLE and
# writes only under BOBSIM_OUT, as BobSim does. A build is skipped when its
# executable exists, so a test can see that make car keeps the build cache.
FAKE_MAKEFILE = f"""\
RESULTS := $(BOBSIM_OUT)/generated_results
BUILD := $(BOBSIM_OUT)/BuildBobLib/FourPostSim
RUNDIR := $(BUILD)/results/run_new

define write_run
\tmkdir -p $(RESULTS) $(RUNDIR)
\ttest -f $(BUILD)/exe || printf 'build\\n' >> $(BUILD)/builds.log
\ttouch $(BUILD)/exe
\tcp "$(BOBSIM_VEHICLE)" $(RESULTS)/seen_vehicle.yml
\tprintf 'metric,value\\nexample,1.0\\n' > $(RESULTS)/{METRICS}
\tprintf 'fake tire\\n' > $(RESULTS)/leaked.tir
\tprintf '{{}}\\n' > $(RUNDIR)/manifest.json
\tmkdir -p "$${{BOBSIM_MODEL_CACHE:-.cache/bobsim/models}}"
\ttouch "$${{BOBSIM_MODEL_CACHE:-.cache/bobsim/models}}/entry"
\tprintf 'log\\n' > $(RUNDIR)/run.log
\tprintf 'time\\n0\\n' > $(RUNDIR)/BobLib.Experiments.Standards.FourPostSim_res.csv
endef

ok:
\t$(write_run)

fail:
\t$(write_run)
\texit 3

dirty:
\t$(write_run)
\tprintf 'changed\\n' >> README.md

checkout-results:
\t$(write_run)
\tmkdir -p simulations/mbd/generated_results
\tprintf 'metric,value\\n' > simulations/mbd/generated_results/{METRICS}

seed-configs:
\ttest "$$BOBSIM_SEED_CONFIGS" = 1
\t$(write_run)

nested-results:
\t$(write_run)
\tprintf 'run\\n' >> results/lap/run.csv

lap-results:
\t$(write_run)
\tmkdir -p $(BOBSIM_OUT)/simulations/lap/results/sweep
\tprintf 'lap,time\\n1,62.1\\n' > $(BOBSIM_OUT)/simulations/lap/results/sweep/laps.csv
\thead -c 1048576 /dev/zero > $(BOBSIM_OUT)/simulations/lap/results/big.csv
\tprintf 'tire\\n' > $(BOBSIM_OUT)/simulations/lap/results/car.tir
\tmkdir -p $(BOBSIM_OUT)/simulations/envelope/Build/GGV
\tprintf 'v,ax,ay\\n' > $(BOBSIM_OUT)/simulations/envelope/Build/GGV/ggv.csv

opt-standard:
\t$(write_run)
\tmkdir -p $(BOBSIM_OUT)/optimization/results
\tprintf 'variant,metric\\n0,1.0\\n' > $(BOBSIM_OUT)/optimization/results/standard_sensitivity_results.csv

standard-eval-four-post:
\t$(write_run)
\tprintf 'four post\\n' >> $(BOBSIM_OUT)/goals.log

lap-eval-qss:
\ttest -f $(RESULTS)/{METRICS}
\tprintf 'lap\\n' >> $(BOBSIM_OUT)/goals.log

opt-solve:
\t$(write_run)
\tmkdir -p $(BOBSIM_OUT)/optimization/Build/StandardSens/solve/variants
\tprintf '{{}}\\n' > $(BOBSIM_OUT)/optimization/Build/StandardSens/solve/last_result.json
\tprintf 'variant\\n' > $(BOBSIM_OUT)/optimization/Build/StandardSens/solve/variants/v0.csv

envelope-ymd:
\tmkdir -p $(BOBSIM_OUT)/simulations/envelope/Build/YMD/cache
\tprintf 'trim\\n' > $(BOBSIM_OUT)/simulations/envelope/Build/YMD/ymd_trim_curve.csv
\tprintf 'limit\\n' > $(BOBSIM_OUT)/simulations/envelope/Build/YMD/ymd_limit_surface.csv
\tprintf 'npz\\n' > $(BOBSIM_OUT)/simulations/envelope/Build/YMD/cache/sweep.npz

odd-name:
\t$(write_run)
\tmkdir -p simulations/mbd/generated_results
\tprintf 'x\\n' > 'simulations/mbd/generated_results/café "q".csv'

empty-folder:
\t$(write_run)
\tmkdir -p .cache/empty

nested-empty-folder:
\t$(write_run)
\tmkdir -p results/lap/empty

nested-link:
\t$(write_run)
\tln -s .. results/lap/link

pycache:
\t$(write_run)
\tprintf 'new bytecode\\n' > common/__pycache__/vehicle_io.cpython-311.pyc

hang:
\t$(write_run)
\ttouch $(RESULTS)/started
\tsleep 60

blocked:
\t$(write_run)
\ttouch $(BOBSIM_OUT)/../generated_results

which:
\t@echo "vehicle=[$(BOBSIM_VEHICLE)] out=[$(BOBSIM_OUT)]"
"""

# Stands in for docker compose: runs the command in simulation/ with the
# compose file's environment, then the -e flags, and keeps running through
# Ctrl-C so the tool inside can finish, as a container does.
FAKE_COMPOSE = '''\
import os
import subprocess
import sys
from pathlib import Path

SIM = Path(__file__).resolve().parent / "lhre" / "simulation"
args = sys.argv[1:]
if args[:2] == ["config", "--images"]:
    print("fake-image:test")
    sys.exit(0)
assert args.pop(0) == "run", args
env = dict(os.environ)
env["BOBSIM_VEHICLE"] = str(SIM.parent / "vehicle" / "vehicle.yml")
env["PYTHONPATH"] = f"{SIM / 'bobsim'}:{SIM}"
while args[0].startswith("-"):
    flag = args.pop(0)
    if flag == "-e":
        key, _, value = args.pop(0).partition("=")
        env[key] = value
assert args.pop(0) == "sim", args
process = subprocess.Popen(args, cwd=SIM, env=env)
while True:
    try:
        sys.exit(process.wait())
    except KeyboardInterrupt:
        pass
'''

# Stands in for docker on the host: make car asks it for the id of the sim
# image. FAKE_IMAGE_ID sets the id, and an empty value means docker cannot
# name the image.
FAKE_DOCKER = """\
#!/bin/sh
printf '%s\\n' "${FAKE_IMAGE_ID-sha256:image-one}"
"""

FAKE_BUNDLE_CHECK = '''\
import hashlib
import sys
from pathlib import Path

import yaml

bundle = Path(sys.argv[sys.argv.index("--bundle") + 1])
vehicle = Path(sys.argv[sys.argv.index("--vehicle") + 1])
expected = yaml.safe_load(bundle.read_text(encoding="utf-8"))["members"]["vehicle"]["sha256"]
if hashlib.sha256(vehicle.read_bytes()).hexdigest() != expected:
    print("FAIL: members.vehicle.sha256 does not match the vehicle.")
    sys.exit(1)
'''


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env={**os.environ, **GIT_ENV})


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def lhre(tmp_path):
    root = tmp_path / "lhre"
    _write(root / "vehicle" / "vehicle.yml", OUR_VEHICLE)
    _write(root / "vehicle" / "bundle.yml", BUNDLE.format(sha256=hashlib.sha256(OUR_VEHICLE.encode()).hexdigest()))
    _write(root / "vehicle" / "tires" / "fake_tire.tir", "FAKE TIRE\n")
    sim = root / "simulation"
    for name in ("Makefile", "tools/car.py", "tools/car_identity.py"):
        _write(sim / name, (SIM / name).read_text(encoding="utf-8"))
    _write(sim / "tools" / "bundle.py", FAKE_BUNDLE_CHECK)
    bobsim = sim / "bobsim"
    _write(bobsim / "vehicle.yml", BOBSIM_VEHICLE)
    _write(bobsim / "README.md", "fake BobSim\n")
    _write(bobsim / "makefile", FAKE_MAKEFILE)
    # The result folder is ignored as in BobSim's own .gitignore.
    _write(
        bobsim / ".gitignore",
        "__pycache__/\n.cache/\n/results/\nsimulations/mbd/generated_results/**\n!simulations/mbd/generated_results/\n",
    )
    _write(bobsim / "common" / "__init__.py", "")
    _write(bobsim / "common" / "vehicle_io.py", FAKE_VEHICLE_IO)
    _write(bobsim / FOUR_POST_CONFIG, "procedure:\n  heaveMagnitude: 0.03\n")
    _git(bobsim, "init", "-q")
    _git(bobsim, "add", "-A")
    _git(bobsim, "commit", "-q", "-m", "fake BobSim")
    _git(root, "init", "-q")
    _write(root / ".gitignore", "simulation/bobsim/\nsimulation/out/\n__pycache__/\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fake lhre")
    _write(tmp_path / "compose.py", FAKE_COMPOSE)
    _write(tmp_path / "bin" / "docker", FAKE_DOCKER)
    (tmp_path / "bin" / "docker").chmod(0o755)
    return root


def _compose(lhre):
    return f"{sys.executable} {lhre.parent / 'compose.py'}"


def _env(lhre, **extra):
    path = f"{lhre.parent / 'bin'}{os.pathsep}{os.environ['PATH']}"
    return {**os.environ, **GIT_ENV, "PATH": path, **extra}


def _make(lhre, *args, **env):
    return subprocess.run(  # noqa: PLW1510 the tests read returncode
        ["make", *args, f"COMPOSE={_compose(lhre)}"],
        cwd=lhre / "simulation",
        capture_output=True,
        text=True,
        env=_env(lhre, **env),
    )


def _make_car(lhre, target, *args, **env):
    return _make(lhre, "car", f"T={target}", *args, **env)


def _bobsim_status(lhre):
    return subprocess.run(
        ["git", "status", "--porcelain", "--ignore-submodules=none"],
        cwd=lhre / "simulation" / "bobsim",
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def _out(lhre, target):
    return lhre / "simulation" / "out" / "car" / target


def _identity(lhre, target):
    return json.loads((_out(lhre, target) / "identity.json").read_text(encoding="utf-8"))


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_make_car_hands_bobsim_our_vehicle_and_leaves_bobsim_untouched(lhre):
    result = _make_car(lhre, "ok")
    assert result.returncode == 0, result.stdout + result.stderr

    bobsim = lhre / "simulation" / "bobsim"
    out = _out(lhre, "ok")
    our_vehicle = lhre / "vehicle" / "vehicle.yml"
    assert (out / "generated_results" / "seen_vehicle.yml").read_bytes() == our_vehicle.read_bytes()
    assert (bobsim / "vehicle.yml").read_text(encoding="utf-8") == BOBSIM_VEHICLE
    assert _bobsim_status(lhre) == ""

    assert (out / "vehicle.yml").read_bytes() == our_vehicle.read_bytes()
    assert (out / "generated_results" / METRICS).is_file()
    run = out / "runs" / "FourPostSim" / "run_new"
    assert {p.name for p in run.iterdir()} == {
        "manifest.json",
        "run.log",
        "BobLib.Experiments.Standards.FourPostSim_res.csv",
    }
    assert not list((out / "generated_results").glob("*.tir")), "make car copied a .tir file into the outputs"
    assert (out / "target.log").is_file()

    identity = _identity(lhre, "ok")
    assert identity["schema"] == "lhre.car-run.v2"
    assert "records" not in identity
    assert identity["status"] == "ok", identity
    assert identity["failures"] == []
    assert identity["target"] == "ok"
    assert identity["target_exit_status"] == 0
    assert identity["vehicle"]["name"] == NAME
    assert identity["vehicle"]["sha256"] == _sha256(our_vehicle)
    assert identity["vehicle"]["executed_sha256"] == _sha256(our_vehicle)
    assert identity["vehicle"]["candidate"] is False
    assert identity["bobsim"]["commit"] and identity["bobsim"]["clean_after"] is True
    assert identity["lhre"]["commit"] and identity["lhre"]["dirty"] is False
    assert identity["image"]["name"] == "fake-image:test"
    assert identity["tires"] == [
        {"template": "fake_tire", "axles": ["front", "rear"], "sha256": _sha256(lhre / "vehicle/tires/fake_tire.tir")}
    ]
    assert identity["bundle"] == {
        "path": "vehicle/bundle.yml",
        "sha256": _sha256(lhre / "vehicle" / "bundle.yml"),
        "bundle_id": "test-car-1",
        "status": "candidate",
        "describes_vehicle": True,
    }
    outputs = {item["path"]: item["sha256"] for item in identity["outputs"]}
    assert outputs[f"generated_results/{METRICS}"] == _sha256(out / "generated_results" / METRICS)
    assert outputs["four_post_eval_config.yml"] == _sha256(bobsim / FOUR_POST_CONFIG)
    assert not [path for path in outputs if path.startswith(".bobsim/")], "the build cache is not an output"


def test_make_car_keeps_the_build_and_clears_the_last_results(lhre):
    assert _make_car(lhre, "ok").returncode == 0
    cache = _out(lhre, "ok") / ".bobsim"
    _write(cache / "BuildBobLib/FourPostSim/results/run_old/run.log", "an older run\n")
    _write(cache / "generated_results/old_car_metrics.csv", "metric,value\nold,1\n")
    _write(_out(lhre, "ok") / "left_over.txt", "from an older run\n")

    result = _make_car(lhre, "ok")
    assert result.returncode == 0, result.stdout + result.stderr
    out = _out(lhre, "ok")
    assert (cache / "BuildBobLib/FourPostSim/builds.log").read_text(encoding="utf-8") == "build\n"
    assert {p.name for p in (out / "runs" / "FourPostSim").iterdir()} == {"run_new"}
    assert not (out / "generated_results" / "old_car_metrics.csv").exists()
    assert not (out / "left_over.txt").exists()


def test_make_car_rebuilds_after_the_sim_image_changes(lhre):
    build = _out(lhre, "ok") / ".bobsim" / "BuildBobLib"
    marker = build / "from_an_older_build"
    stamp = _out(lhre, "ok") / ".bobsim" / "image_id"

    assert _make_car(lhre, "ok", FAKE_IMAGE_ID="sha256:image-one").returncode == 0
    _write(marker, "kept\n")
    assert _make_car(lhre, "ok", FAKE_IMAGE_ID="sha256:image-one").returncode == 0
    assert marker.exists()
    assert _identity(lhre, "ok")["image"]["id"] == "sha256:image-one"

    result = _make_car(lhre, "ok", FAKE_IMAGE_ID="sha256:image-two")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not marker.exists()
    assert (build / "FourPostSim" / "builds.log").read_text(encoding="utf-8") == "build\n"
    assert stamp.read_text(encoding="utf-8") == "sha256:image-two"

    # docker cannot name the image, so nothing shows that the build is current.
    _write(marker, "kept\n")
    result = _make_car(lhre, "ok", FAKE_IMAGE_ID="")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not marker.exists()
    assert not stamp.exists()
    assert _identity(lhre, "ok")["image"]["id"] is None


def test_make_car_leaves_a_run_folder_the_host_can_delete(lhre):
    assert _make_car(lhre, "ok").returncode == 0
    out = _out(lhre, "ok")
    # The container makes out/ and out/car/ too when they are missing.
    for path in [out.parent.parent, out.parent, out, *out.rglob("*")]:
        mode = path.stat().st_mode
        assert mode & stat.S_IWOTH, f"{path} is not writable by everyone"


def _candidate(lhre, bundle_sha256=None):
    vehicle = OUR_VEHICLE.replace("mass_kg: 160.0", "mass_kg: 170.0")
    folder = lhre / "simulation" / "out" / "cand"
    _write(folder / "vehicle.yml", vehicle)
    _write(folder / "bundle.yml", BUNDLE.format(sha256=bundle_sha256 or hashlib.sha256(vehicle.encode()).hexdigest()))
    return folder / "vehicle.yml"


def test_make_car_runs_a_candidate_vehicle_into_its_own_folder(lhre):
    assert _make_car(lhre, "ok").returncode == 0
    candidate = _candidate(lhre)
    result = _make_car(lhre, "ok", "VEHICLE=out/cand/vehicle.yml")
    assert result.returncode == 0, result.stdout + result.stderr

    assert _bobsim_status(lhre) == ""
    assert (_out(lhre, "ok--cand") / "generated_results" / "seen_vehicle.yml").read_bytes() == candidate.read_bytes()
    assert (_out(lhre, "ok--cand") / "vehicle.yml").read_bytes() == candidate.read_bytes()
    assert (_out(lhre, "ok") / "vehicle.yml").read_bytes() == (lhre / "vehicle" / "vehicle.yml").read_bytes()
    identity = _identity(lhre, "ok--cand")
    assert identity["status"] == "ok", identity
    assert identity["vehicle"]["path"] == "simulation/out/cand/vehicle.yml"
    assert identity["vehicle"]["sha256"] == _sha256(candidate)
    assert identity["vehicle"]["candidate"] is True
    assert identity["bundle"]["path"] == "simulation/out/cand/bundle.yml"
    assert identity["bundle"]["describes_vehicle"] is True
    assert "is not the vehicle member" in result.stdout
    assert _identity(lhre, "ok")["vehicle"]["candidate"] is False


def test_make_car_stops_before_the_target_on_a_candidate_that_fails_the_check(lhre):
    _candidate(lhre, bundle_sha256="0" * 64)
    result = _make_car(lhre, "ok", "VEHICLE=out/cand/vehicle.yml")
    assert result.returncode != 0
    assert "fails the candidate check" in result.stderr
    assert not _out(lhre, "ok--cand").exists()
    assert _bobsim_status(lhre) == ""


def test_make_car_fails_without_a_vehicle_bundle(lhre):
    (lhre / "vehicle" / "bundle.yml").unlink()
    _git(lhre, "commit", "-q", "-am", "no bundle")
    result = _make_car(lhre, "ok")
    assert result.returncode != 0
    assert "bundle" in result.stdout + result.stderr
    identity = _identity(lhre, "ok")
    assert identity["status"] == "failed"
    assert identity["bundle"] is None
    assert _bobsim_status(lhre) == ""


def test_make_car_records_a_bundle_that_does_not_describe_the_vehicle(lhre):
    (lhre / "vehicle" / "bundle.yml").write_text(BUNDLE.format(sha256="0" * 64), encoding="utf-8")
    _git(lhre, "commit", "-q", "-am", "stale bundle")
    result = _make_car(lhre, "ok")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "does not describe" in result.stdout
    assert _identity(lhre, "ok")["bundle"]["describes_vehicle"] is False


def test_make_car_marks_a_dirty_lhre_tree(lhre):
    (lhre / "simulation" / "Makefile").write_text(
        (lhre / "simulation" / "Makefile").read_text(encoding="utf-8") + "\n", encoding="utf-8"
    )
    assert _make_car(lhre, "ok").returncode == 0
    assert _identity(lhre, "ok")["lhre"]["dirty"] is True


def test_make_car_keeps_the_outputs_of_a_failing_target(lhre):
    result = _make_car(lhre, "fail")
    assert result.returncode != 0
    assert "make -C bobsim fail failed with exit status 2." in result.stdout
    assert _bobsim_status(lhre) == ""
    identity = _identity(lhre, "fail")
    assert identity["status"] == "failed"
    assert identity["target_exit_status"] == 2
    assert identity["bobsim"]["clean_after"] is True
    assert (_out(lhre, "fail") / "runs/FourPostSim/run_new/run.log").is_file()


def test_make_car_fails_when_the_target_leaves_bobsim_changed(lhre):
    result = _make_car(lhre, "dirty")
    assert result.returncode != 0
    assert "README.md" in result.stdout + result.stderr
    identity = _identity(lhre, "dirty")
    assert identity["status"] == "failed"
    assert identity["target_exit_status"] == 0
    assert identity["bobsim"]["clean_after"] is False


def test_make_car_writes_a_failed_identity_after_an_interrupt(lhre):
    started = _out(lhre, "hang") / ".bobsim" / "generated_results" / "started"
    process = subprocess.Popen(
        ["make", "car", "T=hang", f"COMPOSE={_compose(lhre)}"],
        cwd=lhre / "simulation",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=_env(lhre),
        start_new_session=True,
    )
    deadline = time.monotonic() + 30
    while not started.exists() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.1)
    assert started.exists(), "The fake target did not start."
    os.killpg(process.pid, signal.SIGINT)
    output, _ = process.communicate(timeout=60)
    assert process.returncode != 0, output
    assert _bobsim_status(lhre) == "", output
    identity = _identity(lhre, "hang")
    assert identity["status"] == "failed"
    assert "make car was interrupted." in identity["failures"]


def test_make_car_writes_its_identity_when_the_outputs_cannot_be_copied(lhre):
    # A file where the generated_results folder goes makes copy_outputs fail.
    result = _make_car(lhre, "blocked")
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    identity = _identity(lhre, "blocked")
    assert identity["status"] == "failed"
    assert any(f.startswith("Cannot copy the outputs:") for f in identity["failures"]), identity["failures"]
    assert _out(lhre, "blocked").stat().st_mode & 0o777 == 0o777


def test_make_car_writes_its_identity_when_interrupted_while_it_clears_the_run_folder(lhre, monkeypatch):
    from tools import car

    def interrupted_clear(out):
        out.mkdir(parents=True, exist_ok=True)
        signal.raise_signal(signal.SIGTERM)

    monkeypatch.chdir(lhre / "simulation")
    monkeypatch.setattr(car, "clear_run_folder", interrupted_clear)
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        status = car.main(["car.py", "ok", "../vehicle/vehicle.yml", "out/car/ok"])
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)
    assert status == 1
    identity = _identity(lhre, "ok")
    assert "make car was interrupted." in identity["failures"]
    assert identity["target_exit_status"] is None


def test_make_car_ignores_a_second_signal_while_it_stops(lhre, monkeypatch):
    from tools import car

    def interrupted_twice(out):
        out.mkdir(parents=True, exist_ok=True)
        signal.raise_signal(signal.SIGTERM)

    def copy_with_a_second_signal(out):
        signal.raise_signal(signal.SIGHUP)
        signal.raise_signal(signal.SIGINT)

    monkeypatch.chdir(lhre / "simulation")
    monkeypatch.setattr(car, "clear_run_folder", interrupted_twice)
    monkeypatch.setattr(car, "copy_outputs", copy_with_a_second_signal)
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        status = car.main(["car.py", "ok", "../vehicle/vehicle.yml", "out/car/ok"])
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)
    assert status == 1
    assert "make car was interrupted." in _identity(lhre, "ok")["failures"]


def test_make_car_writes_its_identity_when_the_first_signal_comes_during_cleanup(lhre, monkeypatch):
    from tools import car

    def copy_with_a_signal(out):
        signal.raise_signal(signal.SIGTERM)

    monkeypatch.chdir(lhre / "simulation")
    monkeypatch.setattr(car, "clear_run_folder", lambda out: out.mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(car, "run_target", lambda target, vehicle, out: 0)
    monkeypatch.setattr(car, "copy_outputs", copy_with_a_signal)
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        status = car.main(["car.py", "ok", "../vehicle/vehicle.yml", "out/car/ok"])
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)
    assert status == 1
    identity = _identity(lhre, "ok")
    assert identity["target_exit_status"] == 0
    assert identity["failures"].count("make car was interrupted.") == 1
    assert _out(lhre, "ok").stat().st_mode & 0o777 == 0o777


def _session_processes(sid):
    """Return (pid, argv) of each live process in session sid."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        # A process can exit while we read it, and other tests start and stop
        # processes in parallel.
        try:
            if os.getsid(int(entry.name)) != sid:
                continue
            stat = (entry / "stat").read_text(encoding="utf-8")
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except (OSError, ProcessLookupError):
            continue
        if stat.rsplit(")", 1)[1].split()[0] != "Z":
            found.append((int(entry.name), [arg.decode(errors="replace") for arg in argv if arg]))
    return found


def _children(pid):
    """Return the pids of the live child processes of pid."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (entry / "stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
        except OSError:
            continue
        if fields[0] != "Z" and int(fields[1]) == pid:
            found.append(int(entry.name))
    return found


def test_make_car_stops_the_target_when_only_it_gets_sigterm(lhre):
    # A CI cancel or docker stop signals car.py alone, not its process group.
    started = _out(lhre, "hang") / ".bobsim" / "generated_results" / "started"
    process = subprocess.Popen(
        ["make", "car", "T=hang", f"COMPOSE={_compose(lhre)}"],
        cwd=lhre / "simulation",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=_env(lhre),
        start_new_session=True,
    )
    target = []
    try:
        deadline = time.monotonic() + 30
        while not started.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        assert started.exists(), "The fake target did not start."
        car = [pid for pid, argv in _session_processes(process.pid) if argv[1:2] == ["tools/car.py"]]
        assert len(car) == 1, car
        # car.py starts the target make in a session of its own.
        target = _children(car[0])
        assert len(target) == 1, target
        assert _session_processes(target[0]), "The target is not in its own session."
        os.kill(car[0], signal.SIGTERM)
        output, _ = process.communicate(timeout=60)
        assert process.returncode != 0, output
        identity = _identity(lhre, "hang")
        assert "make car was interrupted." in identity["failures"]
        assert not _session_processes(target[0]), output
    finally:
        for group in [process.pid, *target]:
            try:
                os.killpg(group, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_make_car_stops_the_target_when_a_signal_comes_as_it_starts(lhre, monkeypatch):
    from tools import car

    started = []

    class SignalAfterStart(subprocess.Popen):
        # The first read of stdout raises, as a signal that comes just after
        # Popen returns does.
        armed = False

        @property
        def stdout(self):
            if self.armed:
                self.armed = False
                raise KeyboardInterrupt
            return self._stdout

        @stdout.setter
        def stdout(self, value):
            self._stdout = value

    def popen(command, **kwargs):
        process = SignalAfterStart(command, **kwargs)
        process.armed = True
        started.append(process)
        return process

    monkeypatch.chdir(lhre / "simulation")
    monkeypatch.setattr(car.subprocess, "Popen", popen)
    out = Path("out/car/hang")
    out.mkdir(parents=True)
    try:
        with pytest.raises(KeyboardInterrupt):
            car.run_target("hang", Path("../vehicle/vehicle.yml"), out)
        assert len(started) == 1
        assert started[0].returncode is not None
        assert not _session_processes(started[0].pid)
    finally:
        for process in started:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_make_car_stops_the_target_when_a_signal_comes_during_popen(lhre, monkeypatch):
    from tools import car

    started = []
    real_popen = subprocess.Popen

    def popen(command, **kwargs):
        process = real_popen(command, **kwargs)
        started.append(process)
        # The signal comes after the child exists and before Popen returns.
        signal.raise_signal(signal.SIGTERM)
        return process

    monkeypatch.chdir(lhre / "simulation")
    monkeypatch.setattr(car.subprocess, "Popen", popen)
    out = Path("out/car/hang")
    out.mkdir(parents=True)
    saved = signal.getsignal(signal.SIGTERM)
    car._signals.reset()
    signal.signal(signal.SIGTERM, car._signals.handle)
    try:
        with pytest.raises(KeyboardInterrupt):
            car.run_target("hang", Path("../vehicle/vehicle.yml"), out)
        assert len(started) == 1
        assert started[0].returncode is not None
        assert not _session_processes(started[0].pid)
    finally:
        signal.signal(signal.SIGTERM, saved)
        for process in started:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_make_car_marks_a_run_interrupted_by_a_signal_while_it_writes_its_identity(lhre, monkeypatch):
    from tools import car

    real_build = car.car_identity.build_identity
    calls = []

    def build_with_a_signal(*args):
        calls.append(args)
        if len(calls) == 1:
            signal.raise_signal(signal.SIGTERM)
        return real_build(*args)

    monkeypatch.chdir(lhre / "simulation")
    monkeypatch.setattr(car, "clear_run_folder", lambda out: out.mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(car, "run_target", lambda target, vehicle, out: 0)
    monkeypatch.setattr(car.car_identity, "build_identity", build_with_a_signal)
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        status = car.main(["car.py", "ok", "../vehicle/vehicle.yml", "out/car/ok"])
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)
    assert status == 1
    assert len(calls) == 2
    assert _identity(lhre, "ok")["failures"].count("make car was interrupted.") == 1


def test_make_car_marks_a_run_interrupted_by_a_signal_while_it_opens_the_run_folder(lhre, monkeypatch):
    from tools import car

    real_open = car.open_run_folder
    calls = []

    def open_with_a_signal(out):
        calls.append(out)
        if len(calls) == 1:
            signal.raise_signal(signal.SIGTERM)
        real_open(out)

    monkeypatch.chdir(lhre / "simulation")
    monkeypatch.setattr(car, "clear_run_folder", lambda out: out.mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(car, "run_target", lambda target, vehicle, out: 0)
    monkeypatch.setattr(car, "open_run_folder", open_with_a_signal)
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        status = car.main(["car.py", "ok", "../vehicle/vehicle.yml", "out/car/ok"])
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)
    assert status == 1
    assert len(calls) == 2
    assert _identity(lhre, "ok")["failures"].count("make car was interrupted.") == 1


def test_make_car_rebuilds_after_an_unfinished_run(lhre):
    # BobSim writes the staged records before its build stamp. A run that
    # stops between the two leaves a build that looks current.
    marker = _out(lhre, "ok") / ".bobsim" / "BuildBobLib" / "from_an_older_build"
    assert _make_car(lhre, "ok").returncode == 0
    _write(marker, "kept\n")
    assert _make_car(lhre, "fail").returncode != 0
    assert (_out(lhre, "fail") / ".bobsim" / "unfinished").exists()
    assert _make_car(lhre, "ok").returncode == 0
    assert marker.exists()

    _write(_out(lhre, "ok") / ".bobsim" / "unfinished", "")
    result = _make_car(lhre, "ok")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not marker.exists()
    assert not (_out(lhre, "ok") / ".bobsim" / "unfinished").exists()


def test_make_car_opens_the_run_folder_when_it_cannot_write_its_identity(lhre, monkeypatch):
    from tools import car

    def broken_identity(*args):
        raise RuntimeError("identity failed")

    monkeypatch.chdir(lhre / "simulation")
    monkeypatch.setattr(car, "clear_run_folder", lambda out: out.mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(car, "run_target", lambda target, vehicle, out: 0)
    monkeypatch.setattr(car.car_identity, "build_identity", broken_identity)
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        with pytest.raises(RuntimeError):
            car.main(["car.py", "ok", "../vehicle/vehicle.yml", "out/car/ok"])
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)
    assert _out(lhre, "ok").stat().st_mode & 0o777 == 0o777


def test_make_car_refuses_a_bobsim_with_local_changes(lhre):
    bobsim = lhre / "simulation" / "bobsim"
    (bobsim / "README.md").write_text("local edit\n", encoding="utf-8")
    result = _make_car(lhre, "ok")
    assert result.returncode != 0
    assert "local changes" in result.stdout + result.stderr
    assert (bobsim / "README.md").read_text(encoding="utf-8") == "local edit\n"
    assert not _out(lhre, "ok").exists()


def test_make_car_fails_a_target_that_writes_results_into_bobsim(lhre):
    # git ignores BobSim's result folders, so a plain status reads clean after
    # a target writes there and not under BOBSIM_OUT.
    result = _make_car(lhre, "checkout-results")
    assert result.returncode != 0
    assert f"simulations/mbd/generated_results/{METRICS}" in result.stderr
    identity = _identity(lhre, "checkout-results")
    assert identity["status"] != "ok"
    assert "The target wrote into bobsim/, not BOBSIM_OUT." in identity["failures"]
    assert identity["bobsim"]["clean_after"] is False


def test_make_car_fails_a_target_that_overwrites_a_result_file_in_bobsim(lhre):
    # The file exists before the run, so only its size or mtime shows the write.
    old = lhre / "simulation" / "bobsim" / "simulations" / "mbd" / "generated_results" / METRICS
    _write(old, "metric,value\n")
    os.utime(old, ns=(1_000_000_000, 1_000_000_000))
    result = _make_car(lhre, "checkout-results")
    assert result.returncode != 0
    assert "The target wrote into bobsim/, not BOBSIM_OUT." in _identity(lhre, "checkout-results")["failures"]


def test_make_car_runs_with_result_files_from_an_earlier_bobsim_run(lhre):
    # Since BobSim #191, a target with BOBSIM_OUT set reads its results there,
    # so files that make bobsim left in the checkout do not stop make car.
    _write(lhre / "simulation" / "bobsim" / "simulations" / "mbd" / "generated_results" / "stale.csv", "metric,value\n")
    _write(lhre / "simulation" / "bobsim" / "common" / "__pycache__" / "x.pyc", "")
    result = _make_car(lhre, "ok")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _identity(lhre, "ok")["bobsim"]["clean_after"] is True


def test_make_car_fails_a_write_into_a_file_of_an_ignored_folder(lhre):
    # git lists the ignored folder results/ once, not the files in it.
    _write(lhre / "simulation" / "bobsim" / "results" / "lap" / "run.csv", "old\n")
    result = _make_car(lhre, "nested-results")
    assert result.returncode != 0
    assert "results/lap/run.csv" in result.stderr


def test_make_car_reads_the_committed_study_configs(lhre):
    # BobSim reads a config that its app edited in the checkout unless
    # BOBSIM_SEED_CONFIGS is set.
    result = _make_car(lhre, "seed-configs")
    assert result.returncode == 0, result.stdout + result.stderr


def test_make_car_copies_the_lap_results_out_of_the_bobsim_output_folder(lhre):
    result = _make_car(lhre, "lap-results")
    assert result.returncode == 0, result.stdout + result.stderr
    laps = _out(lhre, "lap-results") / "simulations" / "lap" / "results" / "sweep" / "laps.csv"
    assert laps.read_text(encoding="utf-8") == "lap,time\n1,62.1\n"
    # A CSV of 1 MiB or more stays in the cache, like a run's result CSV.
    assert not (_out(lhre, "lap-results") / "simulations" / "lap" / "results" / "big.csv").exists()
    assert not (_out(lhre, "lap-results") / "simulations" / "lap" / "results" / "car.tir").exists()
    assert (_out(lhre, "lap-results") / "simulations" / "envelope" / "Build" / "GGV" / "ggv.csv").is_file()


def test_make_car_runs_four_post_before_a_target_that_reads_its_metrics(lhre):
    # BobSim's lap and envelope targets fall back to its own roll stiffness
    # when the FourPost metrics are missing, and they still pass.
    result = _make_car(lhre, "lap-eval-qss")
    assert result.returncode == 0, result.stdout + result.stderr
    goals = _out(lhre, "lap-eval-qss") / ".bobsim" / "goals.log"
    assert goals.read_text(encoding="utf-8") == "four post\nlap\n"
    assert "make -C bobsim standard-eval-four-post lap-eval-qss" in result.stdout


@pytest.mark.parametrize(
    ("target", "goals"),
    [
        ("lap-eval", ["standard-eval-four-post", "lap-eval"]),
        ("lap-eval-all-dof", ["standard-eval-four-post", "lap-eval-all-dof"]),
        ("envelope-ggv", ["standard-eval-four-post", "envelope-ggv"]),
        ("envelope-ymd", ["standard-eval-four-post", "envelope-ymd"]),
        ("envelope-all", ["standard-eval-four-post", "envelope-all"]),
        ("opt-envelope", ["standard-eval-four-post", "opt-envelope"]),
        ("reduced-suspension-correlation", ["standard-eval-four-post", "reduced-suspension-correlation"]),
        ("standard-eval-four-post", ["standard-eval-four-post"]),
        ("opt-solve", ["opt-solve"]),
        ("lap-evaluation", ["lap-evaluation"]),
        ("envelope-ggv-extra", ["envelope-ggv-extra"]),
    ],
)
def test_make_goals_puts_four_post_first_only_for_targets_that_read_its_metrics(target, goals):
    from tools import car

    assert car.make_goals(target) == goals


def test_make_car_copies_the_solve_result_and_ymd_csvs_but_not_their_build_trees(lhre):
    solve = _make_car(lhre, "opt-solve")
    assert solve.returncode == 0, solve.stdout + solve.stderr
    solve_dir = _out(lhre, "opt-solve") / "optimization" / "Build" / "StandardSens" / "solve"
    assert (solve_dir / "last_result.json").read_text(encoding="utf-8") == "{}\n"
    assert not (solve_dir / "variants").exists()

    ymd = _make_car(lhre, "envelope-ymd")
    assert ymd.returncode == 0, ymd.stdout + ymd.stderr
    ymd_dir = _out(lhre, "envelope-ymd") / "simulations" / "envelope" / "Build" / "YMD"
    assert sorted(p.name for p in ymd_dir.iterdir()) == ["ymd_limit_surface.csv", "ymd_trim_curve.csv"]


def test_make_car_fails_a_write_to_a_file_name_that_git_quotes(lhre):
    # git quotes a name with a non-ASCII character or a double quote unless
    # it lists with -z.
    result = _make_car(lhre, "odd-name")
    assert result.returncode != 0
    assert 'café "q".csv' in result.stderr


def test_make_car_fails_a_target_that_makes_an_empty_folder_in_bobsim(lhre):
    result = _make_car(lhre, "empty-folder")
    assert result.returncode != 0
    # git lists the new ignored folder .cache/ once. It holds no file.
    assert "\n.cache\n" in result.stderr


def test_make_car_fails_a_new_empty_folder_in_an_ignored_folder_with_files(lhre):
    # results/ already holds a file, so only the new folder itself shows.
    _write(lhre / "simulation" / "bobsim" / "results" / "lap" / "run.csv", "old\n")
    result = _make_car(lhre, "nested-empty-folder")
    assert result.returncode != 0
    assert "results/lap/empty" in result.stderr


def test_make_car_fails_a_new_folder_link_in_an_ignored_folder(lhre):
    # os.walk does not follow a folder link, so the link itself is stamped.
    _write(lhre / "simulation" / "bobsim" / "results" / "lap" / "run.csv", "old\n")
    result = _make_car(lhre, "nested-link")
    assert result.returncode != 0
    assert "results/lap/link" in result.stderr


def test_make_car_stops_when_it_cannot_read_an_ignored_folder(lhre):
    if os.geteuid() == 0:
        pytest.skip("root reads every folder")
    locked = lhre / "simulation" / "bobsim" / "results" / "locked"
    _write(locked / "run.csv", "old\n")
    locked.chmod(0)
    try:
        result = _make_car(lhre, "ok")
    finally:
        locked.chmod(0o755)
    assert result.returncode != 0
    assert "cannot read" in result.stderr


def test_make_car_runs_an_opt_target_and_keeps_its_results(lhre):
    # Since BobSim #221, the opt-* targets sweep the car in BOBSIM_VEHICLE.
    result = _make_car(lhre, "opt-standard")
    assert result.returncode == 0, result.stdout + result.stderr
    table = _out(lhre, "opt-standard") / "optimization" / "results" / "standard_sensitivity_results.csv"
    assert table.read_text(encoding="utf-8") == "variant,metric\n0,1.0\n"


def test_make_car_does_not_walk_node_modules_in_bobsim(lhre, monkeypatch):
    sys.path.insert(0, str(lhre / "simulation" / "tools"))
    try:
        import car
    finally:
        sys.path.pop(0)
    monkeypatch.setattr(car, "BOBSIM", lhre / "simulation" / "bobsim")
    _write(lhre / "simulation" / "bobsim" / "results" / "app" / "node_modules" / "x" / "index.js", "")
    _write(lhre / "simulation" / "bobsim" / "results" / "run.csv", "")
    # Folders are recorded too, so a new empty folder shows as a write.
    assert sorted(car._stamps("results")) == ["results", "results/app", "results/run.csv"]


def test_make_car_ignores_bytecode_that_python_writes_into_bobsim(lhre):
    pyc = lhre / "simulation" / "bobsim" / "common" / "__pycache__" / "vehicle_io.cpython-311.pyc"
    _write(pyc, "old\n")
    result = _make_car(lhre, "pycache")
    assert result.returncode == 0, result.stdout + result.stderr
    assert pyc.read_text(encoding="utf-8") == "new bytecode\n"


def test_make_car_keeps_the_model_cache_out_of_bobsim(lhre):
    assert _make_car(lhre, "ok").returncode == 0
    cache = _out(lhre, "ok") / ".bobsim" / "model-cache"
    assert (cache / "entry").is_file()
    assert not (lhre / "simulation" / "bobsim" / ".cache").exists()
    _write(cache / "kept", "kept\n")
    assert _make_car(lhre, "ok").returncode == 0
    assert (cache / "kept").is_file()
    # A new image can have another OpenModelica, so its cache starts empty.
    assert _make_car(lhre, "ok", FAKE_IMAGE_ID="sha256:image-two").returncode == 0
    assert not (cache / "kept").exists()


def test_make_car_rejects_a_candidate_in_a_nested_folder(lhre):
    _write(lhre / "simulation/out/a/b/vehicle.yml", OUR_VEHICLE)
    result = _make_car(lhre, "ok", "VEHICLE=out/a/b/vehicle.yml")
    assert result.returncode != 0
    assert "is not a file under out/<name>/" in result.stderr
    assert not (lhre / "simulation/out/car").exists()


def test_make_car_rejects_a_missing_candidate(lhre):
    result = _make_car(lhre, "ok", "VEHICLE=out/cand/vehicle.yml")
    assert result.returncode != 0
    assert "does not exist" in result.stderr
    assert not (lhre / "simulation/out/car").exists()


@pytest.mark.parametrize("target", ["ok VEHICLE=x", "-B", "../ok", "ok--cand", ".", "..", ".hidden"])
def test_make_car_rejects_a_target_that_is_not_a_name(lhre, target):
    result = _make_car(lhre, target)
    assert result.returncode != 0
    assert "not a BobSim target name" in result.stdout + result.stderr
    assert _bobsim_status(lhre) == ""
    assert not (lhre / "simulation" / "out").exists() or not any((lhre / "simulation" / "out").rglob("*"))


def test_make_bobsim_runs_bobsim_on_its_own_car(lhre):
    result = _make(lhre, "bobsim", "T=which")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "vehicle=[] out=[]" in result.stdout


def test_make_car_is_not_run_by_a_dry_run():
    result = subprocess.run(  # noqa: PLW1510 the test reads returncode
        ["make", "-n", "car", "T=dry-run-probe", "COMPOSE=compose"],
        cwd=SIM,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "tools/car.py 'dry-run-probe' '../vehicle/vehicle.yml' 'out/car/dry-run-probe'" in result.stdout
    assert not (SIM / "out" / "car" / "dry-run-probe").exists()


def test_make_car_skips_a_folder_that_is_gone_and_stops_on_one_it_cannot_read():
    from tools import car

    car._unreadable(FileNotFoundError(2, "No such file or directory", "results/tmp"))
    with pytest.raises(car.Stop, match="cannot read results/locked"):
        car._unreadable(PermissionError(13, "Permission denied", "results/locked"))


def test_make_car_writes_its_identity_when_it_cannot_read_bobsim_after_the_run(lhre, monkeypatch):
    # The target has run by then, so the run still needs its record.
    from tools import car

    real_state = car.bobsim_state
    calls = []

    def unreadable_after_the_run():
        calls.append(1)
        if len(calls) > 1:
            raise car.Stop("make car: cannot read results/locked in bobsim/ (Permission denied).")
        return real_state()

    monkeypatch.chdir(lhre / "simulation")
    monkeypatch.setattr(car, "bobsim_state", unreadable_after_the_run)
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        status = car.main(["car.py", "ok", "../vehicle/vehicle.yml", "out/car/ok"])
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)
    assert status == 1
    identity = _identity(lhre, "ok")
    assert identity["bobsim"]["clean_after"] is None
    assert any("cannot read results/locked" in failure for failure in identity["failures"])


@pytest.mark.parametrize("name", [b"a\rb.csv", b"bad-\xff.csv"], ids=["carriage-return", "not-utf8"])
def test_bobsim_state_stamps_an_ignored_file_by_its_real_name(tmp_path, monkeypatch, name):
    # Text mode would read a carriage return as a newline, or stop on a name
    # that is not UTF-8. Then the stamp is for a file that does not exist.
    from tools import car

    bobsim = tmp_path / "bobsim"
    (bobsim / "results").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(bobsim)], check=True, env={**os.environ, **GIT_ENV})
    # Ignore the file, not its folder, so git lists the file by name.
    (bobsim / ".gitignore").write_text("*.csv\n", encoding="utf-8")
    real = os.path.join(os.fsencode(bobsim / "results"), name)
    with open(real, "wb") as file:
        file.write(b"x\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(car, "BOBSIM", Path("bobsim"))
    changes, ignored = car.bobsim_state()
    key = "results/" + os.fsdecode(name)
    assert ignored[key] == car._stamp(Path(os.fsdecode(real)))
    assert ignored[key] is not None
