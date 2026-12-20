import json
from collections import defaultdict

import numpy as np
import pytest
import yaml

from beamng.mesh import frame_graph as F

DATA = json.loads(F.OUT.read_text(encoding="utf-8"))
NODES = {k: np.array(v) for k, v in DATA["nodes"].items()}


def test_frame_file_names_its_source_and_frame():
    prov = DATA["provenance"]
    assert prov["part"] == F.FRAME_PART
    assert prov["svn"]["repository_head"] >= prov["svn"]["part_working_copy"] >= prov["svn"]["part_last_changed"]
    assert prov["extracted"] and prov["script"] == "simulation/beamng/mesh/frame_graph.py"
    assert "vehicle.yml frame" in DATA["frame"]


def test_frame_graph_is_connected_and_its_tubes_match_their_nodes():
    links = defaultdict(set)
    pairs = set()
    for t in DATA["tubes"]:
        a, b = t["nodes"]
        assert a != b and a in NODES and b in NODES
        assert frozenset((a, b)) not in pairs, f"tube {t['id']} repeats {a}-{b}"
        pairs.add(frozenset((a, b)))
        assert t["length_m"] == pytest.approx(np.linalg.norm(NODES[a] - NODES[b]), abs=2e-4)
        assert t["size_m"] > 0.015 and 0.0005 < t["wall_m"] < 0.003
        links[a].add(b)
        links[b].add(a)
    seen, todo = set(), [next(iter(NODES))]
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo += links[n] - seen
    assert seen == set(NODES), f"nodes not connected to the rest: {sorted(set(NODES) - seen)}"


def test_frame_nodes_are_distinct_inside_the_car_and_mirror_by_name():
    names = list(NODES)
    pts = np.array([NODES[n] for n in names])
    d = np.linalg.norm(pts[:, None] - pts[None], axis=2) + np.eye(len(pts))
    assert d.min() > F.NODE_MERGE
    assert (pts.min(axis=0) > [-1.6, -0.45, 0.0]).all() and (pts.max(axis=0) < [0.7, 0.45, 1.2]).all()
    for n in names:
        if n.endswith("l") and n[:-1] + "r" in NODES:
            assert NODES[n[:-1] + "r"] == pytest.approx(NODES[n] * [1, -1, 1], abs=1e-4)
        if n.endswith("c"):
            assert NODES[n][1] == 0.0


def test_every_vehicle_yml_pickup_is_within_tolerance_or_flagged():
    vehicle = yaml.safe_load(F.VEHICLE_YML.read_text(encoding="utf-8"))
    mounts = {m["id"]: m for m in DATA["mounts"] if m["kind"] == "suspension"}
    pts = np.array(list(NODES.values()))
    for axle in ("front", "rear"):
        for key, group in F.PICKUPS:
            node = vehicle[axle]
            for part in group.split("."):
                node = node[part]
            for side, sign in (("left", 1), ("right", -1)):
                m = mounts.pop(f"{axle}.{group}.{key}.{side}")
                p = np.array(node[key]) * [1, sign, 1]
                assert m["pos"] == pytest.approx(p, abs=1e-4), "vehicle.yml moved this pickup. Run frame_graph again"
                d = np.linalg.norm(pts - p, axis=1).min()
                assert m["distance_m"] == pytest.approx(d, abs=1e-4)
                assert m["flag"] == (d > F.PICKUP_TOL)
    assert not mounts


def test_hoop_tops_are_centreline_nodes():
    tops = {m["id"]: m for m in DATA["mounts"] if m["kind"] == "hoop_top"}
    assert set(tops) == set(F.HOOPS)
    for m in tops.values():
        assert m["distance_m"] == 0.0 and NODES[m["node"]][1] == 0.0
    assert NODES[tops["main_hoop_top"]["node"]][2] > NODES[tops["front_hoop_top"]["node"]][2]


def cylinder(radius, axis, centre, outward=True, n=24, length=0.3):
    axis = np.asarray(axis, dtype=float) / np.linalg.norm(axis)
    u = np.cross(axis, [0.0, 0.0, 1.0]) if abs(axis[2]) < 0.9 else np.cross(axis, [1.0, 0.0, 0.0])
    u /= np.linalg.norm(u)
    v = np.cross(axis, u)
    ang = np.linspace(0, np.pi, n)
    t = np.linspace(0, length, 5)
    radial = np.array([np.cos(a) * u + np.sin(a) * v for a in ang for _ in t])
    along = np.array([s * axis for _ in ang for s in t])
    return centre + along + radius * radial, radial if outward else -radial


@pytest.mark.parametrize("outward", [True, False])
def test_fit_cylinder_finds_axis_and_signed_radius(outward):
    p, n = cylinder(0.0127, [1.0, 0.2, 0.1], np.array([0.1, 0.2, 0.3]), outward)
    fit = F.fit_cylinder(p, n)
    assert fit["radius"] == pytest.approx(0.0127 if outward else -0.0127, abs=1e-9)
    assert abs(fit["axis"] @ (np.array([1.0, 0.2, 0.1]) / np.linalg.norm([1.0, 0.2, 0.1]))) == pytest.approx(1.0)
    assert fit["res"] < 1e-9


def test_fit_cylinder_rejects_a_plane():
    p = np.random.default_rng(0).random((20, 3)) * [1, 1, 0]
    assert F.fit_cylinder(p, np.tile([0.0, 0.0, 1.0], (20, 1))) is None


def tube(p0, p1, size=0.0254):
    p0, p1 = np.asarray(p0, dtype=float), np.asarray(p1, dtype=float)
    axis = F.canon((p1 - p0) / np.linalg.norm(p1 - p0))
    point = p0 - (p0 @ axis) * axis
    t0, t1 = sorted([p0 @ axis, p1 @ axis])
    return {"axis": axis, "point": point, "t0": t0, "t1": t1, "profile": "round", "size_m": size, "wall_m": 0.00124}


def test_build_graph_joins_coped_tubes_at_one_node_and_bends_a_hoop():
    # A hoop of two legs and a top, joined by bends, and a cross tube coped onto both legs.
    r = 0.08
    legs = [tube([0, 0.3, 0.0], [0, 0.3, 0.8]), tube([0, -0.3, 0.0], [0, -0.3, 0.8])]
    top = tube([0, 0.3 - r, 0.8 + r], [0, -0.3 + r, 0.8 + r])
    cross = tube([0, 0.3 - 0.0127, 0.4], [0, -0.3 + 0.0127, 0.4])
    nodes, edges, bends = F.build_graph([*legs, top, cross])
    assert len(bends) == 2 and all(b["radius"] == pytest.approx(r, rel=1e-6) for b in bends)
    assert all(b["angle"] == pytest.approx(np.pi / 2) for b in bends)
    at_cross = [i for i, p in enumerate(nodes) if abs(p[2] - 0.4) < 1e-6]
    assert len(at_cross) == 2
    assert sorted(np.round(nodes[at_cross][:, 1], 6)) == [-0.3, 0.3]
    kinds = [k for *_, k in edges]
    assert kinds.count("bend") == 4 and kinds.count("straight") == 6


def test_mirror_cluster_merges_both_sides_the_same_way():
    pts = np.array([[0, 0.2, 0], [0.008, 0.2, 0], [0, -0.2, 0], [0.008, -0.2, 0], [0.5, 0.001, 0], [0.5, -0.002, 0]])
    labels, nodes = F.mirror_cluster(pts, 0.01)
    assert len(nodes) == 3
    assert labels[0] == labels[1] and labels[2] == labels[3] and labels[4] == labels[5]
    assert nodes[labels[0]] == pytest.approx(nodes[labels[2]] * [1, -1, 1])
    assert nodes[labels[4]][1] == 0.0


def test_tubes_coped_onto_a_third_tube_are_not_a_bend():
    # Two tubes end 15 mm short of a shared point, as they do where both are coped onto a third tube.
    a = tube([0.015, 0, 0], [0.3, 0, 0])
    u = np.array([np.cos(np.radians(60)), 0, np.sin(np.radians(60))])
    b = tube(0.015 * u, 0.3 * u)
    assert F.bends([a, b]) == []
    r = 0.0826
    # A 90 deg bend of radius r: each straight piece ends r short of the vertex.
    c = tube([-0.3, 0, 0], [-r, 0, 0])
    d = tube([0, 0, r], [0, 0, 0.3])
    found = F.bends([c, d])
    assert len(found) == 1 and found[0]["radius"] == pytest.approx(r, rel=1e-6)
