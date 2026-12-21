import io
import json
import math

import numpy as np
import pytest

from beamng import paths
from beamng.drive import abuse, backend as be, cli, crash as check, maneuvers
from beamng.generator import build as b
from beamng.generator import crash, jbeam_doc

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
        # A cone on the centre line meets no touching wing corner.
        if name.startswith("front_wing"):
            assert [abs(model.nodes[n].pos[1]) for n in touching] == [max(abs(box["min"][1]), abs(box["max"][1]))]
        # Corners that can touch the ground in normal driving stay out of collisions.
        assert min(model.nodes[n].pos[2] for n in touching) > 0.15


def test_the_colliding_shell_corners_are_the_leading_ones(model):
    touching = {name: sorted(n for n in b.shell_nodes(model.nodes, name) if model.nodes[n].collision)
                for name in b.shell_boxes()}
    # All four front corners of the nose touch, the lower two too: a low cone meets them first.
    assert touching == {"nose": ["sh_nose_4", "sh_nose_5", "sh_nose_6", "sh_nose_7"],
                        "front_wing_left": ["sh_front_wing_left_7"], "front_wing_right": ["sh_front_wing_right_5"],
                        "rear_wing": ["sh_rear_wing_1", "sh_rear_wing_3", "sh_rear_wing_5", "sh_rear_wing_7"],
                        "sidepod_left": [], "sidepod_right": [], "undertray": []}
    nose = b.shell_boxes()["nose"]
    assert sorted({round(model.nodes[n].pos[2], 3) for n in touching["nose"]}) == [nose["min"][2], nose["max"][2]]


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
    rear = model.derived["suspension"]["rear"]["arb_spring"]
    assert bars["arb_rear"]["strength"] == pytest.approx(rear * crash.ARB_BREAK_RAD, rel=1e-6)
    # The tuning menu scales the front bar from 1x to 3x. It must still break at ARB_BREAK_RAD of twist.
    for scale in (b.FRONT_ARB_SCALE, 3.0):
        strength, spring = (_scaled(bars["arb_front"][k], scale) for k in ("strength", "spring"))
        assert strength / spring == pytest.approx(crash.ARB_BREAK_RAD, rel=1e-5)
    assert _scaled(bars["arb_front"]["spring"], 1.0) == pytest.approx(
        model.derived["suspension"]["front"]["arb_spring"], rel=1e-5)
    kingpin = [o for n, o in bars.items() if n.startswith("kingpin_")]
    assert len(kingpin) == 16
    assert all(o["strength"] == crash.KINGPIN_BAR_STRENGTH and o["breakGroup"].startswith("lhr_orion_corner_")
               for o in kingpin)


def _scaled(value, scale):
    factor, _, variable = value.removeprefix("$=").partition("*")
    assert variable == jbeam_doc.FRONT_ARB_VARIABLE
    return float(factor) * scale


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
    # The single cones stand on the centre line, where a cone can tear the nose or a wing half off.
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
                "run.crashlog.write", "params.parking_brake", "crash_log_error = run.crashlogError"):
        assert key in lua, key
    log = (paths.BEAMNG / "lua" / "vehicle" / "extensions" / "lhr_orion" / "crashlog.lua").read_text(encoding="utf-8")
    for key in ("getBeamStress", "onBeamBroke", "freeze_mps", "pos0", "pos1", "M.step", "M.stop", "M.write",
                "getTorsionbarAngle", "torsionbarIsBroken", "torsionbars = bars",
                "local where = rec.ringPositions and {} or nil"):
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


class NoLogBackend(CrashBackend):
    def start(self, params):
        # The run times out before the game writes its crash log and the striker's CSV.
        super().start(params)
        self.files.pop(params["crash_log"]["path"])
        self.files.pop(params["crash"]["striker"]["params"]["csv"])


def test_a_run_that_writes_no_crash_log_keeps_no_copy_of_the_last_one(tmp_path):
    params = maneuvers.crash(only=["crash-side-15mps"])[0].params
    be.run_maneuver(CrashBackend(), params, tmp_path, {"maneuver": "crash"}, sleep=lambda s: None)
    assert (tmp_path / "crash-side-15mps.crashlog.json").is_file()
    be.run_maneuver(NoLogBackend(), params, tmp_path, {"maneuver": "crash"}, sleep=lambda s: None)
    assert not (tmp_path / "crash-side-15mps.crashlog.json").exists()
    assert not (tmp_path / "crash-side-15mps.striker.csv").exists()


class PlaceFailsOnRepeatBackend(CrashBackend):
    def __init__(self):
        super().__init__()
        self.placed = 0

    def remove_files(self, paths):
        for path in paths:
            self.files.pop(path, None)

    def place_crash(self, spec):
        self.placed += 1
        if self.placed > 1:
            raise be.DriveError("the crash targets were not placed: no ground")
        return super().place_crash(spec)


def test_a_run_whose_placement_fails_copies_no_crash_files_of_the_last_run(tmp_path):
    params = maneuvers.crash(only=["crash-side-15mps"])[0].params
    backend = PlaceFailsOnRepeatBackend()
    be.run_maneuver(backend, params, tmp_path, {"maneuver": "crash"}, sleep=lambda s: None)
    assert (tmp_path / "crash-side-15mps.crashlog.json").is_file()
    with pytest.raises(be.DriveError, match="no ground"):
        be.run_maneuver(backend, params, tmp_path, {"maneuver": "crash"}, sleep=lambda s: None)
    assert not (tmp_path / "crash-side-15mps.crashlog.json").exists()
    assert not (tmp_path / "crash-side-15mps.striker.csv").exists()


def test_crash_outputs_name_the_crash_log_and_the_striker_files():
    params = maneuvers.crash(only=["crash-side-15mps"])[0].params
    striker = params["crash"]["striker"]["params"]
    assert be.crash_outputs(params) == [params["crash_log"]["path"], striker["status"], striker["csv"]]
    assert be.crash_outputs({"status": "s", "csv": "c"}) == []


def test_remove_files_deletes_each_path_in_the_game():
    backend = LuaBackend("ok")
    backend.remove_files(["a.json", "b.csv"])
    assert backend.code == [f"FS:removeFile({be.lua_string('a.json')}) FS:removeFile({be.lua_string('b.csv')}) "
                            "return 'ok'"]
    with pytest.raises(be.DriveError, match="could not delete a.json in the game: no FS"):
        LuaBackend("no FS").remove_files(["a.json"])


def test_run_outputs_name_the_crash_log_of_a_run_that_has_one():
    params = maneuvers.crash(only=["crash-wall-10mps"])[0].params
    assert be.run_outputs(params) == [params["status"], params["csv"], params["crash_log"]["path"]]
    params.pop("crash_log")
    assert be.run_outputs(params) == [params["status"], params["csv"]]


class LuaBackend(be.GameLuaBackend):
    def __init__(self, *replies):
        self.replies, self.code = list(replies), []

    def _ge(self, code):
        self.code.append(code)
        return self.replies.pop(0)

    def prepare(self, level, model, config):
        pass

    def start(self, params):
        pass


TWO_WALLS = {"targets": [{"kind": "wall"}, {"kind": "wall"}]}


def test_place_crash_returns_the_targets_the_game_placed():
    backend = LuaBackend(json.dumps({"targets": [{"id": 3}, {"id": 4}], "rays": []}))
    assert backend.place_crash(TWO_WALLS)["targets"] == [{"id": 3}, {"id": 4}]
    code = backend.code[0]
    assert f"extensions.load({be.lua_string(be.CRASH_PATH)})" in code
    assert f"extensions.{be.CRASH_NAME}.place(" in code and be.lua_string(json.dumps(TWO_WALLS, sort_keys=True)) in code


@pytest.mark.parametrize("reply", [
    "error: no level",
    json.dumps({"error": "no player vehicle", "targets": []}),
    json.dumps({"targets": [{"id": 3}, {"error": "no ground"}]}),
    json.dumps({"targets": [{"id": 3}]}),
])
def test_place_crash_fails_on_any_target_the_game_did_not_place(reply):
    with pytest.raises(be.DriveError, match="the crash targets were not placed"):
        LuaBackend(reply).place_crash(TWO_WALLS)


def test_start_striker_deletes_its_old_files_and_starts_it_in_its_own_vehicle():
    params = maneuvers.crash(only=["crash-side-15mps"])[0].params["crash"]["striker"]["params"]
    backend = LuaBackend("ok", "ok", "ok")
    backend.start_striker(9, params)
    assert backend.code[:2] == [f"FS:removeFile({be.lua_string(path)}) return 'ok'"
                                for path in (params["status"], params["csv"])]
    assert backend.code[2] == (f"return extensions.{be.CRASH_NAME}.command(9, "
                               f"{be.lua_string(be.vehicle_start_code(params))})")
    with pytest.raises(be.DriveError, match="could not start the striker: no vehicle 9"):
        LuaBackend("ok", "ok", "no vehicle 9").start_striker(9, params)


@pytest.mark.parametrize("reply, result", [
    (json.dumps({"vehicles": [5], "instability": []}), {"vehicles": [5], "instability": []}),
    ("", None),
    ("error: closed", None),
])
def test_clear_crash_returns_what_the_game_cleared(reply, result):
    backend = LuaBackend(reply)
    assert backend.clear_crash() == result
    assert backend.code == [f"local e = extensions.{be.CRASH_NAME} if not e then return '' end return e.clear()"]


def test_cli_crash_keeps_going_after_a_failed_run(tmp_path, monkeypatch):
    seen = []

    def run(backend, params, out, sidecar, **kwargs):
        seen.append(params["id"])
        if len(seen) == 1:
            raise be.DriveError("the game reset the car")
        return out / f"{params['id']}.csv"

    class Backend:
        def prepare(self, *args):
            pass

    monkeypatch.setattr(cli, "run_maneuver", run)
    code = cli.main(["crash", "--only", "crash-wall-10mps", "--only", "crash-ia-7mps", "--out", str(tmp_path)],
                    backend_factory=lambda args: Backend(), stdout=io.StringIO())
    assert code == 1 and seen == ["crash-ia-7mps", "crash-wall-10mps"]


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


def test_impact_does_not_count_the_turn_of_the_car_axes():
    t = np.arange(0, 2, 0.001)
    heading = 5.0 * t
    # 20 m/s along the ground while the car turns at 5 rad/s. In its own axes the velocity turns at 100 m/s^2.
    assert check.impact(t, 20.0 * np.cos(heading), -20.0 * np.sin(heading), heading) is None
    assert check.evaluate({"t_s": t, "speed_mps": 20.0 * np.cos(heading), "vy_mps": -20.0 * np.sin(heading),
                           "heading_rad": heading}, {"id": "crash-x", "status": {}}, None)["impact"] is None


def test_a_car_that_spins_round_after_the_hit_does_not_rebound():
    t = np.arange(0, 3, 0.001)
    a = 20 * G
    # 10 m/s into the wall, 5 m/s on along it, and the car turns round while it slides on.
    v = np.where(t < 1.0, 10.0, np.maximum(10.0 - a * (t - 1.0), 5.0))
    heading = np.where(t < 1.1, 0.0, np.minimum((t - 1.1) * 10.0, math.pi))
    hit = check.impact(t, v * np.cos(heading), -v * np.sin(heading), heading)
    # In its own axes the car moves backward at 5 m/s at the end, but it never moves back from the wall.
    assert hit["rebound"] == 0.0
    assert hit["peak_g"] == pytest.approx(20, rel=0.2)


def test_impact_does_not_end_a_side_hit_where_the_forward_speed_crosses_zero():
    t = np.arange(0, 2, 0.001)
    # A car that rolls at 2 m/s is hit from the side. Its forward speed passes zero at 1.032 s. The side push goes on
    # and peaks at 30 g after that.
    speed = np.where(t < 1.0, 2.0, np.maximum(2.0 - (t - 1.0) * 62.5, -0.5))
    push = np.where(t < 1.0, 0.0, np.where(t < 1.05, 10 * G, np.where(t < 1.07, 30 * G, 0.0)))
    side = np.cumsum(push) * 0.001
    hit = check.impact(t, speed, side)
    assert hit["t_end_s"] >= 1.065
    assert hit["peak_g"] > 20


def test_impact_does_not_end_the_pulse_of_a_car_that_still_slides_across_its_path():
    t = np.arange(0, 2, 0.001)
    # The car comes in at 20 m/s. Its forward speed reaches zero at 1.05 s, when it slides across at 14 m/s. A
    # second push across ends at 1.08 s.
    speed = np.where(t < 1.0, 20.0, np.maximum(20.0 - (t - 1.0) * 400.0, -0.5))
    push = np.where((t >= 1.0) & (t < 1.05), 280.0, np.where((t >= 1.06) & (t < 1.08), 80 * G, 0.0))
    hit = check.impact(t, speed, np.cumsum(push) * 0.001)
    assert hit["t_end_s"] >= 1.075


def test_impact_reports_a_log_too_slow_for_the_pulse():
    t = np.arange(0, 20, 0.5)
    hit = check.impact(t, np.where(t < 10, 20.0, 0.0))
    assert set(hit) == {"t_start_s", "error"} and "needs 2" in hit["error"]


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


def test_a_run_whose_crash_log_froze_on_a_runaway_node_explodes():
    record = {"id": "crash-x", "status": {"state": "done"}, "instability_events": 0}
    log = {"nodes": [["f01l", 1.0, 1500.0, 0.0]], "frozen_by": ["f01l", 0.42], "broken": {}, "diverged": {}}
    res = check.evaluate({}, record, log)
    assert res["frozen_by"] == ["f01l", 0.42] and res["explodes"] is True
    calm = check.evaluate({}, record, dict(log, frozen_by=None))
    assert calm["explodes"] is False


def _write_run(folder, rid, rows, status, instability=0):
    record = {"id": rid, "status": status, "instability_events": instability}
    (folder / f"{rid}.json").write_text(json.dumps(record), encoding="utf-8")
    if rows:
        lines = [",".join(["phase", *rows])] + [",".join(["maneuver", *(f"{rows[k][i]!r}" for k in rows)])
                                                for i in range(len(rows["t_s"]))]
        (folder / f"{rid}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_crash_command_summarizes_each_run_and_returns_2_on_an_instability(tmp_path, capsys):
    t = np.arange(0, 2, 0.001)
    v = np.where(t < 1.0, 10.0, np.maximum(10.0 - 20 * G * (t - 1.0), 0.0))
    rows = {"t_s": t.tolist(), "speed_mps": v.tolist(), "vy_mps": [0.0] * len(t), "heading_rad": [0.5] * len(t),
            "roll_rad": [0.0] * len(t)}
    _write_run(tmp_path, "crash-a", rows, {"state": "done"})
    pos = {f"pay{i}": [float(i), float(i % 2), float(i % 3)] for i in range(4)}
    log = {"nodes": [[n, 1.0, 3.0, 0.0] for n in pos], "pos0": pos, "pos1": pos, "broken": [["x", 1.0, 2.0]],
           "diverged": []}
    (tmp_path / f"crash-a{check.CRASH_LOG_SUFFIX}").write_text(json.dumps(log), encoding="utf-8")
    _write_run(tmp_path, "crash-b", {}, {"state": "done", "crash_log_error": "could not write x"}, instability=1)
    (tmp_path / "abuse-c.json").write_text("{}", encoding="utf-8")

    assert check.main([str(tmp_path)]) == 2
    results = json.loads((tmp_path / "crash_summary.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in results] == ["crash-a", "crash-b"]
    a, bad = results
    assert a["impact"]["mean_g"] == pytest.approx(20, rel=0.1) and a["impact"]["rebound"] == 0.0
    assert a["beams_broken"] == 1 and a["explodes"] is False
    assert bad["impact"] is None and bad["explodes"] is True and bad["crash_log_error"] == "could not write x"
    md = (tmp_path / "crash_summary.md").read_text(encoding="utf-8")
    assert "| crash-a | 0 | 10.0 |" in md and "- crash-b: the crash log can be incomplete. could not write x" in md
    assert md in capsys.readouterr().out
    (tmp_path / "crash-b.json").unlink()
    assert check.main([str(tmp_path)]) == 0
    # A run that did not finish, for example after a Lua error, fails the check too.
    _write_run(tmp_path, "crash-c", {}, {"state": "failed", "message": "error: boom"})
    assert check.main([str(tmp_path)]) == 2
    results = json.loads((tmp_path / "crash_summary.json").read_text(encoding="utf-8"))
    assert [r["finished"] for r in results] == [True, False] and results[1]["explodes"] is False
    assert "- crash-c: the run did not finish. State failed: error: boom" in \
        (tmp_path / "crash_summary.md").read_text(encoding="utf-8")


def test_crash_summary_names_a_run_with_too_few_samples(tmp_path):
    t = np.arange(0, 20, 0.5)
    hit = check.impact(t, np.where(t < 10, 20.0, 0.0))
    check.write_summary([{"id": "crash-a", "impact": hit}], tmp_path / "s.md")
    assert "- crash-a: The log has 1 sample in the 0.3 s after the contact. The pulse needs 2." in \
        (tmp_path / "s.md").read_text(encoding="utf-8")


def test_crash_command_needs_a_folder(tmp_path):
    with pytest.raises(SystemExit):
        check.main([str(tmp_path / "none")])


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
