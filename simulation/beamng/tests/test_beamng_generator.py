import io
import json
import math
import random
import re
import zipfile
from pathlib import Path

import numpy as np
import pytest
import yaml

from beamng.drive import abuse
from beamng.generator import __main__ as cli
from beamng.generator import build as b
from beamng.generator import aero, crash, jbeam_doc, tire
from beamng.generator import model as car_model
from beamng.generator.model import CORNERS, GRAVITY, VEHICLE_YML, corner_point, mirror, tire_file, to_beamng
from beamng.paths import VEHICLE

JBEAM = f"vehicles/{VEHICLE}/{VEHICLE}.jbeam"


@pytest.fixture(scope="module")
def model():
    return b.build()


@pytest.fixture(scope="module")
def frame_model():
    return b.build(with_meshes=False, chassis="frame")


@pytest.fixture(scope="module")
def doc(model):
    # The main part with the default tire part merged in, as the game builds the default car.
    return jbeam_doc.car_part(json.loads(model.files[JBEAM]))


def _rows(section):
    header, out, mods = section[0], [], {}
    for row in section[1:]:
        if isinstance(row, dict):
            mods.update(row)
            continue
        opts = dict(mods)
        if len(row) > len(header) and isinstance(row[len(header)], dict):
            opts.update(row[len(header)])
        out.append((dict(zip(header, row[:len(header)], strict=False)), opts))
    return out


def _wheel_points(car):
    return [corner_point(car, c, "wc") for c in CORNERS]


def _mass_and_cg(model):
    wheel = model.derived["wheel_mass"]
    mass = sum(n.mass for n in model.nodes.values()) + 4 * wheel
    moment = sum(n.mass * n.pos for n in model.nodes.values()) + sum(wheel * w for w in _wheel_points(model.car))
    return mass, moment / mass


def _vehicle_mass_and_cg(car):
    bodies = [car.sprung, car.driver]
    for _, (axle_name, side) in CORNERS.items():
        axle = car.axles[axle_name]
        for body in [axle.unsprung, *axle.links.values()]:
            bodies.append((body.mass, body.cg if side > 0 else mirror(body.cg)))
    pairs = [(x.mass, x.cg) if hasattr(x, "mass") else x for x in bodies]
    mass = sum(m for m, _ in pairs)
    return mass, sum(m * c for m, c in pairs) / mass


def test_mass_and_cg_match_vehicle_yml(model):
    mass, cg = _mass_and_cg(model)
    want_mass, want_cg = _vehicle_mass_and_cg(model.car)
    assert mass == pytest.approx(want_mass, abs=1e-6)
    assert np.allclose(cg, want_cg, atol=1e-6)


def test_axle_loads_match_vehicle_yml(model):
    mass, cg = _mass_and_cg(model)
    want_mass, want_cg = _vehicle_mass_and_cg(model.car)
    front_x, rear_x = _wheel_points(model.car)[0][0], _wheel_points(model.car)[2][0]

    def front_load(m, x):
        return m * GRAVITY * (x - rear_x) / (front_x - rear_x)
    assert front_load(mass, cg[0]) == pytest.approx(front_load(want_mass, want_cg[0]), rel=1e-6)
    assert 0.4 < front_load(mass, cg[0]) / (mass * GRAVITY) < 0.6


def test_jbeam_mass_matches_model(model, doc):
    weights = {n["id"]: o["nodeWeight"] for n, o in _rows(doc["nodes"])}
    wheels = [o for _, o in _rows(doc["pressureWheels"])]
    tire_mass = sum(2 * o["numRays"] * (o["nodeWeight"] + o["hubNodeWeight"]) for o in wheels)
    camera = doc["camerasInternal"][1]["nodeWeight"]
    mass, _ = _mass_and_cg(model)
    assert sum(weights.values()) + tire_mass + camera == pytest.approx(mass, rel=1e-6)


def test_sprung_inertia_matches_vehicle_yml(model):
    _, _, sd_mass, _, sd_inertia = b._targets(model.car)
    pickups = ("ufi", "uai", "lfi", "lai", "tri", "spr", "arb")
    chassis = [n for n in model.nodes.values() if n.role == "chassis"]
    masses = [model.derived["pickup_weight"] if n.name.split("_")[0] in pickups else n.mass for n in chassis]
    assert sum(masses) == pytest.approx(sd_mass, rel=1e-9)
    cg = sum(m * n.pos for m, n in zip(masses, chassis, strict=True)) / sd_mass
    second = sum(m * np.outer(n.pos - cg, n.pos - cg) for m, n in zip(masses, chassis, strict=True))
    inertia = np.trace(second) * np.eye(3) - second
    assert np.allclose(inertia, sd_inertia, rtol=1e-6, atol=1e-6 * np.abs(sd_inertia).max())


@pytest.mark.parametrize("corner", sorted(CORNERS))
def test_nodes_sit_at_the_pickup_points(model, doc, corner):
    pos = {n["id"]: np.array([n["posX"], n["posY"], n["posZ"]]) for n, _ in _rows(doc["nodes"])}
    for key in ("ufi", "uai", "lfi", "lai", "tri", "uo", "lo", "to"):
        want = to_beamng(corner_point(model.car, corner, key))
        assert np.allclose(pos[f"{key}_{corner}"], want, atol=1e-4), key
    centre = 0.5 * (pos[f"ax1_{corner}"] + pos[f"ax2_{corner}"])
    assert np.allclose(centre, to_beamng(corner_point(model.car, corner, "wc")), atol=1e-4)


def test_beamng_frame_puts_the_left_wheels_on_plus_x_and_the_front_on_minus_y(model, doc):
    pos = {n["id"]: (n["posX"], n["posY"], n["posZ"]) for n, _ in _rows(doc["nodes"])}
    assert pos["ax1_fl"][0] > 0 > pos["ax1_fr"][0]
    assert pos["ax1_fl"][1] < pos["ax1_rl"][1]
    assert all(p[2] > 0 for p in pos.values())


@pytest.mark.parametrize("axle", ["front", "rear"])
def test_equivalent_spring_gives_the_vehicle_yml_wheel_rate(model, axle):
    s = model.derived["suspension"][axle]
    a = model.car.axles[axle]
    assert s["wheel_rate"] == pytest.approx(a.spring_rate * s["shock_motion_ratio"] ** 2, rel=1e-12)
    assert s["beam_spring"] * s["beam_motion_ratio"] ** 2 == pytest.approx(s["wheel_rate"], rel=1e-9)
    assert 0.3 < abs(s["shock_motion_ratio"]) < 1.5
    assert 0.3 < abs(s["beam_motion_ratio"]) < 1.5


@pytest.mark.parametrize("axle", ["front", "rear"])
def test_motion_ratio_matches_a_finite_difference_of_the_rocker(model, axle):
    s = model.derived["suspension"][axle]
    corner = b.Corner(model.car.axles[axle])
    h = 1e-3
    up, down = corner.rocker(corner.pose(h)), corner.rocker(corner.pose(-h))
    ratio = (up["shock_length"] - down["shock_length"]) / (2 * h)
    assert ratio == pytest.approx(s["shock_motion_ratio"], rel=1e-3)


@pytest.mark.parametrize("axle,corner", [("front", "fl"), ("rear", "rl")])
def test_spring_preload_holds_the_car_at_the_design_ride_height(model, axle, corner):
    mass, cg = _mass_and_cg(model)
    front_x, rear_x = _wheel_points(model.car)[0][0], _wheel_points(model.car)[2][0]
    front = mass * GRAVITY * (cg[0] - rear_x) / (front_x - rear_x)
    axle_load = front if axle == "front" else mass * GRAVITY - front
    unsprung = sum(n.mass for k, n in model.nodes.items() if n.role == "unsprung" and k.endswith(corner))
    sprung_corner = axle_load / 2 - (unsprung + model.derived["wheel_mass"]) * GRAVITY
    preload = abs(model.derived["suspension"][axle]["wheel_preload_force"])
    assert preload == pytest.approx(sprung_corner, rel=0.02)


def test_jbeam_references_only_existing_nodes(model, doc):
    nodes = {n["id"] for n, _ in _rows(doc["nodes"])}
    groups = set()
    for _, o in _rows(doc["nodes"]):
        g = o.get("group", [])
        groups.update([g] if isinstance(g, str) else g)
    for section, keys in (("beams", ("id1:", "id2:")), ("hydros", ("id1:", "id2:")),
                          ("torsionbars", ("id1:", "id2:", "id3:", "id4:"))):
        rows = _rows(doc[section])
        assert rows, section
        for row, _ in rows:
            for k in keys:
                assert row[k] in nodes, f"{section} {row}"
    for row, opts in _rows(doc["pressureWheels"]):
        for k in ("node1:", "node2:", "nodeArm:"):
            assert row[k] in nodes
        assert opts["steerAxisUp:"] in nodes and opts["steerAxisDown:"] in nodes
        groups.update([row["hubGroup"], row["group"]])
    for row, _ in _rows(doc["refNodes"]):
        assert set(row.values()) <= nodes
    driver = next(row for row in doc["camerasInternal"] if isinstance(row, list) and row[0] == "driver")
    assert set(driver[5:11]) <= nodes
    assert set(doc["lhr_orion_aero"]["forceNodes:"]) <= nodes
    for row, _ in _rows(doc["triangles"]):
        assert set(row.values()) <= nodes
    flex = _rows(doc["flexbodies"])
    assert flex
    for row, _ in flex:
        assert set(row["[group]:"]) <= groups, row["mesh"]


def test_aero_controller_arrays_have_one_value_per_force_node(doc):
    aero = doc["lhr_orion_aero"]
    n = len(aero["forceNodes:"])
    assert n == len(aero["dragShare"]) == len(aero["liftCoef"])
    assert sum(aero["dragShare"]) == pytest.approx(1.0)


def test_chassis_section_lists_the_nodes_that_carry_the_sprung_mass(model, doc):
    # The maneuver takes yaw rate and acceleration from these nodes. The 0.5 kg ref nodes ring at the
    # tread-pass frequency (189 Hz at 15 m/s), so their yaw rate aliased into the 100 Hz log.
    names = doc["lhr_orion_chassis"]["chassisNodes:"]
    assert names == model.derived["chassis_nodes"]
    assert not {"ref", "refb", "refl", "refu", "cam"} & set(names)
    sprung = sum(n.mass for n in model.nodes.values() if n.role == "chassis")
    listed = sum(model.nodes[n].mass for n in names)
    assert listed > 0.75 * sprung
    assert min(model.nodes[n].mass for n in names) > 10 * b.REF_WEIGHT
    assert set(model.derived["carrier_nodes"]) <= set(names)


def test_aero_matches_the_bobsim_map_at_the_reference_speed(model):
    a = model.derived["aero"]
    v = a["reference_speed"]
    assert a["drag_coef"] * v * v == pytest.approx(a["loads_at_reference"]["drag_table_n"], rel=1e-6)
    assert sum(a["lift_coef"]) * v * v == pytest.approx(a["loads_at_reference"]["downforce_table_n"], rel=1e-6)


def test_output_is_deterministic(model, tmp_path):
    again = b.build()
    assert again.files == model.files
    one, two = tmp_path / "one", tmp_path / "two"
    cli.write(model, one)
    cli.write(again, two)
    cli.pack(one, tmp_path / "one.zip")
    cli.pack(two, tmp_path / "two.zip")
    assert (tmp_path / "one.zip").read_bytes() == (tmp_path / "two.zip").read_bytes()
    infos = zipfile.ZipFile(io.BytesIO((tmp_path / "one.zip").read_bytes())).infolist()
    names = [i.filename for i in infos]
    assert JBEAM in names and f"vehicles/{VEHICLE}/info.json" in names
    assert all(i.compress_type == zipfile.ZIP_STORED or i.compress_size < i.file_size for i in infos)


def test_pack_stores_each_file_that_deflate_does_not_make_smaller(tmp_path):
    # BeamNG 0.40.6 reads an entry as stored when its compressed size equals its size. The cone info files
    # (about 50 bytes) deflated to their own size on Windows, and the game could not read them from the zip of
    # 2026-12-20. How much a small text file shrinks depends on the zlib build, so the test uses random bytes,
    # which deflate makes larger with every zlib.
    src = tmp_path / "mod"
    noise = src / "vehicles" / "lhr_fsae_cone" / "noise.bin"
    cone = src / "vehicles" / "lhr_fsae_cone" / "info_blue.json"
    big = src / "vehicles" / VEHICLE / "big.jbeam"
    noise.parent.mkdir(parents=True)
    big.parent.mkdir(parents=True)
    noise.write_bytes(random.Random(0).randbytes(48))
    cone.write_bytes(b'{\n  "Configuration": "Blue",\n  "Weight": 1.35\n}\n')
    big.write_bytes(b'["n1", 0.0, 0.0, 0.0],\n' * 1000)
    assert cli.pack(src, tmp_path / "mod.zip") == 3
    with zipfile.ZipFile(tmp_path / "mod.zip") as z:
        info = {i.filename: i for i in z.infolist()}
        assert all(i.compress_type == zipfile.ZIP_STORED or i.compress_size < i.file_size for i in info.values())
        stored = info["vehicles/lhr_fsae_cone/noise.bin"]
        assert stored.compress_type == zipfile.ZIP_STORED and stored.compress_size == stored.file_size == 48
        assert info[f"vehicles/{VEHICLE}/big.jbeam"].compress_type == zipfile.ZIP_DEFLATED
        for path in (noise, cone, big):
            assert z.read(path.relative_to(src).as_posix()) == path.read_bytes()


def test_write_deletes_the_files_of_retired_configs_and_keeps_the_rest(model, tmp_path):
    folder = tmp_path / "vehicles" / VEHICLE
    folder.mkdir(parents=True)
    stale = [folder / "road_grip.pc", folder / "info_road_grip.json", folder / "drive_day.jpg", folder / "drive_day.png",
             folder / "base_airless.pc", folder / "info_base_airless.json"]
    for path in stale:
        path.write_text("old", encoding="utf-8")
    (folder / "quick.jpg").write_text("tile", encoding="utf-8")
    cli.write(model, tmp_path)
    assert not any(path.exists() for path in stale)
    assert (folder / "quick.jpg").read_text(encoding="utf-8") == "tile"
    assert (folder / "base.pc").is_file()
    # A retired config must not come back in the build.
    assert not set(jbeam_doc.retired_files()) & set(model.files)


def test_files_use_lf_line_endings(model):
    # The cockpit's sound and glow map are binary files.
    for rel, text in model.files.items():
        if not isinstance(text, bytes):
            assert "\r" not in text, rel


@pytest.mark.parametrize("chassis", ["core", "frame"])
def test_whole_model_rings_below_the_stable_frequency(model, frame_model, chassis):
    # Light nodes beamed to each other ring above the node budget. At 3849 rad/s both variants exploded on
    # spawn. The model at d61b4e61 rang at 3539 rad/s and was stable.
    from beamng.generator import statics
    m = model if chassis == "core" else frame_model
    omega, _ = b.structure_frequency(m.nodes, m.beams, bars=statics.torsion_bars(m))
    assert omega <= b.OMEGA_STRUCT * (1 + 1e-9)


@pytest.mark.parametrize("chassis", ["core", "frame"])
def test_every_node_stays_inside_the_explicit_stability_budget(model, frame_model, chassis):
    # The steer stops carry no load inside the lock. test_an_engaged_steer_stop_keeps_the_model_stable covers them.
    m = model if chassis == "core" else frame_model
    load = b.node_spring_load(m.nodes, [x for x in m.beams if x.kind != "steerstop"])
    for name, extra in b.torsion_loads(m.nodes, m.derived["kingpin_dampers"]).items():
        load[name] += extra
    for name, node in m.nodes.items():
        assert load[name] <= node.mass * b.OMEGA_MAX ** 2 * (1 + 1e-9), name


def test_dampers_use_a_low_cutoff(doc):
    # A 500 Hz cutoff made the car explode on spawn in BeamNG.drive 0.40.6.
    # The air tires' damping rates are tuning expressions, so the damper beams are found by name.
    dampers = [o for _, o in _rows(doc["beams"]) if o.get("name", "").startswith("damper_")]
    assert len(dampers) == 4
    assert all(o["dampCutoffHz"] <= 100 for o in dampers)


def test_tire_sidewall_spring_stays_below_the_stable_limit(doc):
    # Stiffer sidewalls made the tread nodes go unstable under wheelspin in BeamNG.drive 0.40.6.
    for _, o in _rows(doc["pressureWheels"]):
        assert o["wheelSideBeamSpring"] <= 55000.0


def test_hub_springs_follow_the_hub_node_weight():
    stock = 901000 * b.HUB_NODE_WEIGHT / b.STOCK_HUB_NODE_WEIGHT
    assert b.DESIRED_HUB["hubSideBeamSpring"] < stock
    omega = math.sqrt(2 * b.DESIRED_HUB["hubSideBeamSpring"] / b.HUB_NODE_WEIGHT)
    assert omega < b.OMEGA_MAX


def test_steering_reaches_the_autonomy_lock_angle(model, doc):
    s = model.derived["steering"]
    assert 0.5 * (s["inner_angle"] + s["outer_angle"]) == pytest.approx(model.car.steer_max_angle, abs=1e-6)
    hydros = [o for _, o in _rows(doc["hydros"])]
    assert len(hydros) == 2
    assert hydros[0]["extentFactor"] == pytest.approx(-hydros[1]["extentFactor"])
    assert all(h["steeringWheelLock"] == pytest.approx(s["steering_wheel_lock_deg"], rel=1e-6) for h in hydros)
    lock = s["rack_travel"] / model.car.axles["front"].rack_travel_per_rev * 360
    assert s["steering_wheel_lock_deg"] == pytest.approx(lock)


def test_sidewall_calibration_is_monotonic_and_capped():
    side, vert = zip(*tire.SIDEWALL_CALIBRATION, strict=True)
    assert list(side) == sorted(side) and list(vert) == sorted(vert)
    assert tire.sidewall_spring(vert[0]) == pytest.approx(side[0])
    assert tire.sidewall_spring(vert[-1]) == tire.SIDEWALL_MAX
    assert tire.vertical_stiffness_of(tire.sidewall_spring(60000.0)) == pytest.approx(60000.0, rel=1e-6)
    with pytest.raises(ValueError, match="outside the calibration"):
        tire.sidewall_spring(vert[-1] * 2)


def test_tire_friction_matches_the_pac2002_peak(model):
    for axle, t in model.derived["tire"].items():
        tir = tire.read_tir(tire_file(model.car, axle))
        assert t["mu_nominal"] == pytest.approx(abs(tir["PDY1"]), rel=0.05)
        assert t["frictionCoef"] * tire.PEAK_GROUND_FRICTION == pytest.approx(t["mu_nominal"], rel=1e-6)


def test_mu_scale_scales_the_friction():
    half = b.build(mu_scale=0.5, with_meshes=False)
    full = b.build(with_meshes=False)
    for axle in ("front", "rear"):
        assert half.derived["tire"][axle]["frictionCoef"] == pytest.approx(
            0.5 * full.derived["tire"][axle]["frictionCoef"])


def test_no_meshes_writes_no_flexbodies():
    assert "flexbodies" not in b.build(with_meshes=False).jbeam[VEHICLE]


def test_dumps_round_trips(doc):
    assert json.loads(jbeam_doc.dumps({VEHICLE: doc}))[VEHICLE] == doc


def test_wrong_vehicle_schema_fails_loudly(tmp_path):
    bad = tmp_path / "vehicle.yml"
    bad.write_text("schema: something.else\n", encoding="utf-8")
    with pytest.raises(ValueError):
        b.build(bad, with_meshes=False)


def _autonomy_copy(tmp_path, *edits):
    # The shared loader reads the vehicle.yml beside autonomy.yml, so the copy needs both.
    for name in ("vehicle.yml", "autonomy.yml"):
        (tmp_path / name).write_bytes((car_model.AUTONOMY_YML.parent / name).read_bytes())
    path = tmp_path / "autonomy.yml"
    text = path.read_text(encoding="utf-8")
    for old, new in edits:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")
    return path


def test_steering_lock_and_rate_come_from_autonomy_yml(tmp_path):
    path = _autonomy_copy(tmp_path, ("max_angle_rad: 0.55", "max_angle_rad: 0.5"),
                          ("max_rate_rad_s: 10.0", "max_rate_rad_s: 7.5"))
    car = car_model.load_car(autonomy_yml=path)
    assert (car.steer_max_angle, car.steer_max_rate) == (0.5, 7.5)


def test_default_steering_is_the_repo_autonomy_yml_through_the_shared_loader():
    assert car_model.AUTONOMY_YML == car_model.REPO / "vehicle" / "autonomy.yml"
    vehicle = car_model.vehicle_loader().load_vehicle(car_model.AUTONOMY_YML)
    car = car_model.load_car()
    assert (car.steer_max_angle, car.steer_max_rate) == (vehicle.max_steer_rad, vehicle.max_steer_rate_rad_s)


@pytest.mark.parametrize(("edit", "message"), [
    (("max_angle_rad: 0.55", 'max_angle_rad: "0.55"'), "steering.max_angle_rad: require a finite number"),
    (("schema: lhr.vehicle.v2", "schema: lhr.vehicle.v1"), "expected schema 'lhr.vehicle.v2'"),
])
def test_autonomy_yml_that_the_shared_loader_refuses_fails_loudly(tmp_path, edit, message):
    with pytest.raises(ValueError, match=message):
        car_model.load_car(autonomy_yml=_autonomy_copy(tmp_path, edit))


def test_vehicle_loader_is_the_repo_loader_and_a_failed_load_leaves_no_module(tmp_path, monkeypatch):
    monkeypatch.delitem(car_model.sys.modules, "vehicle_loader", raising=False)
    broken = tmp_path / "__init__.py"
    broken.write_text("raise ImportError('broken loader')\n", encoding="utf-8")
    monkeypatch.setattr(car_model, "VEHICLE_LOADER", broken)
    with pytest.raises(ImportError, match="broken loader"):
        car_model.vehicle_loader()
    assert "vehicle_loader" not in car_model.sys.modules
    monkeypatch.undo()
    monkeypatch.delitem(car_model.sys.modules, "vehicle_loader", raising=False)
    assert Path(car_model.vehicle_loader().__file__) == car_model.VEHICLE_LOADER
    assert car_model.vehicle_loader() is car_model.sys.modules["vehicle_loader"]


def test_mit_code_does_not_import_the_gpl_folder():
    # simulation/beamng is GPL-3.0 (ADR-040). Code outside it is MIT and must not import it.
    root = b.SIMULATION.parent
    found = []
    for folder in ("simulation/tools", "simulation/studies", "simulation/tests", "tools", "apps", "vehicle", "autonomy"):
        for path in (root / folder).rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="replace")
            if any(line.lstrip().startswith(("import beamng", "from beamng")) for line in text.splitlines()):
                found.append(str(path.relative_to(root)))
    assert found == []


@pytest.mark.parametrize("chassis", ["core", "frame"])
def test_steer_compliance_is_inside_the_budget_limit(model, frame_model, chassis):
    # The front was 82.6 mdeg/(N m) before the axle frame sections and the upright back node. With the upright
    # mass split evenly it is 58.7 mdeg/(N m) on the core and 53.7 mdeg/(N m) on the frame. The wishbone pivot
    # links share the ball joint budget with the upright beams, so the rear went from 21.6 to 22.5 mdeg/(N m).
    # The 100 mm front brake arm adds 1.3% front steer compliance, from 52.8 to 53.5 mdeg/(N m). It fixes the brake
    # torque that chattered after a front lock. Gray approved the higher limit on 2026-12-11.
    from beamng.generator import statics
    m = model if chassis == "core" else frame_model
    assert math.degrees(statics.steer_compliance(m, "fl")) * 1000 < 53.6
    assert math.degrees(statics.steer_compliance(m, "rl")) * 1000 < 23


def test_corner_mass_sits_where_the_parts_are(model):
    # At the front, the hub, disc and bearings are on the axle nodes, and the rest of the upright and caliper
    # mostly on the steering arm and the back node.
    for c, (axle_name, _) in CORNERS.items():
        n = model.nodes
        unsprung = model.car.axles[axle_name].unsprung.mass
        upright = sum(n[f"{k}_{c}"].mass for k in ("uo", "lo", "to", "ub", "ax1", "ax2"))
        links = sum(model.car.axles[axle_name].links[k].mass for k in ("upper_control_arm", "lower_control_arm", "tie_rod"))
        assert upright + model.derived["wheel_mass"] < unsprung + links
        assert n[f"ax1_{c}"].mass == n[f"ax2_{c}"].mass == b.AXLE_NODE_WEIGHT[axle_name]
    assert b.AXLE_NODE_WEIGHT["front"] >= 0.65
    for share in b.UPRIGHT_SHARE.values():
        assert sum(share.values()) == pytest.approx(1.0)
    # The steering arm carries the most. The lower ball joint, which has the pivot links and carries most of
    # the braking force, comes next.
    front = b.UPRIGHT_SHARE["front"]
    assert front["to"] == max(front.values()) and front["lo"] >= max(front["uo"], front["ub"])


def _toe_per_force(m, corner, force):
    # Toe change of the axle line, in deg, under a force split over the two axle nodes, with the chassis held.
    from beamng.generator import statics
    loads = {f"ax1_{corner}": np.asarray(force) / 2, f"ax2_{corner}": np.asarray(force) / 2}
    u = statics.solve(m.nodes, m.beams, loads, set(m.derived["chassis_nodes"]))
    a, c = m.nodes[f"ax1_{corner}"].pos, m.nodes[f"ax2_{corner}"].pos
    before, after = c - a, (c + u[f"ax2_{corner}"]) - (a + u[f"ax1_{corner}"])
    return math.degrees(math.atan2(after[0], abs(after[1])) - math.atan2(before[0], abs(before[1])))


@pytest.mark.parametrize("chassis", ["core", "frame"])
def test_rear_toe_stays_stiff_under_side_force(model, frame_model, chassis):
    # With the front mass split at the rear, the rear toe moved 1.1 deg per kN of side force, and the car spun
    # under full throttle on a straight. The even split gives 0.8 deg per kN.
    m = model if chassis == "core" else frame_model
    assert abs(_toe_per_force(m, "rl", [0.0, 1000.0, 0.0])) < 0.9


def test_tie_rod_length_change_steers_by_the_kinematic_gain(model):
    from beamng.generator import statics
    corner = b.Corner(model.car.axles["front"])
    h = 1e-4
    kinematic = (corner.steer_angle(h) - corner.steer_angle(-h)) / (2 * h)
    assert statics.steer_per_tie_rod_length(model) == pytest.approx(kinematic, rel=0.01)


def test_tie_rod_pickup_is_held_across_the_car(model):
    # On its box mounts alone the pickup moved 1.27 mm per kN across the car.
    from beamng.generator import statics
    held = set(model.derived["chassis_nodes"])
    u = statics.solve(model.nodes, model.beams, {"tri_fl": np.array([0.0, 1000.0, 0.0])}, held)
    assert u["tri_fl"][1] < 0.6e-3


@pytest.mark.parametrize("corner", sorted(CORNERS))
def test_upright_cage_has_nodes_on_both_sides_of_the_ball_joint_plane(model, corner):
    n = model.nodes
    normal = np.cross(n[f"uo_{corner}"].pos - n[f"lo_{corner}"].pos, n[f"ax1_{corner}"].pos - n[f"lo_{corner}"].pos)
    normal /= np.linalg.norm(normal)
    sides = [float((n[f"{k}_{corner}"].pos - n[f"lo_{corner}"].pos) @ normal) for k in ("to", "ub")]
    assert min(sides) < -0.03 < 0.03 < max(sides)


def test_frame_torsion_reaches_the_budget_limit(frame_model):
    # The budget hands the rate that light nodes cannot use back to their heavy neighbours. With one
    # pass, as before, the frame gave 54 kN m/rad. 300 kN m/rad needs about 4 times the frame mass.
    from beamng.generator import statics
    assert statics.torsional_stiffness(frame_model) > 58e3


def test_default_core_keeps_the_stiff_core(model):
    # With 0.5 kg frame nodes the core was narrower and gave 155 kN m/rad. The bodywork shell's 0.24 kg sits up to
    # 1.9 m from the CG, and the payload box gives up that inertia, so the core went from 185.5 to 184.1 kN m/rad.
    from beamng.generator import statics
    assert b.CHASSIS == "core"
    assert statics.torsional_stiffness(model) > 184e3
    assert model.derived["carrier_nodes"] == model.derived["frame"]["payload_nodes"]


def _groups(doc):
    groups = {}
    for row, opts in _rows(doc["nodes"]):
        g = opts.get("group", [])
        for name in [g] if isinstance(g, str) else g:
            groups.setdefault(name, set()).add(row["id"])
    return groups


def test_body_meshes_ride_only_on_the_load_carrying_nodes(model, doc):
    groups = _groups(doc)
    assert groups[b.CHASSIS_GROUP] == set(model.derived["carrier_nodes"]) == set(model.derived["frame"]["payload_nodes"])
    flex = {row["mesh"]: row["[group]:"] for row, _ in _rows(doc["flexbodies"])}
    assert flex["lhr_orion_body"] == [b.CHASSIS_GROUP]
    # The mannequin moved to its part in the driver slot (generator/driver.py), on the same nodes.
    assert "lhr_orion_driver" not in flex
    mannequin = json.loads(model.files["vehicles/lhr_orion/lhr_orion_driver.jbeam"])["lhr_orion_driver_mannequin"]
    assert mannequin["flexbodies"][1] == ["lhr_orion_driver", [b.CHASSIS_GROUP]]


def test_frame_nodes_are_the_merged_frame_graph(model):
    from beamng.generator import frame
    pos, tubes, members = frame.merge(frame.load(), b.FRAME_MERGE)
    assert set(model.derived["frame_nodes"]) == set(pos)
    for n, p in pos.items():
        assert np.allclose(model.nodes[n].pos, p)
    # Only the bend pieces of the hoops merge, so every tube longer than the merge distance stays.
    assert all(length > b.FRAME_MERGE for _, _, _, length in tubes)
    assert {n for n, group in members.items() if len(group) > 1} == {"f07l", "f07r", "f15l", "f15r", "f21c"}
    # The LiDAR goes on the main hoop top.
    assert np.allclose(model.nodes["f21c"].pos, frame.load()["nodes"]["f21c"], atol=1e-9)


def test_frame_has_no_mechanism():
    from beamng.generator import frame
    pos, tubes, _ = frame.merge(frame.load(), b.FRAME_MERGE)
    pairs = [(a, c) for a, c, _, _ in tubes] + frame.joint_pairs(pos, tubes, b.FRAME_JOINT_DEG)
    braces = frame.brace_mechanisms(pos, pairs)
    k, _ = frame.stiffness(pos, pairs + braces)
    w = np.linalg.eigvalsh(k)
    assert int((w < 1e-9 * w[-1]).sum()) == 6
    # Without the braces the main hoop top swings out of the hoop plane.
    k, _ = frame.stiffness(pos, pairs)
    w = np.linalg.eigvalsh(k)
    assert int((w < 1e-9 * w[-1]).sum()) > 6


@pytest.mark.parametrize("prefix", ["ufi", "uai", "lfi", "lai", "tri", "spr"])
def test_pickups_hang_on_frame_nodes_on_all_sides(frame_model, prefix):
    frame_nodes = set(frame_model.derived["frame_nodes"])
    for c in CORNERS:
        n = f"{prefix}_{c}"
        ends = [bm.b if bm.a == n else bm.a for bm in frame_model.beams if bm.kind == "tab" and n in (bm.a, bm.b)]
        assert len(ends) == b.TAB_MOUNTS and set(ends) <= frame_nodes
        d = np.array([frame_model.nodes[e].pos - frame_model.nodes[n].pos for e in ends])
        d /= np.linalg.norm(d, axis=1)[:, None]
        assert np.linalg.svd(d, compute_uv=False)[-1] > 0.1


def test_wings_load_the_frame_at_their_mounts(frame_model):
    mounts = frame_model.derived["frame"]["mount_nodes"]
    want = set(mounts["front_wing"]) | set(mounts["rear_wing"])
    assert set(frame_model.derived["aero"]["nodes"]) == want <= set(frame_model.derived["frame_nodes"])


def test_core_takes_the_wing_load(model, doc):
    # On the light frame nodes of the core variant the wing mounts moved 1.1 mm against the core at 27 m/s.
    from beamng.generator import statics
    nodes = model.derived["aero"]["nodes"]
    assert set(nodes) <= set(model.derived["carrier_nodes"])
    assert set(doc["lhr_orion_aero"]["forceNodes:"]) <= _groups(doc)[b.CHASSIS_GROUP]
    loads = {n: np.array([0.0, 0.0, -c * 27.0 ** 2]) for n, c in zip(nodes, model.derived["aero"]["lift_coef"], strict=True)}
    u = statics.solve(model.nodes, model.beams, loads, set(model.derived["carrier_nodes"]))
    assert max(float(np.linalg.norm(u[n])) for n in nodes) < 0.5e-3


def test_payload_box_stays_inside_the_frame(model, frame_model):
    # The frame is wider than the sprung mass. The payload box takes what the frame nodes cannot.
    for m in (model, frame_model):
        half = m.derived["frame"]["payload_half_size"]
        # The wishbone pivot points add 3.2 kg out at the pickups. The frame variant's box is then 21 mm wide
        # on each side of its CG, down from 46 mm.
        assert half.min() > 0.02
        frame_y = max(abs(m.nodes[n].pos[1]) for n in m.derived["frame_nodes"])
        assert half[1] < frame_y


def test_aero_split_of_the_yml_part_matches_boblib(model):
    # BobLib applies the map loads at aero_ref_m with positive My nose-down, clamped to the grid edge.
    a = model.derived["aero_variants"]["yml"]
    assert a["front_axle_downforce"] == pytest.approx(-17.4, abs=0.5)
    assert a["rear_axle_downforce"] == pytest.approx(321.6, abs=0.5)
    assert a["centre_of_pressure_x"] == pytest.approx(-1.638, abs=0.005)


def test_team_cfd_aero_puts_59_percent_on_the_front_axle_and_yml_is_the_default(model):
    # The aero team's design binder puts the centre of pressure at 41% of the wheelbase at the clamped map cell.
    cfd, yml = model.derived["aero_variants"]["cfd"], model.derived["aero_variants"]["yml"]
    assert model.derived["aero"] is yml and b.DEFAULT_AERO == "yml"
    lift = cfd["front_axle_downforce"] + cfd["rear_axle_downforce"]
    assert cfd["front_axle_downforce"] / lift == pytest.approx(0.588, abs=0.005)
    assert cfd["centre_of_pressure_x"] == pytest.approx(-0.638, abs=0.005)
    # Only the balance changes: the same total downforce and drag, on the same nodes.
    assert sum(cfd["lift_coef"]) == pytest.approx(sum(yml["lift_coef"]), rel=1e-9)
    assert cfd["drag_coef"] == yml["drag_coef"] and cfd["nodes"] == yml["nodes"]


def test_the_25_percent_part_blends_the_lift_of_each_node(model):
    v = model.derived["aero_variants"]
    yml, cfd, mid = v["yml"], v["cfd"], v["cfd25"]
    assert b.AERO_BLENDS == {"cfd25": ("yml", "cfd", 0.25)}
    assert mid["lift_coef"] == pytest.approx([0.75 * y + 0.25 * c for y, c in zip(yml["lift_coef"], cfd["lift_coef"],
                                                                                   strict=True)], rel=1e-12)
    lift = mid["front_axle_downforce"] + mid["rear_axle_downforce"]
    assert lift == pytest.approx(yml["front_axle_downforce"] + yml["rear_axle_downforce"], rel=1e-9)
    assert mid["front_axle_downforce"] / lift == pytest.approx(0.104, abs=0.005)
    assert mid["centre_of_pressure_x"] == pytest.approx(0.75 * yml["centre_of_pressure_x"]
                                                         + 0.25 * cfd["centre_of_pressure_x"], rel=1e-9)
    assert mid["drag_coef"] == yml["drag_coef"] and mid["nodes"] == yml["nodes"]
    # The ends of a blend are the balances themselves.
    assert aero.blend(yml, cfd, 0.0)["lift_coef"] == pytest.approx(yml["lift_coef"])
    assert aero.blend(yml, cfd, 1.0)["front_axle_downforce"] == pytest.approx(cfd["front_axle_downforce"])
    with pytest.raises(ValueError, match="same force nodes"):
        aero.blend(yml, dict(cfd, nodes=cfd["nodes"][1:]), 0.5)


def test_aero_slot_holds_every_balance_and_only_one_aero_controller(model):
    jbeam = json.loads(model.files[JBEAM])
    main = jbeam[VEHICLE]
    assert [jbeam_doc.AERO_SLOT, jbeam_doc.AERO_PARTS["yml"], "Aero Balance"] in main["slots"]
    assert "lhr_orion_aero" not in main and jbeam_doc.AERO_CONTROLLER not in main["controller"]
    for v in b.AERO_VARIANTS:
        part = jbeam[jbeam_doc.AERO_PARTS[v]]
        assert part["slotType"] == jbeam_doc.AERO_SLOT
        assert part["controller"] == [["fileName"], jbeam_doc.AERO_CONTROLLER]
        a = model.derived["aero_variants"][v]
        assert part["lhr_orion_aero"]["liftCoef"] == pytest.approx(a["lift_coef"], rel=1e-6)
    merged = jbeam_doc.car_part(jbeam, aero="cfd")
    assert merged["controller"].count(jbeam_doc.AERO_CONTROLLER) == 1
    assert merged["lhr_orion_aero"] == jbeam[jbeam_doc.AERO_PARTS["cfd"]]["lhr_orion_aero"]


def test_ackermann_matches_the_boblib_rack_kinematics(model):
    # BobSim with a sliding rack and fixed tie rods: Orion is anti-Ackermann at lock.
    s = model.derived["steering"]
    assert s["inner_angle"] == pytest.approx(0.5126, abs=0.001)
    assert s["outer_angle"] == pytest.approx(0.5874, abs=0.001)


def test_tread_and_hub_nodes_stay_inside_the_stability_budget(model):
    loads = b.tire_node_loads(jbeam_doc.wheel_options(model.derived))
    assert loads["tread"] <= b.TIRE_NODE_WEIGHT * b.OMEGA_MAX ** 2
    assert loads["hub"] <= b.HUB_NODE_WEIGHT * b.OMEGA_MAX ** 2


def test_load_sensitivity_is_normalised_at_the_measured_load_share(model):
    t = model.derived["tire"]["front"]
    f0 = tire.read_tir(tire_file(model.car, "front"))["FNOMIN"] * tire.LOAD_SENSITIVITY_SHARE
    coef = t["fullLoadCoef"] + (t["noLoadCoef"] - t["fullLoadCoef"]) * math.exp(-t["loadSensitivitySlope"] * f0)
    assert coef == pytest.approx(1.0, rel=1e-9)


def test_tread_rates_do_not_follow_the_node_weight(doc):
    wheels = [o for _, o in _rows(doc["pressureWheels"])]
    assert wheels[0]["wheelTreadBeamSpring"] == pytest.approx(121000 * 0.075 / 0.115)
    # Tread nodes of 0.075 kg went unstable under full-throttle wheelspin on smallgrid.
    assert wheels[0]["nodeWeight"] >= 0.1


def test_wheel_spin_inertia_is_physical(model):
    # A 16x7.5-10 tire on a 10 in rim is about 0.12 to 0.17 kg m^2. vehicle.yml gives 0.02.
    t = model.derived["tire"]["front"]
    inertia = 2 * b.NUM_RAYS * (b.TIRE_NODE_WEIGHT * t["radius"] ** 2 + b.HUB_NODE_WEIGHT * t["hubRadius"] ** 2)
    assert 0.12 < inertia < 0.18


def test_mesh_spec_option_chooses_the_flexbodies(tmp_path):
    spec = json.loads(b.MESH_SPEC.read_text(encoding="utf-8"))
    spec["meshes"] = [m for m in spec["meshes"] if m["mesh"] != "lhr_orion_driver"]
    path = tmp_path / "meshes.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    assert cli.main(["--out", str(tmp_path / "mod"), "--mesh-spec", str(path)]) == 0
    doc = json.loads((tmp_path / "mod" / JBEAM).read_text(encoding="utf-8"))[VEHICLE]
    meshes = {row["mesh"] for row, _ in _rows(doc["flexbodies"])}
    assert "lhr_orion_driver" not in meshes and "lhr_orion_body" in meshes


def test_chassis_option_puts_the_body_on_the_frame(tmp_path, frame_model):
    assert cli.main(["--out", str(tmp_path / "mod"), "--no-meshes", "--chassis", "frame"]) == 0
    doc = json.loads((tmp_path / "mod" / JBEAM).read_text(encoding="utf-8"))[VEHICLE]
    assert _groups(doc)[b.CHASSIS_GROUP] == set(frame_model.derived["frame_nodes"])


# Round 4: driver abuse. Each test pins one fix for what a driver saw in the game.


def _vcu():
    return json.loads(b.VCU_FILE.read_text(encoding="utf-8"))


def test_motor_curve_is_the_competition_vcu_map_with_the_power_limit(doc):
    vcu = _vcu()
    assert vcu["source"]["commit"] == "b513a5a"
    tmap, power = vcu["torque_map"], vcu["power_limit"]["watts"]
    assert power == 70000
    motor = doc["mainMotor"]
    curve = {int(r): t for r, t in motor["torque"][1:]}
    for rpm, torque in zip(tmap["rpm"], tmap["torque_nm"], strict=True):
        w = rpm * 2 * math.pi / 60
        assert curve[rpm] == pytest.approx(min(torque, power / w) if w else torque, rel=1e-3)
    assert max(t * r * 2 * math.pi / 60 for r, t in curve.items()) <= power * (1 + 1e-6)
    assert curve[6000] == pytest.approx(103.0)


def test_inverter_clamps_motor_speed_just_past_6000_rpm(doc):
    motor = doc["mainMotor"]
    curve = {int(r): t for r, t in motor["torque"][1:]}
    assert max(curve) == motor["maxRPM"] <= 6200
    assert curve[6100] <= 0.15 * curve[6000]
    assert curve[max(curve)] == 0


def test_regen_is_off_as_on_competition_orion(doc):
    assert _vcu()["regen"]["enabled"] is False
    assert doc["mainMotor"]["maxRegenTorque"] == 0 and doc["mainMotor"]["maxRegenPower"] == 0


def test_brake_torque_is_bobsims_limit_split_by_the_bias(model, doc):
    # BobLib's VCURecord.mechanicalBrakeTorqueLimit, as BobSim uses it when vehicle.yml gives none.
    torque = {row["name"]: opts["brakeTorque"] for row, opts in _rows(doc["pressureWheels"])}
    bias = model.car.brake_front_bias
    assert torque["FL"] == torque["FR"] == pytest.approx(1500.0 * bias / 2)
    assert torque["RL"] == torque["RR"] == pytest.approx(1500.0 * (1 - bias) / 2)
    assert sum(torque.values()) == pytest.approx(1500.0)


def test_brake_reaction_is_a_pure_couple_about_the_axle(model, doc):
    # The game reacts the brake torque as a force on the arm node and half the opposite force on each axle node.
    # With the arm node off the wheel's centre plane, the forces also made a yaw couple. On the tie-rod end that
    # was about 320 N m about the kingpin under full front braking.
    nodes = model.nodes
    for row, opts in _rows(doc["pressureWheels"]):
        a1, a2, arm = (nodes[row[k]].pos for k in ("node1:", "node2:", "nodeArm:"))
        axis = (a2 - a1) / np.linalg.norm(a2 - a1)
        mid = 0.5 * (a1 + a2)
        r = (arm - mid) - axis * float(axis @ (arm - mid))
        d = float(np.linalg.norm(r))
        force = np.cross(axis, r / d) * opts["brakeTorque"] / d
        couple = np.cross(arm - mid, force)
        assert float(couple @ axis) == pytest.approx(opts["brakeTorque"], rel=1e-6)
        off_axis = couple - axis * float(couple @ axis)
        assert float(np.linalg.norm(off_axis)) < 0.01 * opts["brakeTorque"], row["name"]


def test_lsd_matches_the_boblib_clutch_law(model, doc):
    # BobLib holds preload + fraction * |T_in| / 2. The game holds lsdPreload + lsdLockCoef * |T_in|.
    dl = {**model.car.data["powertrain"]["pDriveline"], **b.LSD_OVERRIDE}
    (diff,) = [r[4] for r in doc["powertrain"][1:] if r[0] == "differential"]
    assert diff["diffType"] == "lsd"
    assert diff["lsdPreload"] == dl["diff_T_preload"]
    assert diff["lsdLockCoef"] == pytest.approx(dl["diff_lockFractionAccel"] / 2)
    assert diff["lsdRevLockCoef"] == pytest.approx(dl["diff_lockFractionDecel"] / 2)


def test_lsd_is_orions_drexler_diff_in_ramp_option_1(doc):
    # Drexler's table (manual p. 14): the locking value S = (T_high - T_low) / T_in is 0.60 at the 40 deg drive ramp
    # and 0.42 at the 50 deg coast ramp. The game's coefficient is S / 2. The preload is the 16.5 N m of 2026-12-08.
    (diff,) = [r[4] for r in doc["powertrain"][1:] if r[0] == "differential"]
    assert diff["lsdPreload"] == pytest.approx(16.5)
    assert diff["lsdLockCoef"] == pytest.approx(0.60 / 2)
    assert diff["lsdRevLockCoef"] == pytest.approx(0.42 / 2)


def test_collision_triangles_add_no_drag_or_lift(doc):
    # The aero map gives all of it. The game gives a triangle drag and lift unless both are zero.
    rows = _rows(doc["triangles"])
    assert rows
    for _, opts in rows:
        assert opts["dragCoef"] == 0 and opts["liftCoef"] == 0 and opts["skinDragCoef"] == 0


def _steer_stops(model):
    return {x.a.split("_")[1]: x for x in model.beams if x.kind == "steerstop"}


def test_each_front_wheel_has_a_steer_stop_just_past_the_lock(model, doc):
    stops = _steer_stops(model)
    assert set(stops) == {c for c, (axle, _) in CORNERS.items() if axle == "front"}
    steer = model.derived["steering"]
    margin = math.radians(b.STEER_STOP_MARGIN_DEG)
    for c, stop in stops.items():
        side = CORNERS[c][1]
        left, right = (steer["inner_angle"], steer["outer_angle"]) if side > 0 else (steer["outer_angle"], steer["inner_angle"])
        d0 = b.steer_stop_length(model.nodes, c, 0.0)
        angles = np.linspace(-(right + 2 * margin), left + 2 * margin, 200)
        lengths = [b.steer_stop_length(model.nodes, c, a) for a in angles]
        steps = np.diff(lengths)
        assert np.all(steps > 0) or np.all(steps < 0), c
        free = (d0 - stop.options["short_range"], d0 + stop.options["long_range"])
        for a in (left, -right):
            assert free[0] < b.steer_stop_length(model.nodes, c, a) < free[1], c
        for a in (left + 2 * margin, -(right + 2 * margin)):
            assert not free[0] < b.steer_stop_length(model.nodes, c, a) < free[1], c
    beams = [o for r, o in _rows(doc["beams"]) if o.get("beamLimitSpring") == b.STEER_STOP_SPRING]
    assert len(beams) == 2 and all(o["beamType"] == "|BOUNDED" and o["beamSpring"] == 0 for o in beams)


def test_steer_stop_stays_slack_while_the_tire_pushes_the_outer_wheel_past_the_lock(model):
    # Past its peak the tire pushes the outer front wheel past the lock. With the stop 0.5 deg past the lock, the
    # wheel bounced on it at 28 Hz in every full-lock window of the 12/08 replay. At 1.5 deg it still bounced in 2 of
    # the 5 windows, and at 2.0 deg in 1 of 5 on two of three machines, so the stop must stay slack to at least
    # 2.5 deg past each lock.
    steer = model.derived["steering"]
    push = math.radians(2.5)
    for c, stop in _steer_stops(model).items():
        side = CORNERS[c][1]
        left, right = (steer["inner_angle"], steer["outer_angle"]) if side > 0 else (steer["outer_angle"], steer["inner_angle"])
        d0 = b.steer_stop_length(model.nodes, c, 0.0)
        free = (d0 - stop.options["short_range"], d0 + stop.options["long_range"])
        for a in (left + push, -(right + push)):
            assert free[0] < b.steer_stop_length(model.nodes, c, a) < free[1], c


def test_an_engaged_steer_stop_keeps_the_model_stable(model):
    # The model ran at 3540 rad/s and exploded at 3849 rad/s.
    from beamng.generator import statics
    names = sorted(model.nodes)
    kinds = tuple(sorted({x.kind for x in model.beams} - {"damper", "bumpstop"}))
    k, index = statics._assemble(model.nodes, model.beams, names, kinds)
    for n in names:
        i = 3 * index[n]
        k[i:i + 3, i:i + 3] += np.eye(3) * b._external_load(n)
    m = np.repeat([model.nodes[n].mass for n in names], 3)
    omega = math.sqrt(np.linalg.eigvalsh(k / np.sqrt(np.outer(m, m)))[-1])
    assert omega < 3600


def _tie_rod_line_up(nodes, corner, rack, sign):
    """The upright angle where the tie rod lines up with the steering arm, so its length stops changing.

    Past it the tie rod no longer holds the wheel, and the wheel can turn round.
    """
    lo, uo = nodes[f"lo_{corner}"].pos, nodes[f"uo_{corner}"].pos
    angles = sign * np.radians(np.arange(0.0, 180.0, 0.1))
    lengths = [np.linalg.norm(b._rotate(nodes[f"to_{corner}"].pos, lo, uo, a) - nodes[rack].pos) for a in angles]
    turns = np.nonzero(np.diff(np.sign(np.diff(lengths))))[0]
    return abs(float(angles[turns[0] + 1])) if len(turns) else math.pi


def test_steer_stop_holds_the_peak_kingpin_moment_near_the_stop_and_far_from_the_tie_rod_line_up(model):
    # The peak moment about the kingpin: the tire's peak force at the contact patch on the larger of the scrub
    # and the mechanical trail, plus a 25 mm pneumatic trail. The tie rod alone let the outer wheel run past the
    # lock to the point where the steering arm lines up with the tie rod. The stop must hold that moment within
    # 1 deg of the angle where it engages, and well short of the line-up.
    # Gray approved a 3.0 deg margin on 2026-12-12, so that the outer wheel stops bouncing on the stop at full lock.
    # A wider margin lets the model turn further past the real lock, so it needs a new decision.
    assert b.STEER_STOP_MARGIN_DEG <= 3.0
    car, nodes = model.car, model.nodes
    corner = b._suspension(car)["front"]["corner"]
    steer = model.derived["steering"]
    mu = max(t["mu_nominal"] for t in model.derived["tire"].values())
    fz = 1.5 * model.derived["frame"]["total_mass"] * GRAVITY / 4
    wc = corner_point(car, "fl", "wc")
    patch = np.asarray(wc) - np.array([0.0, 0.0, car.axles["front"].wheel_radius])
    up, down = nodes["uo_fl"].pos, nodes["lo_fl"].pos
    k = (up - down) / np.linalg.norm(up - down)
    arms = [abs(float(np.cross(patch - down, f) @ k)) for f in (np.array([1.0, 0, 0]), np.array([0, 1.0, 0]))]
    moment = mu * fz * (max(arms) + 0.025)
    hydro = next(x for x in model.beams if x.kind == "hydro" and x.b == "to_fl")
    stop = _steer_stops(model)["fl"]
    for lock, sign in ((steer["outer_angle"], -1), (steer["inner_angle"], 1)):
        a = sign * (lock + math.radians(b.STEER_STOP_MARGIN_DEG))
        h = 1e-4
        lever_stop = abs(b.steer_stop_length(nodes, "fl", a + h) - b.steer_stop_length(nodes, "fl", a - h)) / (2 * h)
        e = steer["tie_rod_extent"]
        gain = abs(corner.steer_angle(sign * e + 1e-4) - corner.steer_angle(sign * e - 1e-4)) / 2e-4
        stiffness = stop.spring * lever_stop ** 2 + hydro.spring / gain ** 2
        overshoot = math.degrees(moment / stiffness)
        assert overshoot < 1.0
        # The abuse runs fail a front wheel that turns further past its lock than this.
        past_lock = b.STEER_STOP_MARGIN_DEG + overshoot
        assert past_lock <= b.STEER_STOP_MARGIN_DEG + 1.0 == abuse.front_margin_deg()
        reach = math.degrees(lock) + past_lock
        assert reach < math.degrees(_tie_rod_line_up(nodes, "fl", hydro.a, sign)) - 30.0


def test_uprights_are_rigid_bodies_that_cannot_fold(model):
    # Six nodes with a beam between each pair. At least four quadruples span half the largest volume, so no
    # node lies near the plane of three others.
    import itertools
    names = ("uo", "lo", "to", "ub", "ax1", "ax2")
    pairs = {frozenset((x.a, x.b)) for x in model.beams if x.kind == "upright"}
    for c in CORNERS:
        nodes = [f"{n}_{c}" for n in names]
        assert all(frozenset(p) in pairs for p in itertools.combinations(nodes, 2)), c
        vols = []
        for q in itertools.combinations(nodes, 4):
            p = [model.nodes[n].pos for n in q]
            vols.append(abs(float(np.dot(p[1] - p[0], np.cross(p[2] - p[0], p[3] - p[0])))))
        assert sum(v >= 0.5 * max(vols) for v in vols) >= 4, c


def _rotate(p, a, axis, theta):
    k = axis / np.linalg.norm(axis)
    v = p - a
    return a + v * math.cos(theta) + np.cross(k, v) * math.sin(theta) + k * float(k @ v) * (1 - math.cos(theta))


def test_wishbone_pivot_links_keep_the_suspension_kinematics(model):
    # The pivot points lie on the line through the inner pickups, so a ball joint that swings about that line
    # keeps its distance to them.
    nodes = model.nodes
    links = {frozenset((x.a, x.b)) for x in model.beams if x.kind == "link"}
    for c in CORNERS:
        for arm, (fi, ai), joint in b.WISHBONES:
            front, back, ball = nodes[f"{fi}_{c}"].pos, nodes[f"{ai}_{c}"].pos, nodes[f"{joint}_{c}"].pos
            axis = front - back
            for tag in ("fv", "av"):
                pivot = nodes[f"{arm}{tag}_{c}"].pos
                off = np.cross(pivot - back, axis / np.linalg.norm(axis))
                assert float(np.linalg.norm(off)) < 1e-9, (c, arm, tag)
                assert frozenset((f"{arm}{tag}_{c}", f"{joint}_{c}")) in links
                for theta in (-0.15, 0.15):
                    moved = _rotate(ball, back, axis, theta)
                    assert np.linalg.norm(moved - pivot) == pytest.approx(np.linalg.norm(ball - pivot), abs=1e-12)
            for k in (fi, ai):
                assert frozenset((f"{k}_{c}", f"{joint}_{c}")) in links


def test_ball_joints_are_stiff_fore_and_aft(model):
    # With links to the pickups alone the ball joints moved 6.5 to 9.3 mm per kN fore and aft, and the front
    # uprights pitched 30 to 40 deg under full braking in the game.
    from beamng.generator import statics
    chassis = {n for n, node in model.nodes.items() if node.role == "chassis"}
    for c in CORNERS:
        for joint in ("uo", "lo"):
            name = f"{joint}_{c}"
            u = statics.solve(model.nodes, model.beams, {name: np.array([1000.0, 0.0, 0.0])}, chassis)
            assert abs(u[name][0]) * 1000 < 1.6, name


def test_vcu_pedal_data_is_the_competition_firmware():
    pedal = _vcu()["pedal"]
    # lhre-2026 b513a5a: APPS.c filters the pedal with pedal_ema_alpha, TorqueMap.c raises it to
    # pedal_curve_exponent, and app_freertos.c sleeps CONTROL_LOOP_PERIOD_MS between steps.
    assert pedal["ema_alpha"] == 0.35 and pedal["curve_exponent"] == 1.5 and pedal["loop_period_s"] == 0.003
    assert pedal["travel_deadzone"] == [0.09, 0.74]
    assert pedal["pedal_map"] == pytest.approx(np.linspace(0, 1, 11).tolist())
    assert pedal["traction_control"] is False


@pytest.mark.parametrize("travel, fraction", [(0.0, 0.0), (0.09, 0.0), (0.415, 0.5 ** 1.5), (0.74, 1.0), (1.0, 1.0)])
def test_vcu_pedal_fraction_has_the_deadzone_and_the_curve(travel, fraction):
    assert jbeam_doc.vcu_torque_fraction(travel) == pytest.approx(fraction, abs=1e-9)


def test_motor_takes_its_torque_fraction_from_the_vcu_controller(doc):
    motor = next(r for r in doc["powertrain"][1:] if r[1] == "mainMotor")
    assert motor[0] == "electricMotor"
    assert doc["mainMotor"]["electricsThrottleName"] == "lhr_vcu_throttle"
    assert ["lhr_orion/vcu_pedal", {"name": "lhr_orion_vcu"}] in doc["controller"]
    section = doc["lhr_orion_vcu"]
    pedal = _vcu()["pedal"]
    assert section["emaAlpha"] == pedal["ema_alpha"] and section["curveExponent"] == pedal["curve_exponent"]
    assert section["loopPeriod"] == pedal["loop_period_s"] and section["travelDeadzone"] == pedal["travel_deadzone"]
    assert "lua/vehicle/controller/lhr_orion/vcu_pedal.lua" in b.build(with_meshes=False).files


def test_vcu_controller_writes_the_torque_fraction_the_motor_reads():
    lua = (b.BEAMNG / "lua" / "vehicle" / "controller" / "lhr_orion" / "vcu_pedal.lua").read_text(encoding="utf-8")
    assert "motor.torqueCoef = f" in lua
    assert "electrics.values.lhr_vcu_throttle" in lua
    # The filter runs once per VCU loop, not once per physics step.
    assert "while elapsed >= period do" in lua


def test_kingpin_dampers_stay_inside_the_explicit_step(model):
    bars = model.derived["kingpin_dampers"]
    assert {d["corner"] for d in bars} == set(CORNERS)
    for d in bars:
        ratio = b.KINGPIN_DAMP_STEP_RATIO[d["axle"]]
        assert b.kingpin_damper_step_ratio(model.nodes, d) == pytest.approx(ratio, rel=1e-6)
        assert d["ids"][:3] == (f"tri_{d['corner']}", f"lo_{d['corner']}", f"uo_{d['corner']}")


def test_kingpin_dampers_damp_the_unloaded_front_steer_mode(model):
    from beamng.generator import statics
    # A wheel in the air has no tire to damp its steer mode. Its yaw inertia about the kingpin is mostly the wheel.
    t = model.derived["tire"]["front"]
    inertia = b._wheel_mass() * (t["radius"] ** 2 / 2 + b.kingpin_arm(model.nodes, "fl", "ax1_fl") ** 2)
    k = 1 / statics.steer_compliance(model, "fl")
    damp = sum(d["damp"] for d in model.derived["kingpin_dampers"] if d["corner"] == "fl")
    assert damp / (2 * math.sqrt(k * inertia)) > 0.4


def test_kingpin_bars_damp_and_only_the_rear_toe_bars_have_a_spring(doc):
    rows = [(r, o) for r, o in _rows(doc["torsionbars"]) if o.get("name", "").startswith("kingpin_")]
    assert len(rows) == 4 * len(b.KINGPIN_ARMS)
    springs = {o["name"]: o["spring"] for _, o in rows if o["spring"] != 0}
    assert springs == {f"kingpin_{b.REAR_TOE_BAR_ARM}_{c}": b.REAR_TOE_BAR_RATE for c in ("rl", "rr")}
    assert all(o["damp"] > 0 for _, o in rows)


def _rear_toe(model, loads, bars):
    # The toe of the rear left axle line in deg, with the chassis held. Negative is toe-in.
    from beamng.generator import statics, toe_alloc
    g = toe_alloc._toe_functional(model.nodes, "rl")
    u = statics.solve(model.nodes, model.beams, loads, set(model.derived["chassis_nodes"]), bars=bars)
    return math.degrees(sum(float(np.dot(g[n], u[n])) for n in g))


def test_rear_toe_bar_puts_the_toe_under_drive_inside_the_team_estimate(model):
    # The team estimates 0.1 to 0.15 deg of rear toe per kN (see the README, "Rear toe compliance"). Inside the node
    # budget the beams alone gave 0.35 deg/kN under drive and 0.42 deg/kN under side force at the contact patch.
    from beamng.generator import statics, toe_alloc
    bars = statics.torsion_bars(model)
    assert len(bars) == 2
    drive, side = toe_alloc.drive_loads(model.nodes, "rl"), toe_alloc.side_loads(model.nodes, "rl")
    assert -0.15 <= _rear_toe(model, drive, bars) <= -0.10
    assert abs(_rear_toe(model, side, bars)) < 0.2
    assert abs(_rear_toe(model, drive, ())) > 0.3


def test_shell_boxes_cover_the_bodywork(model):
    boxes = b.shell_boxes()
    assert set(boxes) == {"nose", "front_wing_left", "front_wing_right", "sidepod_left", "sidepod_right", "undertray",
                          "rear_wing"}
    names = [n for n in model.nodes if n.startswith(b.SHELL_PREFIX)]
    assert len(names) == 8 * len(boxes)
    for n in names:
        node = model.nodes[n]
        box = boxes[n[len(b.SHELL_PREFIX):].rpartition("_")[0]]
        # Only the leading corners of the nose and the wings touch walls and the ground in a crash.
        assert node.mass == crash.shell_node_weight(n[len(b.SHELL_PREFIX):].rpartition("_")[0], b.SHELL_NODE_WEIGHT)
        assert node.collision is crash.shell_collides(n[len(b.SHELL_PREFIX):].rpartition("_")[0], node.pos,
                                                      np.array(box["min"], float), np.array(box["max"], float))
    # The nose reaches past the front of the frame, and the rear wing past its back.
    frame_x = [model.nodes[n].pos[0] for n in model.derived["frame_nodes"]]
    assert boxes["nose"]["max"][0] > max(frame_x) + 0.2
    assert boxes["rear_wing"]["min"][0] < min(frame_x) - 0.1


def test_shell_triangles_face_out_and_add_no_aero(model, doc):
    tris = model.derived["shell_triangles"]
    assert len(tris) == 12 * len(b.shell_boxes())
    # Every box has its faces, the front wing halves too, so a cone or a car pushes on the wing.
    faced = {t[0][len(b.SHELL_PREFIX):].rpartition("_")[0] for t in tris}
    assert faced == set(b.shell_boxes()) and {"front_wing_left", "front_wing_right", "nose"} <= faced
    rows = _rows(doc["triangles"])
    written = {tuple(r[k] for k in ("id1:", "id2:", "id3:")) for r, _ in rows}
    assert {tuple(t) for t in tris} <= written
    for _, opts in rows:
        assert opts["dragCoef"] == 0 and opts["liftCoef"] == 0 and opts["skinDragCoef"] == 0
    for name in b.shell_boxes():
        corners = b.shell_nodes(model.nodes, name)
        centre = np.mean([model.nodes[n].pos for n in corners], axis=0)
        for t in tris:
            if t[0] in corners:
                p = [model.nodes[n].pos for n in t]
                assert np.cross(p[1] - p[0], p[2] - p[0]) @ (p[0] - centre) > 0


def test_shell_hangs_on_the_carriers_and_rings_below_the_cap(model):
    carriers = set(model.derived["carrier_nodes"])
    shell = [x for x in model.beams if x.kind == "shell"]
    mounts = [x for x in shell if (x.a in carriers) != (x.b in carriers)]
    assert len(mounts) == b.SHELL_MOUNTS * 8 * len(b.shell_boxes())
    for n in (n for n in model.nodes if n.startswith(b.SHELL_PREFIX)):
        load = sum(x.spring for x in shell if n in (x.a, x.b))
        assert math.sqrt(load / model.nodes[n].mass) == pytest.approx(b.SHELL_OMEGA, rel=1e-6)
    omega, _ = b.structure_frequency(model.nodes, model.beams)
    assert omega <= b.OMEGA_STRUCT


def test_shell_damping_stays_inside_the_explicit_step(model):
    # With 30% of critical damping on each beam, a 5 g corner node took 1.8 m / dt of damping, which the explicit
    # step cannot hold. Keep it below the 0.4 m / dt that the kingpin dampers use.
    shell = [x for x in model.beams if x.kind == "shell"]
    for n in (n for n in model.nodes if n.startswith(b.SHELL_PREFIX)):
        damp = sum(x.damp for x in shell if n in (x.a, x.b))
        assert damp * b.PHYSICS_DT / model.nodes[n].mass < 0.4


def test_frame_variant_has_no_shell(frame_model):
    assert not any(n.startswith(b.SHELL_PREFIX) for n in frame_model.nodes)
    assert frame_model.derived["shell_triangles"] == []


def test_grip_scale_is_the_bobsim_comparison_grip(model, doc):
    # BobSim reads LMUY from the .tir and no comparison config scales it, so the game's default is the file as it is too.
    assert b.GRIP_SCALE == 1.0
    tir = tire.read_tir(tire_file(model.car, "front"))
    assert tir["LMUY"] == 1.0
    t = model.derived["tire"]["front"]
    assert t["frictionCoef"] * tire.PEAK_GROUND_FRICTION == pytest.approx(tire.mu_lateral(tir, tir["FNOMIN"]))


def test_tire_friction_follows_the_tir_lmuy(model):
    tir = tire.read_tir(tire_file(model.car, "front"))
    base = tire.tire_settings(tir, 0.2, 100000.0)
    scaled = tire.tire_settings(dict(tir, LMUY=0.5), 0.2, 100000.0)
    assert scaled["frictionCoef"] == pytest.approx(0.5 * base["frictionCoef"])


@pytest.mark.parametrize(("peak", "lmuy"), [(1.05, 1), (2.0, 1), (2.4, 0.5)])
def test_the_configs_give_each_tire_the_friction_of_the_surface(model, tmp_path, peak, lmuy):
    # A scale that was set for one tire gives another tire the wrong grip, so the scale must follow the loaded file.
    text = tire_file(model.car, "front").read_text(encoding="utf-8")
    changed = re.sub(r"(?m)^(PDY1\s*=).*$", rf"\1 {-peak}", text)
    changed = re.sub(r"(?m)^(LMUY\s*=).*$", rf"\1 {lmuy}", changed)
    (tmp_path / "other.tir").write_text(changed, encoding="utf-8")
    car = yaml.safe_load(VEHICLE_YML.read_text(encoding="utf-8"))
    car["paths"]["tire_templates"] = str(tmp_path)
    for axle in ("front", "rear"):
        car[axle]["tire"]["template"] = "other"
    (tmp_path / "vehicle.yml").write_text(yaml.safe_dump(car), encoding="utf-8")
    other = b.build(tmp_path / "vehicle.yml", with_meshes=False)
    for config, friction in ((jbeam_doc.REALISTIC_CONFIG, b.ROAD_FRICTION),
                             (jbeam_doc.DRIVE_DAY_1208_CONFIG, b.DRIVE_DAY_1208_FRICTION)):
        grip = json.loads(other.files[f"vehicles/{VEHICLE}/{config}.pc"])["vars"][jbeam_doc.GRIP_VARIABLE]
        peak_friction = other.derived["tire"]["front"]["frictionCoef"] * tire.PEAK_GROUND_FRICTION
        assert grip * peak_friction == pytest.approx(friction, rel=1e-3)
    assert peak_friction == pytest.approx(peak * lmuy)


@pytest.mark.parametrize("friction", [0.3, 1.8])
def test_a_grip_scale_outside_the_tuning_menu_stops_the_build(model, friction):
    # The game can clamp the config to the menu, so the car would drive on another friction with no message.
    tir = dict(tire.read_tir(tire_file(model.car, "front")), PDY1=-1.0)
    with pytest.raises(ValueError, match="outside the 0.4 to 1.6"):
        tire.grip_scale(tir, friction)


def test_grip_is_a_tuning_variable(model, doc):
    header, row = doc["variables"][0], doc["variables"][1]
    var = dict(zip(header, row, strict=False))
    assert var["name"] == jbeam_doc.GRIP_VARIABLE and var["type"] == "range" and var["default"] == 1.0
    assert all(var["min"] <= grip <= var["max"] for grip in model.derived["config_grip"].values())
    friction = {k: v for r in doc["pressureWheels"][1:] if isinstance(r, dict) for k, v in r.items()}
    t = model.derived["tire"]["front"]
    for key in jbeam_doc.GRIP_KEYS:
        assert friction[key] == f"$={float(jbeam_doc.clean(t[key]))!r}*{jbeam_doc.GRIP_VARIABLE}"
    assert json.loads(model.files[f"vehicles/{VEHICLE}/base.pc"])["vars"] == {}


def test_rear_tires_slide_at_1_4_times_their_peak_friction_and_the_front_tires_do_not(model, doc):
    # The ground's sliding friction (0.70 against 0.98 static) made a sliding rear tire lose up to 12% of its force,
    # and the rear spun where the car held a slide. The rear wheel rows cancel that drop. The front rows keep it.
    t = model.derived["tire"]["rear"]
    assert t["slidingFrictionCoef"] == t["frictionCoef"]
    want = f"$={float(jbeam_doc.clean(t['slidingFrictionCoef'] * 1.4))!r}*{jbeam_doc.GRIP_VARIABLE}"
    assert b.REAR_SLIDING_FRICTION_SCALE == 1.4
    rows = {r[0]: r[-1] for r in doc["pressureWheels"][1:] if isinstance(r, list)}
    assert set(rows) == {"FL", "FR", "RL", "RR"}
    for name, opts in rows.items():
        if name.startswith("R"):
            assert opts["slidingFrictionCoef"] == want
        else:
            assert "slidingFrictionCoef" not in opts


def test_front_anti_roll_bar_scales_its_spring_from_the_tuning_menu_and_keeps_its_damping(model, doc):
    var = {row[0]: dict(zip(doc["variables"][0], row, strict=False)) for row in doc["variables"][1:]}
    arb = var[jbeam_doc.FRONT_ARB_VARIABLE]
    assert arb["type"] == "range" and arb["default"] == b.FRONT_ARB_SCALE == 1.0 and (arb["min"], arb["max"]) == (1.0, 3.0)
    bars = {o["name"]: o for _, o in _rows(doc["torsionbars"]) if o.get("name", "").startswith("arb_")}
    front, rear = (model.derived["suspension"][a]["arb_spring"] for a in ("front", "rear"))
    assert bars["arb_front"]["spring"] == f"$={float(jbeam_doc.clean(front))!r}*{jbeam_doc.FRONT_ARB_VARIABLE}"
    # At 2x with 2x damping the game reset the car. The damping stays at the 1x value.
    assert bars["arb_front"]["damp"] == pytest.approx(0.02 * front, rel=1e-6)
    assert bars["arb_rear"]["spring"] == pytest.approx(rear, rel=1e-6)


def test_realistic_config_has_the_cfd_aero_the_road_grip_and_the_cfd_damper_trim(model, doc):
    base = f"vehicles/{VEHICLE}"
    pc = json.loads(model.files[f"{base}/{jbeam_doc.REALISTIC_CONFIG}.pc"])
    assert pc["parts"] == {jbeam_doc.AERO_SLOT: jbeam_doc.AERO_PARTS["cfd"]}
    assert pc["vars"] == pytest.approx({jbeam_doc.GRIP_VARIABLE: model.derived["config_grip"]["road"],
                                        jbeam_doc.DAMPER_VARIABLE: b.CFD_DAMPER_SCALE_AIR / b.DAMPER_SCALE_AIR}, abs=1e-4)
    assert (b.CFD_DAMPER_SCALE_AIR, b.DAMPER_SCALE_AIR) == (1.35, 1.13)
    info = json.loads(model.files[f"{base}/info_{jbeam_doc.REALISTIC_CONFIG}.json"])
    assert info["Configuration"] == "Realistic (team CFD aero, road grip)" and "not validated" in info["Description"]
    var = {row[0]: dict(zip(doc["variables"][0], row, strict=False)) for row in doc["variables"][1:]}
    damp = var[jbeam_doc.DAMPER_VARIABLE]
    assert damp["type"] == "range" and damp["default"] == 1.0
    assert damp["min"] <= 1.0 < pc["vars"][jbeam_doc.DAMPER_VARIABLE] <= damp["max"]
    # The default car keeps the vehicle.yml balance and the default damper trim.
    assert json.loads(model.files[f"{base}/base.pc"]) == {"format": 2, "model": VEHICLE, "parts": {}, "vars": {}}


def test_drive_day_1208_config_has_the_25_percent_part_grip_and_its_damper_trim(model, doc):
    base = f"vehicles/{VEHICLE}"
    pc = json.loads(model.files[f"{base}/{jbeam_doc.DRIVE_DAY_1208_CONFIG}.pc"])
    assert pc["parts"] == {jbeam_doc.AERO_SLOT: jbeam_doc.AERO_PARTS["cfd25"],
                           jbeam_doc.GOPRO_SLOT: jbeam_doc.GOPRO_PART}
    assert pc["vars"] == pytest.approx({jbeam_doc.GRIP_VARIABLE: model.derived["config_grip"]["drive_day_1208"],
                                        jbeam_doc.DAMPER_VARIABLE: b.CFD25_DAMPER_SCALE_AIR / b.DAMPER_SCALE_AIR},
                                       abs=1e-4)
    assert b.DRIVE_DAY_1208_FRICTION == 1.08
    var = {row[0]: dict(zip(doc["variables"][0], row, strict=False)) for row in doc["variables"][1:]}
    for name, value in pc["vars"].items():
        assert var[name]["min"] <= value <= var[name]["max"]
    info = json.loads(model.files[f"{base}/info_{jbeam_doc.DRIVE_DAY_1208_CONFIG}.json"])
    assert info["Configuration"] == "Drive day 12/08" and "not for the real aero balance" in info["Description"]
    # The other configs keep their aero: the default is vehicle.yml, Realistic is the team CFD balance.
    real = json.loads(model.files[f"{base}/{jbeam_doc.REALISTIC_CONFIG}.pc"])
    assert real["parts"] == {jbeam_doc.AERO_SLOT: jbeam_doc.AERO_PARTS["cfd"]}
    assert b.ROAD_FRICTION == 1.50 and b.DEFAULT_AERO == "yml"


def test_one_pedal_driving_is_off_so_the_pedal_reaches_the_vcu_controller(doc):
    # The game's default one-pedal mode took 15% off the throttle above 2.5 m/s, even with no regen torque. The
    # 12/08 replay showed 64% of the measured motor torque. Competition Orion had regen off.
    vcu = json.loads(b.VCU_FILE.read_text(encoding="utf-8"))
    assert vcu["regen"]["enabled"] is False
    assert doc["vehicleController"]["defaultRegenStrength"] == 0
    assert doc["mainMotor"]["maxRegenTorque"] == 0


def test_main_part_has_the_cockpit_paint_and_side_wing_slots(doc):
    slots = {row[0]: row[1] for row in doc["slots"][1:]}
    assert slots["lhr_orion_cockpit"] == "lhr_orion_cockpit"
    # A build with no skin keeps the plain carbon: a default that names a missing part is an error in the game.
    assert slots[jbeam_doc.PAINT_SLOT] == ""
    # The side wings did not run at competition, so the default car has none. The part stays for a config.
    assert slots[jbeam_doc.SIDE_WINGS_SLOT] == ""


def test_competition_skin_is_the_default_paint_when_it_is_built():
    from beamng.mesh import livery
    spec = json.loads(livery.SPEC.read_text(encoding="utf-8"))
    assert jbeam_doc.COMP_SKIN in spec["skins"]
    assert jbeam_doc.COMP_SKIN_PART == livery.skin_part(spec, jbeam_doc.COMP_SKIN)
    model = b.build(with_meshes=False, skin=True)
    slots = {row[0]: row[1] for row in json.loads(model.files[JBEAM])[VEHICLE]["slots"][1:]}
    assert slots[jbeam_doc.PAINT_SLOT] == jbeam_doc.COMP_SKIN_PART
    assert slots[jbeam_doc.SIDE_WINGS_SLOT] == ""
    # The base config sets no parts, so it is the competition car that the slot defaults give.
    base = f"vehicles/{b.VEHICLE}"
    assert json.loads(model.files[f"{base}/base.pc"])["parts"] == {}
    assert json.loads(model.files[f"{base}/info_base.json"])["Configuration"] == "FSAE Electric 2026"
    assert json.loads(model.files[f"{base}/info.json"])["default_pc"] == "base"


def _put_skin(mod, names):
    from beamng.mesh import livery
    folder = mod / "vehicles" / b.VEHICLE
    folder.mkdir(parents=True, exist_ok=True)
    spec = json.loads(livery.SPEC.read_text(encoding="utf-8"))
    part = livery.skin_part(spec, jbeam_doc.COMP_SKIN)
    files = {"jbeam": f"{part}.jbeam", "materials": f"{part}.materials.json"}
    files.update(zip(("color", "opacity"), livery.texture_names(spec, jbeam_doc.COMP_SKIN), strict=True))
    for key in names:
        (folder / files[key]).write_bytes(b"x")


@pytest.mark.parametrize("names, built", [
    ((), False),
    (("jbeam", "materials"), False),
    (("jbeam", "materials", "color"), False),
    (("jbeam", "materials", "color", "opacity"), True),
])
def test_skin_counts_as_built_only_with_its_part_and_both_textures(tmp_path, names, built):
    _put_skin(tmp_path, names)
    assert jbeam_doc.skin_in_mod(tmp_path) is built


@pytest.mark.parametrize("built", [False, True])
def test_cli_makes_the_skin_the_default_paint_only_when_the_mod_has_it(tmp_path, built):
    mod = tmp_path / "mod"
    if built:
        _put_skin(mod, ("jbeam", "materials", "color", "opacity"))
    assert cli.main(["--out", str(mod), "--no-meshes"]) == 0
    doc = json.loads((mod / "vehicles" / b.VEHICLE / f"{b.VEHICLE}.jbeam").read_text(encoding="utf-8"))
    slots = {row[0]: row[1] for row in doc[b.VEHICLE]["slots"][1:]}
    assert slots[jbeam_doc.PAINT_SLOT] == (jbeam_doc.COMP_SKIN_PART if built else "")
    assert slots[jbeam_doc.SIDE_WINGS_SLOT] == ""
    # The side wings part stays, so a config can put the wings on.
    assert jbeam_doc.SIDE_WINGS_SLOT in doc


def _spec_with_side_wings(tmp_path, present):
    spec = json.loads(b.MESH_SPEC.read_text(encoding="utf-8"))
    parts = tmp_path / "parts"
    parts.mkdir()
    for m in spec["meshes"]:
        if present or m["mesh"] != jbeam_doc.SIDE_WINGS_MESH:
            (parts / m["source"]).write_bytes(b"")
    spec["source_dir"] = str(parts)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return path


@pytest.mark.parametrize("present", [True, False])
def test_side_wings_are_a_part_of_their_own(tmp_path, present):
    model = b.build(mesh_spec=_spec_with_side_wings(tmp_path, present))
    jbeam = json.loads(model.files[JBEAM])
    wings = jbeam[jbeam_doc.SIDE_WINGS_SLOT]
    assert wings["slotType"] == jbeam_doc.SIDE_WINGS_SLOT
    main = [row[0] for row in jbeam[VEHICLE]["flexbodies"][1:]]
    assert jbeam_doc.SIDE_WINGS_MESH not in main and "lhr_orion_body" in main
    if present:
        assert [row[0] for row in wings["flexbodies"][1:]] == [jbeam_doc.SIDE_WINGS_MESH]
    else:
        # The current Blender build has no side wing mesh. The wings stay in the body mesh and the part is empty.
        assert "flexbodies" not in wings


@pytest.mark.parametrize("present,in_dae,warned", [(True, True, False), (False, True, True), (False, False, False)])
def test_generator_warns_when_a_dae_mesh_gets_no_flexbody(tmp_path, capsys, present, in_dae, warned):
    # The default spec over the mod of a Blender build: the DAE has the side wings, but the spec finds no GLB for them.
    folder = tmp_path / "mod" / "vehicles" / VEHICLE
    folder.mkdir(parents=True)
    name = jbeam_doc.SIDE_WINGS_MESH if in_dae else "lhr_orion_body"
    (folder / f"{VEHICLE}.dae").write_text(f'<node id="{name}" name="{name}" type="NODE">', encoding="utf-8")
    spec = _spec_with_side_wings(tmp_path, present)
    assert jbeam_doc.meshes_without_flexbody(tmp_path / "mod", spec) == ([jbeam_doc.SIDE_WINGS_MESH] if warned else [])
    cli.main(["--out", str(tmp_path / "mod"), "--mesh-spec", str(spec)])
    assert ("--mesh-spec <build folder>/meshes.json" in capsys.readouterr().out) == warned


def test_mass_moved_into_the_uprights_keeps_the_total_mass_and_cg(monkeypatch):
    from beamng.generator import statics
    base = b.build(with_meshes=False)
    monkeypatch.setattr(b, "UPRIGHT_EXTRA_KG", {"front": 1.0, "rear": 1.0})
    heavy = b.build(with_meshes=False)
    mass, cg = _mass_and_cg(heavy)
    want_mass, want_cg = _vehicle_mass_and_cg(heavy.car)
    assert mass == pytest.approx(want_mass, abs=1e-6)
    assert np.allclose(cg, want_cg, atol=1e-6)
    for c in CORNERS:
        moved = sum(heavy.nodes[f"{k}_{c}"].mass - base.nodes[f"{k}_{c}"].mass for k in ("uo", "lo", "to", "ub"))
        assert moved == pytest.approx(1.0)
    # The heavier nodes get more of the stability budget, so the steering path is stiffer.
    assert statics.steer_compliance(heavy, "fl") < 0.9 * statics.steer_compliance(base, "fl")


def _whole_car_second_moment(model):
    wheel = model.derived["wheel_mass"]
    points = [(n.mass, n.pos) for n in model.nodes.values()] + [(wheel, w) for w in _wheel_points(model.car)]
    mass = sum(m for m, _ in points)
    cg = sum(m * p for m, p in points) / mass
    return sum(m * np.outer(p - cg, p - cg) for m, p in points)


def test_mass_moved_into_the_uprights_keeps_the_whole_car_inertia(monkeypatch):
    # The box gives up the moved mass with its second moment, so yaw, roll and pitch inertia do not change.
    base = _whole_car_second_moment(b.build(with_meshes=False))
    monkeypatch.setattr(b, "UPRIGHT_EXTRA_KG", {"front": 1.0, "rear": 1.0})
    heavy = _whole_car_second_moment(b.build(with_meshes=False))
    assert np.allclose(heavy, base, atol=1e-6 * np.abs(base).max())


def test_drive_logger_is_a_controller_with_its_own_key_files(doc, model):
    assert [jbeam_doc.LOGGER_CONTROLLER, {"name": jbeam_doc.LOGGER_NAME}] in doc["controller"]
    section = doc[jbeam_doc.LOGGER_NAME]
    assert section["logHz"] >= 200 and section["preSeconds"] > 0 and section["maxSeconds"] > section["preSeconds"]
    base = f"vehicles/{VEHICLE}"
    actions = json.loads(model.files[f"{base}/input_actions_lhr_logger.json"])
    keyboard = json.loads(model.files[f"{base}/inputmaps/keyboard_lhr_logger.json"])
    assert actions["lhr_logger_toggle"]["onDown"] == "controller.getControllerSafe('lhr_orion_logger').toggle()"
    assert keyboard["bindings"] == [{"control": "ctrl f5", "action": "lhr_logger_toggle"}]
    # The cockpit owns Ctrl+F6 to Ctrl+F10, and Ctrl+F11 toggles the world editor in safe mode.
    from beamng.generator import cockpit
    assert jbeam_doc.LOGGER_KEY not in {key for _, key, *_ in cockpit.KEYS} | {"ctrl f11"}
    # The game reads every input_actions*.json and inputmaps/keyboard*.json of a vehicle, so the cockpit's stay as they are.
    assert f"{base}/input_actions.json" in model.files and f"{base}/inputmaps/keyboard.json" in model.files
    assert "lua/vehicle/controller/lhr_orion/logger.lua" in model.files
    assert "lua/ge/extensions/lhr_orion/camlog.lua" in model.files


def test_drive_logger_lua_logs_what_round_6_asks_for():
    lua = (b.BEAMNG / "lua" / "vehicle" / "controller" / "lhr_orion" / "logger.lua").read_text(encoding="utf-8")
    for key in ("steering_raw", "steering_unassisted", "throttle_raw", "brake_raw", "yaw_rate_radps", "ay_mps2",
                "ax_mps2", "speed_mps", "steer_%s_deg", "load_%s_n", "slip_angle_%s_deg", "slip_ratio_%s",
                "tierod_%s_cmd", "tierod_%s_actual", "tierod_%s_force_n", "motor_torque_nm", "motor_rpm",
                "diff_torque_l_nm", "view_yaw_deg", "cam_dy_mm", "colIndex.view_yaw_absmax_deg",
                "colIndex.cam_dy_absmax_mm", "M.toggle = toggle", "M.update = update", "preSeconds"):
        assert key in lua, key
    camlog = (b.BEAMNG / "lua" / "ge" / "extensions" / "lhr_orion" / "camlog.lua").read_text(encoding="utf-8")
    for key in ("core_camera.getActiveCamName()", "getDirectionVector()", "cam_minus_veh_deg", "M.onUpdate = onUpdate"):
        assert key in camlog, key


def test_rear_drive_torque_reacts_on_the_chassis_through_a_lever_across_the_axle(model, doc):
    # The motor and differential sit on the chassis and drive the rear wheels through half shafts. With no torqueArm
    # almost none of the drive torque reaction reached the car.
    assert b.REAR_DRIVE_REACTION == "chassis"
    rows = {r[0]: r[-1] for r in doc["pressureWheels"][1:] if isinstance(r, list)}
    carriers = set(model.derived["carrier_nodes"])
    for c, name in (("rl", "RL"), ("rr", "RR")):
        coupling, arm, arm2 = model.derived["drive_reaction"][c]
        assert rows[name]["torqueCoupling:"] == coupling and rows[name]["torqueArm:"] == arm
        assert rows[name]["torqueArm2:"] == arm2
        assert coupling == b.DIFF_NODE and {arm, arm2} <= carriers
        # The coupling is on the axle line, as the stock cars' transaxle and differential nodes are.
        wc = 0.5 * (model.nodes[f"ax1_{c}"].pos + model.nodes[f"ax2_{c}"].pos)
        axis = model.nodes[f"ax1_{c}"].pos - model.nodes[f"ax2_{c}"].pos
        axis /= np.linalg.norm(axis)
        off = model.nodes[coupling].pos - wc
        assert np.linalg.norm(off - off.dot(axis) * axis) < 0.005
        lever = model.nodes[arm].pos - model.nodes[coupling].pos
        assert np.linalg.norm(lever - lever.dot(axis) * axis) > 0.2
        # The arm is on the wheel's own side.
        assert np.sign(model.nodes[arm].pos[1]) == np.sign(model.nodes[f"ax1_{c}"].pos[1])
    # The differential node hangs on the carriers, inside the stability budget.
    mounts = [x for x in model.beams if b.DIFF_NODE in (x.a, x.b)]
    assert {x.a if x.b == b.DIFF_NODE else x.b for x in mounts} <= carriers and len(mounts) >= 4
    assert sum(x.spring for x in mounts) <= model.nodes[b.DIFF_NODE].mass * b.OMEGA_MAX ** 2 * 1.0001
    # The front wheels are not driven, and their brakes react on the upright.
    for name in ("FL", "FR"):
        assert not any(k.startswith("torque") for k in rows[name])


def test_upright_drive_reaction_stays_available_for_comparison(monkeypatch):
    monkeypatch.setattr(b, "REAR_DRIVE_REACTION", "upright")
    m = b.build(with_meshes=False)
    assert b.DIFF_NODE not in m.nodes
    doc = jbeam_doc.car_part(json.loads(m.files[JBEAM]))
    for r in doc["pressureWheels"][1:]:
        if isinstance(r, list):
            assert "torqueArm:" not in r[-1]


def test_a_locked_front_wheel_keeps_its_brake_arm_node_inside_the_tested_limit(model):
    # At 70 mm and brakeSpring 100 the locked front brake spring put 12.9 MN/m on the 0.31 kg arm node. The node
    # rang at 7300 rad/s, and after a front lock the car braked at only 0.4 g to 1.3 g. With the 100 mm arm and the
    # air part's spring of 50, full pedal from 20 and 37 m/s braked at 1.8 g to 2.1 g on BeamNG.tech, stable on both
    # tire parts, with the model ringing at 3897 rad/s with every wheel locked.
    couples = {c[0]: c for c in model.derived["brake_couples"]}
    arm, _, _, rate, _ = couples["ub_fl"]
    lever = np.linalg.norm((model.nodes[arm].pos - 0.5 * (model.nodes["ax1_fl"].pos + model.nodes["ax2_fl"].pos))[[0, 2]])
    assert lever == pytest.approx(b.UPRIGHT_ARM["front"], abs=1e-6) and b.UPRIGHT_ARM["front"] == 0.10
    assert rate == pytest.approx(630.0 * b.AIR_BRAKE_SPRING / 0.1 ** 2, rel=1e-6)
    locked, _ = b.structure_frequency(model.nodes, model.beams, model.derived["brake_couples"])
    assert locked < 3920
    # r10's brake spring of 100 (tests/data/r10_airless_tire.json) gives the older, higher frequency.
    r10 = json.loads((Path(__file__).parent / "data" / "r10_airless_tire.json").read_text(encoding="utf-8"))
    springs = {r[-1]["brakeSpring"] for r in r10["pressureWheels"][1:] if isinstance(r, list)}
    assert springs == {100.0}
    stiff = b.brake_couples(model.car, model.nodes, springs.pop())
    assert b.structure_frequency(model.nodes, model.beams, stiff)[0] > 5000


def test_hub_drag_gives_the_coasting_drag_of_the_12_08_drive_on_all_four_wheels(model, doc):
    assert doc["mainMotor"]["friction"] == b.MOTOR_FRICTION_NM == 0.5
    shafts = {row[4]["connectedWheel"]: row for row in doc["powertrain"][1:] if row[0] == "shaft"}
    assert sorted(shafts) == ["FL", "FR", "RL", "RR"]
    for wheel in ("FL", "FR"):
        assert shafts[wheel][2] == "dummy" and shafts[wheel][4]["friction"] == b.HUB_DRAG_NM
    for wheel in ("RL", "RR"):
        assert shafts[wheel][2] == "differential_R"
        assert shafts[wheel][4]["friction"] == pytest.approx(b.HALFSHAFT_FRICTION_NM + b.HUB_DRAG_NM)
    fd = float(model.car.data["powertrain"]["pDriveline"]["finalDriveRatio"])
    radius = float(model.car.axles["rear"].wheel_radius)
    # About 100 N at the tires. Less left the model's coasting drag 0.25 to 0.3 m/s^2 short of the car's on 12/08.
    assert 85.0 <= (b.MOTOR_FRICTION_NM * fd + 4 * b.HUB_DRAG_NM) / radius <= 110.0
    # A drag on the drive path holds back a spinning rear axle. Most of this drag is not on it.
    assert b.MOTOR_FRICTION_NM * fd < b.HUB_DRAG_NM
