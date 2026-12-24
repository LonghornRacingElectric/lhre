import abc
import json
import secrets
import time
from pathlib import Path

from beamng.drive.mcp import McpError, lua_string

EXTENSION_PATH = "lhr_orion/maneuver"
# extensions.lua maps "_" in a name to "/", so the folder lhr_orion needs "__".
EXTENSION_NAME = "lhr__orion_maneuver"
# The game engine extension that watches the cone. A double underscore in the name is an underscore in the path.
CONEWATCH_PATH = "lhr_orion/conewatch"
CONEWATCH_NAME = "lhr__orion_conewatch"
MANEUVER_DIR = "lhr_orion/maneuvers"
VEHICLE_CONE = "lhr_fsae_cone"
VEHICLE_CONE_CONFIG_DIR = "vehicles/lhr_fsae_cone/"
# The game engine extension that counts instability events for the BeamNG.tech backend.
INSTABILITY_PATH = "lhr_orion/instability"
INSTABILITY_NAME = "lhr__orion_instability"
CRASH_PATH = "lhr_orion/crash"
CRASH_NAME = "lhr__orion_crash"
# Lets a spawned crash target settle on its wheels before the run starts.
CRASH_SETTLE_S = 0.5
CRASH_LOG_SUFFIX = ".crashlog.json"
STRIKER_SUFFIX = ".striker.csv"
# BeamNG.tech listens on this port. BeamNG.drive's MCP server uses 29292, so both games can run at once.
TECH_PORT = 25252
# Graphics steps per simulated second in stepped mode. The game's 2000 Hz physics makes each one 20 physics steps.
STEPS_PER_SECOND = 100


class DriveError(RuntimeError):
    pass


class Backend(abc.ABC):
    @abc.abstractmethod
    def prepare(self, level, model, config): ...

    @abc.abstractmethod
    def start(self, params): ...

    @abc.abstractmethod
    def status(self, params): ...

    @abc.abstractmethod
    def fetch(self, path): ...


def run_outputs(params):
    # A run that ends before it writes a file must not leave the last run's file for the fetch to copy.
    log = (params.get("crash_log") or {}).get("path")
    return [params["status"], params["csv"]] + ([log] if log else [])


def crash_outputs(params):
    # The game files that the cleanup of a crash run copies, also after a run that failed before its start.
    striker = (params.get("crash") or {}).get("striker")
    log = (params.get("crash_log") or {}).get("path")
    return ([log] if log else []) + (run_outputs(striker["params"]) if striker else [])


def vehicle_start_code(params):
    payload = json.dumps(params, sort_keys=True)
    return (
        f"extensions.load({lua_string(EXTENSION_PATH)}) "
        f"return extensions.{EXTENSION_NAME}.start(jsonDecode({lua_string(payload)}))"
    )


class GameLuaBackend(Backend):
    """The calls that both backends make through the game engine Lua. A subclass supplies _ge, which runs a chunk
    there and returns its result as text."""

    def _ge(self, code):
        raise NotImplementedError

    def _scene(self):
        text = self._ge(
            "local l = getCurrentLevelIdentifier() or '' "
            "local v = be:getPlayerVehicle(0) "
            "return l .. '|' .. (v and v:getJBeamFilename() or '')"
        )
        level, _, model = text.partition("|")
        return level, model

    def _wait(self, timeout_s, done):
        deadline = self.clock() + timeout_s
        while True:
            scene = self._scene()
            if done(*scene):
                return True, scene
            if self.clock() > deadline:
                return False, scene
            self.sleep(self.poll_s)

    def status(self, params):
        text = self.fetch(params["status"])
        if not text.strip():
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return None

    def fetch(self, path):
        return self._ge(f"return readFile({lua_string(path)}) or ''")

    def place_cone(self, cone):
        """Spawns a cone on the player vehicle's centre line, cone["ahead_m"] ahead. Returns its id and pose."""
        text = self._ge(
            "local v = be:getPlayerVehicle(0) "
            "local p = v:getPosition() local d = v:getDirectionVector() d.z = 0 d:normalize() "
            f"local pos = p + d * {float(cone['ahead_m'])!r} "
            "local h = be:getSurfaceHeightBelow(vec3(pos.x, pos.y, pos.z + 2)) "
            "if h and h > -1e6 then pos.z = h + 0.01 end "
            f"local c = core_vehicles.spawnNewVehicle({lua_string(VEHICLE_CONE)}, {{pos = pos, "
            "rot = quatFromDir(d, vec3(0, 0, 1)), autoEnterVehicle = false, "
            f"config = {lua_string(VEHICLE_CONE_CONFIG_DIR + cone['config'] + '.pc')}}}) "
            "be:enterVehicle(0, v) "
            # The game engine side compares the cone and car positions in each frame. See conewatch.lua.
            f"extensions.load({lua_string(CONEWATCH_PATH)}) "
            f"extensions.{CONEWATCH_NAME}.start(c:getID(), v:getID(), d.x, d.y) "
            "return string.format('%d|%.4f|%.4f|%.4f|%.6f|%.6f', c:getID(), pos.x, pos.y, pos.z, d.x, d.y)"
        )
        parts = text.split("|")
        if len(parts) != 6:
            raise DriveError(f"the cone did not spawn: {text}")
        cid, x, y, z, fx, fy = parts
        return {"id": int(cid), "start": [float(x), float(y), float(z)], "forward": [float(fx), float(fy)]}

    def remove_cone(self, cone):
        """Deletes the cone. Returns where it ended and the watcher's first-motion record, or None for each."""
        text = self._ge(
            f"local w = extensions.{CONEWATCH_NAME} and extensions.{CONEWATCH_NAME}.result() or '' "
            f"local c = be:getObjectByID({int(cone['id'])}) if not c then return '#' .. w end "
            "local p = c:getPosition() c:delete() "
            "return string.format('%.4f|%.4f|%.4f', p.x, p.y, p.z) .. '#' .. w"
        )
        where, _, watched = text.partition("#")
        parts = where.split("|")
        try:
            motion = json.loads(watched) if watched.strip() else None
        except json.JSONDecodeError:
            motion = None
        return ([float(x) for x in parts] if len(parts) == 3 else None), motion

    def remove_files(self, paths):
        result = self._ge(" ".join(f"FS:removeFile({lua_string(p)})" for p in paths) + " return 'ok'")
        if result.strip() != "ok":
            raise DriveError(f"could not delete {', '.join(paths)} in the game: {result}")

    def place_crash(self, crash):
        text = self._ge(f"extensions.load({lua_string(CRASH_PATH)}) "
                        f"return extensions.{CRASH_NAME}.place({lua_string(json.dumps(crash, sort_keys=True))})")
        try:
            placed = json.loads(text)
        except json.JSONDecodeError as err:
            raise DriveError(f"the crash targets were not placed: {text}") from err
        bad = [t for t in placed.get("targets") or [] if t.get("error")]
        if placed.get("error") or bad or len(placed.get("targets") or []) != len(crash["targets"]):
            raise DriveError(f"the crash targets were not placed: {text}")
        return placed

    def start_striker(self, vehicle_id, params):
        for path in run_outputs(params):
            self._ge(f"FS:removeFile({lua_string(path)}) return 'ok'")
        result = self._ge(f"return extensions.{CRASH_NAME}.command({int(vehicle_id)}, "
                          f"{lua_string(vehicle_start_code(params))})")
        if result != "ok":
            raise DriveError(f"{params['id']}: could not start the striker: {result}")

    def clear_crash(self):
        text = self._ge(f"local e = extensions.{CRASH_NAME} if not e then return '' end return e.clear()")
        try:
            return json.loads(text) if text.strip() else None
        except json.JSONDecodeError:
            return None

    def game_settings(self, values):
        """Sets game settings and returns their old values, which the runner restores after the run."""
        code = (f"local new = jsonDecode({lua_string(json.dumps(values, sort_keys=True))}) local old = {{}} "
                "for k, v in pairs(new) do old[k] = settings.getValue(k) settings.setValue(k, v) end "
                "return jsonEncode(old)")
        result = self._ge(code)
        try:
            return json.loads(result)
        except ValueError as err:
            raise DriveError(f"could not set the game settings {sorted(values)}: {result}") from err

    def upload(self, path, text):
        """Writes a text file in the game's user folder."""
        result = self._ge(f"return tostring(writeFile({lua_string(path)}, {lua_string(text)}))")
        if result.strip() != "true":
            raise DriveError(f"could not write {path} in the game: {result}")


class McpBackend(GameLuaBackend):
    def __init__(self, client, clock=time.monotonic, sleep=time.sleep, ready_timeout_s=120.0,
                 vehicle_wait_s=10.0, poll_s=0.5):
        self.client = client
        self.clock = clock
        self.sleep = sleep
        self.ready_timeout_s = ready_timeout_s
        self.vehicle_wait_s = vehicle_wait_s
        self.poll_s = poll_s

    def _ge(self, code):
        return self.client.call("run_lua", code=code)

    def prepare(self, level, model, config):
        current, _ = self._scene()
        if current != level:
            self.client.call("load_level", name=level)
            ok, scene = self._wait(self.ready_timeout_s, lambda lvl, veh: lvl == level)
            if not ok:
                raise DriveError(f"Level {level} did not load in {self.ready_timeout_s:g} s. Last scene: {scene}.")
            # The default vehicle spawns when the level is ready. Some setups spawn none.
            self._wait(self.vehicle_wait_s, lambda lvl, veh: veh != "")
        self.client.call("spawn", model=model, config=config)
        ok, scene = self._wait(self.ready_timeout_s, lambda lvl, veh: veh == model)
        if not ok:
            raise DriveError(f"Vehicle {model} did not spawn in {self.ready_timeout_s:g} s. Last scene: {scene}.")
        self.client.call("make_dir", path=MANEUVER_DIR)

    def start(self, params):
        for path in run_outputs(params):
            self.client.call("delete_file", path=path)
        self.client.call("run_lua_vehicle", code=vehicle_start_code(params))

    def instability(self, clear):
        """The game's count of instability events since the last clear."""
        try:
            return int(json.loads(self.client.call("get_instability", clear=clear)).get("count", 0))
        except (ValueError, TypeError, AttributeError):
            return None


def level_load_code(level):
    """Starts a level in free roam, as the MCP server's load_level does."""
    name = lua_string(level)
    return (
        "local p = nil "
        f"for _, l in ipairs(core_levels.getList() or {{}}) do if l.levelName == {name} then "
        "p = l.fullfilename or l.misFilePath break end end "
        f"if not p and path and path.getPathLevelMain then p = path.getPathLevelMain({name}) end "
        f"if not p then return 'no level ' .. {name} end "
        "core_levels.startLevel(p) return 'loading ' .. p"
    )


class BeamngpyBackend(GameLuaBackend):
    """Drives BeamNG.tech through BeamNGpy. The game stays paused, and the runner advances it in whole graphics steps
    from Python. The maneuver Lua runs in each physics step, so it gets the same steps whatever the PC load. Each run
    starts from the same pose, so the same maneuver can give the same result twice."""

    def __init__(self, bng, errors=(), steps_per_second=STEPS_PER_SECOND, settle_s=0.5, clock=time.monotonic,
                 sleep=time.sleep, ready_timeout_s=120.0, vehicle_wait_s=10.0, poll_s=0.5):
        self.bng = bng
        self.errors = tuple(errors) + (OSError,)
        self.steps_per_second = int(steps_per_second)
        self.settle_s = settle_s
        self.clock = clock
        self.sleep = sleep
        self.ready_timeout_s = ready_timeout_s
        self.vehicle_wait_s = vehicle_wait_s
        self.poll_s = poll_s
        self.home = None
        self.steps = 0
        self._token = 0
        self.physics_hz = float(self._call(bng.settings.get_physics_frequency))
        per_step = self.physics_hz / steps_per_second if steps_per_second > 0 else 0
        if steps_per_second != self.steps_per_second or per_step < 1 or abs(per_step - round(per_step)) > 1e-9:
            raise DriveError(f"{steps_per_second} steps per second does not split the {self.physics_hz:g} Hz "
                             "physics into whole physics steps")
        self._call(bng.settings.set_deterministic, self.steps_per_second)
        self._call(bng.control.pause)

    @classmethod
    def open(cls, host="localhost", port=TECH_PORT, home=None, user=None, launch=True, module=None, nogpu=False,
             headless=False, **kwargs):
        """Connects to BeamNG.tech on the port, or starts it there when launch is true and none answers. nogpu starts
        it with -headless -gfx null: physics only, with no rendering and no GPU. headless starts it with the GPU and no
        window."""
        if module is None:
            try:
                import beamngpy as module
            except ImportError as err:
                raise DriveError("The beamngpy backend needs beamngpy and BeamNG.tech. Use --backend mcp.") from err
        errors = tuple(getattr(module.logging, name) for name in ("BNGError", "BNGValueError", "BNGDisconnectedError"))
        bng = module.BeamNGpy(host, port, home=home, user=user, **({"nogpu": True} if nogpu else {}),
                                **({"headless": True} if headless else {}))
        try:
            bng.open(launch=launch)
        except errors + (OSError,) as err:
            raise DriveError(f"could not reach BeamNG.tech on {host}:{port}: {err}") from err
        return cls(bng, errors, **kwargs)

    def _call(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except self.errors as err:
            raise DriveError(f"BeamNG.tech: {err}") from err

    def _ge(self, code):
        result = self._call(self.bng.control.queue_lua_command, code, response=True)
        return "" if result is None else str(result)

    @property
    def sim_time_s(self):
        """Simulated time that this backend has stepped."""
        return self.steps / self.steps_per_second

    def advance(self, seconds):
        """Steps the paused game by this much simulated time, in whole graphics steps. The runner calls it where the
        MCP backend sleeps."""
        steps = max(1, round(seconds * self.steps_per_second))
        self._call(self.bng.control.step, steps, wait=True)
        self.steps += steps

    def _vehicle_ready(self):
        """Steps one graphics step at a time until the player vehicle's Lua answers. The vehicle takes no physics steps
        while it loads, so these steps do not change the run."""
        # A new token for each wait, so an answer from an earlier command or process does not count.
        token = f"{secrets.token_hex(4)}{self._token}"
        self._token += 1
        answer = f"obj:queueGameEngineLua(\"lhr_orion_ready = '{token}'\")"
        ask = ("local v = be:getPlayerVehicle(0) if not v then return 'no vehicle' end "
               f"v:queueLuaCommand({lua_string(answer)}) return 'asked'")
        self._ge("lhr_orion_ready = nil return 'ok'")
        deadline = self.clock() + self.ready_timeout_s
        while True:
            self._ge(ask)
            self.advance(1 / self.steps_per_second)
            if self._ge("return tostring(lhr_orion_ready)") == token:
                return
            if self.clock() > deadline:
                raise DriveError(f"The vehicle Lua did not answer in {self.ready_timeout_s:g} s.")

    def _teleport_home(self):
        """Puts the car down at the home pose of the level with a reset, so every run starts alike. The home pose is
        the car's pose at the first run on the level. It lives in the game engine Lua, so later commands use it too."""
        text = self._ge(
            "local lvl = getCurrentLevelIdentifier() or '' local v = be:getPlayerVehicle(0) "
            "if not lhr_orion_home or lhr_orion_home.level ~= lvl then "
            "local p = v:getPosition() local d = v:getDirectionVector() "
            "lhr_orion_home = {level = lvl, x = p.x, y = p.y, z = p.z, dx = d.x, dy = d.y, dz = d.z} end "
            "local h = lhr_orion_home "
            "spawn.safeTeleport(v, vec3(h.x, h.y, h.z), quatFromDir(vec3(h.dx, h.dy, h.dz)), "
            "nil, nil, nil, false, true, nil, true) "
            "return string.format('%.6f|%.6f|%.6f|%.6f|%.6f|%.6f', h.x, h.y, h.z, h.dx, h.dy, h.dz)"
        )
        parts = text.split("|")
        if len(parts) != 6:
            raise DriveError(f"could not put the car at its home pose: {text}")
        self.home = [float(x) for x in parts]

    def prepare(self, level, model, config):
        current, _ = self._scene()
        if current != level:
            text = self._ge(level_load_code(level))
            if not text.startswith("loading"):
                raise DriveError(f"Level {level} did not start: {text}")
            ok, scene = self._wait(self.ready_timeout_s, lambda lvl, veh: lvl == level)
            if not ok:
                raise DriveError(f"Level {level} did not load in {self.ready_timeout_s:g} s. Last scene: {scene}.")
            self._wait(self.vehicle_wait_s, lambda lvl, veh: veh != "")
        self._ge(f"extensions.load({lua_string(INSTABILITY_PATH)}) "
                 f"core_vehicles.replaceVehicle({lua_string(model)}, {{config = {lua_string(config)}}}) return 'ok'")
        ok, scene = self._wait(self.ready_timeout_s, lambda lvl, veh: veh == model)
        if not ok:
            raise DriveError(f"Vehicle {model} did not spawn in {self.ready_timeout_s:g} s. Last scene: {scene}.")
        self._vehicle_ready()
        self._teleport_home()
        self.advance(self.settle_s)
        self._ge(f"FS:directoryCreate({lua_string(MANEUVER_DIR)}, true) return 'ok'")

    def start(self, params):
        self._start_vehicle(params, vehicle_start_code(params), run_outputs(params))

    def _start_vehicle(self, params, code, outputs):
        """Deletes the old output files, then queues the start code in the player vehicle's Lua."""
        self._ge(" ".join(f"FS:removeFile({lua_string(path)})" for path in outputs) + " return 'ok'")
        result = self._ge("local v = be:getPlayerVehicle(0) if not v then return 'no vehicle' end "
                          f"v:queueLuaCommand({lua_string(code)}) return 'ok'")
        if result != "ok":
            raise DriveError(f"{params['id']}: could not start the maneuver: {result}")

    def instability(self, clear):
        """The count of instability events since the last clear, from instability.lua."""
        text = self._ge(f"local e = extensions.{INSTABILITY_NAME} if not e then return '' end "
                        f"return tostring(e.take({'true' if clear else 'false'}))")
        try:
            return int(text)
        except ValueError:
            return None

    def close(self, quit=False):
        """Gives the game back to real time and disconnects. The game keeps running for the next command unless
        quit is true."""
        if quit:
            self._call(self.bng.close)
            return
        try:
            self._call(self.bng.control.resume)
            self._call(self.bng.settings.set_nondeterministic)
        finally:
            # A lost connection fails the resume. Disconnect anyway, so the socket closes.
            self._call(self.bng.disconnect)


def run_maneuver(backend, params, out_dir, sidecar, timeout_s=600.0, poll_s=0.5, start_timeout_s=20.0,
                 clock=time.monotonic, sleep=None):
    # A stepped backend advances the game where the MCP backend waits in real time.
    sleep = sleep or getattr(backend, "advance", None) or time.sleep
    # A run that writes no crash log must not keep the copy of the last run with this id, in the game or here.
    for suffix in (CRASH_LOG_SUFFIX, STRIKER_SUFFIX):
        (Path(out_dir) / f"{params['id']}{suffix}").unlink(missing_ok=True)
    stale = crash_outputs(params)
    if stale and hasattr(backend, "remove_files"):
        backend.remove_files(stale)
    cone = crash = None
    try:
        if params.get("cone"):
            if not hasattr(backend, "place_cone"):
                raise DriveError(f"{params['id']}: this backend cannot place a cone")
            cone = backend.place_cone(params["cone"])
        if params.get("crash"):
            if not hasattr(backend, "place_crash"):
                raise DriveError(f"{params['id']}: this backend cannot place crash targets")
            # A placement that fails part way leaves targets in the level. The cleanup clears them too.
            crash = {}
            crash["placed"] = backend.place_crash(params["crash"])
            sleep(CRASH_SETTLE_S)
            striker = params["crash"].get("striker")
            if striker:
                backend.start_striker(crash["placed"]["targets"][striker["target"]]["id"], striker["params"])
        path = _run(backend, params, out_dir, dict(sidecar, cone=cone) if cone else sidecar, timeout_s, poll_s,
                    start_timeout_s, clock, sleep)
    except BaseException as err:
        _clean_up(backend, params, Path(out_dir), cone, crash, err)
        raise
    _clean_up(backend, params, Path(out_dir), cone, crash, None)
    return path


def _clean_up(backend, params, out_dir, cone, crash, error):
    # Each step runs when a step before it fails, and a cleanup error never hides the run's own error.
    def remove_cone():
        cone["end"], cone["first_motion"] = backend.remove_cone(cone)
        _record_cone(out_dir / f"{params['id']}.json", cone)

    def clear_crash():
        crash["end"] = backend.clear_crash()
        _record(out_dir / f"{params['id']}.json", "crash", crash)

    steps = []
    if cone:
        steps.append(remove_cone)
    if params.get("crash_log"):
        steps.append(lambda: _fetch_crash(backend, params, out_dir))
    if crash is not None:
        steps.append(clear_crash)
    first = None
    for step in steps:
        try:
            step()
        except (DriveError, McpError, OSError, ValueError) as err:
            if error is not None:
                error.add_note(f"The cleanup after the run also failed: {err}")
            elif first is None:
                first = err
            else:
                first.add_note(f"A later cleanup step also failed: {err}")
    if first is not None:
        raise first


def _record_cone(path, cone):
    _record(path, "cone", cone)


def _record(path, key, value):
    if path.is_file():
        record = json.loads(path.read_text(encoding="utf-8"))
        record[key] = value
        path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")


def _fetch_crash(backend, params, out_dir):
    # A missing file does not fail the run.
    out_dir.mkdir(parents=True, exist_ok=True)
    log = params.get("crash_log", {}).get("path")
    text = backend.fetch(log) if log else ""
    if text.strip().startswith("{"):
        (out_dir / f"{params['id']}{CRASH_LOG_SUFFIX}").write_text(text, encoding="utf-8", newline="\n")
    striker = (params.get("crash") or {}).get("striker")
    if striker:
        text = backend.fetch(striker["params"]["csv"])
        if text.startswith("t_s,"):
            (out_dir / f"{params['id']}{STRIKER_SUFFIX}").write_text(text if text.endswith("\n") else text + "\n",
                                                                 encoding="utf-8", newline="\n")


def _run(backend, params, out_dir, sidecar, timeout_s, poll_s, start_timeout_s, clock, sleep):
    wanted = params.get("game_settings")
    if not wanted:
        return _run_vehicle(backend, params, out_dir, sidecar, timeout_s, poll_s, start_timeout_s, clock, sleep)
    old = backend.game_settings(wanted)
    try:
        return _run_vehicle(backend, params, out_dir, sidecar, timeout_s, poll_s, start_timeout_s, clock, sleep)
    finally:
        backend.game_settings(old)


def _run_vehicle(backend, params, out_dir, sidecar, timeout_s, poll_s, start_timeout_s, clock, sleep):
    counter = getattr(backend, "instability", None)
    if counter:
        counter(True)
    backend.start(params)
    t0 = last_start = clock()
    restarted = False
    while True:
        sleep(poll_s)
        status = backend.status(params)
        now = clock()
        mine = bool(status) and status.get("id") == params["id"]
        if mine and status.get("written"):
            break
        if not mine and now - last_start > start_timeout_s:
            if restarted:
                raise DriveError(
                    f"{params['id']}: the vehicle wrote no status in {start_timeout_s:g} s. Check that the mod has "
                    f"lua/vehicle/extensions/{EXTENSION_PATH}.lua, then read beamng.log."
                )
            backend.start(params)
            restarted = True
            last_start = now
        if now - t0 > timeout_s:
            phase = status.get("phase") if mine else None
            raise DriveError(f"{params['id']}: timed out after {timeout_s:g} s. Last phase: {phase}.")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    record = dict(sidecar, id=params["id"], params=params, status=status)
    if counter:
        record["instability_events"] = counter(False)
    (out_dir / f"{params['id']}.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    done = status.get("state") == "done"
    # A failed run keeps the rows it logged, so the abuse check can show what broke.
    text = backend.fetch(params["csv"]) if done or status.get("rows") else ""
    csv_path = out_dir / f"{params['id']}.csv"
    if text.startswith("t_s,"):
        csv_path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8", newline="\n")
    if status.get("logger_csv"):
        _fetch_logs(backend, status["logger_csv"], out_dir / f"{params['id']}", clock, sleep)
    if not done:
        raise DriveError(f"{params['id']} {status.get('state')}: {status.get('message')}")
    if not text.startswith("t_s,"):
        raise DriveError(f"{params['id']}: {params['csv']} is missing or has no header.")
    return csv_path


def _fetch_logs(backend, logger_csv, stem, clock, sleep, wait_s=10.0, poll_s=0.5):
    """Copies the drive logger's CSV and its camera CSV next to the run. The game writes them a frame or two after
    the run ends, so this waits for them. A missing log does not fail the run."""
    sources = {".log.csv": logger_csv, ".camera.csv": logger_csv[:-len(".csv")] + ".camera.csv"}
    for suffix, source in sources.items():
        t0 = clock()
        text = ""
        while True:
            text = backend.fetch(source)
            if text.startswith("t_s,") or clock() - t0 > wait_s:
                break
            sleep(poll_s)
        if text.startswith("t_s,"):
            path = Path(str(stem) + suffix)
            path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8", newline="\n")
