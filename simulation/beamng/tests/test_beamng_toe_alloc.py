import math

import pytest

from beamng.generator import build as b
from beamng.generator import statics
from beamng.generator import toe_alloc as T


def _model(table):
    keep = b.REAR_UPRIGHT_RATE_SCALE
    b.REAR_UPRIGHT_RATE_SCALE = table
    try:
        return b.build(with_meshes=False)
    finally:
        b.REAR_UPRIGHT_RATE_SCALE = keep


@pytest.fixture(scope="module")
def plain():
    return _model({})


@pytest.fixture(scope="module")
def model():
    return b.build(with_meshes=False)


def _response(m, name, corner="rl"):
    held = set(m.derived["chassis_nodes"])
    for n, loads, g in T.responses(m.nodes, corner):
        if n == name:
            u = statics.solve(m.nodes, m.beams, loads, held)
            return sum(float(g[k] @ u[k]) for k in g)
    raise KeyError(name)


def test_reallocation_keeps_each_node_inside_its_rate_sum_and_stiffens_the_toe():
    m = _model({})
    free = T.free_beams(m.beams, "rl")
    ends = {n for x in free for n in (x.a, x.b)}
    start = {n: sum(x.spring for x in free if n in (x.a, x.b)) for n in ends}
    rates = [x.spring for x in free]
    before, after = T.reallocate(m.nodes, m.beams, set(m.derived["chassis_nodes"]), "rl", iterations=3)
    for n in ends:
        assert sum(x.spring for x in free if n in (x.a, x.b)) <= start[n] * 1.001, n
    # The steps trade the terms of the objective. The toe under side and drive force gets stiffer, and the objective
    # goes down. The aligning-moment toe can get up to 3% softer here. The split test below holds it within 2%.
    ratios = {name: abs(v1) / abs(v0) for (name, v0, _), (_, v1, _) in zip(before, after, strict=True)}
    for name in ("toe, side force at the contact patch", "toe, side force at the wheel centre", "toe, drive force"):
        assert ratios[name] < 1, name
    assert sum(r ** 2 for r in ratios.values()) < len(ratios)
    table = T.scale_table(m.beams, rates, "rl")
    assert table and min(table.values()) >= T.FLOOR - 0.005


def test_reallocation_with_budget_caps_keeps_each_node_inside_its_budget():
    m = _model({})
    others = [x for x in m.beams if x.kind != "steerstop"]
    load = b.node_spring_load(m.nodes, others)
    caps = T.budget_caps(m.nodes, m.beams, "rl", load, b.OMEGA_MAX)
    # The inner pickups have headroom, so their caps are above the rate sum they have.
    assert caps["uai_rl"] > sum(x.spring for x in T.free_beams(m.beams, "rl") if "uai_rl" in (x.a, x.b))
    before, after = T.reallocate(m.nodes, m.beams, set(m.derived["chassis_nodes"]), "rl", iterations=3, caps=caps)
    load = b.node_spring_load(m.nodes, others)
    for n in caps:
        assert load[n] <= m.nodes[n].mass * b.OMEGA_MAX ** 2 * (1 + 1e-6), n
    for (name, v0, _), (_, v1, _) in zip(before, after, strict=True):
        if name.startswith("toe"):
            assert abs(v1) < abs(v0), name


def test_rear_rate_split_makes_the_rear_toe_stiffer_and_keeps_the_wheel_centre(plain, model):
    # The real car is about 0.1 deg/kN. The node budget keeps the model well above that.
    deg = math.degrees(1.0)
    patch = "toe, side force at the contact patch"
    drive = "toe, drive force"
    assert abs(_response(plain, patch)) * deg == pytest.approx(1.161, abs=0.01)
    assert abs(_response(plain, drive)) * deg == pytest.approx(1.284, abs=0.01)
    assert abs(_response(model, patch)) * deg < 0.45
    assert abs(_response(model, drive)) * deg < 0.4
    # The wheel centre and the toe under a pure aligning moment do not get softer by more than 2%.
    for name in ("fore-aft, drive force", "side, side force at the wheel centre", "toe, aligning moment"):
        assert abs(_response(model, name)) < 1.02 * abs(_response(plain, name)), name
    # The right rear gets the same split as the left.
    assert abs(_response(model, patch, "rr")) == pytest.approx(abs(_response(model, patch)), rel=0.02)


def test_rear_rate_split_touches_only_rear_upright_and_link_beams(plain, model):
    assert len(plain.beams) == len(model.beams)
    for x, y in zip(plain.beams, model.beams, strict=True):
        if x.spring != pytest.approx(y.spring, rel=1e-9):
            ends = {x.a.rpartition("_")[2], x.b.rpartition("_")[2]}
            changed = x.kind in ("upright", "link") and (ends <= {"rl"} or ends <= {"rr"})
            # The frequency cap may soften a few beams of the top mode anywhere.
            assert changed or y.spring < x.spring, (x.a, x.b)
