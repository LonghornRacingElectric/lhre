import json
import sys

import numpy as np
import pytest

from beamng.mesh.blend import rules as R
from beamng.mesh.blend.__main__ import EXTRACT, RULES, TEMPLATE, VEHICLE, blender_command, main

TARGETS = {
    "fl": np.array([0.0, 0.606, 0.2]),
    "fr": np.array([0.0, -0.606, 0.2]),
    "rl": np.array([-1.55, 0.606, 0.2]),
    "rr": np.array([-1.55, -0.606, 0.2]),
}
TEMPLATE_DATA = {
    "vehicle": "lhr_orion",
    "source_dir": "x",
    "meshes": [{"source": f"{g}.glb", "mesh": f"lhr_orion_{g}", "groups": [f"lhr_orion_{g}"]}
               for g in ["body", "driver"] + [f"{p}_{c}" for p in ("wheel", "upright") for c in R.CORNERS]
               + ["tie_rod_fl", "tie_rod_fr", "toe_link_rl", "toe_link_rr"]],
}
MATERIALS = {
    "targets": {
        "tire": {"base_color": [0.02, 0.02, 0.02, 1], "metallic": 0, "roughness": 0.5},
        "grey": {"base_color": [0.3, 0.3, 0.3, 1], "metallic": 0, "roughness": 0.7},
        "black": {"base_color": [0.01, 0.01, 0.01, 1], "metallic": 0, "roughness": 0.7},
        "red": {"base_color": [1, 0, 0, 1], "metallic": 0, "roughness": 0.7, "match_srgb": [0.85, 0.1, 0.1]},
        "blue": {"base_color": [0, 0, 1, 1], "metallic": 0, "roughness": 0.7, "match_srgb": [0.2, 0.4, 0.85]},
        "green": {"base_color": [0, 0.1, 0, 1], "metallic": 0, "roughness": 0.7, "match_srgb": [0.3, 0.8, 0.4]},
        "copper": {"base_color": [0.84, 0.47, 0.37, 1], "metallic": 1, "roughness": 0.4,
                   "match_srgb": [0.75, 0.55, 0.45]},
    },
    "rules": [{"id": "tire", "match": "^Tire$", "target": "tire"}],
    "leftovers": {"neutral_saturation": 0.25, "dark_below": 0.35, "dark": "black", "light": "grey",
                  "accents": ["red", "blue", "green", "copper"]},
}


def rules_data(**extra):
    data = {
        "frame": {"hints": [{"id": "nose", "match": {"name": "^nose$"}, "expect": "front", "reason": "r"},
                            {"id": "hoop", "match": {"name": "^hoop$"}, "expect": "up", "reason": "r"},
                            {"id": "left", "match": {"chain": "^Rear Left$"}, "expect": "left", "reason": "r"}]},
        "exclude": {"names": ["Plane"]},
        "aliases": {"tie_rod_rl": "toe_link_rl", "tie_rod_rr": "toe_link_rr"},
        "rules": [
            {"id": "tire", "match": {"material": "^Tire$"}, "group": "wheel_{corner}", "detail": 3,
             "anchor": True, "reason": "r"},
            {"id": "screws", "match": {"chain": "Screw"}, "group": "drop", "reason": "r"},
            {"id": "upright", "match": {"chain": r"\(Upright\)"}, "group": "upright_{corner}", "reason": "r"},
            {"id": "links", "match": {"chain": "Tie Rod|Toe Rod"}, "group": "tie_rod_{corner}", "reason": "r"},
        ],
        "unmatched": {"group": "body", "reason": "r"},
        "materials": MATERIALS,
    }
    data.update(extra)
    return data


def load(tmp_path, data=None):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(data or rules_data()), encoding="utf-8")
    return R.load_rules(path, TEMPLATE_DATA)


def mesh(name, c, size=0.05, tris=100, parents=(), materials=("color-1",)):
    c = np.asarray(c, dtype=float)
    return {"name": name, "type": "MESH", "parents": list(parents), "collections": ["Collection"],
            "materials": list(materials), "tris": tris, "min": (c - size).tolist(), "max": (c + size).tolist()}


def scene_to_ours(rot, t):
    # A scene point s maps to ours by rot @ s + t, so a point p of ours sits at rot.T @ (p - t) in the scene.
    return lambda p: rot.T @ (np.asarray(p, dtype=float) - t)


def inventory(place):
    objs = [mesh(f"tire_{c}", place(p), size=0.2, materials=["Tire"]) for c, p in TARGETS.items()]
    objs += [
        mesh("nose", place([0.5, 0.0, 0.2])),
        mesh("hoop", place([-1.0, 0.0, 1.1])),
        mesh("upright-1 - Part", place([-1.52, 0.55, 0.2]), parents=["(Upright)-1", "Rear Left"]),
        mesh("upright-2 - Part", place([0.02, -0.55, 0.2]), parents=["(Upright)-2"]),
        mesh("tie-1 - Part", place([0.05, 0.4, 0.15]), parents=["Front Tie Rods-1"]),
        mesh("toe-1 - Part", place([-1.45, -0.4, 0.18]), parents=["Rear Toe Rods-1"]),
        mesh("Screw-1 - Part", place([-0.5, 0.2, 0.3]), tris=50),
        mesh("frame - Part", place([-0.7, 0.0, 0.5]), tris=5000, materials=["color-9.1", "color-1"]),
        {"name": "Plane", "type": "MESH", "parents": [], "collections": [], "materials": [], "tris": 2,
         "min": [-100, -100, 0], "max": [100, 100, 0]},
        {"name": "Empty", "type": "EMPTY", "parents": [], "collections": []},
    ]
    mats = {"color-1": {"principled": {"Base Color": [0.5, 0.5, 0.5, 1]}},
            "color-9.1": {"principled": {"Base Color": [0.6, 0.02, 0.02, 1]}},
            "Tire": {"principled": {"Base Color": [0.02, 0.02, 0.02, 1]}}}
    return {"source": "scene.blend", "frame": 0, "objects": objs, "materials": mats}


def test_first_matching_rule_wins(tmp_path):
    rules = load(tmp_path)
    screw_tire = mesh("Screw-9 - Part", [0, 0, 0], materials=["Tire"])
    assert R.classify(screw_tire, rules).id == "tire"
    assert R.classify(mesh("Screw-9 - Part", [0, 0, 0]), rules).id == "screws"
    assert R.classify(mesh("panel", [0, 0, 0]), rules) is rules.unmatched


def test_chain_matches_parent_names_but_name_does_not(tmp_path):
    data = rules_data()
    data["rules"].insert(1, {"id": "by_name", "match": {"name": "Wing"}, "group": "body", "reason": "r"})
    rules = load(tmp_path, data)
    child = mesh("Body - Part 12", [0, 0, 0], parents=["Wing Rib-1", "(Upright)-3"])
    assert R.classify(child, rules).id == "upright"
    assert R.classify(mesh("Wing - Part", [0, 0, 0]), rules).id == "by_name"


@pytest.mark.parametrize("change, message", [
    (lambda d: d["rules"].append({"id": "x", "match": {"name": "a"}, "group": "spoiler", "reason": "r"}),
     "group 'spoiler'"),
    (lambda d: d["rules"].append({"id": "x", "match": {"name": "("}, "group": "body", "reason": "r"}),
     "bad regex"),
    (lambda d: d["rules"].append({"id": "x", "match": {"colour": "a"}, "group": "body", "reason": "r"}),
     "unknown match keys"),
    (lambda d: d["rules"].append({"id": "x", "match": {"name": "a"}, "group": "body"}), "'reason' is missing"),
    (lambda d: d["rules"].append({"id": "x", "match": {}, "group": "body", "reason": "r"}), "'match' is empty"),
    (lambda d: d["rules"].append(dict(d["rules"][1])), "duplicate rule ids"),
    (lambda d: d["rules"][0].pop("anchor"), "anchor"),
    (lambda d: d["rules"].append({"id": "x", "match": {"name": "a"}, "group": "body", "detail": 0,
                                  "reason": "r"}), "detail"),
    (lambda d: d["aliases"].clear(), "group 'tie_rod_rl'"),
    (lambda d: d["frame"]["hints"].append({"id": "h", "match": {"name": "a"}, "expect": "down", "reason": "r"}),
     "expect must be"),
])
def test_rule_file_errors_name_the_problem(tmp_path, change, message):
    data = rules_data()
    change(data)
    with pytest.raises(R.RulesError, match=message):
        load(tmp_path, data)


def test_committed_rules_load_against_committed_template():
    template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    rules = R.load_rules(RULES, template)
    assert [r.id for r in rules.rules if r.anchor] == ["tire"]
    assert {"Plane", "Plane.002"} <= rules.exclude_names
    targets = rules.materials["targets"]
    left = rules.materials["leftovers"]
    assert {r["target"] for r in rules.materials["rules"]} | {left["dark"], left["light"], *left["accents"]} <= set(targets)
    assert all("match_srgb" in targets[a] for a in left["accents"])


def test_vehicle_wheel_centres_mirror_the_left_side():
    wc = R.vehicle_wheel_centres(VEHICLE)
    np.testing.assert_allclose(wc["fl"], [0.0, 0.606111, 0.199898], atol=1e-6)
    np.testing.assert_allclose(wc["rr"], [-1.5494, -0.606111, 0.199898], atol=1e-6)


@pytest.mark.parametrize("rot", [np.eye(3), np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1.0]]),
                                 np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0.0]])])
def test_solve_frame_recovers_rotation_and_offset(rot):
    t = np.array([0.1, -0.713, 0.02])
    place = scene_to_ours(rot, t)
    pts = [place(p) + 0.001 * i for i, p in enumerate(TARGETS.values())]
    hints = {"nose": (place([0.6, 0, 0.2]), "front"), "hoop": (place([-1, 0, 1]), "up"),
             "left": (place([-1.5, 0.5, 0.2]), "left")}
    fit = R.solve_frame(pts[::-1], TARGETS, hints)
    np.testing.assert_allclose(fit.rotation, rot)
    np.testing.assert_allclose(fit.translation, t, atol=0.003)
    assert fit.rms < 0.003
    assert fit.candidates == 8
    assert all(fit.hints.values())


def test_solve_frame_without_hints_cannot_tell_front_from_rear():
    fit = R.solve_frame(list(TARGETS.values()), TARGETS)
    assert fit.candidates == 8


def test_solve_frame_rejects_a_mirrored_scene():
    place = scene_to_ours(np.diag([1.0, -1.0, 1.0]), np.zeros(3))
    hints = {"nose": (place([0.6, 0, 0.2]), "front"), "hoop": (place([-1, 0, 1]), "up"),
             "left": (place([-1.5, 0.5, 0.2]), "left")}
    with pytest.raises(R.RulesError, match="mirror"):
        R.solve_frame([place(p) for p in TARGETS.values()], TARGETS, hints)


def test_solve_frame_needs_four_wheels():
    with pytest.raises(R.RulesError, match="found 3 wheel centres"):
        R.solve_frame(list(TARGETS.values())[:3], TARGETS)


def test_cluster_wheels_joins_tire_and_rim():
    objs = [mesh("tire", [0, 0.6, 0.2], size=0.2), mesh("rim", [0, 0.62, 0.2], size=0.15),
            mesh("other", [-1.5, 0.6, 0.2], size=0.2)]
    clusters = R.cluster_wheels(objs)
    assert [c["names"] for c in clusters] == [["other"], ["rim", "tire"]]
    np.testing.assert_allclose(clusters[1]["centre"], [0, 0.6, 0.2])


def test_allocate_meets_budget_and_favours_detail():
    ratios = R.allocate([1000, 1000, 10], [1.0, 3.0, 1.0], 600)
    assert sum(r * n for r, n in zip(ratios, [1000, 1000, 10], strict=True)) == pytest.approx(600, abs=1)
    assert ratios[1] == pytest.approx(3 * ratios[0])
    assert all(0 < r <= 1 for r in ratios)
    np.testing.assert_array_equal(R.allocate([10, 20], [1, 1], 100), [1.0, 1.0])


def test_allocate_saturates_high_detail_parts_at_full_detail():
    ratios = R.allocate([100, 1000], [100.0, 1.0], 500)
    assert ratios[0] == 1.0
    assert 100 + 1000 * ratios[1] == pytest.approx(500, abs=1)


@pytest.mark.parametrize("name, info, target, why", [
    ("Tire", None, "tire", "tire"),
    ("color-1", {"principled": {"Base Color": [0.02, 0.02, 0.02, 1]}}, "black", "leftover-dark"),
    ("color-2", {"principled": {"Base Color": [0.75, 0.75, 0.75, 1]}}, "grey", "leftover-light"),
    ("color-3", {"principled": {"Base Color": [0.69, 0.1, 0.1, 1]}}, "red", "leftover-accent"),
    ("color-4", {"principled": {"Base Color": [0.05, 0.2, 0.7, 1]}}, "blue", "leftover-accent"),
    ("color-6", {"principled": {"Base Color": [0.4, 0.94, 0.45, 1]}}, "green", "leftover-accent"),
    ("color-5", {"principled": {"Base Color": "linked"}, "viewport": [0.6, 0.02, 0.02, 1]}, "red",
     "leftover-accent"),
    ("", None, "grey", "leftover-none"),
])
def test_map_material(name, info, target, why):
    assert R.map_material(name, info, MATERIALS) == (target, why)


def test_plan_assigns_corners_drops_and_reports(tmp_path):
    rot = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1.0]])
    t = np.array([0.0, -0.7, 0.0])
    plan = R.plan(inventory(scene_to_ours(rot, t)), load(tmp_path), TARGETS, budget=2000)
    np.testing.assert_allclose(plan["transform"]["rotation"], rot)
    groups = {n: o["group"] for n, o in plan["objects"].items()}
    assert groups["tire_fl"] == "wheel_fl" and groups["tire_rr"] == "wheel_rr"
    assert groups["upright-1 - Part"] == "upright_rl"
    assert groups["upright-2 - Part"] == "upright_fr"
    assert groups["tie-1 - Part"] == "tie_rod_fl"
    assert groups["toe-1 - Part"] == "toe_link_rr"
    assert groups["frame - Part"] == "body"
    assert plan["objects"]["upright-1 - Part"]["by_geometry"] is True
    assert plan["objects"]["frame - Part"]["by_geometry"] is False
    assert plan["dropped"] == {"screws": {"objects": 1, "tris": 50}}
    assert plan["excluded"] == ["Empty", "Plane"]
    assert plan["unmatched"][0] == ["frame - Part", 5000]
    assert plan["materials"]["color-9.1"]["target"] == "red"
    assert plan["materials"]["Tire"]["target"] == "tire"
    table = R.group_table(plan)
    assert sum(r["planned"] for r in table.values()) == pytest.approx(2000, abs=5)
    assert table["wheel_fl"]["planned"] / table["wheel_fl"]["before"] == pytest.approx(
        3 * table["body"]["planned"] / table["body"]["before"], rel=0.01)


def test_plan_fails_when_a_hint_matches_nothing(tmp_path):
    inv = inventory(scene_to_ours(np.eye(3), np.zeros(3)))
    inv["objects"] = [o for o in inv["objects"] if o["name"] != "nose"]
    with pytest.raises(R.RulesError, match="frame hint nose matches no object"):
        R.plan(inv, load(tmp_path), TARGETS, budget=2000)


def test_write_spec_keeps_template_entries_for_present_groups(tmp_path):
    spec = R.write_spec(TEMPLATE_DATA, ["body", "wheel_fl"], tmp_path)
    assert spec["vehicle"] == "lhr_orion"
    assert spec["source_dir"] == str(tmp_path)
    assert [m["source"] for m in spec["meshes"]] == ["body.glb", "wheel_fl.glb"]
    assert spec["meshes"][1]["groups"] == ["lhr_orion_wheel_fl"]


def test_plan_command_writes_plan_and_spec(tmp_path, capsys):
    inv_path = tmp_path / "inventory.json"
    inv_path.write_text(json.dumps(inventory(scene_to_ours(np.eye(3), np.array([0, -0.7, 0])))), encoding="utf-8")
    rules_path = tmp_path / "rules.json"
    rules_path.write_text(json.dumps(rules_data()), encoding="utf-8")
    template_path = tmp_path / "meshes.json"
    template_path.write_text(json.dumps(TEMPLATE_DATA), encoding="utf-8")
    vehicle_path = tmp_path / "vehicle.yml"
    vehicle_path.write_text("front:\n  suspension:\n    wheel_center_m: [0.0, 0.606, 0.2]\n"
                            "rear:\n  suspension:\n    wheel_center_m: [-1.55, 0.606, 0.2]\n", encoding="utf-8")
    out = tmp_path / "out"
    main(["plan", "--inventory", str(inv_path), "--out", str(out), "--rules", str(rules_path),
          "--template", str(template_path), "--vehicle", str(vehicle_path), "--budget", "3000"])
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    spec = json.loads((out / "meshes.json").read_text(encoding="utf-8"))
    assert plan["meshes"]["wheel_fl"] == "lhr_orion_wheel_fl"
    assert spec["source_dir"] == str((out / "parts").resolve())
    assert {m["source"] for m in spec["meshes"]} == {f"{g}.glb" for g in plan["meshes"]}
    text = capsys.readouterr().out
    assert "wheel centre residual rms 0.0 mm" in text
    missing = next(line for line in text.splitlines() if line.startswith("template groups with no parts"))
    assert "'driver'" in missing and "'wheel_fl'" not in missing


def test_blender_command_opens_a_blend_file():
    cmd = blender_command("blender", "scene.blend", ["inventory", "--out", "x"])
    assert cmd == ["blender", "-b", "--disable-autoexec", "scene.blend", "--python", str(EXTRACT), "--",
                   "inventory", "--out", "x"]


@pytest.mark.parametrize("source", ["Orion_BeamNG.glb", "car.GLTF"])
def test_blender_command_imports_gltf_into_an_empty_scene(source):
    cmd = blender_command("blender", source, ["build", "--plan", "p.json"])
    assert "--factory-startup" in cmd and source not in cmd[:cmd.index("--")]
    assert cmd[cmd.index("--") + 1:] == ["build", "--plan", "p.json", "--import", source]


def test_host_modules_do_not_import_bpy():
    assert "bpy" not in sys.modules
