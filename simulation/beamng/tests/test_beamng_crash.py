import json
import math

import numpy as np
import pytest

from beamng import paths
from beamng.drive import abuse, backend as be, cli, crash as check, maneuvers
from beamng.generator import build as b
from beamng.generator import crash, jbeam_doc
from beamng.mesh import cones as cone_geometry

JBEAM = f"vehicles/{paths.VEHICLE}/{paths.VEHICLE}.jbeam"
G = 9.80665


@pytest.fixture(scope="module")
def model():
    return b.build(with_meshes=False)


@pytest.fixture(scope="module")
def frame_model():
    return b.build(with_meshes=False, chassis="frame")


def _part(model):
    return json.loads(model.files[JBEAM])[paths.VEHICLE]


def _rows(section):
    header, out, mods = section[0], [], {}
    for row in section[1:]:
        if isinstance(row, dict):
            mods.update(row)
            continue
        opts = dict(mods)
        if len(row) > len(header) and isinstance(row[len(header)], dict):
            opts.update(row[len(header)])
        out.append((row[:len(header)], opts))
    return out


# Generator


def test_every_threshold_stays_well_above_the_normal_driving_peak():
    # The peaks come from the crash logs of the 22 abuse runs. A beam that yields or breaks in normal driving would
    # change the car.
    peaks = {k: v["force_n"] for k, v in crash.normal_peaks()["peaks_n"].items()}
    assert crash.LINK_STRENGTH["front"] >= crash.NORMAL_MARGIN * peaks["link_front"]
    assert crash.LINK_STRENGTH["rear"] >= crash.NORMAL_MARGIN * peaks["link_rear"]
    assert crash.FRAME_YIELD >= crash.NORMAL_MARGIN * peaks["frame"]
    assert crash.SHELL_STRENGTH >= crash.NORMAL_MARGIN * peaks["shell_mount"]
    # The panel corners weigh more than the others, so their peaks come from a model with them.
    panel = {k: v["force_n"] for k, v in crash.normal_peaks()["peaks_panel_n"].items()}
    assert crash.PANEL_STRENGTH >= crash.NORMAL_MARGIN * max(panel["mount"], peaks["shell_mount"])
    assert crash.PANEL_YIELD >= crash.NORMAL_MARGIN * max(panel["inner"], peaks["shell_inner"])
    # A panel bends before it breaks off.
    assert crash.PANEL_YIELD < crash.PANEL_STRENGTH
    bars = crash.normal_peaks()["peaks_torsion"]
    assert crash.ARB_BREAK_RAD >= crash.NORMAL_MARGIN * bars["arb"]["angle_rad"]
    assert crash.KINGPIN_BAR_STRENGTH >= crash.NORMAL_MARGIN * bars["kingpin"]["torque_nm"]


def test_each_corner_breaks_off_as_one_group(model):
    for c in ("fl", "fr", "rl", "rr"):
        group = crash.CORNER_GROUP.format(c)
        members = [x for x in model.beams if x.crash.get("breakGroup") == group]
        kinds = {x.kind for x in members}
        assert {"link", "spring", "damper", "bumpstop"} <= kinds
        assert ("hydro" in kinds and "steerstop" in kinds) == c.startswith("f")
        # Only the links break by force. The others go with them.
        for x in members:
            assert x.a.endswith(c) and x.b.endswith(c)
            assert ("beamStrength" in x.crash) == (x.kind == "link")
        axle = "front" if c.startswith("f") else "rear"
        assert {x.crash["beamStrength"] for x in members if x.kind == "link"} == {crash.LINK_STRENGTH[axle]}
    # Every wishbone leg, pivot link and toe link of a corner is in it.
    assert all(x.crash.get("breakGroup") for x in model.beams if x.kind == "link")


def test_the_frame_yields_and_the_rest_of_the_structure_holds(model):
    frame = set(model.derived["frame_nodes"])
    for x in model.beams:
        on_frame = x.a in frame or x.b in frame
        if x.kind in ("tube", "joint") or (x.kind == "mount" and on_frame):
            assert x.crash == {"beamDeform": crash.FRAME_YIELD}
        elif x.kind in ("core", "tab", "section", "upright", "cockpit"):
            assert x.crash == {}, (x.a, x.b, x.kind)


def test_shell_boxes_come_off_whole_and_touch_only_at_their_leading_corners(model):
    for name, box in b.shell_boxes().items():
        corners = b.shell_nodes(model.nodes, name)
        mounts = [x for x in model.beams if x.kind == "shell" and (x.a in corners) != (x.b in corners)]
        assert {x.crash.get("breakGroup") for x in mounts} == {crash.SHELL_GROUP.format(name)}
        panel = name in crash.PANELS
        assert {x.crash.get("beamStrength") for x in mounts} == {crash.PANEL_STRENGTH if panel else crash.SHELL_STRENGTH}
        inner = [x for x in model.beams if x.a in corners and x.b in corners]
        assert all(x.crash == ({"beamDeform": crash.PANEL_YIELD} if panel else {}) for x in inner)
        for n in corners:
            assert model.nodes[n].mass == (crash.PANEL_NODE_WEIGHT if panel else b.SHELL_NODE_WEIGHT)
            assert model.nodes[n].groups == [crash.PANEL_GROUP.format(name)]
        hi = np.array(box["max"], float)
        touching = [n for n in corners if model.nodes[n].collision]
        if name not in crash.SHELL_COLLIDING:
            assert touching == []
            continue
        assert touching
        for n in touching:
            p = model.nodes[n].pos
            assert p[0] >= hi[0] or "max_x" not in crash.SHELL_COLLIDING[name]
            assert p[2] >= hi[2] or "max_z" not in crash.SHELL_COLLIDING[name]
        # Cones reach only the corners below their tip, so the nose touches them with its faces alone.
        if name == "nose":
            tip = cone_geometry.load_cone_geometry().CONE_SPECS["orange_large"].height_m
            assert min(model.nodes[n].pos[2] for n in touching) > tip
        # A cone on the centre line meets no touching wing corner.
        if name.startswith("front_wing"):
            assert [abs(model.nodes[n].pos[1]) for n in touching] == [max(abs(box["min"][1]), abs(box["max"][1]))]
        # Corners that can touch the ground in normal driving stay out of collisions.
        assert min(model.nodes[n].pos[2] for n in touching) > 0.15


def test_ia_sits_ahead_of_the_bulkhead_and_crushes_at_the_set_force(model):
    ia = sorted(n for n in model.nodes if crash.is_ia(n))
    assert len(ia) == 4
    frame_front = max(model.nodes[n].pos[0] for n in model.derived["frame_nodes"])
    for n in ia:
        node = model.nodes[n]
        assert node.pos[0] == pytest.approx(frame_front + crash.IA_LENGTH)
        assert node.mass == crash.IA_NODE_WEIGHT and node.collision is True
    crush = [x for x in model.beams if x.kind == "ia_crush"]
    assert len(crush) == 4 * crash.IA_ANCHORS
    total = 0.0
    for x in crush:
        d = model.nodes[x.b].pos - model.nodes[x.a].pos
        total += x.crash["beamDeform"] * abs(d[0]) / np.linalg.norm(d)
        assert x.b in model.derived["carrier_nodes"]
    assert total == pytest.approx(crash.IA_CRUSH, rel=1e-9)
    assert all(x.crash == {} for x in model.beams if x.kind == "ia_face")
    # The IA nodes ring at IA_OMEGA on their own beams, below the model's cap.
    for n in ia:
        load = sum(x.spring for x in model.beams if n in (x.a, x.b))
        assert math.sqrt(load / model.nodes[n].mass) == pytest.approx(crash.IA_OMEGA, rel=1e-9)
    omega, _ = b.structure_frequency(model.nodes, model.beams)
    assert omega <= b.OMEGA_STRUCT * (1 + 1e-9)


def test_ia_crush_force_meets_the_fsae_test_on_paper():
    # 300 kg at 7.0 m/s: at most 20 g mean, at least 7350 J inside the block's length.
    mass, speed = 300.0, 7.0
    assert crash.IA_CRUSH / (mass * G) <= 20.0
    assert crash.IA_CRUSH * crash.IA_LENGTH >= 0.5 * mass * speed ** 2


def test_jbeam_writes_the_crash_options(model):
    part = _part(model)
    beams = _rows(part["beams"])
    links = [o for _, o in beams if o.get("breakGroup", "").startswith("lhr_orion_corner_")]
    assert links and all(o["beamDeform"] == "FLT_MAX" for o in links)
    assert any(o.get("beamStrength") == crash.LINK_STRENGTH["front"] for o in links)
    assert any(o.get("beamDeform") == crash.FRAME_YIELD for _, o in beams)
    tie_rods = [o for _, o in _rows(part["hydros"])]
    assert {o["breakGroup"] for o in tie_rods} == {"lhr_orion_corner_fl", "lhr_orion_corner_fr"}
    bars = {o["name"]: o for _, o in _rows(part["torsionbars"])}
    assert bars["arb_front"]["strength"] == pytest.approx(
        model.derived["suspension"]["front"]["arb_spring"] * crash.ARB_BREAK_RAD, rel=1e-6)
    kingpin = [o for n, o in bars.items() if n.startswith("kingpin_")]
    assert len(kingpin) == 16
    assert all(o["strength"] == crash.KINGPIN_BAR_STRENGTH and o["breakGroup"].startswith("lhr_orion_corner_")
               for o in kingpin)


def test_frame_variant_has_no_crash_behaviour(frame_model):
    assert not any(crash.is_ia(n) for n in frame_model.nodes)
    assert all(x.crash == {} for x in frame_model.beams)
    bars = _rows(_part(frame_model)["torsionbars"])
    assert all(o["strength"] == "FLT_MAX" for _, o in bars)


def test_crash_beams_stay_inside_the_node_budget(model):
    load = b.node_spring_load(model.nodes, [x for x in model.beams if x.kind != "steerstop"])
    for name, extra in b.torsion_loads(model.nodes, model.derived["kingpin_dampers"]).items():
        load[name] += extra
    for n in (n for n in model.nodes if crash.is_ia(n)):
        assert load[n] <= model.nodes[n].mass * b.OMEGA_MAX ** 2


# Crash runs


def test_crash_suite_covers_walls_a_car_into_the_side_a_parked_car_and_a_ramp():
    runs = {r.id: r for r in maneuvers.crash()}
    steer = {f"crash-steer-{s}" for s in ("0mps", "0mps-thr50", "1mps", "2mps", "2mps-coast")}
    assert set(runs) == {"crash-ia-7mps", "crash-wall-10mps", "crash-wall-20mps", "crash-wall-30mps",
                         "crash-wall45-20mps", "crash-offset-left-15mps", "crash-parked-20mps", "crash-ramp-20mps",
                         "crash-side-15mps", "crash-cone-small-15mps", "crash-cone-large-20mps",
                         "crash-cones-20mps"} | steer
    for r in runs.values():
        p = r.params
        assert p["maneuver"] == "crash" and p["log_hz"] == maneuvers.CRASH_LOG_HZ
        assert p["crash_log"]["path"].endswith(f"{r.id}.crashlog.json")
        assert bool(p.get("crash")) == (r.id not in steer)
    # The lock-to-lock runs swing the handwheel from lock to lock at walking pace, with no target.
    for rid in steer:
        p = runs[rid].params
        assert p["steer"]["mode"] == "sine" and p["steer"]["lock_fraction"] == 1.0
        assert p["speed"]["target_mps"] <= 2.0
        assert p["duration_s"] > p["steer"]["start_s"] + p["steer"]["cycles"] / p["steer"]["freq_hz"]
    assert runs["crash-steer-0mps-thr50"].params["pedals"][0]["throttle"] == 0.5
    assert runs["crash-steer-2mps-coast"].params["pedals"][0]["throttle"] == 0.0
    assert runs["crash-wall45-20mps"].params["crash"]["targets"][0]["yaw_deg"] == 45.0
    assert runs["crash-ramp-20mps"].params["crash"]["targets"][0]["kind"] == "ramp"
    # The offset wall's inner edge stands left of the centre line, inside the left half of the front wing.
    wall = runs["crash-offset-left-15mps"].params["crash"]["targets"][0]
    edge = wall["left_m"] - wall["width_m"] / 2
    left_wing = b.shell_boxes()["front_wing_left"]
    assert 0 < edge < left_wing["max"][1] and edge > b.shell_boxes()["nose"]["max"][1]
    # The single cones stand on the centre line, where a cone tore the nose or a wing half off before.
    for rid, size in (("crash-cone-small-15mps", "small"), ("crash-cone-large-20mps", "large")):
        (cone,) = runs[rid].params["crash"]["targets"]
        assert cone["model"] == be.VEHICLE_CONE and cone["config"].endswith(f"orange_{size}.pc")
        assert cone["left_m"] == 0.0
    # The cone line hits every spot of the front at a steady speed: the centre, the middle of each wing half and each
    # endplate. The car coasts only past the last cone.
    line = runs["crash-cones-20mps"].params
    cones = line["crash"]["targets"]
    assert {c["left_m"] for c in cones} == {0.0, 0.35, -0.35, 0.66, -0.66}
    wing = b.shell_boxes()["front_wing_left"]
    assert all(abs(c["left_m"]) <= wing["max"][1] for c in cones)
    assert {c["config"].rpartition("_")[2] for c in cones} == {"small.pc", "large.pc"}
    gaps = np.diff([c["ahead_m"] for c in cones])
    assert np.all(gaps >= 10.0)
    assert line["coast_at_m"] > cones[-1]["ahead_m"]
    parked = runs["crash-parked-20mps"].params["crash"]["targets"][0]
    assert parked["kind"] == "vehicle" and parked["parked"] is True
    side = runs["crash-side-15mps"].params
    assert side["speed"]["target_mps"] == 0.0 and side["parking_brake"] is True
    striker = side["crash"]["striker"]["params"]
    assert striker["speed"]["target_mps"] == maneuvers.CRASH_SIDE_SPEED_MPS and "crash" not in striker


def test_crash_targets_stand_beyond_the_speed_ramp_and_the_car_coasts_into_them():
    reach = maneuvers.crash_geometry()["nose_m"]
    for r in maneuvers.crash():
        p = r.params
        if "coast_at_m" not in p or p["speed"]["target_mps"] == 0:
            continue
        v = p["speed"]["target_mps"]
        ramp = v ** 2 / (2 * p["speed"]["accel_limit_mps2"])
        ahead = p["crash"]["targets"][0]["ahead_m"]
        # The car reaches its speed and holds it for the lead before the first target.
        assert ahead - reach > ramp + v * (p["settle_s"] + maneuvers.CRASH_LEAD_S)
        assert p["coast_at_m"] > ramp + v * (p["settle_s"] + maneuvers.CRASH_LEAD_S)
        if len(p["crash"]["targets"]) == 1:
            assert p["coast_at_m"] < ahead - min(reach, maneuvers.crash_geometry()["front_axle_m"])
        assert p["after_coast_s"] >= maneuvers.CRASH_AFTER_S


def test_crash_only_picks_runs_and_rejects_unknown_ids():
    assert [r.id for r in maneuvers.crash(only=["crash-ia-7mps"])] == ["crash-ia-7mps"]
    with pytest.raises(ValueError):
        maneuvers.crash(only=["crash-nope"])


def test_lua_runner_and_crash_log_know_the_crash_parameters():
    lua = (paths.BEAMNG / "lua" / "vehicle" / "extensions" / "lhr_orion" / "maneuver.lua").read_text(encoding="utf-8")
    for key in ("p.coast_at_m", "p.after_coast_s", "params.crash_log", "st.amplitude_deg or (st.lock_fraction", "lhr_orion/crashlog", "run.crashlog.stop",
                "run.crashlog.write", "params.parking_brake"):
        assert key in lua, key
    log = (paths.BEAMNG / "lua" / "vehicle" / "extensions" / "lhr_orion" / "crashlog.lua").read_text(encoding="utf-8")
    for key in ("getBeamStress", "onBeamBroke", "freeze_mps", "pos0", "pos1", "M.step", "M.stop", "M.write",
                "getTorsionbarAngle", "torsionbarIsBroken", "torsionbars = bars"):
        assert key in log, key
    ge = (paths.BEAMNG / "lua" / "ge" / "extensions" / "lhr_orion" / "crash.lua").read_text(encoding="utf-8")
    for key in ("createCube", "createRamp", "spawnNewVehicle", "reloadCollision", "onInstabilityDetected", "M.place",
                "M.clear", "M.command", "castRayStatic"):
        assert key in ge, key
    files = b.build(with_meshes=False).files
    assert "lua/ge/extensions/lhr_orion/crash.lua" in files
    assert "lua/vehicle/extensions/lhr_orion/crashlog.lua" in files


class CrashBackend:
    def __init__(self, fail=False):
        self.calls, self.fail, self.files = [], fail, {}

    def place_crash(self, spec):
        self.calls.append(("place", spec))
        return {"targets": [{"kind": t["kind"], "id": 7 + i} for i, t in enumerate(spec["targets"])], "rays": []}

    def start_striker(self, vid, params):
        self.calls.append(("striker", vid, params["id"]))

    def clear_crash(self):
        self.calls.append(("clear",))
        return {"vehicles": [], "instability": []}

    def instability(self, clear):
        return 0

    def start(self, params):
        self.calls.append(("start", params["id"]))
        self.files[params["status"]] = json.dumps({"id": params["id"], "state": "failed" if self.fail else "done",
                                                   "written": True, "rows": 2, "message": "m"})
        self.files[params["csv"]] = "t_s,phase\n0,maneuver\n"
        self.files[params["crash_log"]["path"]] = '{"state": "done"}'
        striker = params.get("crash", {}).get("striker")
        if striker:
            self.files[striker["params"]["csv"]] = "t_s,phase\n0,maneuver\n"

    def status(self, params):
        return json.loads(self.files.get(params["status"], "null"))

    def fetch(self, path):
        return self.files.get(path, "")


@pytest.mark.parametrize("fail", [False, True])
def test_run_maneuver_places_the_targets_starts_the_striker_and_clears_them(tmp_path, fail):
    params = maneuvers.crash(only=["crash-side-15mps"])[0].params
    backend = CrashBackend(fail)
    run = lambda: be.run_maneuver(backend, params, tmp_path, {"maneuver": "crash"}, sleep=lambda s: None)  # noqa: E731
    if fail:
        with pytest.raises(be.DriveError):
            run()
    else:
        run()
    kinds = [c[0] for c in backend.calls]
    assert kinds == ["place", "striker", "start", "clear"]
    assert backend.calls[1][1] == 7
    record = json.loads((tmp_path / "crash-side-15mps.json").read_text(encoding="utf-8"))
    assert record["crash"]["placed"]["targets"][0]["id"] == 7 and record["crash"]["end"]["vehicles"] == []
    assert (tmp_path / "crash-side-15mps.crashlog.json").is_file()
    assert (tmp_path / "crash-side-15mps.striker.csv").is_file()


class PlaceFailsBackend(CrashBackend):
    def place_crash(self, spec):
        # The game spawned the first target and then failed on the next one.
        self.calls.append(("place", spec))
        raise be.DriveError("the crash targets were not placed: no ground")


class FetchFailsBackend(CrashBackend):
    def fetch(self, path):
        if not path.endswith(".crashlog.json"):
            return super().fetch(path)
        self.calls.append(("fetch", path))
        raise be.DriveError("the game closed the connection")


def test_run_maneuver_clears_the_targets_when_their_placement_fails(tmp_path):
    params = maneuvers.crash(only=["crash-wall-10mps"])[0].params
    backend = PlaceFailsBackend()
    with pytest.raises(be.DriveError, match="no ground"):
        be.run_maneuver(backend, params, tmp_path, {"maneuver": "crash"}, sleep=lambda s: None)
    # The walls that the game placed before the failure must not stay in the level for the next run.
    assert [c[0] for c in backend.calls] == ["place", "clear"]


@pytest.mark.parametrize("fail", [False, True])
def test_run_maneuver_clears_the_targets_when_the_crash_log_fetch_fails(tmp_path, fail):
    params = maneuvers.crash(only=["crash-wall-10mps"])[0].params
    backend = FetchFailsBackend(fail)
    with pytest.raises(be.DriveError) as caught:
        be.run_maneuver(backend, params, tmp_path, {"maneuver": "crash"}, sleep=lambda s: None)
    assert [c[0] for c in backend.calls] == ["place", "start", "fetch", "clear"]
    record = json.loads((tmp_path / "crash-wall-10mps.json").read_text(encoding="utf-8"))
    assert record["crash"]["end"]["vehicles"] == []
    if fail:
        # The run's own error stays, and the fetch error is a note on it.
        assert "closed the connection" not in str(caught.value)
        assert any("closed the connection" in note for note in getattr(caught.value, "__notes__", []))
    else:
        assert "closed the connection" in str(caught.value)


def test_cli_crash_log_flag_adds_the_log_to_every_run(tmp_path, capsys):
    assert cli.main(["abuse", "--only", "abuse-launch-lock", "--crash-log", "--dry-run"]) == 0
    runs = json.loads(capsys.readouterr().out)
    assert runs[0]["params"]["crash_log"]["path"].endswith("abuse-launch-lock.crashlog.json")
    assert cli.main(["crash", "--only", "crash-ia-7mps", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["params"]["log_hz"] == maneuvers.CRASH_LOG_HZ


def test_abuse_summary_skips_the_crash_logs(tmp_path):
    (tmp_path / "abuse-launch-lock.json").write_text(json.dumps({"id": "abuse-launch-lock", "status": {}}))
    (tmp_path / "abuse-launch-lock.crashlog.json").write_text("{}")
    assert [r["id"] for r in abuse.summarize(tmp_path, 33.6)] == ["abuse-launch-lock"]


# Crash check


def test_impact_measures_a_constant_deceleration_pulse_and_its_rebound():
    t = np.arange(0, 2, 0.001)
    v0, a, rebound = 10.0, 20 * G, 0.3
    t_hit, t_stop = 1.0, 1.0 + v0 * (1 + rebound) / a
    v = np.where(t < t_hit, v0, np.where(t < t_stop, v0 - a * (t - t_hit), -rebound * v0))
    hit = check.impact(t, v)
    assert hit["speed_in_mps"] == pytest.approx(v0, rel=0.01)
    assert hit["mean_g"] == pytest.approx(20, rel=0.1)
    assert hit["rebound"] == pytest.approx(rebound, rel=0.02)
    # The chassis moves on v0^2 / 2a until it stops.
    assert hit["crush_m"] == pytest.approx(v0 ** 2 / (2 * a), rel=0.1)
    assert check.impact(t, np.full_like(t, 10.0)) is None


def test_impact_counts_a_side_hit():
    t = np.arange(0, 2, 0.001)
    side = np.where(t < 1.0, 0.0, np.minimum((t - 1.0) * 10 * G, 6.0))
    hit = check.impact(t, np.zeros_like(t), side)
    assert hit["mean_g"] == pytest.approx(10, rel=0.1) and hit["peak_g"] == pytest.approx(10, rel=0.2)


def test_displacements_follow_the_chassis_and_find_parts_that_came_off():
    rng = np.random.default_rng(1)
    pos0 = {f"pay{i}": rng.normal(size=3).tolist() for i in range(8)}
    pos0.update({"sh_nose_0": [2.0, 0.0, 0.5], "uo_fl": [1.0, 0.6, 0.3], "#12": [1.0, 0.7, 0.2]})
    turn = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    pos1 = {n: (turn @ np.array(p) + [5.0, 1.0, 0.0]).tolist() for n, p in pos0.items()}
    pos1["sh_nose_0"] = (turn @ np.array([2.0, 0.0, 1.5]) + [5.0, 1.0, 0.0]).tolist()
    moved = check.displacements(pos0, pos1, [f"pay{i}" for i in range(8)])
    assert moved["uo_fl"] == pytest.approx(0.0, abs=1e-9)
    assert moved["sh_nose_0"] == pytest.approx(1.0)
    record = {"id": "crash-x", "status": {"state": "done"}, "instability_events": 0}
    log = {"nodes": [[n, 1.0, 5.0, 0.0] for n in pos0], "pos0": pos0, "pos1": pos1, "broken": {}, "diverged": {}}
    res = check.evaluate({}, record, log)
    assert res["detached"] == ["shell"] and res["explodes"] is False and res["beams_broken"] == 0
    assert [check.part_of(n) for n in ("cam", "lhr_pedals_x", "f01l", "ia0", "lo_fl", "#3")] == \
        ["camera", "props", "frame", "ia", "corner_fl", "tire"]


def test_a_run_with_an_instability_explodes():
    res = check.evaluate({}, {"id": "crash-x", "status": {}, "instability_events": 1}, None)
    assert res["explodes"] is True


def test_a_corner_that_breaks_off_takes_its_torsion_bars_and_its_wheel_with_it(model):
    # The game breaks the beams of a group but not its torsion bars, and a kingpin bar between the chassis and a free
    # corner diverged in the side hit. A broken axle beam frees the wheel from the powertrain and the brakes.
    part = _part(model)
    assert [jbeam_doc.CRASH_CONTROLLER, {"name": jbeam_doc.CRASH_NAME}] in part["controller"]
    groups = part[jbeam_doc.CRASH_NAME]["barGroups"]
    bars = {o["name"] for _, o in _rows(part["torsionbars"])}
    assert set(groups) == bars
    assert groups["arb_front"] == ["lhr_orion_corner_fl", "lhr_orion_corner_fr"]
    for name, g in groups.items():
        if name.startswith("kingpin_"):
            assert g == [crash.CORNER_GROUP.format(name[-2:])]
    tires = json.loads(model.files[JBEAM])[jbeam_doc.TIRE_PART]["pressureWheels"]
    springs = {x.options.get("name"): x.crash.get("breakGroup") for x in model.beams if x.kind == "spring"}
    for row in (r for r in tires[1:] if isinstance(r, list)):
        (axle_beam,) = row[-1]["axleBeams"]
        assert springs[axle_beam] == crash.CORNER_GROUP.format(row[0].lower())
    lua = (paths.BEAMNG / "lua" / "vehicle" / "controller" / "lhr_orion" / "crash.lua").read_text(encoding="utf-8")
    for key in ("M.beamBroken = beamBroken", "setTorsionbarSpringDamp(cid, 0, 0)", "jbeamData.barGroups", "M.reset"):
        assert key in lua, key


def test_each_panel_mesh_rides_on_its_own_box_and_the_frame_variant_keeps_it_on_the_chassis(model, frame_model,
                                                                                         tmp_path):
    template = json.loads((paths.BEAMNG / "mesh" / "meshes.json").read_text(encoding="utf-8"))
    panels = [m for m in template["meshes"] if any(g.startswith(crash.PANEL_GROUP.format("")) for g in m["groups"])]
    # The Blender build makes these GLBs. The lhr_vehicle parts do not have them, so they are optional.
    assert {m["mesh"] for m in panels} == {"lhr_orion_front_wing_left", "lhr_orion_front_wing_right",
                                           "lhr_orion_rear_wing", "lhr_orion_nosecone"}
    assert all(m.get("optional") for m in panels)
    boxes = {g[len(crash.PANEL_GROUP.format("")):] for m in panels for g in m["groups"]
             if g.startswith(crash.PANEL_GROUP.format(""))}
    assert boxes == set(crash.PANELS)
    for m in panels:
        (tmp_path / m["source"]).write_bytes(b"")
    spec = tmp_path / "meshes.json"
    spec.write_text(json.dumps({**template, "source_dir": str(tmp_path), "meshes": panels}), encoding="utf-8")
    with_shell = {r[0]: r[1] for r in jbeam_doc._flexbodies(spec)[1:]}
    without = {r[0]: r[1] for r in jbeam_doc._flexbodies(spec, panels=False)[1:]}
    assert with_shell["lhr_orion_front_wing_left"] == [crash.PANEL_GROUP.format("front_wing_left")]
    assert with_shell["lhr_orion_front_wing_right"] == [crash.PANEL_GROUP.format("front_wing_right")]
    # The nosecone runs back to the main hoop: its front rides on the nose box, its back on the chassis.
    assert with_shell["lhr_orion_nosecone"] == [crash.PANEL_GROUP.format("nose"), b.CHASSIS_GROUP]
    assert all(g == [b.CHASSIS_GROUP] for g in without.values())
    groups = {g for n in model.nodes.values() for g in n.groups}
    assert {g for gs in with_shell.values() for g in gs} <= groups
    assert not any(g.startswith(crash.PANEL_GROUP.format("")) for n in frame_model.nodes.values() for g in n.groups)


def test_front_wing_halves_are_groups_of_their_own_in_the_blender_build():
    from beamng.mesh.blend import rules as R
    rules_path = paths.BEAMNG / "mesh" / "blend" / "part_rules.json"
    data = json.loads(rules_path.read_text(encoding="utf-8"))
    template = json.loads((paths.BEAMNG / "mesh" / "meshes.json").read_text(encoding="utf-8"))
    cockpit_template = json.loads((paths.BEAMNG / "mesh" / "cockpit_meshes.json").read_text(encoding="utf-8"))
    rules = R.load_rules(rules_path, R.merged_template(template, cockpit_template))
    ids = [r.id for r in rules.rules]
    # The wing and nosecone rules come before the rule that puts the other aero parts in the body.
    assert ids.index("front_wing") < ids.index("aero") and ids.index("rear_wing") < ids.index("aero")
    assert ids.index("nosecone") < ids.index("aero") and ids.index("rear_wing_internals") < ids.index("rear_wing")
    assert {c: rules.group_for("front_wing_{corner}", c) for c in ("fl", "fr", "rl", "rr")} == {
        "fl": "front_wing_left", "fr": "front_wing_right", "rl": "front_wing_left", "rr": "front_wing_right"}
    assert data["aliases"]["front_wing_fl"] == "front_wing_left"
