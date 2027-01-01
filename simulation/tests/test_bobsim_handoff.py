import copy
import os
import re
import subprocess
from pathlib import Path, PurePosixPath

import pytest
import yaml
from bobsim.analyses.envelope.vehicle_loader import load_active_envelope_inputs
from bobsim.build.modelica_generator import plan_modelica_stack
from bobsim.studies import config_io
from bobsim.vehicle.vehicle_io import output_path

from tools import four_post_acceptance

SIM = Path(__file__).resolve().parents[1]
REPO = SIM.parent
AXLES = ("front", "rear")
# A key of vehicle.yml under each axle, and where the Modelica record of that axle holds it.
AXLE_NUMBERS = {
    "suspension.upper_fore_i_m": "geometry.upperFore_i",
    "suspension.lower_aft_i_m": "geometry.lowerAft_i",
    "suspension.upper_o_m": "geometry.upper_o",
    "suspension.lower_o_m": "geometry.lower_o",
    "suspension.tie_o_m": "geometry.tie_o",
    "suspension.wheel_center_m": "geometry.wheelCenter",
    "steering.rack_pickup_m": "steering.leftPickup",
    "steering.rack_travel_per_rev_m": "steering.cFactor",
    "wheel.radius_m": "tire.wheel.geometry.R0",
    "tire.vertical_stiffness_n_per_m": "tire.wheel.vertical.wheelC",
    "actuation.rod_mount_m": "actuation.rodMount",
    "actuation.bellcrank.pivot_m": "actuation.bellcrankPivot",
    "actuation.shock.free_length_m": "actuation.springFreeLength",
    "actuation.shock.spring_table.table": "actuation.springTable",
    "actuation.stabar.rate_n_m_per_rad": "stabilizer.barRate",
    "masses.unsprung.mass_kg": "masses.unsprungMass.m",
}
CAR_NUMBERS = {
    "sprung_mass.mass_kg": "frame.baseMass.m",
    "sprung_mass.cg_m": "frame.baseMass.rCM",
    "driver_mass.mass_kg": "frame.driverMass.m",
    "driver_mass.cg_m": "frame.driverMass.rCM",
}


def _get(node, path):
    for key in path.split("."):
        node = node[key]
    return node


def _scaled(value, factor):
    return [_scaled(v, factor) for v in value] if isinstance(value, list) else value * factor


def _numbers(value):
    return [n for v in value for n in _numbers(v)] if isinstance(value, list) else [value]


@pytest.fixture(scope="module")
def candidate(tmp_path_factory):
    vehicle = yaml.safe_load((REPO / "vehicle" / "vehicle.yml").read_text(encoding="utf-8"))
    paths = [f"{axle}.{key}" for axle in AXLES for key in AXLE_NUMBERS] + list(CAR_NUMBERS)
    # A factor of its own for each number, so that no value can arrive in the place of another.
    for number, path in enumerate(paths, 1):
        parent, _, key = path.rpartition(".")
        node = _get(vehicle, parent)
        node[key] = _scaled(node[key], 1 + number / 5000)
    vehicle["brake"]["front_bias"] = 0.61
    file = tmp_path_factory.mktemp("candidate") / "vehicle.yml"
    file.write_text(yaml.safe_dump(vehicle, sort_keys=False), encoding="utf-8")
    return file, vehicle


def _arguments(text):
    """The arguments of a Modelica call by name. An argument that is a call gives its own arguments."""
    parts, depth = [""], 0
    for char in text:
        depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(char, 0)
        if depth < 0:
            break
        if char == "," and depth == 0:
            parts.append("")
        else:
            parts[-1] += char
    found = {}
    for part in filter(None, map(str.strip, parts)):
        name, kind, rest = re.fullmatch(r"(\w+)\s*([(=])(.*)", part, re.DOTALL).groups()
        found[name] = _arguments(rest) if kind == "(" else rest.strip()
    return found


def _chassis(plan):
    record = plan.contents[0][1]
    return _arguments(record[re.search(r"\bchassis\(", record).end():])


def _in_record(chassis, path):
    return [float(n) for n in re.findall(r"-?\d[\d.]*(?:e[+-]?\d+)?", _get(chassis, path))]


def test_each_number_of_a_candidate_reaches_its_place_in_the_modelica_record(candidate):
    file, vehicle = candidate
    plan = plan_modelica_stack(file, root=SIM / "bobsim")
    chassis = _chassis(plan)
    places = {f"{axle}.{key}": f"{axle}Axle.{place}" for axle in AXLES for key, place in AXLE_NUMBERS.items()}
    wrong = {
        key: (_numbers(_get(vehicle, key)), _in_record(chassis, place))
        for key, place in {**places, **CAR_NUMBERS}.items()
        if _in_record(chassis, place) != pytest.approx(_numbers(_get(vehicle, key)), rel=1e-6)
    }
    assert not wrong, f"vehicle.yml and the record that BobSim makes from it: {wrong}"
    assert plan.front_brake_bias == 0.61


def test_each_axle_gets_the_tire_file_that_vehicle_yml_names(candidate, tmp_path):
    _, vehicle = candidate
    vehicle = copy.deepcopy(vehicle)
    source = SIM / "bobsim" / "bobsim" / "vehicle" / "tires" / f"{vehicle['front']['tire']['template']}.tir"
    grip = {"front": "-1.25", "rear": "-1.75"}
    for axle, value in grip.items():
        text = re.sub(r"(?m)^(\s*PDY1\s*=\s*)\S+", rf"\g<1>{value}", source.read_text(encoding="utf-8"))
        (tmp_path / f"{axle}_tire.tir").write_text(text, encoding="utf-8")
        vehicle[axle]["tire"]["template"] = f"{axle}_tire"
    vehicle["paths"]["tire_templates"] = str(tmp_path)
    file = tmp_path / "vehicle.yml"
    file.write_text(yaml.safe_dump(vehicle, sort_keys=False), encoding="utf-8")
    chassis = _chassis(plan_modelica_stack(file, root=SIM / "bobsim"))
    found = {axle: _in_record(chassis, f"{axle}Axle.tire.force.fyPure.PDY1") for axle in AXLES}
    assert found == {axle: [float(value)] for axle, value in grip.items()}


def test_the_lap_and_envelope_tools_read_the_candidate_and_not_bobsims_car(candidate, monkeypatch):
    file, vehicle = candidate
    monkeypatch.setenv("BOBSIM_VEHICLE", str(file))
    car = load_active_envelope_inputs()
    corners = sum(part["mass_kg"] for axle in AXLES for part in vehicle[axle]["masses"].values())
    front, rear = (vehicle[axle]["suspension"]["wheel_center_m"] for axle in AXLES)
    assert car.mass == pytest.approx(vehicle["sprung_mass"]["mass_kg"] + vehicle["driver_mass"]["mass_kg"] + 2 * corners)
    assert car.wheelbase == pytest.approx(front[0] - rear[0])
    assert (car.track_front, car.track_rear) == pytest.approx((2 * front[1], 2 * rear[1]))
    assert car.brake_distribution_front == pytest.approx(0.61)


@pytest.mark.parametrize("target", four_post_acceptance.TARGETS)
def test_a_bobsim_target_builds_our_car_in_our_folder(tmp_path, target):
    car, out = tmp_path / "car.yml", tmp_path / "out"
    result = subprocess.run(
        ["make", "-n", "-C", str(SIM / "bobsim"), target, "RUN=", f"BOBSIM_VEHICLE={car}", f"BOBSIM_OUT={out}"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    staged = re.search(rf'modelica_generator "{car}" --stage "({out}/[^"]+)"', result.stdout)
    assert staged, f"BobSim does not stage BOBSIM_VEHICLE in BOBSIM_OUT:\n{result.stdout}"
    builds = [line for line in result.stdout.splitlines() if "model_cache build" in line]
    assert builds
    for line in builds:
        assert f'--source "{staged[1]}"' in line and f'BOBSIM_OUT="{out}"' in line, line


def test_bobsim_writes_the_metrics_where_the_acceptance_reads_them(tmp_path, monkeypatch):
    monkeypatch.setenv("BOBSIM_OUT", str(tmp_path))
    metrics = output_path(f"bobsim/analyses/mbd/{four_post_acceptance.METRICS}")
    assert metrics == tmp_path / four_post_acceptance.METRICS


def test_a_run_reads_the_committed_study_config_and_not_an_edited_copy(tmp_path, monkeypatch):
    seed = tmp_path / four_post_acceptance.FOUR_POST_CONFIG
    edited = config_io.active_config_path(seed.name, root=tmp_path)
    for file in (seed, edited):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("{}\n", encoding="utf-8")
    monkeypatch.delenv("BOBSIM_SEED_CONFIGS", raising=False)
    assert config_io.resolve(seed.name, root=tmp_path) == edited
    monkeypatch.setenv("BOBSIM_SEED_CONFIGS", "1")
    assert config_io.resolve(seed.name, root=tmp_path) == seed


def test_the_container_gives_bobsim_our_car_by_default():
    sim = yaml.safe_load((SIM / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["sim"]
    host, inside = sim["volumes"][0].split(":")
    car = PurePosixPath(sim["environment"]["BOBSIM_VEHICLE"]).relative_to(inside)
    assert Path(os.path.normpath(SIM / host / car)) == REPO / "vehicle" / "vehicle.yml"
