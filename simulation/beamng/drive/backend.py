import abc
import json
import time
from pathlib import Path

from beamng.drive.mcp import lua_string

EXTENSION_PATH = "lhr_orion/maneuver"
# extensions.lua maps "_" in a name to "/", so the folder lhr_orion needs "__".
EXTENSION_NAME = "lhr__orion_maneuver"
# The game engine extension that watches the cone. A double underscore in the name is an underscore in the path.
CONEWATCH_PATH = "lhr_orion/conewatch"
CONEWATCH_NAME = "lhr__orion_conewatch"
MANEUVER_DIR = "lhr_orion/maneuvers"
VEHICLE_CONE = "lhr_fsae_cone"
VEHICLE_CONE_CONFIG_DIR = "vehicles/lhr_fsae_cone/"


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


def vehicle_start_code(params):
    payload = json.dumps(params, sort_keys=True)
    return (
        f"extensions.load({lua_string(EXTENSION_PATH)}) "
        f"return extensions.{EXTENSION_NAME}.start(jsonDecode({lua_string(payload)}))"
    )


class McpBackend(Backend):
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
        for key in ("status", "csv"):
            self.client.call("delete_file", path=params[key])
        self.client.call("run_lua_vehicle", code=vehicle_start_code(params))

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

    def instability(self, clear):
        """The game's count of instability events since the last clear."""
        try:
            return int(json.loads(self.client.call("get_instability", clear=clear)).get("count", 0))
        except (ValueError, TypeError, AttributeError):
            return None


class BeamngpyBackend(Backend):
    def __init__(self, host="localhost", port=25252):
        try:
            import beamngpy
        except ImportError as err:
            raise DriveError("The beamngpy backend needs beamngpy and BeamNG.tech. Use --backend mcp.") from err
        self.beamngpy = beamngpy
        self.host = host
        self.port = port

    def _stub(self):
        raise NotImplementedError("The beamngpy backend is a stub until the BeamNG.tech licence arrives. Use --backend mcp.")

    def prepare(self, level, model, config):
        self._stub()

    def start(self, params):
        self._stub()

    def status(self, params):
        self._stub()

    def fetch(self, path):
        self._stub()


def run_maneuver(backend, params, out_dir, sidecar, timeout_s=600.0, poll_s=0.5, start_timeout_s=20.0,
                 clock=time.monotonic, sleep=time.sleep):
    cone = None
    if params.get("cone"):
        if not hasattr(backend, "place_cone"):
            raise DriveError(f"{params['id']}: this backend cannot place a cone")
        cone = backend.place_cone(params["cone"])
    try:
        return _run(backend, params, out_dir, dict(sidecar, cone=cone) if cone else sidecar, timeout_s, poll_s,
                    start_timeout_s, clock, sleep)
    finally:
        if cone:
            cone["end"], cone["first_motion"] = backend.remove_cone(cone)
            _record_cone(Path(out_dir) / f"{params['id']}.json", cone)


def _record_cone(path, cone):
    if path.is_file():
        record = json.loads(path.read_text(encoding="utf-8"))
        record["cone"] = cone
        path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")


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
