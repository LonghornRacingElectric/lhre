import json
from pathlib import Path

import pytest

from beamng.generator import build as b
from beamng.generator import jbeam_doc
from beamng.generator import tire as T
from beamng.paths import VEHICLE

JBEAM = f"vehicles/{VEHICLE}/{VEHICLE}.jbeam"
R10 = json.loads((Path(__file__).parent / "data" / "r10_airless_tire.json").read_text(encoding="utf-8"))
# The pressure-wheel options that the air part changes or adds. The refit is in the README, Round 9 results.
# The pressure is the same 12 psi in both parts, but the airless part has dragCoef 0, which turns it off.
AIR_KEYS = {"pressurePSI", "wheelSideBeamSpringExpansion", "dragCoef", *b.AIR_SIDE_REINF}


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


def test_airless_part_writes_the_r10_tire_and_damper_rows_exactly(jbeam):
    part = jbeam[jbeam_doc.TIRE_PARTS["airless"]]
    assert part["pressureWheels"] == R10["pressureWheels"]
    assert part["beams"][len(jbeam_doc.BEAMS_HEADER):] == R10["damperBeams"]
    assert part["beams"][:len(jbeam_doc.BEAMS_HEADER)] == jbeam_doc.BEAMS_HEADER


def test_air_part_has_air_and_changes_only_the_air_keys(jbeam):
    air = _options(jbeam[jbeam_doc.TIRE_PARTS["air"]]["pressureWheels"])
    airless = _options(R10["pressureWheels"])
    assert list(air)[:len(airless)] == list(airless)
    assert {k for k in air if air.get(k) != airless.get(k)} == AIR_KEYS
    assert air["enableTireSideReinfBeams"] is True and airless["enableTireSideReinfBeams"] is False
    # dragCoef 0 turns the tire pressure groups off in the game.
    assert airless["dragCoef"] == 0 and 0 < air["dragCoef"] <= 0.1
    tir = T.read_tir(b.TIRE_DIR / "16x7p5_10_12psi.tir")
    # The game loses pressure as the tire grows, so the part sets more than the IP to hold the IP at rest.
    assert air["pressurePSI"] == pytest.approx(tir["IP"] / T.PA_PER_PSI + b.AIR_PRESSURE_OFFSET_PSI, abs=0.005)
    assert air["pressurePSI"] == pytest.approx(13.54, abs=0.01)
    assert airless["pressurePSI"] == b.TIRE_PRESSURE_PSI
    # The wheel rows (brakes, drive reaction) are the same for both parts.
    rows = [r for r in jbeam[jbeam_doc.TIRE_PARTS["air"]]["pressureWheels"] if isinstance(r, list)]
    assert rows == [r for r in R10["pressureWheels"] if isinstance(r, list)]


def test_tire_slot_defaults_to_air_and_the_airless_config_picks_the_legacy_part(model, jbeam):
    main = jbeam[VEHICLE]
    assert [jbeam_doc.TIRE_SLOT, jbeam_doc.TIRE_PARTS["air"], "Tires"] in main["slots"]
    assert b.DEFAULT_TIRE == "air"
    for t in b.TIRE_VARIANTS:
        assert jbeam[jbeam_doc.TIRE_PARTS[t]]["slotType"] == jbeam_doc.TIRE_SLOT
    base = json.loads(model.files[f"vehicles/{VEHICLE}/base.pc"])
    airless = json.loads(model.files[f"vehicles/{VEHICLE}/{jbeam_doc.AIRLESS_CONFIG}.pc"])
    assert jbeam_doc.TIRE_SLOT not in base["parts"]
    assert airless["parts"] == {jbeam_doc.TIRE_SLOT: jbeam_doc.TIRE_PARTS["airless"]}
    assert "airless" in json.loads(model.files[f"vehicles/{VEHICLE}/info_{jbeam_doc.AIRLESS_CONFIG}.json"])[
        "Configuration"]


def test_main_part_leaves_the_wheels_and_dampers_to_the_tire_parts(jbeam):
    main = jbeam[VEHICLE]
    assert "pressureWheels" not in main
    names = {r[-1].get("name") for r in main["beams"] if isinstance(r, list) and isinstance(r[-1], dict)}
    assert not any(str(n).startswith("damper_") for n in names)
    merged = jbeam_doc.car_part(jbeam, "airless")
    assert len(merged["beams"]) == len(main["beams"]) + len(R10["damperBeams"])


def test_each_tire_part_carries_its_damper_scale(jbeam):
    k = b.DAMPER_SCALE_AIR / b.DAMPER_SCALE
    air = jbeam[jbeam_doc.TIRE_PARTS["air"]]["beams"][len(jbeam_doc.BEAMS_HEADER):]
    assert len(air) == len(R10["damperBeams"]) == 4
    for a, r in zip(air, R10["damperBeams"], strict=True):
        assert a[:2] == r[:2]
        for key in ("beamDamp", *jbeam_doc.DAMPER_RATE_KEYS):
            assert a[2][key] == pytest.approx(r[2][key] * k, rel=1e-6)
        assert a[2]["beamDampVelocitySplit"] == r[2]["beamDampVelocitySplit"]
        assert {x: v for x, v in a[2].items() if x not in ("beamDamp", *jbeam_doc.DAMPER_RATE_KEYS)} == \
            {x: v for x, v in r[2].items() if x not in ("beamDamp", *jbeam_doc.DAMPER_RATE_KEYS)}


def test_wheel_options_reject_an_unknown_tire(model):
    with pytest.raises(ValueError):
        jbeam_doc.wheel_options(model.derived, "slick")


def test_air_tire_nodes_stay_inside_the_budget(model):
    # The air part softens the side beams in expansion by more than its side reinforcement beams add.
    air = b.tire_node_loads(jbeam_doc.wheel_options(model.derived, "air"))
    airless = b.tire_node_loads(jbeam_doc.wheel_options(model.derived, "airless"))
    assert air["tread"] <= airless["tread"] and air["hub"] <= airless["hub"]
    assert air["tread"] <= b.TIRE_NODE_WEIGHT * b.OMEGA_MAX ** 2
    assert air["hub"] <= b.HUB_NODE_WEIGHT * b.OMEGA_MAX ** 2


def test_side_reinforcement_beams_count_twice_at_each_tread_and_hub_node(model):
    options = jbeam_doc.wheel_options(model.derived, "air")
    off = b.tire_node_loads(dict(options, enableTireSideReinfBeams=False))
    on = b.tire_node_loads(dict(options, wheelSideReinfBeamSpring=7000.0, wheelSideReinfBeamSpringExpansion=9000.0))
    assert on["tread"] - off["tread"] == pytest.approx(18000.0)
    assert on["hub"] - off["hub"] == pytest.approx(18000.0)
