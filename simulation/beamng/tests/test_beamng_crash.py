import json

import numpy as np
import pytest

from beamng import paths
from beamng.drive import abuse, backend as be, cli, crash as check, maneuvers
from beamng.generator import build as b

G = 9.80665


# Crash runs


def test_crash_suite_covers_walls_a_car_into_the_side_a_parked_car_and_a_ramp():
    runs = {r.id: r for r in maneuvers.crash()}
    steer = {f"crash-steer-{s}" for s in ("0mps", "0mps-thr50", "1mps", "2mps", "2mps-coast")}
    assert set(runs) == {"crash-ia-7mps", "crash-wall-10mps", "crash-wall-20mps", "crash-wall-30mps",
                         "crash-wall45-20mps", "crash-parked-20mps", "crash-ramp-20mps", "crash-side-15mps"} | steer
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
        # The car reaches its speed and holds it for the lead before it coasts.
        assert p["coast_at_m"] > ramp + v * (p["settle_s"] + maneuvers.CRASH_LEAD_S)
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