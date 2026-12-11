import io
import json
import math
import re
import types

import numpy as np
import pytest

from beamng.generator import build as b
from beamng.generator import jbeam_doc, statics
from beamng.paths import BEAMNG, VEHICLE
from beamng.tirerig import __main__ as cli
from beamng.tirerig import metrics as mt
from beamng.tirerig import reference as ref
from beamng.tirerig import rig, runner

LUA = BEAMNG / "lua" / "vehicle" / "extensions" / "lhr_orion" / "tirerig.lua"
RIG_JBEAM = f"vehicles/{rig.RIG}/{rig.RIG}.jbeam"
RIG_KINDS = ("sled", "link", "upright")
# PAC2002 at 12 m/s and zero camber, from BobSim's MF5.2 code at eed0aba: Fy peak (N), C (N/rad), Mz peak (N m),
# trail at zero slip (m). C and the trail are derivatives at zero slip.
PAC = {
    300.0: (776.3, 12926.0, 9.142, 0.01623),
    650.0: (1561.8, 24703.0, 29.31, 0.03099),
    1100.0: (2381.4, 32679.0, 57.39, 0.04338),
}


@pytest.fixture(scope="module")
def model():
    return b.build(with_meshes=False)


@pytest.fixture(scope="module")
def tirerig(model):
    return rig.build_rig(model)


@pytest.fixture(scope="module")
def jbeam(tirerig):
    return json.loads(tirerig.files[RIG_JBEAM])[rig.RIG]


@pytest.fixture(scope="module")
def pac():
    return ref.reference()


def _modifiers(section):
    out = {}
    for row in section[1:]:
        if isinstance(row, dict):
            out.update(row)
    return out


def _sweep(alphas, c0=30000.0, peak_deg=9.0, trail=0.03, mz_peak_deg=4.0, offset=0.0):
    a = np.radians(alphas)
    a_star = math.radians(peak_deg)
    fy = c0 * a - c0 / (3 * a_star ** 2) * a ** 3
    am = math.radians(mz_peak_deg) * math.sqrt(2)
    mz = -trail * c0 * a * np.exp(-(a / am) ** 2) + offset
    return fy, mz, {"fy_peak": 2 / 3 * c0 * a_star, "mz_peak": trail * c0 * am / math.sqrt(2) * math.exp(-0.5)}


# PAC2002 reference


def test_reference_uses_the_vehicle_tire_at_its_test_speed(pac):
    assert pac["tir"] == "vehicle/tires/16x7p5_10_12psi.tir"
    assert pac["speed_mps"] == 12.0
    assert [row["load_n"] for row in pac["loads"]] == list(ref.LOADS_N)


@pytest.mark.parametrize("load", sorted(PAC))
def test_reference_metrics_match_the_pac2002_values(pac, load):
    fy_peak, stiffness, mz_peak, trail = PAC[load]
    m = ref.metrics_at(pac, load)
    assert m["fy_peak_n"] == pytest.approx(fy_peak, rel=2e-3)
    assert m["mz_peak_nm"] == pytest.approx(mz_peak, rel=2e-3)
    assert m["cornering_stiffness_n_per_rad"] == pytest.approx(stiffness, rel=1e-2)
    assert m["pneumatic_trail_m"] == pytest.approx(trail, rel=2e-2)


@pytest.mark.parametrize("load", sorted(PAC))
def test_metrics_find_the_pac2002_derivatives_at_zero_slip(pac, load):
    tire, _ = ref.pac_tire(ref.tire_path())
    h = 1e-5
    _, fy, _, _, mz = tire.evaluate(load, np.array([-h, h]), 0.0, 0.0, 12.0)
    stiffness = (fy[1] - fy[0]) / (2 * h)
    m = ref.metrics_at(pac, load)
    assert stiffness == pytest.approx(PAC[load][1], rel=1e-3)
    assert m["cornering_stiffness_n_per_rad"] == pytest.approx(stiffness, rel=1e-2)
    assert m["pneumatic_trail_m"] == pytest.approx(-(mz[1] - mz[0]) / (fy[1] - fy[0]), rel=2e-2)


def test_reference_sign_convention(pac):
    for row in pac["loads"]:
        c = row["curve"]
        assert c["fy_n"][0] == pytest.approx(0.0, abs=1e-6)
        assert all(f > 0 for f in c["fy_n"][1:])
        assert all(m < 0 for m in c["mz_nm"][1:])


def test_reference_rejects_a_load_outside_the_tir_range():
    with pytest.raises(ValueError, match="outside the .tir range"):
        ref.reference(loads=(50.0,))


# Metrics from a sweep


@pytest.mark.parametrize("grid", [runner.SWEEP_DEG, ref.fine_grid()])
def test_metrics_recover_a_synthetic_sweep(grid):
    fy, mz, want = _sweep(grid)
    m = mt.metrics(grid, fy, mz)
    assert m["cornering_stiffness_n_per_rad"] == pytest.approx(30000.0, rel=1e-6)
    assert m["pneumatic_trail_m"] == pytest.approx(0.03, rel=5e-3)
    assert m["fy_peak_n"] == pytest.approx(want["fy_peak"], rel=1e-3)
    assert m["alpha_fy_peak_deg"] == pytest.approx(9.0, abs=0.1)
    assert m["mz_peak_nm"] == pytest.approx(want["mz_peak"], rel=5e-3)
    assert m["alpha_mz_peak_deg"] == pytest.approx(4.0, abs=0.2)
    assert m["cornering_stiffness_n_per_deg"] == pytest.approx(30000.0 * math.pi / 180, rel=1e-6)


def test_metrics_ignore_an_aligning_moment_offset_and_the_point_order():
    grid = list(runner.SWEEP_DEG)
    fy, mz, _ = _sweep(grid)
    plain = mt.metrics(grid, fy, mz)
    _, mz_offset, _ = _sweep(grid, offset=-0.8)
    shifted = mt.metrics(grid[::-1], fy[::-1], mz_offset[::-1])
    assert shifted["pneumatic_trail_m"] == pytest.approx(plain["pneumatic_trail_m"], rel=1e-9)
    assert shifted["cornering_stiffness_n_per_rad"] == pytest.approx(plain["cornering_stiffness_n_per_rad"], rel=1e-9)


def test_metrics_need_points_at_small_slip():
    grid = [0.0, 1.0, 2.0, 5.0, 10.0]
    fy, mz, _ = _sweep(grid)
    with pytest.raises(ValueError, match="5 or more points"):
        mt.metrics(grid, fy, mz)


def test_metrics_reject_a_value_that_is_not_finite():
    grid = list(runner.SWEEP_DEG)
    fy, mz, _ = _sweep(grid)
    fy[3] = float("nan")
    with pytest.raises(ValueError, match="not finite"):
        mt.metrics(grid, fy, mz)


def test_compare_applies_the_tolerances():
    reference = {"fy_peak_n": 1000.0, "cornering_stiffness_n_per_rad": 20000.0, "mz_peak_nm": 30.0,
                 "pneumatic_trail_m": 0.03}
    measured = {"fy_peak_n": 1095.0, "cornering_stiffness_n_per_rad": 17000.0, "mz_peak_nm": 34.0,
                "pneumatic_trail_m": 0.0350}
    out = mt.compare(measured, reference)
    assert out["fy_peak_n"]["pass"] and out["fy_peak_n"]["error_pct"] == pytest.approx(9.5)
    assert not out["cornering_stiffness_n_per_rad"]["pass"]
    assert out["mz_peak_nm"]["pass"]
    assert not out["pneumatic_trail_m"]["pass"]


# The rig vehicle


def _at_default_grip(options):
    # Orion's friction is an expression of its tuning grip scale. The rig has no tuning menu, so it is the default.
    out = dict(options)
    for key in jbeam_doc.GRIP_KEYS:
        value, var = out[key].removeprefix("$=").split("*")
        assert var == jbeam_doc.GRIP_VARIABLE
        out[key] = float(value)
    return out


def test_rig_writes_the_orion_pressure_wheel_options(model, jbeam):
    # The rig takes the default tire part.
    orion = jbeam_doc.car_part(json.loads(model.files[f"vehicles/{VEHICLE}/{VEHICLE}.jbeam"]))
    assert _modifiers(jbeam["pressureWheels"]) == _at_default_grip(_modifiers(orion["pressureWheels"]))
    assert jbeam["pressureWheels"][0] == orion["pressureWheels"][0]


def test_rig_upright_and_axle_copy_the_orion_front_left_corner(model, tirerig):
    wc = tirerig.wheel["center"]
    orion_wc = (model.nodes["ax1_fl"].pos + model.nodes["ax2_fl"].pos) / 2
    for key in rig.CAGE:
        name = rig.cage_name(key)
        assert tirerig.nodes[name].mass == model.nodes[name].mass
        assert np.allclose(tirerig.nodes[name].pos - wc, model.nodes[name].pos - orion_wc, atol=1e-12)
    assert wc[2] == pytest.approx(orion_wc[2])


def test_rig_wheel_has_the_orion_mass_and_spin_inertia(tirerig):
    assert tirerig.wheel["mass_kg"] == pytest.approx(b._wheel_mass())
    assert 0.12 <= tirerig.wheel["spin_inertia_kg_m2"] <= 0.17


def test_rig_jbeam_names_only_existing_nodes(jbeam):
    names = {row[0] for row in jbeam["nodes"][1:] if isinstance(row, list)}
    for row in jbeam["beams"][1:]:
        if isinstance(row, list):
            assert {row[0], row[1]} <= names
    assert set(jbeam["refNodes"][1]) <= names
    wheel = jbeam["pressureWheels"][-1]
    assert {wheel[3], wheel[4], wheel[6], wheel[8]["steerAxisUp:"], wheel[8]["steerAxisDown:"]} <= names


def test_rig_nodes_stay_inside_the_stability_budget(tirerig):
    load = b.node_spring_load(tirerig.nodes, tirerig.beams)
    for name, node in tirerig.nodes.items():
        assert load[name] <= node.mass * b.OMEGA_MAX ** 2 * (1 + 1e-9), name


def test_rig_links_leave_only_vertical_travel_free(tirerig):
    names = sorted(tirerig.nodes)
    k_global, _ = statics._assemble(tirerig.nodes, tirerig.beams, names, RIG_KINDS)
    cage = {rig.cage_name(k) for k in rig.CAGE}
    free = [i for i in range(3 * len(names)) if names[i // 3] in cage]
    values, vectors = np.linalg.eigh(k_global[np.ix_(free, free)])
    mode = vectors[:, 0].reshape(-1, 3)
    assert abs(values[0]) < 1e-3 * values[1]
    assert np.allclose(mode[:, :2], 0.0, atol=1e-6)
    assert np.allclose(mode[:, 2], mode[0, 2])
    assert values[1] > 1e4


def test_rig_links_are_level_with_their_upright_nodes(tirerig):
    links = [x for x in tirerig.beams if x.kind == "link"]
    assert {x.options["name"] for x in links} == {rig.link_name(k) for k in rig.LINKS}
    for x in links:
        d = tirerig.nodes[x.b].pos - tirerig.nodes[x.a].pos
        assert d[2] == pytest.approx(0.0, abs=1e-12)
        assert d[1] == pytest.approx(rig.ARM_LENGTH)
        assert x.a.startswith("piv_") and x.b in {rig.cage_name(k) for k in rig.CAGE}


def test_rig_yaw_compliance_is_small(tirerig):
    nodes = dict(tirerig.nodes)
    wc = tirerig.wheel["center"]
    b._add(nodes, "ground", wc - np.array([0.0, 0.0, 0.2]), 1.0, [])
    beams = [*tirerig.beams, b.Beam("ground", "ax1_fl", "link", 45000.0), b.Beam("ground", "ax2_fl", "link", 45000.0)]
    fixed = {n for n, node in nodes.items() if node.role in ("skid", "sled") or n.startswith("piv_")} | {"ground"}
    span = np.linalg.norm(nodes["ax1_fl"].pos - nodes["ax2_fl"].pos)
    side = np.array([1.0, 0.0, 0.0])
    loads = {"ax1_fl": 10.0 / span * side, "ax2_fl": -10.0 / span * side}
    u = statics.solve(nodes, beams, loads, fixed, kinds=RIG_KINDS)
    yaw = (u["ax1_fl"][0] - u["ax2_fl"][0]) / span / 10.0
    assert 0 < math.degrees(yaw) * 1000 < 60


def test_skids_are_the_lowest_sled_nodes_and_have_no_friction(jbeam):
    rows = [row for row in jbeam["nodes"][1:] if isinstance(row, list)]
    sled = [row for row in rows if row[0].startswith("sled")]
    skids = [row for row in sled if row[4]["frictionCoef"] == 0]
    assert len(skids) == 4
    assert all(row[3] == 0.0 for row in skids)
    assert min(row[3] for row in sled) == 0.0
    assert all(row[4]["frictionCoef"] > 0 for row in rows if row not in skids)


def test_rig_overrides_change_only_the_named_option(model):
    plain = rig.build_rig(model)
    changed = rig.build_rig(model, {"frictionCoef": 2.0})
    a = _modifiers(json.loads(plain.files[RIG_JBEAM])[rig.RIG]["pressureWheels"])
    c = _modifiers(json.loads(changed.files[RIG_JBEAM])[rig.RIG]["pressureWheels"])
    assert c.pop("frictionCoef") == 2.0
    a.pop("frictionCoef")
    assert a == c
    with pytest.raises(KeyError, match="not a pressure-wheel option"):
        rig.build_rig(model, {"frictonCoef": 2.0})


def test_rig_output_is_deterministic_with_lf_endings(model, tirerig):
    assert rig.build_rig(model).files == tirerig.files
    assert all("\r" not in text for text in tirerig.files.values())


def test_lua_params_name_rig_nodes_and_beams(tirerig, jbeam):
    p = tirerig.params
    names = {row[0] for row in jbeam["nodes"][1:] if isinstance(row, list)}
    beams = {row[2].get("name") for row in jbeam["beams"][1:] if isinstance(row, list)}
    assert set(p["sled_nodes"]) <= set(p["frame_nodes"]) <= names
    assert set(p["load_nodes"]) <= names and not set(p["load_nodes"]) & set(p["frame_nodes"])
    assert p["axle_nodes"] == [jbeam["pressureWheels"][-1][3], jbeam["pressureWheels"][-1][4]]
    assert set(p["link_beams"]) <= beams
    assert p["wheel"] == jbeam["pressureWheels"][-1][0]
    skids = {row[0] for row in jbeam["nodes"][1:] if isinstance(row, list) and row[4]["frictionCoef"] == 0}
    assert set(p["ground_nodes"]) == skids and skids <= set(p["frame_nodes"])


# The Lua harness and the runner


def test_the_orion_mod_carries_the_lua_harness(model):
    assert model.files["lua/vehicle/extensions/lhr_orion/tirerig.lua"] == LUA.read_text(encoding="utf-8")


def _lua_list(name):
    text = LUA.read_text(encoding="utf-8")
    block = re.search(rf"local {name} = \{{(.*?)\}}", text, re.S).group(1)
    return re.findall(r'"([a-z0-9_]+)"', block)


def test_lua_point_columns_match_the_runner():
    assert tuple(_lua_list("POINT_COLUMNS")) == runner.POINT_COLUMNS
    assert _lua_list("RAW_COLUMNS")[0] == "t_s"


def test_sweep_params_give_the_lua_every_required_key(tirerig):
    params = runner.sweep_params(tirerig.params, 650.0, 12.0)
    assert set(_lua_list("REQUIRED")) <= set(params)
    assert params["id"] == "tirerig_650N_12mps"
    assert params["points"] == f"{runner.RIG_DIR}/tirerig_650N_12mps.points.csv"


@pytest.mark.parametrize("alphas", [[], [0.0, -1.0], [0.0, 2.0, 1.0]])
def test_sweep_params_reject_bad_slip_angles(tirerig, alphas):
    with pytest.raises(ValueError):
        runner.sweep_params(tirerig.params, 650.0, 12.0, alphas)


def test_sweep_params_reject_an_unknown_control_key(tirerig):
    with pytest.raises(KeyError):
        runner.sweep_params(tirerig.params, 650.0, 12.0, control={"speed_kpp": 1.0})


def test_start_code_loads_the_extension_by_path(tirerig):
    code = runner.start_code(runner.sweep_params(tirerig.params, 650.0, 12.0))
    assert code.startswith('extensions.load([[lhr_orion/tirerig]])')
    assert "extensions.lhr__orion_tirerig.start(jsonDecode(" in code


class SceneClient:
    def __init__(self):
        self.calls = []

    def call(self, tool, **arguments):
        self.calls.append((tool, arguments))
        return "smallgrid|lhr_tirerig" if tool == "run_lua" else ""


def test_rig_backend_places_the_rig_after_a_spawn():
    client = SceneClient()
    runner.RigBackend(client, position=(1.0, 2.0, 0.3), sleep=lambda s: None).prepare("smallgrid", rig.RIG, "base")
    tools = [c[0] for c in client.calls]
    rig_dir = client.calls.index(("make_dir", {"path": runner.RIG_DIR}))
    assert tools.index("spawn") < tools.index("set_position") < rig_dir
    assert client.calls[tools.index("set_position")][1]["pos"] == {"x": 1.0, "y": 2.0, "z": 0.3}
    client = SceneClient()
    runner.RigBackend(client, sleep=lambda s: None).prepare("smallgrid", rig.RIG, "base")
    assert "set_position" not in [c[0] for c in client.calls]


class TinyTech:
    """A stand-in for an open BeamNGpy object, enough for the rig backend's calls."""

    def __init__(self):
        self.lua, self.steps, self.token = [], 0, None
        self.control = types.SimpleNamespace(queue_lua_command=self.queue_lua_command, step=self.step,
                                             pause=lambda: None)
        self.settings = types.SimpleNamespace(get_physics_frequency=lambda: 2000.0, set_deterministic=lambda sps: None)

    def queue_lua_command(self, code, response=False):
        self.lua.append(code)
        if "spawn.safeTeleport" in code:
            return "0.000000|0.000000|0.150000|0.000000|-1.000000|0.000000"
        if "getCurrentLevelIdentifier" in code:
            return "smallgrid|lhr_tirerig"
        if code == "return tostring(lhr_orion_ready)":
            return str(self.token)
        match = re.search(r"lhr_orion_ready = '(\w+)'", code)
        if match:
            self.token = match.group(1)
        return "ok"

    def step(self, count, wait=True):
        self.steps += count


def test_tech_rig_backend_makes_the_rig_folder_after_the_car_is_home():
    tech = TinyTech()
    runner.TechRigBackend(tech).prepare("smallgrid", rig.RIG, "base")
    teleport = next(i for i, code in enumerate(tech.lua) if "spawn.safeTeleport" in code)
    rig_dir = tech.lua.index(f"FS:directoryCreate({runner.lua_string(runner.RIG_DIR)}, true) return 'ok'")
    assert teleport < rig_dir


def test_tech_rig_backend_clears_the_points_and_starts_the_rig_lua(tirerig):
    tech = TinyTech()
    params = runner.sweep_params(rig.lua_params(tirerig.nodes), 650.0, 12.0)
    runner.TechRigBackend(tech).start(params)
    removed, queued = tech.lua[-2:]
    for key in ("status", "csv", "points"):
        assert f"FS:removeFile({runner.lua_string(params[key])})" in removed
    assert runner.lua_string(runner.start_code(params)) in queued


class SteppedRig:
    """Wraps FakeRig with an advance method, as the stepped backend has."""

    def __init__(self, rig_):
        self.rig, self.advanced = rig_, []

    def __getattr__(self, name):
        return getattr(self.rig, name)

    def advance(self, seconds):
        self.advanced.append(seconds)


def test_cli_run_on_tech_rejects_a_position(monkeypatch):
    args = cli.parse_args(["run", "--backend", "beamngpy", "--position", "1", "2", "0.3"])
    with pytest.raises(ValueError, match="--position works only with --backend mcp"):
        cli._backend(args)


def test_cli_run_opens_the_tech_rig_backend_with_its_flags(monkeypatch):
    seen = {}

    def fake_open(**kwargs):
        seen.update(kwargs)
        return "backend"
    monkeypatch.setattr(runner.TechRigBackend, "open", staticmethod(fake_open))
    args = cli.parse_args(["run", "--backend", "beamngpy", "--no-launch", "--port", "25300"])
    assert cli._backend(args) == "backend"
    assert seen == {"port": 25300, "home": None, "user": None, "launch": False, "steps_per_second": 100}


class FakeRig:
    def __init__(self, curves):
        self.curves = curves
        self.files = {}
        self.calls = []

    def prepare(self, level, model, config):
        self.calls.append(("prepare", level, model, config))

    def start(self, params):
        self.calls.append(("start", params["id"]))
        curve = self.curves[params["load_n"]]
        rows = [",".join(runner.POINT_COLUMNS)]
        for i, a in enumerate(curve["alpha_deg"]):
            values = dict.fromkeys(runner.POINT_COLUMNS, 0.0)
            values.update(point=i + 1, alpha_deg=a, alpha_cmd_deg=a, speed_mps=params["speed_mps"],
                          fy_n=curve["fy_n"][i], mz_nm=curve["mz_nm"][i], fz_n=params["load_n"])
            rows.append(",".join(str(values[k]) for k in runner.POINT_COLUMNS))
        self.files[params["points"]] = "\n".join(rows) + "\n"
        self.files[params["csv"]] = "t_s,phase\n0,spinup\n"
        self.files[params["status"]] = json.dumps({"id": params["id"], "state": "done", "written": True})

    def status(self, params):
        return json.loads(self.files[params["status"]])

    def fetch(self, path):
        return self.files[path]


def test_run_loads_writes_a_summary_per_load(tmp_path, pac):
    curves = {}
    for row in pac["loads"]:
        c = ref.sweep(ref.pac_tire(ref.tire_path())[0], row["load_n"], runner.SWEEP_DEG, pac["speed_mps"])
        curves[row["load_n"]] = c
    backend = FakeRig(curves)
    summaries = runner.run_loads(backend, {}, ref.LOADS_N, 12.0, tmp_path,
                                 reference=lambda load: ref.metrics_at(pac, load),
                                 log=lambda text: None, sleep=lambda s: None)
    assert [c[0] for c in backend.calls] == ["prepare", "start"] * 3
    for s in summaries:
        saved = json.loads((tmp_path / f"{s['id']}.summary.json").read_text(encoding="utf-8"))
        assert saved["metrics"].keys() >= set(mt.TOLERANCE_PCT)
        assert saved["fz_mean_n"] == pytest.approx(s["load_n"])
        # The coarse rig grid finds the same metrics as the fine reference grid.
        for row in saved["compare"].values():
            assert row["pass"] and abs(row["error_pct"]) < 1.5
        assert (tmp_path / f"{s['id']}.points.csv").exists() and (tmp_path / f"{s['id']}.csv").exists()
    table = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert table.count("\n") == 2 + 4 * len(ref.LOADS_N)


def test_run_loads_steps_a_stepped_backend_instead_of_sleeping(tmp_path, pac):
    curves = {row["load_n"]: ref.sweep(ref.pac_tire(ref.tire_path())[0], row["load_n"], runner.SWEEP_DEG,
                                       pac["speed_mps"]) for row in pac["loads"]}
    backend = SteppedRig(FakeRig(curves))
    runner.run_loads(backend, {}, ref.LOADS_N, 12.0, tmp_path, log=lambda text: None)
    # One 0.5 s step before each load's first status read, and no real sleep.
    assert backend.advanced == [0.5] * len(ref.LOADS_N)


def test_read_points_names_missing_columns():
    with pytest.raises(runner.DriveError, match="no columns"):
        runner.read_points("point,t_s\n1,0\n")


# Command line


def test_cli_reference_writes_the_curves(tmp_path):
    out = io.StringIO()
    assert cli.main(["reference", "--out", str(tmp_path), "--load", "650"], stdout=out) == 0
    data = json.loads((tmp_path / "reference.json").read_text(encoding="utf-8"))
    assert data["loads"][0]["metrics"]["fy_peak_n"] == pytest.approx(PAC[650.0][0], rel=2e-3)
    assert "| 650 |" in out.getvalue()


def test_cli_generate_writes_the_rig_vehicle(tmp_path):
    report = tmp_path / "report.json"
    assert cli.main(["generate", "--out", str(tmp_path / "mod"), "--set", "pressurePSI=14",
                     "--report", str(report)], stdout=io.StringIO()) == 0
    jb = json.loads((tmp_path / "mod" / RIG_JBEAM).read_text(encoding="utf-8"))[rig.RIG]
    assert _modifiers(jb["pressureWheels"])["pressurePSI"] == 14
    assert json.loads(report.read_text(encoding="utf-8"))["options"]["pressurePSI"] == 14
    assert (tmp_path / "mod" / f"vehicles/{rig.RIG}/info.json").exists()


@pytest.mark.parametrize(("tire", "drag"), [(None, b.AIR_TIRE_DRAG_COEF), ("air", b.AIR_TIRE_DRAG_COEF),
                                          ("airless", 0)])
def test_cli_generate_puts_the_chosen_tire_part_on_the_rig(tmp_path, tire, drag):
    args = ["generate", "--out", str(tmp_path / "mod")] + (["--tire", tire] if tire else [])
    assert cli.main(args, stdout=io.StringIO()) == 0
    jb = json.loads((tmp_path / "mod" / RIG_JBEAM).read_text(encoding="utf-8"))[rig.RIG]
    # dragCoef 0 turns the tire air off in the game.
    assert _modifiers(jb["pressureWheels"])["dragCoef"] == drag


def test_cli_run_dry_run_prints_one_sweep_per_load():
    out = io.StringIO()
    assert cli.main(["run", "--dry-run", "--load", "300", "--load", "1100", "--control", "speed_kp=8"], stdout=out) == 0
    runs = json.loads(out.getvalue())
    assert [r["load_n"] for r in runs] == [300.0, 1100.0]
    assert runs[0]["speed_mps"] == 12.0 and runs[0]["speed_kp"] == 8
