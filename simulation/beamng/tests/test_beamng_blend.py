import json
import sys
from pathlib import Path

import numpy as np
import pytest

from beamng.mesh.blend import rules as R
from beamng.mesh.blend.__main__ import (
    COCKPIT,
    EXTRACT,
    RULES,
    TEMPLATE,
    VEHICLE,
    blender_command,
    main,
    part_files,
)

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
    (lambda d: d["rules"][2].update(halves="yes"), "halves must be true or false"),
    (lambda d: d["rules"].append({"id": "x", "match": {"name": "a"}, "group": "body", "halves": True,
                                  "reason": "r"}), "halves needs a group with {corner}"),
])
def test_rule_file_errors_name_the_problem(tmp_path, change, message):
    data = rules_data()
    change(data)
    with pytest.raises(R.RulesError, match=message):
        load(tmp_path, data)


def committed_templates():
    return R.merged_template(json.loads(TEMPLATE.read_text(encoding="utf-8")),
                             json.loads(COCKPIT.read_text(encoding="utf-8")))


def test_committed_rules_load_against_committed_template():
    rules = R.load_rules(RULES, committed_templates())
    assert [r.id for r in rules.rules if r.anchor] == ["tire"]
    assert {"Plane", "Plane.001", "Plane.002"} <= rules.exclude_names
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
    assert plan["objects"]["frame - Part"]["targets"] == ["red", "grey"]
    assert plan["objects"]["tire_fl"]["targets"] == ["tire"]
    assert set(plan["materials"]) == {"red", "grey", "tire"}
    table = R.group_table(plan)
    assert sum(r["planned"] for r in table.values()) == pytest.approx(2000, abs=5)
    assert table["wheel_fl"]["planned"] / table["wheel_fl"]["before"] == pytest.approx(
        3 * table["body"]["planned"] / table["body"]["before"], rel=0.01)


def test_plan_gives_each_side_of_a_halves_rule_its_own_group(tmp_path):
    data = rules_data()
    data["rules"][2]["halves"] = True
    plan = R.plan(inventory(lambda p: np.asarray(p, dtype=float)), load(tmp_path, data), TARGETS, budget=2000)
    assert plan["objects"]["upright-2 - Part"]["halves"] == {"left": "upright_fl", "right": "upright_fr"}
    assert plan["objects"]["upright-1 - Part"]["halves"] == {"left": "upright_rl", "right": "upright_rr"}
    assert "halves" not in plan["objects"]["tie-1 - Part"]
    assert R.sides(plan) == {"upright_fl": "left", "upright_fr": "right", "upright_rl": "left", "upright_rr": "right"}
    plan["objects"]["x"] = {"halves": {"left": "upright_fr", "right": "upright_fl"}}
    with pytest.raises(R.RulesError, match="upright_fr is the right half of one part and the left half of another"):
        R.sides(plan)


def test_committed_rules_cut_only_the_front_wing_at_the_centre_line():
    rules = R.load_rules(RULES, committed_templates())
    assert [r.id for r in rules.rules if r.halves] == ["front_wing"]
    assert {rules.group_for("front_wing_{corner}", c) for c in ("fl", "fr")} == {"front_wing_left", "front_wing_right"}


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


def _plan_command(tmp_path, data):
    inv_path = tmp_path / "inventory.json"
    inv_path.write_text(json.dumps(inventory(scene_to_ours(np.eye(3), np.array([0, -0.7, 0])))), encoding="utf-8")
    rules_path = tmp_path / "rules.json"
    rules_path.write_text(json.dumps(data), encoding="utf-8")
    template_path = tmp_path / "meshes.json"
    template_path.write_text(json.dumps(TEMPLATE_DATA), encoding="utf-8")
    vehicle_path = tmp_path / "vehicle.yml"
    vehicle_path.write_text("front:\n  suspension:\n    wheel_center_m: [0.0, 0.606, 0.2]\n"
                            "rear:\n  suspension:\n    wheel_center_m: [-1.55, 0.606, 0.2]\n", encoding="utf-8")
    out = tmp_path / "out"
    main(["plan", "--inventory", str(inv_path), "--out", str(out), "--rules", str(rules_path),
          "--template", str(template_path), "--vehicle", str(vehicle_path), "--budget", "3000"])
    return (json.loads((out / name).read_text(encoding="utf-8")) for name in ("plan.json", "meshes.json"))


def test_plan_command_writes_plan_and_spec(tmp_path, capsys):
    out = tmp_path / "out"
    plan, spec = _plan_command(tmp_path, rules_data())
    assert plan["meshes"]["wheel_fl"] == "lhr_orion_wheel_fl"
    assert spec["source_dir"] == str((out / "parts").resolve())
    cockpit = json.loads((out / "cockpit_meshes.json").read_text(encoding="utf-8"))
    assert {m["source"] for m in spec["meshes"] + cockpit["meshes"]} == {f"{g}.glb" for g in plan["meshes"]}
    # props.py writes the props GLBs in every run, so the cockpit spec keeps them with no scene part.
    assert [m["source"] for m in cockpit["meshes"]] == ["props.glb", "props_harness.glb", "props_harness_mannequin.glb",
                                                        "props_brake_fl.glb", "props_brake_fr.glb"]
    text = capsys.readouterr().out
    assert "wheel centre residual rms 0.0 mm" in text
    missing = next(line for line in text.splitlines() if line.startswith("template groups with no parts"))
    assert "'driver'" in missing and "'wheel_fl'" not in missing


def test_plan_command_writes_a_spec_for_each_half_of_a_part_that_is_cut(tmp_path):
    data = rules_data()
    data["rules"][2]["halves"] = True
    plan, spec = _plan_command(tmp_path, data)
    # No part stands at the front left or the rear right. The cut halves of the other uprights go there.
    assert {o["group"] for o in plan["objects"].values()} >= {"upright_fr", "upright_rl"}
    assert not {"upright_fl", "upright_rr"} & {o["group"] for o in plan["objects"].values()}
    assert {"upright_fl", "upright_fr", "upright_rl", "upright_rr"} <= set(plan["meshes"])
    assert {"upright_fl.glb", "upright_rr.glb"} <= {m["source"] for m in spec["meshes"]}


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


def svn_rules(**changes):
    imports = [
        {"id": "shell", "node": r"\(RW 4th Element Composite Shell\)-\d+$", "replaces": r"\(RW 4th Element Composite Shell\)",
         "group": "body", "material": "red", "reason": "r"},
        {"id": "heel", "node": r"26-DYN-2100-18-R15 \(Heel Rest\)-\d+$", "replaces": r"26-DYN-2100-18-R11 \(Heel Rest\)",
         "group": "body", "material": "inherit", "reason": "r"},
        {"id": "core", "node": r"\(RW Fourth Element\)-\d+$", "replaces": r"\(RW Fourth Element\)", "group": "drop",
         "reason": "r"},
        {"id": "vcu", "node": r"26-BDY-2600-01-R2 \(VCU Enclosure\)-\d+$", "group": "body", "material": "grey",
         "reason": "r"},
    ]
    data = rules_data(svn={"imports": imports})
    data["materials"] = {**MATERIALS, "rules": MATERIALS["rules"] + [{"id": "paint", "match": "^Red Paint$",
                                                                      "target": "red"}],
                         "by_part": [{"id": "bellcranks", "match": {"chain": r"26-DYN-13\d{2}"}, "leftover": "blue",
                                      "reason": "r"}]}
    for key, value in changes.items():
        data[key] = value
    return data


def svn_inventory():
    inv = inventory(scene_to_ours(np.eye(3), np.zeros(3)))
    inv["objects"] += [
        mesh("Body 809 - Part", [0.45, 0.0, 0.2], tris=13370, parents=["26-DYN-2100-18-R11 (Heel Rest)-1"],
             materials=["color-9.1"]),
        mesh("Body 2278 - Part", [-1.47, 0.0, 0.98], tris=328,
             parents=["26-AER-2200-01 (RW 4th Element Composite Shell)-1"], materials=["Carbon Fibre"]),
        mesh("Body - Part 2979", [-1.47, 0.0, 0.98], tris=344, parents=["26-AER-2200-01 (RW Fourth Element)-1"]),
        mesh("Body 77 - Part", [-0.03, 0.3, 0.38], tris=900, parents=["26-DYN-1300-01-R2 (Front Bellcrank)-1"],
             materials=["color-1", "Red Paint"]),
        mesh("computa:shell:0", [-1.48, 0.0, 0.99], tris=552, materials=["computa_shell"]),
        mesh("computa:heel:0", [0.46, 0.0, 0.2], tris=20352, materials=["computa_heel"]),
        mesh("computa:vcu:0", [0.38, -0.19, 0.45], tris=10502, materials=["computa_vcu"]),
    ]
    return inv


def test_svn_parts_replace_old_parts_by_part_number(tmp_path):
    plan = R.plan(svn_inventory(), load(tmp_path, svn_rules()), TARGETS, budget=100000)
    objects = plan["objects"]
    assert plan["dropped"]["svn:heel"] == {"objects": 1, "tris": 13370}
    assert plan["dropped"]["svn:shell"] == {"objects": 1, "tris": 328}
    assert plan["dropped"]["svn:core"] == {"objects": 1, "tris": 344}
    assert "Body 809 - Part" not in objects and "Body 2278 - Part" not in objects
    assert objects["computa:heel:0"]["group"] == "body"
    assert objects["computa:heel:0"]["targets"] == ["red"]
    assert objects["computa:shell:0"]["targets"] == ["red"]
    assert objects["computa:vcu:0"]["targets"] == ["grey"]
    assert objects["computa:vcu:0"]["rule"] == "svn:vcu"


def test_part_number_rules_set_leftover_colours_only(tmp_path):
    plan = R.plan(svn_inventory(), load(tmp_path, svn_rules()), TARGETS, budget=100000)
    bellcrank = plan["objects"]["Body 77 - Part"]
    assert bellcrank["targets"] == ["blue", "red"]
    assert bellcrank["why"] == ["part", "paint"]
    assert plan["objects"]["frame - Part"]["targets"] == ["red", "grey"]


def test_svn_import_without_a_rule_is_an_error(tmp_path):
    inv = svn_inventory()
    inv["objects"].append(mesh("computa:mannequin:0", [-0.7, 0.0, 0.4]))
    with pytest.raises(R.RulesError, match="computa:mannequin:0 comes from an svn import"):
        R.plan(inv, load(tmp_path, svn_rules()), TARGETS, budget=100000)


def test_inherit_needs_a_replaced_part(tmp_path):
    inv = svn_inventory()
    inv["objects"] = [o for o in inv["objects"] if o["name"] != "Body 809 - Part"]
    with pytest.raises(R.RulesError, match="svn import heel: 'replaces' matched no object"):
        R.plan(inv, load(tmp_path, svn_rules()), TARGETS, budget=100000)


@pytest.mark.parametrize("change, message", [
    (lambda i: i[0].update(material="carbon"), "material must be 'inherit' or a target"),
    (lambda i: i[3].update(material="inherit"), "'inherit' needs 'replaces'"),
    (lambda i: i[0].pop("node"), "'node' is missing"),
    (lambda i: i.append(dict(i[0])), "the id is used twice"),
])
def test_svn_rule_errors_name_the_problem(tmp_path, change, message):
    data = svn_rules()
    change(data["svn"]["imports"])
    with pytest.raises(R.RulesError, match=message):
        load(tmp_path, data)


def test_by_part_rule_needs_a_known_target(tmp_path):
    data = svn_rules()
    data["materials"]["by_part"][0]["leftover"] = "chrome"
    with pytest.raises(R.RulesError, match="leftover target 'chrome'"):
        load(tmp_path, data)


def write_source_glb(path, nodes):
    import struct
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [], "meshes": [],
           "accessors": [], "bufferViews": [], "buffers": []}
    blob = bytearray()
    cube = np.array([[x, y, z] for x in (0, 0.1) for y in (0, 0.1) for z in (0, 0.1)], dtype=np.float32)
    faces = np.array([0, 1, 3, 0, 3, 2], dtype=np.uint32)
    for array, kind, ctype in ((cube, "VEC3", 5126), (faces, "SCALAR", 5125)):
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(blob), "byteLength": array.nbytes})
        blob.extend(array.tobytes())
        doc["accessors"].append({"bufferView": len(doc["bufferViews"]) - 1, "count": len(array), "type": kind,
                                 "componentType": ctype})
    doc["meshes"].append({"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]})
    doc["nodes"].append({"name": "_26-000", "translation": [0.5, 0.0, 0.0], "children": list(range(1, len(nodes) + 1))})
    for name, translation in nodes:
        doc["nodes"].append({"name": name, "mesh": 0, "translation": translation})
    doc["buffers"].append({"byteLength": len(blob)})
    text = json.dumps(doc).encode()
    text += b" " * (-len(text) % 4)
    body = struct.pack("<II", len(text), 0x4E4F534A) + text + struct.pack("<II", len(blob), 0x004E4942) + bytes(blob)
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body)


def test_svn_extract_maps_vehicle_frame_into_the_scene_for_a_y_up_import(tmp_path):
    from beamng.mesh import gltf
    from beamng.mesh.blend import svn
    source = tmp_path / "computa.glb"
    write_source_glb(source, [("_26-AER-1/26-AER-2200-01 (RW 4th Element Composite Shell)-1", [-2.0, 0.2, 0.9]),
                              ("26-BDY-1200 (Design Table Driver)-1/25-BDY-1200-01-R1 ( Driver Torso)-2", [-1.0, 0, 0])])
    imports = svn_rules()["svn"]["imports"][:1] + svn_rules()["svn"]["imports"][2:3]
    out = tmp_path / "svn_parts.glb"
    summary = svn.extract(source, imports, np.eye(3), np.array([0.0, -0.712675, 0.0]), out)
    assert list(summary) == ["shell"]
    assert summary["shell"][0]["tris"] == 2
    read = gltf.read_glb(out)
    stored = read.blocks[0].positions
    blender_z_up = np.column_stack([stored[:, 0], -stored[:, 2], stored[:, 1]])
    np.testing.assert_allclose(blender_z_up.min(axis=0), [-1.5, 0.2 + 0.712675, 0.9], atol=1e-6)
    np.testing.assert_allclose(blender_z_up.max(axis=0), [-1.4, 0.3 + 0.712675, 1.0], atol=1e-6)
    assert [m.name for m in read.materials] == ["computa_shell"]


def test_svn_extract_fails_when_a_part_number_is_missing(tmp_path):
    from beamng.mesh.blend import svn
    source = tmp_path / "computa.glb"
    write_source_glb(source, [("26-AER-2200-01 (RW Fourth Element Rib)-1", [0, 0, 0])])
    with pytest.raises(svn.SvnError, match="import shell: no GLB node matches"):
        svn.extract(source, svn_rules()["svn"]["imports"][:1], np.eye(3), np.zeros(3), tmp_path / "out.glb")


def test_to_scene_inverts_the_plan_transform():
    from beamng.mesh.blend import svn
    rot = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1.0]])
    t = np.array([0.1, -0.7, 0.0])
    scene = np.array([[0.3, 1.2, 0.4]])
    np.testing.assert_allclose(svn.to_scene(scene @ rot.T + t, rot, t), scene)


CUBE = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], dtype=float)
CUBE_OUT = np.array([[0, 3, 2], [0, 1, 3], [4, 7, 5], [4, 6, 7], [0, 5, 1], [0, 4, 5],
                     [2, 7, 6], [2, 3, 7], [0, 6, 4], [0, 2, 6], [1, 7, 3], [1, 5, 7]])


@pytest.mark.parametrize("offset", [0.0, 25.0])
def test_orientation_tells_outward_inward_and_open_meshes_apart(offset):
    from beamng.mesh.blend import geometry
    volume, gap = geometry.orientation(CUBE + offset, CUBE_OUT)
    assert volume == pytest.approx(1.0) and gap == pytest.approx(0.0, abs=1e-12)
    volume, gap = geometry.orientation(CUBE + offset, CUBE_OUT[:, ::-1])
    assert volume == pytest.approx(-1.0) and gap == pytest.approx(0.0, abs=1e-12)
    _, gap = geometry.orientation(CUBE + offset, CUBE_OUT[:2])
    assert gap == pytest.approx(1.0)


def split_corners(positions, triangles):
    # The exporter gives each triangle its own copies of the vertices at a hard edge or a UV seam.
    t = np.asarray(triangles)
    return np.asarray(positions)[t.ravel()], np.arange(t.size).reshape(-1, 3)


def test_topology_finds_holes_and_flipped_faces_but_not_vertex_copies():
    from beamng.mesh.blend import geometry
    assert geometry.topology(*split_corners(CUBE, CUBE_OUT)) == {"edges": 18, "open": 0, "conflicts": 0}
    assert geometry.topology(CUBE, CUBE_OUT[2:])["open"] == 4
    flipped = CUBE_OUT.copy()
    flipped[:2] = flipped[:2, ::-1]
    assert geometry.topology(CUBE, flipped) == {"edges": 18, "open": 0, "conflicts": 4}
    # Two cubes that share a face: the shared edges have four triangles, and they are no conflicts.
    two = np.vstack([CUBE, CUBE + [1, 0, 0]])
    assert geometry.topology(two, np.vstack([CUBE_OUT, CUBE_OUT + 8]))["conflicts"] == 0


def write_part(path, triangles, double_sided):
    from beamng.mesh import cad
    body = cad.Body("cube", CUBE * 0.1, np.asarray(triangles))
    cad.write_glb(path, {"m": [body]}, {"m": {"color": [0.5, 0.5, 0.5], "double_sided": double_sided}})


def test_check_parts_fails_on_a_culled_part_with_a_hole(tmp_path, capsys):
    from beamng.mesh.blend import __main__ as cli
    write_part(tmp_path / "closed.glb", CUBE_OUT, False)
    write_part(tmp_path / "open_both_sides.glb", CUBE_OUT[2:], True)
    cli.check_parts(tmp_path)
    assert "closed.glb" in capsys.readouterr().out
    write_part(tmp_path / "open.glb", CUBE_OUT[2:], False)
    with pytest.raises(SystemExit, match="open.glb"):
        cli.check_parts(tmp_path)


@pytest.mark.parametrize("group, y, ok", [
    ("front_wing_left", 0.0, True), ("front_wing_left", -0.004, True), ("front_wing_left", -0.05, False),
    ("front_wing_right", 0.0, True), ("front_wing_right", 0.004, True), ("front_wing_right", 0.05, False),
])
def test_check_halves_fails_on_a_wing_half_that_reaches_past_the_centre_line(tmp_path, capsys, group, y, ok):
    from beamng.mesh import cad
    from beamng.mesh.blend import __main__ as cli
    plan = {"objects": {"main plane": {"group": "front_wing_left",
                                       "halves": {"left": "front_wing_left", "right": "front_wing_right"}}}}
    for g in ("front_wing_left", "front_wing_right"):
        corners = CUBE * [0.5, 0.6, 0.1] * [1.0, 1.0 if g.endswith("left") else -1.0, 1.0]
        if g == group:
            corners[:, 1] = np.where(corners[:, 1] == 0.0, y, corners[:, 1])
        cad.write_glb(tmp_path / f"{g}.glb", {"m": [cad.Body("plane", corners, CUBE_OUT)]},
                      {"m": {"color": [0.1, 0.1, 0.1]}})
    if ok:
        cli.check_halves(plan, tmp_path)
        assert f"{group:24}" in capsys.readouterr().out
    else:
        with pytest.raises(SystemExit, match=f"{group} reaches 50.0 mm past the centre line"):
            cli.check_halves(plan, tmp_path)


@pytest.mark.parametrize("y, flip, away", [(0.3, False, False), (0.3, True, True), (-0.3, False, True),
                                            (-0.3, True, False)])
def test_faces_away_from_axis_tells_which_side_of_a_panel_is_out(y, flip, away):
    from beamng.mesh.blend import geometry
    panel = np.array([[0.0, y, 0.1], [1.0, y, 0.1], [1.0, y, 0.6], [0.0, y, 0.6]])
    tris = np.array([[0, 1, 2], [0, 2, 3]])
    tris = tris[:, ::-1] if flip else tris
    assert geometry.faces_away_from_axis(panel, tris, 0.35) is away


def test_box_uvs_project_on_the_dominant_axis_in_tiles():
    from beamng.mesh.blend import geometry
    pos = [[0.036, 0.072, 0.108]] * 3
    normals = [[0.9, 0.1, 0.0], [0.0, -1.0, 0.0], [0.2, 0.3, 0.9]]
    np.testing.assert_allclose(geometry.box_uvs(pos, normals, 0.036), [[2, 3], [1, 3], [1, 2]])


def test_committed_rules_swap_the_svn_parts_and_bake_carbon():
    rules = R.load_rules(RULES, committed_templates())
    assert set(rules.imports) == {"rw_4th_shell", "rw_4th_rib", "rw_4th_core", "heel_rest", "catch_can",
                                  "chain_guard", "vcu_enclosure"}
    assert rules.imports["rw_4th_shell"]["material"] == "carbon"
    assert not any("Driver" in i["node"] for i in rules.imports.values())
    bake = rules.materials["targets"]["carbon"]["bake"]
    assert bake["from"] == "Carbon Fibre" and bake["tile_m"] / bake["checker_scale"] == pytest.approx(0.0045)
    assert {t for _, t in rules.by_part} <= set(rules.materials["targets"])


def test_targets_with_decimate_false_stay_whole_and_the_rest_share_the_budget(tmp_path):
    data = rules_data()
    data["materials"] = json.loads(json.dumps(MATERIALS))
    data["materials"]["targets"]["red"]["decimate"] = False
    plan = R.plan(inventory(scene_to_ours(np.eye(3), np.zeros(3))), load(tmp_path, data), TARGETS, budget=5500)
    whole = {n: o for n, o in plan["objects"].items() if "red" in o["targets"]}
    rest = {n: o for n, o in plan["objects"].items() if n not in whole}
    assert list(whole) == ["frame - Part"] and whole["frame - Part"]["ratio"] == 1.0
    assert all(o["ratio"] < 1.0 for o in rest.values())
    kept = sum(o["tris"] for o in whole.values()) + sum(o["tris"] * o["ratio"] for o in rest.values())
    assert kept == pytest.approx(5500, rel=0.01)


def test_rules_with_decimate_false_keep_their_objects_whole(tmp_path):
    data = rules_data()
    scene = inventory(scene_to_ours(np.eye(3), np.zeros(3)))
    before = R.plan(scene, load(tmp_path, data), TARGETS, budget=5500)["objects"]
    upright = next(r for r in data["rules"] if r["id"] == "upright")
    upright["decimate"] = False
    after = R.plan(scene, load(tmp_path, data), TARGETS, budget=5500)["objects"]
    whole = {n for n, o in after.items() if o["rule"] == "upright"}
    assert whole and all(before[n]["ratio"] < 1.0 and after[n]["ratio"] == 1.0 for n in whole)
    rest = set(after) - whole
    kept = sum(after[n]["tris"] for n in whole) + sum(after[n]["tris"] * after[n]["ratio"] for n in rest)
    assert kept == pytest.approx(5500, rel=0.01)
    upright["decimate"] = "no"
    with pytest.raises(R.RulesError, match="decimate must be true or false"):
        load(tmp_path, data)


@pytest.mark.parametrize("name,parent,group,target", [
    ("Brake Light_PCB.step-1 - Part", "Brake Light-1", "drop", None),
    ("Roll Hoop Light_PCB - Part", "Roll Hoop Light-1", "lamps", None),
    ("Inner Link-7 - Part 2", "Inner Link-7", "chain", "chain_inner"),
    ("Outer Link-26 - Part", "Outer Link-26", "chain", "chain_outer"),
])
def test_committed_rules_drop_the_old_brake_light_board_and_give_the_chain_its_own_materials(name, parent, group,
                                                                                            target):
    rules = R.load_rules(RULES, committed_templates())
    obj = {"name": name, "parents": [parent, "_26-PTN-3000 (Drivetrain Assembly)-1"], "materials": ["Steel Type"]}
    assert R.classify(obj, rules).group == group
    if target:
        assert R.object_targets(obj, {}, rules) == [(target, "object")]


@pytest.mark.parametrize("name,parents,group", [
    ("26-DYN-2210-02-R1 (Rear Rotor)-1 - Part", ["26-DYN-2210-02-R1 (Rear Rotor)-1", "26-DYN-2210-R1 (Rear Rotor Assembly)-1",
                                                "_26-PTN-3200 (Differential Assembly)-1"], "anim_diff"),
    ("DL - 98585A109 - McMaster (Heavy Duty External Retaining Ring)-5 - Part",
     ["DL - 98585A109 - McMaster (Heavy Duty External Retaining Ring)-5", "LocalCirPattern1 4",
      "26-DYN-2210-R1 (Rear Rotor Assembly)-1"], "anim_diff"),
    ("Split12 - Part 3", ["Split12 3", "Brembo p2.34-1", "_26-PTN-3200 (Differential Assembly)-1"], "body"),
    ("26-PTN-3100-01-R1 (Rotor Side Mount)-1 - Part", ["26-PTN-3100-01-R1 (Rotor Side Mount)-1",
                                                      "_26-PTN-3100 (Motor Assembly)-2",
                                                      "_26-PTN-3000 (Drivetrain Assembly)-1"], "body"),
    ("26-DYN-2220-01-R1 (Front Rotor)-1 - Part", ["26-DYN-2220-01-R1 (Front Rotor)-1", "26-DYN-3200 (Hub Assembly)-1"],
     "wheel_fl"),
])
def test_committed_rules_turn_the_rear_rotor_with_the_diff_and_the_front_rotors_with_the_wheels(name, parents, group):
    rules = R.load_rules(RULES, committed_templates())
    obj = {"name": name, "parents": parents, "materials": ["Steel Type"], "center": [0.0, 0.5, 0.0]}
    assert R.classify(obj, rules).group.replace("{corner}", "fl") == group


def test_committed_rules_keep_the_frame_and_the_tires_whole():
    rules = {r.id: r for r in R.load_rules(RULES, committed_templates()).rules}
    assert not rules["frame"].decimate and not rules["tire"].decimate and rules["rim"].decimate


def test_write_spec_falls_back_to_the_template_glb_for_a_missing_driver(tmp_path):
    template = json.loads(json.dumps(TEMPLATE_DATA))
    template["meshes"][1]["fallback"] = True
    spec = R.write_spec(template, ["body", "wheel_fl"], tmp_path / "parts", tmp_path / "template")
    sources = [m["source"] for m in spec["meshes"]]
    assert sources[0] == "body.glb"
    assert sources[1] == str((tmp_path / "template" / "driver.glb").resolve())
    assert spec["meshes"][1]["mesh"] == "lhr_orion_driver"
    assert len(sources) == 3
    assert R.write_spec(template, ["body"], tmp_path / "parts")["meshes"][0]["source"] == "body.glb"


def test_repo_template_marks_only_the_driver_as_a_fallback():
    template = json.loads((Path(R.__file__).resolve().parents[1] / "meshes.json").read_text(encoding="utf-8"))
    assert [m["source"] for m in template["meshes"] if m.get("fallback")] == ["driver.glb"]


def test_thumbnail_renders_the_part_glbs_but_not_the_screen(tmp_path):
    parts = tmp_path / "parts"
    parts.mkdir()
    for name in ("body.glb", "dash_screen.glb"):
        (parts / name).write_bytes(b"")
    driver = tmp_path / "driver.glb"
    driver.write_bytes(b"")
    # A run without the optional side wings leaves them out instead of failing.
    main_spec = {"source_dir": str(parts), "meshes": [{"source": "body.glb"}, {"source": str(driver)},
                                                      {"source": "side_wings.glb", "optional": True}]}
    cockpit = {"source_dir": str(parts), "meshes": [{"source": "dash_screen.glb", "screen": {}}]}
    (tmp_path / "meshes.json").write_text(json.dumps(main_spec), encoding="utf-8")
    (tmp_path / "cockpit_meshes.json").write_text(json.dumps(cockpit), encoding="utf-8")
    assert part_files(tmp_path) == [parts / "body.glb", driver]
    (parts / "body.glb").unlink()
    with pytest.raises(SystemExit, match="part GLBs missing"):
        part_files(tmp_path)


def test_inside_matches_ancestors_only_and_attached_needs_no_template_group(tmp_path):
    data = rules_data()
    data["rules"].insert(1, {"id": "arm_screws", "match": {"chain": "Screw", "inside": r"\(Arms\)"},
                             "group": "@attached", "detail": 0.3, "reason": "r"})
    rules = load(tmp_path, data)
    arm = {"name": "Screw-1", "parents": ["26-DYN-1200 (Arms)-1"], "materials": []}
    case = {"name": "Screw-2", "parents": ["Case-1"], "materials": []}
    named = {"name": "Bracket (Arms) Screw", "parents": ["Case-1"], "materials": []}
    assert R.classify(arm, rules).group == "@attached"
    assert R.classify(case, rules).id == R.classify(named, rules).id == "screws"
    data["rules"][1]["group"] = "@nothing"
    with pytest.raises(R.RulesError, match="not in the mesh template"):
        load(tmp_path, data)


def test_floating_allowances_need_an_id_a_regex_and_a_reason(tmp_path):
    rules = load(tmp_path, rules_data(floating=[{"id": "hubs", "match": r"\(Hub\)", "reason": "bearings"}]))
    assert [(f, rx.pattern, why) for f, rx, why in rules.floating] == [("hubs", r"\(Hub\)", "bearings")]
    with pytest.raises(R.RulesError, match="floating hubs: 'reason' is missing"):
        load(tmp_path, rules_data(floating=[{"id": "hubs", "match": "x"}]))
    with pytest.raises(R.RulesError, match="floating hubs: bad regex"):
        load(tmp_path, rules_data(floating=[{"id": "hubs", "match": "(", "reason": "r"}]))


def boxes_of(centres, half):
    c = np.asarray(centres, dtype=float)
    return np.stack([c - half, c + half], axis=1)


def test_clusters_join_parts_through_chains_of_contacts_largest_first():
    from beamng.mesh.blend import geometry as G
    # Spheres of radius 1 on the x axis: 0-1-2 touch in a chain, 3 stands 0.5 apart from 2, 4 is far away.
    x = np.array([0.0, 2.0, 4.0, 6.5, 20.0])
    calls = []

    def touching(a, b):
        calls.append((a, b))
        return abs(x[a] - x[b]) - 2.0 <= 0.01
    found = G.clusters(boxes_of(np.c_[x, np.zeros((5, 2))], 1.0), touching, 0.01)
    assert found == [[0, 1, 2], [3], [4]]
    assert (0, 2) not in calls and all(abs(a - b) == 1 for a, b in calls), "only near boxes, no joined pairs"


def test_attach_follows_chains_and_prefers_the_lower_rank():
    from beamng.mesh.blend import geometry as G
    # 0 is the body, 1 an arm, 2 a rod end between them, 3 a nut on the rod end, 4 a loose washer far away.
    x = np.array([0.0, 4.0, 2.0, 2.0, 30.0])
    z = np.array([0.0, 0.0, 0.0, 2.0, 0.0])
    fixed = np.array([True, True, False, False, False])

    def distance(i, j, limit):
        d = max(0.0, float(np.hypot(x[i] - x[j], z[i] - z[j])) - 2.0)
        return d if d <= limit else np.inf
    found = G.attach(boxes_of(np.c_[x, np.zeros(5), z], 1.0), fixed, distance, 0.01, rank=lambda j: j == 0)
    assert found == {2: 1, 3: 2}
    assert G.attach(boxes_of(np.c_[x, np.zeros(5), z], 1.0), fixed, distance, 0.01)[2] == 0, "a tie goes to 0"


def test_check_floating_allows_a_group_only_with_a_matching_ancestor(capsys):
    from beamng.mesh.blend import __main__ as cli
    hub = {"objects": 24, "gap_m": 0.0031, "names": ["Hub - Part"], "groups": ["wheel_rl"], "box_m": [[0] * 3] * 2,
           "ancestors": ["Hub - Part", "26-DYN-3200 (Hub Assembly)-1"]}
    stay = {"objects": 3, "gap_m": 0.0134, "names": ["Rod - Part"], "groups": ["body"], "box_m": [[0] * 3] * 2,
            "ancestors": ["Rod - Part", "26-AER-2200-01 (Mounting Rod 1 Assembly)-1"]}
    allowed = [{"id": "hubs", "match": r"\(Hub Assembly\)", "reason": "r"}]
    cli.check_floating({"floating": [hub]}, allowed)
    assert "hubs" in capsys.readouterr().out
    with pytest.raises(SystemExit, match=r"Rod - Part \(3 objects"):
        cli.check_floating({"floating": [hub, stay]}, allowed)


@pytest.mark.parametrize("name,parents,rule", [
    ("Copy of 4483T201_High-Load Ball Joint Rod End-Revolve1-Body - Part",
     ["Copy of 4483T201_Flexible_Rod_End^26-D", "26-DYN-1200 (Control Arms)-1"], "visible_fasteners"),
    ("Body - Part 2973", ["Body 2973", "26-AER-2200-01 (Fine-Thread Alloy Steel Socket Head Screw)-1",
                          "26-AER-2200-01 (Mounting Rod 1 Assembly)-1"], "visible_fasteners"),
    ("DL - 91166A250 - McMaster (M6 Washer)-1 3 - Part", ["26-PTN-1400-R2 (Fuse Box)-1"], "fasteners"),
    ("Body - Part 1157", ["Body 1157", "91290A115 Screw", "26-PTN-1100-R1 (Case Assembly)-1"], "fasteners"),
    ("26-AER-2300-01-R1 (Mount Rib)-1 - Part", ["26-AER-2300-01-R1 (Mount Rib)-1",
                                                "_26-AER-2306-R1 (Mounting Rod Assembly)-1"], "front_wing"),
    ("90117A115_Alloy Steel Wire-Lockable Socket Head Screw-1", ["SENSOR", "_26-DYN-2100-R1 (Pedal Box Assembly)-1"],
     "visible_fasteners"),
])
def test_committed_rules_keep_the_fasteners_that_show_and_attach_them(name, parents, rule):
    rules = R.load_rules(RULES, committed_templates())
    r = R.classify({"name": name, "parents": parents, "materials": ["Steel Type"]}, rules)
    assert r.id == rule
    if rule == "visible_fasteners":
        assert r.group == "@attached" and r.detail < 1.0
    by_id = {x.id: x for x in rules.rules}
    assert by_id["visible_fasteners"].patterns["chain"].pattern == by_id["fasteners"].patterns["chain"].pattern
    assert {"hubs_on_bearings", "frame_tab_bodies"} <= {f for f, _, _ in rules.floating}


@pytest.mark.parametrize("name,parents,rule", [
    ("Body - Part 2935", ["Body 2225", "MSDXLM000 (Emeter)-1", "HV Connectors", "Connectors",
                          "26-PTN-1400-R2 (Fuse Box)-1"], "hv_connectors"),
    ("Body - Part 2940", ["Body 2940", "MSDXLF000F (Emeter Receptical)-1", "HV Connectors"], "hv_connectors"),
    ("Body - Part 3001", ["Body 3001", "DL-HVSL1000062A150-Amphenol (Straight Plug)-1", "HV Connectors",
                          "26-PTN-1400-R2 (Fuse Box)-1"], "hv_connectors"),
    ("Body - Part 1220", ["Body 1356", "DL-HVSL1000082A135-Amphenol (HV Plug)-1",
                          "DL-HVSL1000022A-Amphenol (Plug and Header Assembly)-1", "26-PTN-1300-R1 (ACU Assembly)-1",
                          "26-PTN-1000-R1 (Battery Assembly)-1"], "hv_connectors"),
    ("Body - Part 900", ["Body 900", "26-PTN-1400-06-R1 (MSD to inverter HV connector)-1", "Busbars"], "electrical"),
    ("Body - Part 901", ["Body 901", "Molex Micro-Fit (Header)-1", "LV Connectors"], "electrical"),
    ("Body - Part 902", ["Body 902", "Gate Driver Board", "26-PTN-1300-R1 (ACU Assembly)-1"], "acu"),
])
def test_committed_rules_keep_the_hv_connectors_that_show_and_drop_the_rest(name, parents, rule):
    rules = R.load_rules(RULES, committed_templates())
    r = R.classify({"name": name, "parents": parents, "materials": ["Orange Plastic"]}, rules)
    assert r.id == rule
    if rule == "hv_connectors":
        assert r.group == "body" and r.detail < 1.0
