import json
from pathlib import Path

import pytest

from beamng.generator import build as b
from beamng.generator import jbeam_doc
from beamng.generator import tire as T
from beamng.generator.model import tire_file
from beamng.paths import VEHICLE

JBEAM = f"vehicles/{VEHICLE}/{VEHICLE}.jbeam"
R10 = json.loads((Path(__file__).parent / "data" / "r10_airless_tire.json").read_text(encoding="utf-8"))
# The pressure-wheel options that the air part changes or adds to the airless tire of r10. The refit is in the README,
# Round 9 results. The r10 tire kept 12 psi, but its dragCoef 0 turned the pressure off.
AIR_KEYS = {"pressurePSI", "wheelSideBeamSpringExpansion", "dragCoef", *b.AIR_SIDE_REINF}
# These follow the .tir file that the car loads, so the r10 rows do not have them.
FRICTION_KEYS = {"frictionCoef", "slidingFrictionCoef", "noLoadCoef", "fullLoadCoef", "loadSensitivitySlope"}


@pytest.fixture(scope="module")
def model():
    return b.build(with_meshes=False)


@pytest.fixture(scope="module")
def jbeam(model):
    return json.loads(model.files[JBEAM])


def _options(section):
    out = {}
    for row in section[1:]:
        if isinstance(row, dict):
            out.update(row)
    return out


def test_air_part_has_air_and_changes_only_the_air_keys(model, jbeam):
    air = _options(jbeam[jbeam_doc.TIRE_PART]["pressureWheels"])
    airless = _options(R10["pressureWheels"])
    assert [k for k in air if k not in FRICTION_KEYS][:len(airless)] == list(airless)
    assert {k for k in air if air.get(k) != airless.get(k)} == AIR_KEYS | FRICTION_KEYS
    assert air["enableTireSideReinfBeams"] is True and airless["enableTireSideReinfBeams"] is False
    # dragCoef 0 turns the tire pressure groups off in the game.
    assert airless["dragCoef"] == 0 and 0 < air["dragCoef"] <= 0.1
    # The air part sets 9.75 psi, so the car holds the real car's 8.9 psi at rest. The .tir fit stays at 12 psi.
    tir = T.read_tir(tire_file(model.car, "front"))
    assert air["pressurePSI"] == pytest.approx(9.75, abs=0.01)
    assert tir["IP"] / T.PA_PER_PSI == pytest.approx(12.0, abs=0.01)
    assert airless["pressurePSI"] == pytest.approx(12.0, abs=0.01)
    # The wheel rows (brakes, drive reaction) are those of r10, but the air part's brake spring is softer.
    rows = [r for r in jbeam[jbeam_doc.TIRE_PART]["pressureWheels"] if isinstance(r, list)]
    r10 = [r for r in R10["pressureWheels"] if isinstance(r, list)]
    assert [r[-1]["brakeSpring"] for r in rows[1:]] == [b.AIR_BRAKE_SPRING] * 4
    assert [r[-1]["brakeSpring"] for r in r10[1:]] == [100.0] * 4
    # The rear rows also set the rear sliding friction (see test_beamng_generator.py).
    assert [r[0] for r in rows[1:] if "slidingFrictionCoef" in r[-1]] == ["RL", "RR"]
    # Each wheel also names its corner's spring beam as its axle beam, for the crash behaviour.
    assert [r[-1]["axleBeams"] for r in rows[1:]] == [[f"spring_{r[0].lower()}"] for r in rows[1:]]
    plain = [{k: v for k, v in r[-1].items() if k not in ("slidingFrictionCoef", "axleBeams")} for r in rows[1:]]
    assert [r[:-1] + [{**o, "brakeSpring": 0}] for r, o in zip(rows[1:], plain, strict=True)] == \
        [r[:-1] + [{**r[-1], "brakeSpring": 0}] for r in r10[1:]]


def test_tire_slot_defaults_to_the_air_part_and_no_config_changes_it(model, jbeam):
    main = jbeam[VEHICLE]
    assert [jbeam_doc.TIRE_SLOT, jbeam_doc.TIRE_PART, "Tires"] in main["slots"]
    assert jbeam[jbeam_doc.TIRE_PART]["slotType"] == jbeam_doc.TIRE_SLOT
    # The air part is the only tire part. The airless part of r10 and its config are gone.
    assert [name for name, part in jbeam.items() if part.get("slotType") == jbeam_doc.TIRE_SLOT] == \
        [jbeam_doc.TIRE_PART]
    assert f"vehicles/{VEHICLE}/base_airless.pc" not in model.files
    for name in ("base", "quick", jbeam_doc.REALISTIC_CONFIG, jbeam_doc.DRIVE_DAY_1208_CONFIG):
        assert jbeam_doc.TIRE_SLOT not in json.loads(model.files[f"vehicles/{VEHICLE}/{name}.pc"])["parts"], name


def test_main_part_leaves_the_wheels_and_dampers_to_the_tire_parts(jbeam):
    main = jbeam[VEHICLE]
    assert "pressureWheels" not in main
    names = {r[-1].get("name") for r in main["beams"] if isinstance(r, list) and isinstance(r[-1], dict)}
    assert not any(str(n).startswith("damper_") for n in names)
    merged = jbeam_doc.car_part(jbeam)
    assert len(merged["beams"]) == len(main["beams"]) + len(R10["damperBeams"])


def test_each_tire_part_carries_its_damper_scale(jbeam):
    k = b.DAMPER_SCALE_AIR / b.DAMPER_SCALE
    air = jbeam[jbeam_doc.TIRE_PART]["beams"][len(jbeam_doc.BEAMS_HEADER):]
    assert len(air) == len(R10["damperBeams"]) == 4
    for a, r in zip(air, R10["damperBeams"], strict=True):
        assert a[:2] == r[:2]
        for key in ("beamDamp", *jbeam_doc.DAMPER_RATE_KEYS):
            # Each rate on the air tires is a tuning expression on the damper scale.
            value, variable = a[2][key].removeprefix("$=").split("*")
            assert variable == jbeam_doc.DAMPER_VARIABLE
            assert float(value) == pytest.approx(r[2][key] * k, rel=1e-6)
        assert a[2]["beamDampVelocitySplit"] == r[2]["beamDampVelocitySplit"]
        assert {x: v for x, v in a[2].items() if x not in ("beamDamp", *jbeam_doc.DAMPER_RATE_KEYS)} == \
            {x: v for x, v in r[2].items() if x not in ("beamDamp", *jbeam_doc.DAMPER_RATE_KEYS)}


def test_air_tire_nodes_stay_inside_the_budget(model):
    # The air part softens the side beams in expansion by more than its side reinforcement beams add.
    air = b.tire_node_loads(jbeam_doc.wheel_options(model.derived))
    airless = b.tire_node_loads(_options(R10["pressureWheels"]))
    assert air["tread"] <= airless["tread"] and air["hub"] <= airless["hub"]
    assert air["tread"] <= b.TIRE_NODE_WEIGHT * b.OMEGA_MAX ** 2
    assert air["hub"] <= b.HUB_NODE_WEIGHT * b.OMEGA_MAX ** 2


def test_side_reinforcement_beams_count_twice_at_each_tread_and_hub_node(model):
    options = jbeam_doc.wheel_options(model.derived)
    off = b.tire_node_loads(dict(options, enableTireSideReinfBeams=False))
    on = b.tire_node_loads(dict(options, wheelSideReinfBeamSpring=7000.0, wheelSideReinfBeamSpringExpansion=9000.0))
    assert on["tread"] - off["tread"] == pytest.approx(18000.0)
    assert on["hub"] - off["hub"] == pytest.approx(18000.0)
