import io
import json
import re
import struct
import wave
import zlib

import numpy as np
import pytest
from test_beamng_mesh import make_glb

from beamng.dash.__main__ import inject, install
from beamng.generator import build as b
from beamng.generator import cockpit as C
from beamng.generator import cockpit_logic as L
from beamng.mesh import cad, vehicle
from beamng.mesh.blend import rules as R
from beamng.paths import BEAMNG, REPO

LUA = BEAMNG / "lua" / "vehicle" / "controller" / "lhr_orion_cockpit"
DASHD = REPO / "apps" / "BEVO" / "dashd"


@pytest.fixture(scope="module")
def model():
    return b.build()


@pytest.fixture(scope="module")
def part(model):
    return C.part(model.car, model.nodes, model.beams, model.derived)


def inputs(**over):
    base = {"lv": True, "ts_switch": False, "estop": False, "rtd_switch": False, "brake_psi": 0.0, "pedal": 0.0}
    return {**base, **over}


def run(seq, seconds, dt=0.01, **over):
    out = None
    for _ in range(int(round(seconds / dt))):
        out = seq.step(dt, inputs(**over))
    return out


def armed(seq):
    run(seq, L.HVC_BOOT_S + 0.05)
    run(seq, L.SHUTDOWN_DEBOUNCE_S + L.PRECHARGE_S + 0.1, ts_switch=True)
    assert seq.state == "park"


def time_to(seq, state, dt=0.001, limit=20.0, **over):
    elapsed, out = 0.0, None
    while seq.state != state:
        out = seq.step(dt, inputs(**over))
        elapsed += dt
        assert not out["torque"], f"torque in {seq.state}"
        assert elapsed < limit, f"stuck in {seq.state}"
    return elapsed, out


def test_lv_boot_precharge_and_park_give_no_torque():
    seq = L.Sequence()
    seq.step(0.001, inputs(ts_switch=True))
    assert seq.state == "boot"
    elapsed, out = time_to(seq, "ts_off", ts_switch=True)
    assert elapsed == pytest.approx(L.HVC_BOOT_S, abs=0.002) and out["tssi_green"]
    elapsed, out = time_to(seq, "precharge", ts_switch=True)
    assert elapsed == pytest.approx(L.SHUTDOWN_DEBOUNCE_S, abs=0.002) and out["precharge"] and not out["contactors"]
    elapsed, out = time_to(seq, "park", ts_switch=True)
    assert elapsed == pytest.approx(L.PRECHARGE_S, abs=0.002) and out["contactors"] and not out["torque"]
    run(seq, 30.0, ts_switch=True)
    assert seq.state == "park", "TS active alone never arms the car"


def test_rtd_needs_a_switch_edge_the_brake_and_a_released_pedal():
    seq = L.Sequence()
    armed(seq)
    run(seq, 0.05, ts_switch=True, rtd_switch=True, brake_psi=L.RTD_BRAKE_PSI - 0.5)
    assert seq.state == "park"
    run(seq, 0.05, ts_switch=True, rtd_switch=True, brake_psi=100.0)
    assert seq.state == "park", "a switch that is already on must go off and on again"
    run(seq, 0.05, ts_switch=True, rtd_switch=False, brake_psi=100.0)
    run(seq, 0.05, ts_switch=True, rtd_switch=True, brake_psi=100.0, pedal=L.PEDAL_DEADZONE + 0.01)
    assert seq.state == "park"
    run(seq, 0.05, ts_switch=True, rtd_switch=False, brake_psi=100.0)
    out = seq.step(0.01, inputs(ts_switch=True, rtd_switch=True, brake_psi=L.RTD_BRAKE_PSI, pedal=L.PEDAL_DEADZONE))
    assert seq.state == "drive" and out["torque"] and out["buzzer"]


def test_buzzer_lasts_the_firmware_time_and_leaving_drive_cuts_torque():
    seq = L.Sequence()
    armed(seq)
    seq.step(0.01, inputs(ts_switch=True, rtd_switch=True, brake_psi=50.0))
    assert run(seq, L.BUZZER_S - 0.02, ts_switch=True, rtd_switch=True)["buzzer"]
    out = run(seq, 0.05, ts_switch=True, rtd_switch=True)
    assert not out["buzzer"] and out["torque"]
    out = seq.step(0.01, inputs(ts_switch=True, rtd_switch=False))
    assert seq.state == "park" and not out["torque"]
    seq.step(0.01, inputs(ts_switch=True, rtd_switch=True, brake_psi=50.0))
    out = seq.step(0.01, inputs(ts_switch=True, rtd_switch=True, estop=True))
    assert seq.state == "ts_off" and not out["torque"] and not out["contactors"]


def test_a_fault_latches_flashes_the_tssi_red_and_clears_only_with_lv():
    seq = L.Sequence()
    armed(seq)
    seq.step(0.01, inputs(ts_switch=True, rtd_switch=True, brake_psi=50.0))
    out = seq.step(0.01, inputs(ts_switch=True, rtd_switch=True, imd_fault=True, clock=0.1))
    assert seq.state == "ts_off" and not out["torque"]
    assert out["tssi_red"] and not out["tssi_green"] and out["lamp_imd"] and not out["lamp_bms"]
    assert not seq.step(0.01, inputs(ts_switch=True, clock=0.3))["tssi_red"], "2.5 Hz: off from 0.2 s to 0.4 s"
    assert seq.step(0.01, inputs(ts_switch=True, clock=0.41))["tssi_red"]
    run(seq, 10.0, ts_switch=True)
    assert seq.state == "ts_off", "the shutdown circuit stays open while the fault is latched"
    seq.step(0.01, inputs(lv=False))
    out = seq.step(0.01, inputs())
    assert seq.state == "boot" and out["tssi_green"] and not out["lamp_imd"]


def test_brake_light_follows_the_pressure_threshold():
    seq = L.Sequence()
    assert not seq.step(0.01, inputs(brake_psi=L.BRAKE_LIGHT_PSI - 1))["brake_light"]
    assert seq.step(0.01, inputs(brake_psi=L.BRAKE_LIGHT_PSI))["brake_light"]
    assert not seq.step(0.01, inputs(lv=False, brake_psi=200))["brake_light"]


def test_skip_arms_the_car_at_lv_on_with_no_buzzer():
    seq = L.Sequence(skip=True)
    out = seq.step(0.01, inputs(ts_switch=True, rtd_switch=True))
    assert seq.state == "drive" and out["torque"] and not out["buzzer"]


def test_buzzer_sound_is_the_dui_tone():
    with wave.open(io.BytesIO(L.buzzer_wav())) as w:
        rate, n = w.getframerate(), w.getnframes()
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
        samples = np.frombuffer(w.readframes(n), dtype="<i2").astype(float)
    assert n / rate == pytest.approx(1.2, abs=1e-3)
    rising = np.count_nonzero((samples[:-1] <= 0) & (samples[1:] > 0))
    assert rising / (n / rate) == pytest.approx(991, abs=2)
    assert L.BUZZER_HZ == pytest.approx(991.0, abs=0.5)
    # Near full scale, so that the buzzer is clearly heard over the car.
    assert 0.9 * 32767 <= np.abs(samples).max() <= 32767


def test_rtd_section_carries_the_reference_transitions(part):
    rtd = part["lhr_orion_rtd"]
    assert [(t["from"], t["to"], t["when"]) for t in rtd["transitions"]] == [
        (a, c, {k: pytest.approx(v) for k, v in w.items()}) for a, c, w in L.TRANSITIONS]
    assert rtd["states"] == list(L.STATES) and rtd["torqueStates"] == list(L.TORQUE_STATES)
    assert rtd["skipSequence"] == "$lhr_rtd_skip"
    assert part["variables"][1][0] == "$lhr_rtd_skip"


def test_rtd_lua_knows_every_condition_and_gates_only_through_throttle_factor():
    lua = (LUA / "rtd.lua").read_text(encoding="utf-8")
    tests = set(re.findall(r"^\s+(\w+) = function", lua, re.M))
    used = {k for _, _, cond in L.TRANSITIONS for k in cond}
    assert used <= tests
    gate = re.search(r"if isTorqueState\(state\) then\s+ev\.throttleFactor = nil\s+else\s+ev\.throttleFactor = 0", lua)
    assert gate, "the motor gets throttleFactor 0 before DRIVE and nil in DRIVE"
    assert "and nil or" not in lua, "a Lua 'and nil or' expression never gives nil"
    assert "torqueCoef" not in lua, "lhr_orion_vcu owns torqueCoef"
    for _, signal, _ in C.LAMPS:
        assert re.search(rf"ev\.{signal} = ", lua), signal


def test_lamps_switch_to_materials_that_exist(part):
    mats = json.loads(C.materials_json())
    prefix = json.loads(C.SPEC.read_text(encoding="utf-8"))["material_prefix"]
    for name, glow in part["glowMap"].items():
        assert glow["on"] in mats and glow["off"] in {name, *mats}
    for target, signal, _ in C.LAMPS:
        # In BeamNG.drive 0.40.6 the TSSI LEDs stayed dark because their material had the _2s suffix.
        for name in (f"{prefix}_mat_{target}", f"{prefix}_mat_{target}_2s"):
            assert part["glowMap"][name]["simpleFunction"] == {signal: 1}
        assert mats[f"{prefix}_mat_{target}_2s_on"]["doubleSided"] is True
    screen = mats[C.SCREEN]["Stages"][0]
    assert screen["emissiveMap"] == part["lhr_orion_dash"]["materialName"] == f"@{C.SCREEN}"


def test_handwheel_turns_with_the_rack_at_the_bobsim_ratio(model, part):
    row = part["props"][1]
    lock = model.derived["steering"]["steering_wheel_lock_deg"]
    assert row[0] == "steering" and row[11] == 1 and row[8:10] == [pytest.approx(-lock), pytest.approx(lock)]
    steer = model.derived["steering"]
    assert lock == pytest.approx(steer["rack_travel"] / model.car.axles["front"].rack_travel_per_rev * 360)
    corner = b._suspension(model.car)["front"]["corner"]

    def mean_road_deg(frac):
        e = frac * steer["tie_rod_extent"]
        return np.degrees(0.5 * (corner.steer_angle(e) - corner.steer_angle(-e)))
    assert 0.01 * lock / mean_road_deg(0.01) == pytest.approx(4.1, abs=0.05)
    # At lock the road wheels turn faster per rack mm, so the handwheel is 3.83 x the road wheel, not 4.1 x.
    assert lock / mean_road_deg(1.0) == pytest.approx(3.83, abs=0.02)


def test_wheel_nodes_put_local_z_on_the_column(model, part):
    from beamng.generator.model import to_beamng
    column = C.spec()["steering_column"]
    rows = {r[0]: np.array(r[1:4]) for r in part["nodes"] if isinstance(r, list) and r[0].startswith("lhr_sw")}
    axis = to_beamng(np.array(column["axis"]) / np.linalg.norm(column["axis"]))
    z = rows["lhr_sw_y"] - rows["lhr_sw_ref"]
    x = rows["lhr_sw_x"] - rows["lhr_sw_ref"]
    assert z / np.linalg.norm(z) == pytest.approx(axis, abs=1e-4)
    assert x @ z == pytest.approx(0.0, abs=1e-6) and x[0] > 0, "local x is the car's left, BeamNG +x"
    carriers = set(model.derived["carrier_nodes"])
    tied = {a for a, c in (r for r in part["beams"] if isinstance(r, list) and len(r) == 2) if c in carriers}
    own = {r[0] for r in part["nodes"] if isinstance(r, list) and r[0].startswith(FRAME_PREFIXES)}
    assert set(rows) <= own and tied == own


FRAME_PREFIXES = tuple(f"{prefix}_" for prefix, _ in C.node_frames().values())


@pytest.mark.parametrize("frame", sorted(C.node_frames()))
def test_every_node_frame_puts_local_z_on_its_axis(part, frame):
    from beamng.generator.model import to_beamng
    prefix, f = C.node_frames()[frame]
    rows = {r[0]: np.array(r[1:4]) for r in part["nodes"] if isinstance(r, list) and r[0].startswith(prefix + "_")}
    z = rows[f"{prefix}_y"] - rows[f"{prefix}_ref"]
    x = rows[f"{prefix}_x"] - rows[f"{prefix}_ref"]
    axis = to_beamng(np.array(f["axis"], dtype=float) / np.linalg.norm(f["axis"]))
    assert z / np.linalg.norm(z) == pytest.approx(axis, abs=1e-4)
    assert x @ z == pytest.approx(0.0, abs=1e-6)


def test_wheel_prop_sits_on_the_column_pivot(part):
    from beamng.generator.model import to_beamng
    # The node frame sets only the axes. In BeamNG.drive 0.40.6 the wheel drew at the vehicle origin without this.
    pivot = part["props"][1][12]["baseTranslationGlobal"]
    point = to_beamng(np.array(C.spec()["steering_column"]["point_m"], dtype=float))
    assert [pivot[k] for k in "xyz"] == pytest.approx(point.tolist())


@pytest.mark.parametrize("chassis", ["core", "frame"])
def test_cockpit_nodes_keep_the_car_inside_the_stability_rules(chassis):
    # Light nodes on stiff beams make the car explode on spawn. The cockpit must pass the generator's own rules.
    m = b.build(with_meshes=False, chassis=chassis)
    own, beams = C.physics(m.nodes, m.beams, m.derived, C.spec()["steering_column"])
    nodes = {**m.nodes, **own}
    beams = m.beams + beams
    omega, _ = b.structure_frequency(nodes, beams)
    assert omega <= b.OMEGA_STRUCT * (1 + 1e-9)
    load = b.node_spring_load(nodes, [x for x in beams if x.kind != "steerstop"])
    for name, node in nodes.items():
        assert load[name] <= node.mass * b.OMEGA_MAX ** 2 * (1 + 1e-9), name


def test_cockpit_nodes_skip_a_carrier_with_no_room():
    m = b.build(with_meshes=False)
    column = C.spec()["steering_column"]
    _, first = C.physics(m.nodes, m.beams, m.derived, column)
    full = sorted({x.b for x in first if x.b in m.derived["carrier_nodes"]})[0]
    heavy = [*m.beams, b.Beam(full, full, "frame", m.nodes[full].mass * b.OMEGA_MAX ** 2)]
    _, again = C.physics(m.nodes, heavy, m.derived, column)
    assert full not in {x.b for x in again}
    derived = {**m.derived, "carrier_nodes": [full]}
    with pytest.raises(ValueError, match="room"):
        C.physics(m.nodes, heavy, derived, column)


def test_prop_basis_is_right_handed_with_z_on_the_axis():
    point, basis = vehicle.prop_basis({"point_m": [1, 2, 3], "axis": [-0.6715, 0.0, 0.741]})
    assert basis @ basis.T == pytest.approx(np.eye(3))
    assert np.cross(basis[0], basis[1]) == pytest.approx(basis[2])
    assert basis[0] == pytest.approx([0, 1, 0]) and point.tolist() == [1, 2, 3]


def test_prop_basis_of_an_axis_across_the_car_points_local_x_forward():
    for axis in ([0.0, 1.0, 0.0], [-0.196, -0.975, 0.101]):
        _, basis = vehicle.prop_basis({"point_m": [0, 0, 0], "axis": axis})
        assert basis @ basis.T == pytest.approx(np.eye(3))
        assert np.cross(basis[0], basis[1]) == pytest.approx(basis[2])
        assert basis[0][0] > 0.9


def test_animated_part_is_written_about_its_own_pivot_on_the_axis_of_its_frame():
    s = C.spec()
    for name, a in s["animations"].items():
        frame = s["steering_column"] if a["frame"] == "steering_column" else s["frames"][a["frame"]]
        assert vehicle.prop_spec(s, name) == {"point_m": a["point_m"], "axis": frame["axis"]}
    assert vehicle.prop_spec(s, "steering_column") is s["steering_column"]


def animation_rows(part):
    meshes = {m["mesh"]: m["prop"] for m in C.spec()["meshes"] if m.get("prop") in C.spec()["animations"]}
    return {meshes[r[1]]: r for r in part["props"][1:] if r[1] in meshes}


def test_every_animated_part_has_a_prop_on_its_frame_nodes(part):
    from beamng.generator.jbeam_doc import pos
    s = C.spec()
    rows = animation_rows(part)
    assert set(rows) == set(s["animations"])
    nodes = {r[0] for r in part["nodes"] if isinstance(r, list)}
    for name, row in rows.items():
        a = s["animations"][name]
        prefix = C.node_frames()[a["frame"]][0]
        assert row[2:5] == [f"{prefix}_ref", f"{prefix}_x", f"{prefix}_y"] and set(row[2:5]) <= nodes
        assert row[12]["baseTranslationGlobal"] == dict(zip("xyz", pos(a["point_m"]), strict=True))
        assert row[0] == a["func"] and row[6]["z"] == a.get("turn_deg", 0)


def test_spinning_parts_take_the_whole_turn_and_the_estop_sinks_into_the_dash(part):
    from beamng.generator.model import to_beamng
    rows = animation_rows(part)
    for name in ("drive_sprocket", "diff", "halfshaft_left", "halfshaft_right"):
        assert rows[name][6]["z"] == 1 and rows[name][8:10] == [0, 360], name
    move = np.array([rows["estop_cap"][12]["translationGlobal"][k] for k in "xyz"])
    normal = to_beamng(np.array([-0.985, 0.0, 0.174]))
    assert np.linalg.norm(move) == pytest.approx(0.006, abs=1e-5)
    assert move @ normal / np.linalg.norm(normal) == pytest.approx(-0.006, abs=1e-5)
    # The pedals and keys turn by less than a full turn for their whole input.
    for name in ("pedal_throttle", "pedal_brake", "key_lv", "key_ts"):
        assert 0 < abs(rows[name][6]["z"]) <= 90 and rows[name][8:10] == [0, 1], name


def test_animation_values_come_from_the_game_or_the_cockpit_lua(part):
    lua = "".join((LUA / f).read_text(encoding="utf-8") for f in ("rtd.lua", "spin.lua"))
    for name, row in animation_rows(part).items():
        func = row[0]
        assert func in {"throttle_input", "brake_input"} or re.search(rf"ev\.{func} = ", lua), (name, func)
    assert ["lhr_orion_cockpit/spin", {"name": "lhr_orion_spin"}] in part["controller"]


def test_chain_swaps_to_one_blurred_material_above_its_speed(part):
    mats = json.loads(C.materials_json())
    prefix = C.spec()["material_prefix"]
    for target in C.CHAIN_MATERIALS:
        for suffix in C.DOUBLE_SIDED:
            glow = part["glowMap"][f"{prefix}_mat_{target}{suffix}"]
            assert glow == {"simpleFunction": {"lhr_chain_blur": 1}, "off": f"{prefix}_mat_{target}{suffix}",
                            "on": f"{prefix}_mat_{C.CHAIN_BLUR}{suffix}"}
            assert glow["on"] in mats
    spin = part["lhr_orion_spin"]
    assert spin["chainBlurOffMps"] < spin["chainBlurOnMps"] == C.CHAIN_BLUR_ON_MPS
    lua = (LUA / "spin.lua").read_text(encoding="utf-8")
    assert "ev.lhr_chain_blur = " in lua and "cfg.chainBlurOnMps" in lua and "cfg.chainBlurOffMps" in lua
    chain = next(m for m in C.spec()["meshes"] if m["source"] == "chain.glb")
    assert "prop" not in chain and chain["groups"] == ["lhr_orion_chassis"], "the chain geometry stays still"


def read_png(data):
    width, height = struct.unpack(">II", data[16:24])
    pos, idat = 8, b""
    while pos < len(data):
        size, kind = struct.unpack(">I4s", data[pos:pos + 8])
        if kind == b"IDAT":
            idat += data[pos + 8:pos + 8 + size]
        pos += 12 + size
    rows = np.frombuffer(zlib.decompress(idat), dtype=np.uint8).reshape(height, 1 + 3 * width)
    assert (rows[:, 0] == 0).all()
    return rows[:, 1:].reshape(height, width, 3).astype(float)


def test_chain_blur_is_a_dark_texture_streaked_along_the_chain(model):
    mats = json.loads(C.materials_json())
    prefix = C.spec()["material_prefix"]
    files = C.files(model.car, model.nodes, model.beams, model.derived)
    assert (read_png(files[C.CHAIN_BLUR_MAP]) == read_png(C.png_pixels(C.chain_blur_pixels()))).all()
    for suffix in C.DOUBLE_SIDED:
        assert mats[f"{prefix}_mat_{C.CHAIN_BLUR}{suffix}"]["Stages"][0]["baseColorMap"] == f"/{C.CHAIN_BLUR_MAP}"
    px = read_png(C.png_pixels(C.chain_blur_pixels()))
    assert px.shape == (C.CHAIN_BLUR_SIZE[1], C.CHAIN_BLUR_SIZE[0], 3)
    along = np.abs(np.diff(px, axis=1)).mean()
    across = np.abs(np.diff(px, axis=0)).mean()
    assert along < across / 2, "the streaks run along the chain (u), not across it"
    assert np.abs(px[:, 0] - px[:, -1]).mean() < 2 * along, "the texture tiles round the chain with no seam"
    assert px.mean() < 0.33 * 255, "darker than the plain band it replaces"
    assert px[:, :, 0].mean() > px[:, :, 2].mean(), "the brass outer links tint it warm"


def test_prop_mesh_is_written_about_its_pivot(tmp_path):
    column = {"point_m": [-0.3, 0.0, 0.5], "axis": [-0.6, 0.0, 0.8]}
    tip = np.array(column["point_m"]) + 0.1 * np.array(column["axis"])
    side = np.array(column["point_m"]) + [0.0, 0.2, 0.0]
    make_glb(tmp_path / "w.glb", positions=[column["point_m"], tip, side], primitives=[([[0, 1, 2]], 0)])
    mesh, _ = vehicle.convert_glb(tmp_path / "w.glb", "lhr_test_wheel", vehicle.FRAMES["z"],
                                  vehicle.MaterialRegistry("lhr_test"), prop=column)
    assert mesh.positions == pytest.approx(np.array([[0, 0, 0], [0, 0, 0.1], [0.2, 0, 0]]), abs=1e-6)


def test_screen_quad_faces_the_driver_with_the_page_upright(tmp_path):
    # A thin plate 115 x 68 mm, tilted back 9 deg, like the display of dash 26-BDY-1700-R2.
    tilt = np.radians(9)
    box = np.array([[x, y, z] for x in (0.0, 0.002) for y in (-0.0575, 0.0575) for z in (-0.034, 0.034)])
    rot = np.array([[np.cos(tilt), 0, np.sin(tilt)], [0, 1, 0], [-np.sin(tilt), 0, np.cos(tilt)]])
    make_glb(tmp_path / "s.glb", positions=box @ rot.T + [-0.15, 0, 0.6])
    mesh, size = vehicle.screen_quad(tmp_path / "s.glb", vehicle.FRAMES["z"], [-1, 0, 0], "lhr_test_screen",
                                     "lhr_test_screen")
    assert size["width_m"] == pytest.approx(0.115, abs=1e-6) and size["height_m"] == pytest.approx(0.068, abs=1e-6)
    p = mesh.positions
    to_driver = vehicle.FRAMES["z"] @ np.array([-1.0, 0, 0])
    assert mesh.normals[0] @ to_driver > 0.98
    uv = mesh.uvs
    left, top = vehicle.FRAMES["z"] @ np.array([0, 1.0, 0]), np.array([0, 0, 1.0])
    assert p[np.argmin(uv[:, 0])] @ left > p[np.argmax(uv[:, 0])] @ left, "u runs left to right for the driver"
    assert p[np.argmax(uv[:, 1])] @ top > p[np.argmin(uv[:, 1])] @ top, "v = 1 is the top of the page"


def test_screen_quad_stays_in_front_of_glass_that_leans_toward_the_driver(tmp_path):
    # On the RVT50 of dash 25-BDY-1700-R3 the glass is 0.1 mm to 2.9 mm in front of the active area.
    plate = np.array([[x, y, z] for x in (0.0, 0.002) for y in (-0.05, 0.05) for z in (-0.03, 0.03)])
    make_glb(tmp_path / "s.glb", positions=plate)

    def glass_x(z):
        return -0.001 - 0.005 * (np.asarray(z) + 0.04) / 0.08
    glass = np.array([[glass_x(z), y, z] for y, z in ((-0.06, -0.04), (0.06, -0.04), (0.06, 0.04), (-0.06, 0.04))])
    make_glb(tmp_path / "g.glb", positions=glass, primitives=[([[0, 1, 2], [0, 2, 3]], 0)])
    mesh, _ = vehicle.screen_quad(tmp_path / "s.glb", vehicle.FRAMES["z"], [-1, 0, 0], "lhr_test_screen",
                                  "lhr_test_screen", [tmp_path / "g.glb"])
    v = mesh.positions @ vehicle.FRAMES["z"]
    assert (v[:, 0] < glass_x(v[:, 2])).all(), "every corner of the quad is on the driver's side of the glass"


def test_cockpit_spec_writes_its_own_dae_and_leaves_the_screen_material_to_the_generator(tmp_path):
    make_glb(tmp_path / "parts" / "dash.glb")
    make_glb(tmp_path / "parts" / "dash_screen.glb", positions=np.array(
        [[x, y, z] for x in (0.0, 0.002) for y in (-0.05, 0.05) for z in (-0.03, 0.03)]))
    spec = tmp_path / "cockpit.json"
    spec.write_text(json.dumps({"vehicle": "lhr_test", "dae": "lhr_test_cockpit", "material_prefix": "lhr_test_cp",
                                "materials_file": "cp.materials.json", "source_dir": "x", "meshes": [
                                    {"source": "dash.glb", "mesh": "lhr_test_dash", "groups": ["g"]},
                                    {"source": "dash_screen.glb", "mesh": "lhr_test_screen", "groups": ["g"],
                                     "screen": {"toward": [-1, 0, 0], "material": "lhr_test_screen"}}]}))
    vehicle.build_vehicle(spec, tmp_path / "out", parts_dir=tmp_path / "parts")
    folder = tmp_path / "out" / "vehicles" / "lhr_test"
    assert sorted(p.name for p in folder.iterdir()) == ["cp.materials.json", "lhr_test_cockpit.dae"]
    mats = json.loads((folder / "cp.materials.json").read_text())
    assert "lhr_test_screen" not in mats and all(k.startswith("lhr_test_cp_mat_") for k in mats)
    assert 'material="lhr_test_screen-material"' in (folder / "lhr_test_cockpit.dae").read_text()


def dashd_fields(struct):
    src = (DASHD / "main.rs").read_text(encoding="utf-8")
    body = re.search(rf"struct {struct} \{{(.*?)\n\}}", src, re.S).group(1)
    camel = "rename_all" in src[:src.index(f"struct {struct} {{")].rsplit("#[derive", 1)[-1]
    out, rename = [], None
    for line in body.splitlines():
        m = re.search(r'#\[serde\(rename = "(\w+)"', line)
        if m:
            rename = m.group(1)
            continue
        m = re.match(r"\s*(\w+): ", line)
        if m:
            name = m.group(1)
            if camel and not rename:
                name = re.sub(r"_(\w)", lambda g: g.group(1).upper(), name)
            out.append(rename or name)
            rename = None
    return out


@pytest.mark.parametrize("part_name,struct", [("can", "CanData"), ("mqtt", "MqttData"), ("pacing", "PacingData")])
def test_dash_frames_carry_every_key_that_dashd_sends(part_name, struct):
    assert C.DASH_KEYS[part_name] == dashd_fields(struct)


def test_shim_takes_the_websocket_that_the_dash_app_opens():
    ts = (DASHD / "frontend" / "src" / "hooks" / "useCarData.ts").read_text(encoding="utf-8")
    assert re.search(r"WS_URL = '([^']+)'", ts).group(1) == C.DASH_URL
    config = C.dash_files()["vehicles/lhr_orion/dash/lhr_dash_config.js"]
    assert json.loads(config.split("=", 1)[1].rstrip(";\n")) == {"url": C.DASH_URL, "keys": C.DASH_KEYS}


def test_dash_lua_sends_only_keys_that_dashd_has():
    lua = (LUA / "dash.lua").read_text(encoding="utf-8")
    can = re.search(r"local can = \{(.*?)\n  \}", lua, re.S).group(1)
    sent = set(re.findall(r"(\w+) = ", can)) | {f"wheelSpeed{n}" for n in ("FL", "FR", "RL", "RR")}
    assert sent <= set(C.DASH_KEYS["can"])
    assert "lhrDashFrame" in lua and "lhrDashFrame" in (BEAMNG / "dash" / "lhr_dash_shim.js").read_text()


def test_inject_puts_the_shim_before_the_app_bundle():
    page = '<html><head><meta charset="utf-8"/><script defer src="./static/js/main.js"></script></head></html>'
    out = inject(page)
    assert out.index("lhr_dash_config.js") < out.index("lhr_dash_shim.js") < out.index("main.js")
    assert inject(out) == out
    with pytest.raises(ValueError, match="no <head>"):
        inject("<html></html>")


def test_key_bindings_name_actions_that_exist():
    files = C.input_files()
    actions = json.loads(files["vehicles/lhr_orion/input_actions.json"])
    keys = json.loads(files["vehicles/lhr_orion/inputmaps/keyboard.json"])["bindings"]
    assert {k["action"] for k in keys} == set(actions)
    assert len({k["control"] for k in keys}) == len(keys)
    lua = (LUA / "rtd.lua").read_text(encoding="utf-8")
    for a in actions.values():
        call = re.search(r"\)\.(\w+)\(", a["onDown"]).group(1)
        assert f"M.{call} = {call}" in lua


def test_cockpit_files_have_the_part_the_sound_and_the_quick_config(model):
    files = C.files(model.car, model.nodes, model.beams, model.derived)
    assert isinstance(files[C.BUZZER_FILE], bytes) and files[C.GLOW_MAP].startswith(b"\x89PNG")
    assert json.loads(files["vehicles/lhr_orion/quick.pc"])["vars"] == {"$lhr_rtd_skip": 1}
    assert C.slots()[1] == [C.PART, C.PART, "Cockpit"]
    no_mesh = C.part(model.car, model.nodes, model.beams, model.derived, with_meshes=False)
    assert "props" not in no_mesh and "flexbodies" not in no_mesh


def variant_data(**cand):
    return {"rules": [{"id": "fasteners"}, {"id": "cockpit"}], "svn": {"imports": []}, "variants": {"dash": {
        "use": "A", "group": "dash", "screen_group": "dash_screen", "before": "cockpit", "candidates": {
            "A": {"scene": "A \\(Dash\\)", "screen": "DST", "reason": "r"},
            "B": {"scene": "B \\(Dash\\)", "reason": "r"},
            "C": {"svn": "C \\(Dash\\)-1$", "reason": "r", **cand},
            "D": {"cad": "D-source", "reason": "r"}}}}}


def test_dash_variant_from_the_scene_drops_the_other_scene_dashes():
    rules = R.expand_variants(variant_data())["rules"]
    ids = [r["id"] for r in rules]
    assert ids == ["dash_unused", "dash_screen", "fasteners", "dash", "cockpit"]
    assert rules[0]["match"]["chain"] == "(?:B \\(Dash\\))" and rules[0]["group"] == "drop"
    assert rules[1]["match"] == {"chain": "A \\(Dash\\)", "name": "DST"}


def test_dash_variant_from_svn_replaces_every_scene_dash():
    data = R.expand_variants(variant_data(material="black"), {"dash": "C"})
    imp = data["svn"]["imports"][0]
    assert imp["node"] == "C \\(Dash\\)-1$" and imp["group"] == "dash" and imp["material"] == "black"
    assert imp["replaces"] == "(?:A \\(Dash\\))|(?:B \\(Dash\\))"
    assert [r["id"] for r in data["rules"]] == ["dash_unused", "fasteners", "cockpit"]


def test_dash_variant_from_cad_drops_every_scene_dash_and_names_its_source():
    data = R.expand_variants(variant_data(), {"dash": "D"})
    assert data["cad"] == {"dash": {"source": "D-source", "groups": ["dash", "dash_screen"], "reason": "dash D: r"}}
    assert [r["id"] for r in data["rules"]] == ["dash_unused", "fasteners", "cockpit"]
    assert data["rules"][0]["match"]["chain"] == "(?:A \\(Dash\\))|(?:B \\(Dash\\))"
    assert data["svn"]["imports"] == []


@pytest.mark.parametrize("choice,extra,message", [
    ("Z", {}, "no candidate 'Z'"),
    ("C", {"screen": "DST"}, "'screen' works only"),
    ("C", {"cad": "x"}, "give one of"),
])
def test_dash_variant_errors(choice, extra, message):
    with pytest.raises(R.RulesError, match=message):
        R.expand_variants(variant_data(**extra), {"dash": choice})


def test_committed_dash_variant_and_cockpit_groups_load():
    from beamng.mesh.blend.__main__ import COCKPIT, RULES, TEMPLATE
    template = R.merged_template(json.loads(TEMPLATE.read_text()), json.loads(COCKPIT.read_text()))
    rules = R.load_rules(RULES, template)
    # The comp dash comes from the SOLIDWORKS export, so every scene dash is dropped.
    assert rules.cad["dash"]["source"] == "25-BDY-1700-R3"
    assert rules.cad["dash"]["groups"] == ["dash", "dash_screen", "anim_estop"]
    assert "25-BDY-1700-R3" in json.loads(cad.SPEC.read_text(encoding="utf-8"))["sources"]
    scene_dash = {"name": "x", "parents": ["_26-BDY-1700-R2 (Dash Assembly)-1"], "materials": []}
    assert R.classify(scene_dash, rules).group == "drop"
    groups = {r.id: r.group for r in rules.rules}
    assert groups["steering_wheel"] == "steering_wheel" and groups["lamps"] == "lamps"
    longhorn = {"name": "25-BDY-1300-02-R1 (Longhorn)-1 - Part", "parents": [], "materials": ["Orange Plastic"]}
    assert R.object_targets(longhorn, {}, rules) == [("white", "object")]
    r2 = R.load_rules(RULES, template, {"dash": "26-BDY-1700-R2"})
    groups = {r.id: r.group for r in r2.rules}
    assert groups["dash"] == "dash" and groups["dash_screen"] == "dash_screen" and r2.cad == {}
    lamp = {"name": "BIVAR__INC_Part20^PM5-KNXXXWXX.X_A-2", "parents": [], "materials": ["Orange Plastic"]}
    assert R.object_targets(lamp, {}, r2) == [("lamp_imd", "object")]
    led = {"name": "led", "parents": ["Roll Hoop Light-1"], "materials": ["green emission"]}
    assert R.object_targets(led, {}, rules) == [("lamp_tssi_green", "lamp_tssi_green")]
    assert R.classify(led, rules).group == "lamps"


@pytest.mark.parametrize("name,parents,group,target", [
    ("hella master switch key-1 - Part", ["hella master switch key-1", "master switch assembly-1", "LV Connectors",
                                          "Connectors", "26-PTN-1400-R2 (Fuse Box)-1"], "anim_key_ts", "black"),
    ("Body-Move/Copy2 - Part", ["Body-Move/Copy2", "DL-EM30MSD-Mouser (Hirose HVD)-1", "HV Connectors"], "body", None),
    ("24-PTN-4300-08-R1 (4mm Banana Jack)-1 - Part", ["24-PTN-4300-08-R1 (4mm Banana Jack)-1", "HV Connectors"],
     "body", "red"),
    ("Body 9 - Part", ["Body 9", "30315T570_316 SS TURNBUCKLE-2", "Fittings"], "body", None),
    ("Body 9 - Part", ["Body 9", "26-AER-2400-01 (30315T570_316 SS TURNBUCKLE)-1", "26-AER-2400 (Side Wing Assem)-2"],
     "side_wings", None),
    ("Body 9 - Part", ["Body 9", "DL-HVSL1000022A1H8-Amphenol (HV Header)-1", "HV Connectors"], "body", None),
    ("Body 9 - Part", ["Body 9", "Molex Micro-Fit (Header)-1", "LV Connectors"], "drop", None),
])
def test_master_switches_and_rear_turnbuckles_survive_the_drop_rules(name, parents, group, target):
    from beamng.mesh.blend.__main__ import COCKPIT, RULES, TEMPLATE
    template = R.merged_template(json.loads(TEMPLATE.read_text()), json.loads(COCKPIT.read_text()))
    rules = R.load_rules(RULES, template)
    obj = {"name": name, "parents": parents, "materials": ["red plastic"]}
    assert R.classify(obj, rules).group == group
    if target:
        assert R.object_targets(obj, {}, rules) == [(target, "object")]


def test_outside_lamps_glow_for_daylight_and_draw_flares_on_main_hoop_and_rear_frame_nodes():
    from beamng.generator import build as b
    from beamng.generator.jbeam_doc import pos
    doc = json.loads(C.materials_json())
    for target in ("lamp_tssi_green", "lamp_tssi_red", "lamp_brake_strip"):
        assert doc[f"{C.material(target)}_on"]["Stages"][0]["emissiveIntensityNits"] >= 100000
    # The board of the April scene, with lamp_brake, is dropped. The strip is the only brake lamp.
    assert "lamp_brake" not in {t for t, _, _ in C.LAMPS}
    assert doc[f"{C.material('lamp_bms')}_on"]["Stages"][0]["emissiveIntensityNits"] == 20000
    glow = C._glow_map(C.spec()["material_prefix"])
    assert glow[C.material("lamp_brake_strip")]["simpleFunction"] == {"lhr_brake_light": 1}
    rows = C.light_props()
    assert {r[0] for r in rows} == {"lhr_tssi_green", "lhr_tssi_red", "lhr_brake_light"}
    for chassis in ("core", "frame"):
        names = set(b.build(with_meshes=False, chassis=chassis).nodes)
        assert all(set(r[2:5]) <= names for r in rows), chassis
    for row in rows:
        opts = row[-1]
        assert opts["flareName"] == C.FLARE and opts["flareScale"] >= 0.3
        place = np.array([opts["baseTranslationGlobal"][k] for k in "xyz"])
        point = next(p for f, p, *_ in C.LIGHTS if f == row[0] and np.allclose(pos(np.asarray(p, dtype=float)), place))
        if row[0].startswith("lhr_tssi"):
            # The TSSI shows from all sides. At 2.5 m of range the green light painted the whole car green.
            assert row[1] == "POINTLIGHT" and opts["lightRange"] <= 0.5
            assert (point[0] > -1.002) == (row[0] == "lhr_tssi_green"), "green in front of the board, red behind"
        else:
            # In the game an unrotated spot light shines to the rear. Rotated by 180 deg it lit the motor bay red.
            assert row[1] == "SPOTLIGHT" and opts["baseRotationGlobal"]["z"] == 0 and opts["lightRange"] <= 1.0


def test_dash_install_writes_lf_line_ends(tmp_path):
    build = tmp_path / "build"
    build.mkdir()
    (build / "index.html").write_bytes(b"<html><head></head><body></body></html>")
    dest = install(build, tmp_path / "mod")
    written = [dest / "index.html", *(dest / name for name in ("lhr_dash_config.js", "lhr_dash_shim.js"))]
    assert all(p.is_file() and b"\r\n" not in p.read_bytes() for p in written)
    assert b"\n" in (dest / "lhr_dash_shim.js").read_bytes()
