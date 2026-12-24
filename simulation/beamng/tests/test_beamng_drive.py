import io
import json
import math
import re
import sys
import types

import pytest
import yaml

from beamng import paths
from beamng.drive import backend as be
from beamng.drive import abuse, cli, maneuvers
from beamng.drive.mcp import McpClient, McpError, McpToolError, lua_string


def reply_ok(result, headers=None):
    def reply(msg):
        body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode("utf-8")
        return 200, {"Content-Type": "application/json", **(headers or {})}, body
    return reply


ACCEPTED = (202, {}, b"")


class ScriptedTransport:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def send(self, body, headers):
        msg = json.loads(body.decode("utf-8"))
        self.requests.append((msg, dict(headers)))
        reply = self.replies.pop(0)
        return reply(msg) if callable(reply) else reply


def text_result(text, is_error=False):
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def decode_long_string(literal):
    match = re.match(r"\[(=*)\[", literal)
    close = "]" + match.group(1) + "]"
    end = literal.index(close, match.end())
    assert end + len(close) == len(literal), "the literal closes early"
    content = literal[match.end():end]
    return content[1:] if content.startswith("\n") else content


# JSON-RPC framing


def test_initialize_sends_handshake_then_tool_call_frames():
    transport = ScriptedTransport([
        reply_ok({"protocolVersion": "2025-06-18", "serverInfo": {"name": "beamng-game"}}),
        ACCEPTED,
        reply_ok(text_result("hello")),
    ])
    client = McpClient(transport)
    client.initialize()
    assert client.call("run_lua", code="return 'hello'") == "hello"

    (init, init_headers), (note, _), (call, call_headers) = transport.requests
    assert init["jsonrpc"] == "2.0" and init["method"] == "initialize" and init["id"] == 1
    assert init["params"]["protocolVersion"] == "2025-06-18"
    assert init["params"]["clientInfo"]["name"] == "lhr-beamng-drive"
    assert "MCP-Protocol-Version" not in init_headers
    assert set(init_headers["Accept"].replace(" ", "").split(",")) == {"application/json", "text/event-stream"}
    assert note == {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert call == {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": "run_lua", "arguments": {"code": "return 'hello'"}}}
    assert call_headers["MCP-Protocol-Version"] == "2025-06-18"
    assert call_headers["Content-Type"] == "application/json"


def test_session_id_from_server_is_sent_back():
    transport = ScriptedTransport([
        reply_ok({"protocolVersion": "2025-03-26"}, {"MCP-Session-Id": "abc"}),
        ACCEPTED,
        reply_ok(text_result("x")),
    ])
    client = McpClient(transport)
    client.initialize()
    client.call("get_status")
    assert transport.requests[1][1]["Mcp-Session-Id"] == "abc"
    assert transport.requests[2][1]["Mcp-Session-Id"] == "abc"
    assert transport.requests[2][1]["MCP-Protocol-Version"] == "2025-03-26"


def test_event_stream_reply_is_decoded():
    def sse(msg):
        other = json.dumps({"jsonrpc": "2.0", "method": "notifications/progress"})
        mine = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": text_result("streamed")})
        body = f"event: message\ndata: {other}\n\nevent: message\ndata: {mine}\n\n".encode("utf-8")
        return 200, {"content-type": "text/event-stream; charset=utf-8"}, body

    client = McpClient(ScriptedTransport([sse]))
    assert client.call("get_status") == "streamed"


def test_tool_error_flag_raises_with_the_text():
    client = McpClient(ScriptedTransport([reply_ok(text_result("no vehicle 7", is_error=True))]))
    with pytest.raises(McpToolError, match="no vehicle 7") as err:
        client.call("get_vehicle", id=7)
    assert err.value.tool == "get_vehicle"


@pytest.mark.parametrize("reply, message", [
    (lambda m: (200, {"Content-Type": "application/json"},
                json.dumps({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32602, "message": "unknown tool: x"}}).encode()),
     "unknown tool: x"),
    ((405, {}, b"Method Not Allowed"), "HTTP 405"),
    (lambda m: (200, {"Content-Type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": 99, "result": {}}).encode()),
     "no reply with id 1"),
])
def test_protocol_failures_raise(reply, message):
    client = McpClient(ScriptedTransport([reply]))
    with pytest.raises(McpError, match=message):
        client.call("x")


def test_notification_rejected_by_server_raises():
    client = McpClient(ScriptedTransport([reply_ok({"protocolVersion": "2025-06-18"}), (500, {}, b"boom")]))
    with pytest.raises(McpError, match="HTTP 500"):
        client.initialize()


# Lua quoting


@pytest.mark.parametrize("text", ["plain", "a]]b", "ends]", "ends]=", "x]=]y]==]", "", '{"k": [1, [2]]}', "\nlead"])
def test_lua_string_round_trips(text):
    literal = lua_string(text)
    assert decode_long_string(literal) == text


def test_lua_string_picks_a_level_that_does_not_appear():
    assert lua_string("a]]b").startswith("[=[")
    assert lua_string("plain") == "[[plain]]"


def test_extension_name_resolves_to_the_shipped_file():
    # Mirrors extNameToLuaPath in the game's lua/common/extensions.lua.
    resolved = be.EXTENSION_NAME.replace("__", "#").replace("_", "/").replace("#", "_")
    assert resolved == be.EXTENSION_PATH
    assert (paths.BEAMNG / "lua" / "vehicle" / "extensions" / f"{be.EXTENSION_PATH}.lua").is_file()


def test_vehicle_start_code_loads_the_extension_and_passes_the_parameters():
    params = {"id": "r1", "steer": {"mode": "step", "amplitude_deg": 5.0}, "note": "a]]b"}
    code = be.vehicle_start_code(params)
    load, _, rest = code.partition(" return ")
    assert decode_long_string(load.removeprefix("extensions.load(").removesuffix(")")) == "lhr_orion/maneuver"
    prefix = "extensions.lhr__orion_maneuver.start(jsonDecode("
    assert rest.startswith(prefix) and rest.endswith("))")
    assert json.loads(decode_long_string(rest[len(prefix):-2])) == params


# Backend against a fake game


class FakeGame:
    def __init__(self, level="", vehicle="", script=None):
        self.level, self.vehicle, self.files = level, vehicle, {}
        self.calls = []
        self.script = script
        self.started = []
        self.polls = 0
        self.settings, self.settings_log = {}, []

    def send(self, body, headers):
        msg = json.loads(body.decode("utf-8"))
        if "id" not in msg:
            return ACCEPTED
        if msg["method"] == "initialize":
            return reply_ok({"protocolVersion": "2025-06-18"})(msg)
        name, args = msg["params"]["name"], msg["params"]["arguments"]
        self.calls.append(name)
        return reply_ok(text_result(self.tool(name, args)))(msg)

    def tool(self, name, args):
        if name == "run_lua":
            code = args["code"]
            if "getCurrentLevelIdentifier" in code:
                return f"{self.level}|{self.vehicle}"
            if "spawnNewVehicle" in code:
                self.cone_code = code
                return "42|10.0000|0.0000|0.0100|1.000000|0.000000"
            if "settings.setValue" in code:
                new = json.loads(decode_long_string(re.search(r"jsonDecode\((.*?\]=*\])\)", code).group(1)))
                old = {k: self.settings.get(k, True) for k in new}
                self.settings.update(new)
                self.settings_log.append(dict(new))
                return json.dumps(old)
            if code.startswith("return tostring(writeFile("):
                m = re.match(r"return tostring\(writeFile\((.*?\]=*\]), (.*)\)\)$", code, re.S)
                self.files[decode_long_string(m.group(1))] = decode_long_string(m.group(2))
                return "true"
            if "getObjectByID(42)" in code:
                self.cone_removed = True
                self.cone_remove_code = code
                return '35.0000|1.0000|0.0000#{"gap_m": 1.85, "gap_before_m": 1.93, "moved_m": 0.03}'
            path = decode_long_string(re.search(r"readFile\((.*)\) or ''", code).group(1))
            if path.endswith(".status.json"):
                self.polls += 1
                if self.script:
                    self.script(self)
            return self.files.get(path, "")
        if name == "load_level":
            self.level, self.vehicle = args["name"], "pickup"
            return "loading level"
        if name == "spawn":
            self.vehicle = args["model"]
            return "replaced"
        if name == "delete_file":
            self.files.pop(args["path"], None)
            return "deleted"
        if name == "run_lua_vehicle":
            payload = re.search(r"jsonDecode\((.*)\)\)$", args["code"]).group(1)
            self.started.append(json.loads(decode_long_string(payload)))
            return "queued in vehicle VM(s); call again in a moment for results"
        return "ok"


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def make_backend(game, clock):
    client = McpClient(game)
    client.initialize()
    return be.McpBackend(client, clock=clock, sleep=clock.sleep, ready_timeout_s=10.0, vehicle_wait_s=2.0, poll_s=0.5)


def step_params():
    return maneuvers.step_steer(TRANSIENT_CFG, speeds=[15.0])[0].params


CSV_TEXT = "t_s,phase,hold\n-1,settle,0\n0,maneuver,0"


def finish_after(polls, state="done"):
    def script(game):
        p = game.started[-1]
        if game.polls >= polls:
            game.files[p["status"]] = json.dumps({"id": p["id"], "state": state, "written": True, "rows": 2, "message": "m"})
            game.files[p["csv"]] = CSV_TEXT
        else:
            game.files[p["status"]] = json.dumps({"id": p["id"], "state": "running", "phase": "approach", "written": False})
    return script


def test_prepare_loads_level_spawns_and_makes_the_output_folder():
    clock = FakeClock()
    game = FakeGame(level="italy", vehicle="pickup")
    make_backend(game, clock).prepare("smallgrid", "lhr_orion", "base")
    assert game.level == "smallgrid" and game.vehicle == "lhr_orion"
    assert game.calls.index("load_level") < game.calls.index("spawn") < game.calls.index("make_dir")


def test_prepare_skips_the_level_load_when_it_is_current():
    game = FakeGame(level="smallgrid", vehicle="lhr_orion")
    make_backend(game, FakeClock()).prepare("smallgrid", "lhr_orion", "base")
    assert "load_level" not in game.calls and "spawn" in game.calls


class NoSpawnGame(FakeGame):
    def tool(self, name, args):
        return "replaced" if name == "spawn" else super().tool(name, args)


def test_prepare_times_out_when_the_vehicle_never_spawns():
    game = NoSpawnGame(level="smallgrid", vehicle="pickup")
    with pytest.raises(be.DriveError, match="did not spawn"):
        make_backend(game, FakeClock()).prepare("smallgrid", "lhr_orion", "base")


def test_run_maneuver_waits_for_the_written_status_and_copies_the_csv(tmp_path):
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=finish_after(4))
    backend = make_backend(game, clock)
    params = step_params()
    path = be.run_maneuver(backend, params, tmp_path, {"maneuver": "step-steer"}, clock=clock, sleep=clock.sleep)

    assert path == tmp_path / f"{params['id']}.csv"
    assert path.read_bytes() == (CSV_TEXT + "\n").encode("utf-8")
    sidecar = json.loads((tmp_path / f"{params['id']}.json").read_text(encoding="utf-8"))
    assert sidecar["maneuver"] == "step-steer" and sidecar["params"] == params
    assert sidecar["status"]["state"] == "done"
    assert game.started == [params]
    assert game.calls.count("delete_file") == 2


def test_run_maneuver_raises_on_a_failed_run_and_keeps_the_sidecar_and_rows(tmp_path):
    # The abuse check reads the rows of a run that broke the car.
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=finish_after(2, state="failed"))
    params = step_params()
    with pytest.raises(be.DriveError, match="failed: m"):
        be.run_maneuver(make_backend(game, clock), params, tmp_path, {}, clock=clock, sleep=clock.sleep)
    assert (tmp_path / f"{params['id']}.json").is_file()
    assert (tmp_path / f"{params['id']}.csv").read_text(encoding="utf-8") == CSV_TEXT + "\n"


def test_run_maneuver_restarts_once_then_names_the_extension(tmp_path):
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion")
    with pytest.raises(be.DriveError, match="lhr_orion/maneuver.lua"):
        be.run_maneuver(make_backend(game, clock), step_params(), tmp_path, {}, start_timeout_s=5.0,
                        clock=clock, sleep=clock.sleep)
    assert len(game.started) == 2
    assert clock.now < 12.0


def test_run_maneuver_times_out_while_running(tmp_path):
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=finish_after(10**9))
    with pytest.raises(be.DriveError, match="timed out after 30 s. Last phase: approach"):
        be.run_maneuver(make_backend(game, clock), step_params(), tmp_path, {}, timeout_s=30.0,
                        clock=clock, sleep=clock.sleep)


# BeamNG.tech backend against a fake BeamNGpy


class FakeBngError(Exception):
    pass


def fake_beamngpy_module(tech=None, open_error=None):
    """A stand-in for the beamngpy module. Its BeamNGpy class returns the fake game and records how it was built."""
    module = types.SimpleNamespace(built=[])
    module.logging = types.SimpleNamespace(BNGError=FakeBngError, BNGValueError=ValueError,
                                           BNGDisconnectedError=ConnectionError)

    def beamngpy(host, port, home=None, user=None, **flags):
        module.built.append({"host": host, "port": port, "home": home, "user": user, **flags})
        game = tech or FakeTech()

        def open_(launch=True):
            game.launch = launch
            if open_error:
                raise open_error
        game.open = open_
        return game
    module.BeamNGpy = beamngpy
    return module


class FakeTech:
    """A stand-in for an open BeamNGpy object. Its game engine matches the backend's Lua by key phrases. Time moves
    only in steps, 100 of them in each simulated second."""

    def __init__(self, level="smallgrid", vehicle="lhr_orion", physics_hz=2000.0, load_steps=3, finish_s=None,
                 state="done"):
        self.level, self.vehicle, self.files = level, vehicle, {}
        self.physics_hz, self.load_steps, self.finish_s, self.state = physics_hz, load_steps, finish_s, state
        self.loading = 0
        self.steps = 0
        self.lua, self.events, self.started, self.teleports = [], [], [], []
        self.pose = [10.0, -5.0, 0.35, 0.0, -1.0, 0.0]
        self.home = None
        self.asked = self.ready = None
        self.instability_count = 0
        self.settings_values, self.paused, self.deterministic = {}, False, None
        self.control = types.SimpleNamespace(queue_lua_command=self.queue_lua_command, step=self.step,
                                             pause=lambda: self._event("pause"), resume=lambda: self._event("resume"))
        self.settings = types.SimpleNamespace(get_physics_frequency=lambda: self.physics_hz,
                                              set_deterministic=lambda sps: self._event(("deterministic", sps)),
                                              set_nondeterministic=lambda: self._event("nondeterministic"))

    def _event(self, event):
        self.events.append(event)

    def disconnect(self):
        self._event("disconnect")

    def close(self):
        self._event("close")

    def step(self, count, wait=True):
        assert wait
        for _ in range(count):
            self.steps += 1
            if self.loading:
                self.loading -= 1
            elif self.asked is not None:
                self.ready, self.asked = self.asked, None
            if self.started and self.finish_s is not None:
                p, t0 = self.started[-1]
                done = self.steps - t0 >= round(self.finish_s * 100)
                self.files[p["status"]] = json.dumps({"id": p["id"], "state": self.state if done else "running",
                                                      "phase": "maneuver", "written": done, "rows": 2, "message": "m"})
                if done:
                    self.files[p["csv"]] = CSV_TEXT
        self._event(("step", count))

    def queue_lua_command(self, code, response=False):
        assert response
        self.lua.append(code)
        if "spawn.safeTeleport" in code:
            # The home pose lives in the game, per level.
            if self.home is None or self.home[0] != self.level:
                self.home = (self.level, list(self.pose))
            self.teleports.append(self.home[1])
            self._event("teleport")
            return "|".join(f"{x:.6f}" for x in self.home[1])
        if "getCurrentLevelIdentifier" in code:
            return f"{self.level}|{self.vehicle}"
        if "core_levels.startLevel" in code:
            self.level, self.vehicle = re.search(r"l.levelName == (.*?\]=*\]) then", code).group(1)[2:-2], "pickup"
            return "loading /levels/x/main/"
        if "replaceVehicle" in code:
            self.vehicle = re.search(r"replaceVehicle\((.*?\]=*\]),", code).group(1)[2:-2]
            self.loading = self.load_steps
            self._event("replace")
            return "ok"
        if code == "lhr_orion_ready = nil return 'ok'":
            self.ready = None
            return "ok"
        if "lhr_orion_ready = " in code:
            self.asked = re.search(r"lhr_orion_ready = '(\w+)'", code).group(1)
            return "asked"
        if code == "return tostring(lhr_orion_ready)":
            return str(self.ready) if self.ready is not None else "nil"
        if "FS:directoryCreate" in code:
            self._event("mkdir")
            return "ok"
        if "FS:removeFile" in code:
            for path in re.findall(r"FS:removeFile\((.*?\]=*\])\)", code):
                self.files.pop(decode_long_string(path), None)
            return "ok"
        if "lhr__orion_maneuver.start" in code:
            start = decode_long_string(re.search(r"queueLuaCommand\((.*)\) return 'ok'$", code).group(1))
            payload = re.search(r"jsonDecode\((.*)\)\)$", start).group(1)
            self.started.append((json.loads(decode_long_string(payload)), self.steps))
            return "ok"
        if "lhr__orion_instability" in code:
            n = self.instability_count
            if "take(true)" in code:
                self.instability_count = 0
            return str(n)
        if "readFile" in code:
            return self.files.get(decode_long_string(re.search(r"readFile\((.*)\) or ''", code).group(1)), "")
        return "ok"


def make_tech(tech, clock=None, **kwargs):
    clock = clock or FakeClock()
    return be.BeamngpyBackend(tech, (FakeBngError,), clock=clock, sleep=clock.sleep, **kwargs)


def test_beamngpy_backend_needs_beamngpy(monkeypatch):
    monkeypatch.setitem(sys.modules, "beamngpy", None)
    with pytest.raises(be.DriveError, match="needs beamngpy"):
        be.BeamngpyBackend.open()


def test_beamngpy_open_connects_and_puts_the_game_in_stepped_mode():
    tech = FakeTech()
    module = fake_beamngpy_module(tech)
    backend = be.BeamngpyBackend.open(port=25252, home="D:/tech", user="D:/user", launch=False, module=module)
    assert module.built == [{"host": "localhost", "port": 25252, "home": "D:/tech", "user": "D:/user"}]
    assert tech.launch is False
    # 100 graphics steps per simulated second, then paused, so only the runner moves time on.
    assert tech.events == [("deterministic", 100), "pause"]
    assert backend.physics_hz == 2000.0


def test_beamngpy_open_reports_a_game_that_does_not_answer():
    module = fake_beamngpy_module(open_error=ConnectionError("Error connecting to BeamNG.tech."))
    with pytest.raises(be.DriveError, match="could not reach BeamNG.tech on localhost:25252"):
        be.BeamngpyBackend.open(module=module)


@pytest.mark.parametrize("sps", [300, 3000, 0.5])
def test_steps_per_second_must_split_the_physics_into_whole_steps(sps):
    with pytest.raises(be.DriveError, match="whole physics steps"):
        make_tech(FakeTech(), steps_per_second=sps)


def test_beamngpy_errors_become_drive_errors():
    tech = FakeTech()
    backend = make_tech(tech)

    def broken(code, response=False):
        raise FakeBngError("Lua error")
    tech.control.queue_lua_command = broken
    with pytest.raises(be.DriveError, match="BeamNG.tech: Lua error"):
        backend.fetch("x.csv")


def test_advance_steps_whole_graphics_steps():
    tech = FakeTech()
    backend = make_tech(tech)
    backend.advance(0.5)
    backend.advance(0.001)
    assert [e for e in tech.events if e[0] == "step"] == [("step", 50), ("step", 1)]
    assert backend.sim_time_s == pytest.approx(0.51)


def test_level_load_code_finds_the_level_by_name():
    code = be.level_load_code("smallgrid")
    assert "l.levelName == [[smallgrid]] then" in code
    assert "core_levels.startLevel(p) return 'loading ' .. p" in code


def test_prepare_loads_the_level_then_waits_for_the_vehicle_lua_and_puts_the_car_home():
    tech = FakeTech(level="italy", vehicle="pickup", load_steps=3)
    backend = make_tech(tech)
    backend.prepare("smallgrid", "lhr_orion", "base")
    assert tech.level == "smallgrid" and tech.vehicle == "lhr_orion"
    assert any(f"extensions.load({lua_string('lhr_orion/instability')})" in code for code in tech.lua)
    # Steps one at a time while the vehicle loads, then teleports home and settles for 0.5 s.
    events = [e for e in tech.events if e not in ("pause",)][1:]
    replace = events.index("replace")
    assert events[replace + 1:replace + 5] == [("step", 1)] * 4
    assert events[replace + 5:] == ["teleport", ("step", 50), "mkdir"]
    assert backend.home == tech.pose
    assert tech.teleports == [tech.pose]


def test_every_run_on_a_level_starts_from_the_first_pose_also_from_a_new_command():
    tech = FakeTech()
    make_tech(tech).prepare("smallgrid", "lhr_orion", "base")
    first = list(tech.pose)
    tech.pose = [400.0, 80.0, 0.31, 1.0, 0.0, 0.0]
    # A second command opens its own backend. The home pose is in the game, so it is the same.
    make_tech(tech).prepare("smallgrid", "lhr_orion", "base")
    assert tech.teleports == [first, first]
    # A run on another level takes the pose there.
    make_tech(tech).prepare("italy", "lhr_orion", "base")
    assert tech.teleports[-1] == tech.pose


def test_an_answer_from_an_earlier_wait_does_not_count_as_ready():
    tech = FakeTech(load_steps=4)
    backend = make_tech(tech)
    tech.ready = "stale"
    backend.prepare("smallgrid", "lhr_orion", "base")
    # The wait clears the old answer, then steps until the vehicle answers with the new token.
    assert [e for e in tech.events if e == ("step", 1)] == [("step", 1)] * 5
    assert tech.ready != "stale"


def test_prepare_raises_when_the_vehicle_lua_never_answers():
    tech = FakeTech(load_steps=10**9)
    clock = FakeClock()
    backend = make_tech(tech, clock=clock, ready_timeout_s=5.0)
    tech.control.step = lambda count, wait=True: clock.sleep(0.5)
    with pytest.raises(be.DriveError, match="did not answer in 5 s"):
        backend.prepare("smallgrid", "lhr_orion", "base")


def test_run_maneuver_steps_the_game_where_the_mcp_backend_sleeps(tmp_path):
    tech = FakeTech(finish_s=3.0)
    backend = make_tech(tech)
    backend.prepare("smallgrid", "lhr_orion", "base")
    before = backend.sim_time_s
    tech.instability_count = 4
    params = step_params()

    def no_sleep(seconds):
        pytest.fail("a stepped run must not sleep")
    backend.sleep = no_sleep
    path = be.run_maneuver(backend, params, tmp_path, {"maneuver": "step-steer"}, clock=FakeClock())
    assert path.read_text(encoding="utf-8") == CSV_TEXT + "\n"
    assert [p for p, _ in tech.started] == [params]
    # The run ends in the first 0.5 s step chunk after 3 s.
    assert backend.sim_time_s - before == pytest.approx(3.0)
    sidecar = json.loads((tmp_path / f"{params['id']}.json").read_text(encoding="utf-8"))
    # The count is cleared when the run starts.
    assert sidecar["instability_events"] == 0


def test_run_maneuver_on_tech_keeps_a_failed_run(tmp_path):
    tech = FakeTech(finish_s=1.0, state="failed")
    backend = make_tech(tech)
    with pytest.raises(be.DriveError, match="failed: m"):
        be.run_maneuver(backend, step_params(), tmp_path, {}, clock=FakeClock())


@pytest.mark.parametrize("tech", [False, True])
def test_start_deletes_the_last_runs_files_and_crash_log_in_the_game(tech):
    params = dict(step_params(), crash_log={"path": "lhr_orion/maneuvers/x.crashlog.json"})
    game = FakeTech() if tech else FakeGame(level="smallgrid", vehicle="lhr_orion")
    backend = make_tech(game) if tech else make_backend(game, FakeClock())
    old = {path: "old" for path in (params["status"], params["csv"], params["crash_log"]["path"], "other.csv")}
    game.files.update(old)
    backend.start(params)
    # A run that times out before it writes its crash log must not leave the last run's log for the fetch.
    assert game.files == {"other.csv": "old"}


def test_start_raises_without_a_vehicle():
    tech = FakeTech()
    backend = make_tech(tech)
    tech.queue_lua_command = None
    tech.control.queue_lua_command = lambda code, response=False: "no vehicle" if "queueLuaCommand" in code else "ok"
    with pytest.raises(be.DriveError, match="could not start the maneuver: no vehicle"):
        backend.start(step_params())


def test_instability_reads_and_clears_the_game_engine_count():
    tech = FakeTech()
    backend = make_tech(tech)
    tech.instability_count = 3
    assert backend.instability(False) == 3
    assert backend.instability(True) == 3
    assert backend.instability(False) == 0
    tech.control.queue_lua_command = lambda code, response=False: ""
    assert backend.instability(False) is None


def test_instability_counter_is_a_game_engine_extension():
    lua = (paths.BEAMNG / "lua" / "ge" / "extensions" / "lhr_orion" / "instability.lua").read_text(encoding="utf-8")
    for key in ("M.onInstabilityDetected = onInstabilityDetected", "M.take = take", "count = count + 1",
                "if clear then count = 0 end"):
        assert key in lua, key
    from beamng.generator import build as b
    assert "lua/ge/extensions/lhr_orion/instability.lua" in b.build(with_meshes=False).files


@pytest.mark.parametrize("quit_game, events", [
    (False, ["resume", "nondeterministic", "disconnect"]),
    (True, ["close"]),
])
def test_close_gives_the_game_back_to_real_time_or_quits(quit_game, events):
    tech = FakeTech()
    backend = make_tech(tech)
    tech.events.clear()
    backend.close(quit=quit_game)
    assert tech.events == events


def test_close_disconnects_even_when_the_game_does_not_resume():
    tech = FakeTech()
    backend = make_tech(tech)
    tech.events.clear()

    def lost():
        raise FakeBngError("connection lost")
    tech.control.resume = lost
    with pytest.raises(be.DriveError, match="connection lost"):
        backend.close()
    assert tech.events == ["disconnect"]


def test_cli_opens_the_tech_backend_with_its_flags(monkeypatch):
    seen = {}

    def fake_open(**kwargs):
        seen.update(kwargs)
        return "backend"
    monkeypatch.setattr(be.BeamngpyBackend, "open", staticmethod(fake_open))
    args = cli.parse_args(["accel-0-60", "--backend", "beamngpy", "--user", "D:/u", "--no-launch",
                           "--steps-per-second", "200"])
    assert cli.make_backend(args) == "backend"
    assert seen == {"port": 25252, "home": None, "user": "D:/u", "launch": False, "steps_per_second": 200,
                    "nogpu": False}
    args = cli.parse_args(["accel-0-60", "--backend", "beamngpy", "--no-gpu"])
    cli.make_backend(args)
    assert seen["nogpu"] is True


def test_beamngpy_open_starts_a_game_without_gpu_only_when_asked():
    module = fake_beamngpy_module()
    be.BeamngpyBackend.open(module=module, nogpu=True)
    be.BeamngpyBackend.open(module=module)
    # BeamNGpy's nogpu adds -headless -gfx null to the game's command line.
    assert module.built[0]["nogpu"] is True and "nogpu" not in module.built[1]


def test_beamngpy_open_starts_a_game_without_a_window_only_when_asked():
    module = fake_beamngpy_module()
    be.BeamngpyBackend.open(module=module, headless=True)
    be.BeamngpyBackend.open(module=module)
    assert module.built[0]["headless"] is True and "headless" not in module.built[1]


def test_cli_closes_the_backend_and_passes_quit(tmp_path, monkeypatch):
    tech = FakeTech(finish_s=1.0)
    backend = make_tech(tech)
    monkeypatch.setattr(cli, "run_maneuver",
                        lambda *args, **kwargs: be.run_maneuver(*args, clock=FakeClock(), **kwargs))
    code = cli.main(["accel-0-60", "--backend", "beamngpy", "--quit", "--out", str(tmp_path)],
                    backend_factory=lambda args: backend, stdout=io.StringIO())
    assert code == 0
    assert tech.events[-1] == "close"


def test_drive_modules_do_not_import_beamngpy():
    assert "beamngpy" not in sys.modules


# Maneuvers from BobSim configs (same keys and shapes as BobSim's YAML)

STEADY_CFG = {
    "simulation": {"init_parameters": {
        "steadyStateAyRampRate": 10.0, "steadyStateMaxHandwheel": math.pi, "steadyStateHoldDuration": 0.5,
        "steadyStateAyTolerance": 0.10, "steadyStateSpeedTolerance": 0.20,
        "steadyStateYawRateDerivativeTolerance": 0.01, "steadyStateSettleTimeout": 30.0,
    }},
    "sweep": {"testVels": [12.5, 15.0, 20.0], "targetAys": [2.0, 3.0, 4.0, 6.0, 8.0],
              "maxAyByVelocity": {12.5: 16.0, 15.0: 6.0, 20.0: 4.0}},
    "fit": {"ay_linear_max": 4.0, "ay_min_magnitude": 1.0},
}
TRANSIENT_CFG = {"test": {"testVel": [15.0, 20.0], "stepTime": 1.0, "steerStep_deg": [5.0],
                          "stepDuration": 0.02, "directions": ["left", "right"], "sweep_freq_hz": [0.5, 0.75, 1.0],
                          "sweep_amp_deg": [5.0], "n_cycles": 4, "analyze_cycles_after": 1,
                          "representative_cont_direction": "left"}}
RAMP_CFG = {
    "simulation": {"stop_time": 45, "init_parameters": {"steerStart": 2.0, "handwheelRampRate": 0.06}},
    "sweep": {"testVels": [12.5, 15], "maxAy": 18},
    "fit": {"ay_linear_max": 4, "ay_min_magnitude": 1.0},
}


def test_steady_state_holds_follow_the_bobsim_sweep_and_caps():
    runs = maneuvers.steady_state(STEADY_CFG)
    assert [r.id for r in runs] == ["steady-state-12.5mps", "steady-state-15mps", "steady-state-20mps"]
    holds = {r.id: r.params["steer"]["holds"] for r in runs}
    assert [h["curvature_inv_m"] * 15.0**2 for h in holds["steady-state-15mps"]] == pytest.approx([2, 3, 4, 6])
    assert [h["curvature_inv_m"] * 20.0**2 for h in holds["steady-state-20mps"]] == pytest.approx([2, 3, 4])
    assert len(holds["steady-state-12.5mps"]) == 5
    steer = runs[0].params["steer"]
    assert steer["mode"] == "curvature"
    assert (steer["hold_s"], steer["ay_tolerance_mps2"], steer["speed_tolerance_mps"]) == (0.5, 0.1, 0.2)
    assert (steer["yaw_acc_tolerance_radps2"], steer["timeout_s"], steer["ay_rate_mps3"]) == (0.01, 30.0, 10.0)
    assert steer["max_handwheel_deg"] == pytest.approx(180.0)
    assert runs[1].params["speed"]["target_mps"] == 15.0
    assert runs[0].source["fit"] == {"ay_min_magnitude": 1.0, "ay_linear_max": 4.0}


def test_steady_state_radius_mode_keeps_speeds_inside_the_caps():
    (run,) = maneuvers.steady_state(STEADY_CFG, radius=50.0)
    assert run.id == "steady-state-r50m"
    # 20 m/s on 50 m is 8 m/s^2, above the 4 m/s^2 cap at 20 m/s.
    assert [(h["speed_mps"], h["curvature_inv_m"]) for h in run.params["steer"]["holds"]] == [(12.5, 0.02), (15.0, 0.02)]


def test_steady_state_rejects_a_speed_that_bobsim_does_not_define():
    with pytest.raises(ValueError, match="no case at"):
        maneuvers.steady_state(STEADY_CFG, speeds=[17.0])


def test_steady_state_gain_override():
    (run,) = maneuvers.steady_state(STEADY_CFG, speeds=[15.0], steer_gains={"kp_deg_m": 80.0})
    assert run.params["steer"]["kp_deg_m"] == 80.0


def test_step_steer_runs_match_transient_eval():
    runs = maneuvers.step_steer(TRANSIENT_CFG)
    assert [r.id for r in runs] == ["step-steer-15mps-left-5deg", "step-steer-15mps-right-5deg",
                                    "step-steer-20mps-left-5deg", "step-steer-20mps-right-5deg"]
    left, right = runs[0].params, runs[1].params
    assert left["steer"] == {"mode": "step", "amplitude_deg": 5.0, "start_s": 1.0, "rise_s": 0.02}
    assert right["steer"]["amplitude_deg"] == -5.0
    assert left["duration_s"] == 6.0
    assert left["csv"] == "lhr_orion/maneuvers/step-steer-15mps-left-5deg.csv"


def test_sine_steer_runs_match_the_bobsim_sweep():
    runs = maneuvers.sine_steer(TRANSIENT_CFG, speeds=[15.0])
    assert [r.id for r in runs] == ["sine-steer-15mps-0.5hz-5deg", "sine-steer-15mps-0.75hz-5deg",
                                    "sine-steer-15mps-1hz-5deg"]
    p = runs[2].params
    assert p["steer"] == {"mode": "sine", "amplitude_deg": 5.0, "start_s": 1.0, "freq_hz": 1.0, "cycles": 4,
                          "analyze_after_cycles": 1}
    assert p["duration_s"] == pytest.approx(5.2)


def test_lua_runner_knows_every_steer_mode_the_maneuvers_use():
    lua = (paths.BEAMNG / "lua" / "vehicle" / "extensions" / "lhr_orion" / "maneuver.lua").read_text(encoding="utf-8")
    runs = (maneuvers.step_steer(TRANSIENT_CFG) + maneuvers.sine_steer(TRANSIENT_CFG)
            + maneuvers.ramp_steer(RAMP_CFG) + maneuvers.steady_state(STEADY_CFG))
    for mode in {r.params["steer"]["mode"] for r in runs}:
        assert f'mode == "{mode}"' in lua, mode


def test_ramp_steer_converts_the_rate_to_degrees():
    (run,) = maneuvers.ramp_steer(RAMP_CFG, speeds=[15.0])
    assert run.params["steer"]["rate_degps"] == pytest.approx(0.06 * 180.0 / math.pi)
    assert (run.params["steer"]["start_s"], run.params["steer"]["max_ay_mps2"], run.params["duration_s"]) == (2.0, 18.0, 45.0)


def test_accel_run_is_full_throttle_to_65_kmh():
    (run,) = maneuvers.accel_0_60()
    p = run.params
    assert p["throttle_mode"] == "full" and p["steer"] == {"mode": "none"}
    assert p["end_speed_mps"] == pytest.approx(65 / 3.6)
    assert p["metric_speed_mps"] == pytest.approx(60 / 3.6)
    assert run.source["bobsim_file"] is None


BOBSIM_CONFIG_DIR = paths.SIMULATION / "bobsim"


@pytest.mark.skipif(not (BOBSIM_CONFIG_DIR / maneuvers.CONFIGS["steady-state"]).is_file(),
                    reason="simulation/bobsim is not checked out")
def test_builders_accept_the_pinned_bobsim_configs():
    configs = maneuvers.load_configs(BOBSIM_CONFIG_DIR)
    for run in maneuvers.steady_state(configs["steady-state"]):
        speed = run.params["speed"]["target_mps"]
        cap = maneuvers.ay_cap(configs["steady-state"]["sweep"], speed)
        assert all(h["curvature_inv_m"] * speed**2 <= cap + 1e-9 for h in run.params["steer"]["holds"])
        # useMode 3 reads steadyStateHoldDuration. steadyHoldDuration is the open-loop ramp hold.
        init = configs["steady-state"]["simulation"]["init_parameters"]
        assert run.params["steer"]["hold_s"] == float(init["steadyStateHoldDuration"])
    assert maneuvers.step_steer(configs["step-steer"])
    assert maneuvers.ramp_steer(configs["ramp-steer"])


# CLI


def write_bobsim_root(root):
    for name, cfg in (("steady-state", STEADY_CFG), ("step-steer", TRANSIENT_CFG), ("ramp-steer", RAMP_CFG)):
        path = root / maneuvers.CONFIGS[name]
        path.parent.mkdir(parents=True)
        path.write_text(yaml.safe_dump(cfg), encoding="utf-8")


def test_cli_dry_run_prints_parameters_without_a_game(tmp_path):
    write_bobsim_root(tmp_path)
    out = io.StringIO()
    code = cli.main(["step-steer", "--dry-run", "--speed", "20", "--bobsim-root", str(tmp_path)],
                    backend_factory=lambda args: pytest.fail("dry run must not connect"), stdout=out)
    assert code == 0
    runs = json.loads(out.getvalue())
    assert [r["id"] for r in runs] == ["step-steer-20mps-left-5deg", "step-steer-20mps-right-5deg"]
    assert runs[0]["source"]["bobsim_file"] == maneuvers.CONFIGS["step-steer"]


def test_cli_runs_each_maneuver_on_the_backend(tmp_path, monkeypatch):
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=finish_after(2))
    backend = make_backend(game, clock)

    def fast(*args, **kwargs):
        return be.run_maneuver(*args, clock=clock, sleep=clock.sleep, **kwargs)

    monkeypatch.setattr(cli, "run_maneuver", fast)
    out = io.StringIO()
    code = cli.main(["accel-0-60", "--out", str(tmp_path)], backend_factory=lambda args: backend, stdout=out)
    assert code == 0
    assert "accel-0-60: wrote" in out.getvalue()
    sidecar = json.loads((tmp_path / "accel-0-60.json").read_text(encoding="utf-8"))
    assert sidecar["level"] == "smallgrid" and sidecar["model"] == "lhr_orion" and sidecar["config"] == "base"
    assert sidecar["source"]["bobsim_sha"] is None


def test_cli_reports_backend_errors(tmp_path, capsys):
    def broken(args):
        raise McpError("Cannot reach the BeamNG MCP server")

    assert cli.main(["accel-0-60", "--out", str(tmp_path)], backend_factory=broken) == 1
    assert "Cannot reach" in capsys.readouterr().err


def test_cli_rejects_radius_outside_steady_state():
    with pytest.raises(SystemExit):
        cli.parse_args(["step-steer", "--radius", "20"])


# Abuse runs


def test_abuse_suite_covers_braking_lock_steps_power_in_a_corner_and_launch():
    runs = maneuvers.abuse()
    ids = [r.id for r in runs]
    assert len(ids) == len(set(ids)) == 22
    for speed in ("27", "37"):
        for pct in (0, 30, 100):
            assert f"abuse-brake-{speed}mps-steer{pct}" in ids
    assert {"abuse-lock-22mps-throttle0", "abuse-lock-22mps-throttle100", "abuse-corner-power-22mps",
            "abuse-launch-lock"} <= set(ids)
    assert sum(r.params["input_filter"] == "keyboard" for r in runs) == 4
    for r in runs:
        p = r.params
        assert p["wheel_log"] is True and p["maneuver"] == "abuse"
        assert p["csv"].endswith(f"{r.id}.csv") and p["status"].endswith(f"{r.id}.status.json")
    brake = next(r for r in runs if r.id == "abuse-brake-27mps-steer100").params
    assert brake["pedals"] == [{"t_s": 0.5, "throttle": 0.0, "brake": 1.0}]
    assert brake["steer"] == {"mode": "step", "lock_fraction": 1.0, "start_s": 0.5, "rise_s": 0.1}
    assert brake["speed"]["target_mps"] == 27.0
    corner = next(r for r in runs if r.id == "abuse-corner-power-22mps").params
    assert corner["yaw_check"] is True and corner["pedals"][0]["t_s"] == maneuvers.ABUSE_CORNER_POWER_S
    half = next(r for r in runs if r.id == "abuse-corner-halfpower-22mps").params
    assert half["yaw_check"] is True and half["pedals"] == [dict(corner["pedals"][0], throttle=0.5)]
    assert half["steer"] == corner["steer"]
    launch = next(r for r in runs if r.id == "abuse-launch-lock").params
    assert launch["throttle_mode"] == "full" and launch["steer"]["lock_fraction"] == 1.0
    for speed in ("22", "27"):
        tighten = next(r for r in runs if r.id == f"abuse-tighten-{speed}mps").params
        assert tighten["speed"]["target_mps"] == float(speed) and tighten["pedals"] == []
        st = tighten["steer"]
        assert st["mode"] == "ramp" and st["max_lock_fraction"] == 0.5
        assert st["rate_lock_fraction"] * maneuvers.ABUSE_TIGHTEN_RAMP_S == pytest.approx(0.5)
        assert tighten["duration_s"] > maneuvers.ABUSE_TIGHTEN_RAMP_S + st["start_s"]
    cone = next(r for r in runs if r.id == "abuse-cone-nose").params
    assert cone["steer"] == {"mode": "none"} and "contact_log" not in cone
    assert cone["cone"] == {"ahead_m": maneuvers.ABUSE_CONE_AHEAD_M, "config": "orange_small"}
    # The car reaches the cone inside the run at the held speed.
    assert cone["speed"]["target_mps"] * cone["duration_s"] > maneuvers.ABUSE_CONE_AHEAD_M


def test_abuse_only_picks_runs_and_rejects_unknown_ids():
    assert [r.id for r in maneuvers.abuse(only=["abuse-launch-lock"])] == ["abuse-launch-lock"]
    with pytest.raises(ValueError):
        maneuvers.abuse(only=["abuse-nope"])


def test_lua_runner_knows_the_abuse_parameters():
    lua = (paths.BEAMNG / "lua" / "vehicle" / "extensions" / "lhr_orion" / "maneuver.lua").read_text(encoding="utf-8")
    for key in ("p.pedals", "params.input_filter", "params.wheel_log", "st.lock_fraction", "st.rate_lock_fraction",
                "st.max_lock_fraction", "lhr_orion_rtd", "params.pedal_filter", "pedal.ramp_s", "params.logger",
                "lhr_orion_logger", "logger_csv"):
        assert key in lua, key
    for name in ("direct", "keyboard"):
        assert f"{name} = FILTER_" in lua, name


def test_top_speed_run_is_full_throttle_in_a_straight_line():
    (run,) = maneuvers.top_speed()
    p = run.params
    assert p["throttle_mode"] == "full" and p["steer"] == {"mode": "none"}
    assert p["duration_s"] == maneuvers.TOP_SPEED_DURATION_S and "end_speed_mps" not in p


ABUSE_COLUMNS = ["t_s", "phase", "speed_mps", "yaw_rate_radps", "handwheel_deg", "heading_rad"]
for _w in abuse.WHEELS:
    ABUSE_COLUMNS += [f"steer_{_w}_deg", f"steer_{_w}_absmax_deg", f"hubtoe_{_w}_deg", f"wcz_{_w}_m", f"inv_{_w}"]


def abuse_rows(n=300, dt=0.01, steer=lambda t, w: 0.0, z=lambda t, w: 0.2, inv=lambda t, w: 0, yaw=lambda t: 0.0):
    rows = []
    for i in range(n):
        t = i * dt
        row = {"t_s": t, "phase": "maneuver", "speed_mps": 20.0, "yaw_rate_radps": yaw(t), "handwheel_deg": 0.0,
               "heading_rad": 0.0}
        for w in abuse.WHEELS:
            a = steer(t, w)
            row.update({f"steer_{w}_deg": a, f"steer_{w}_absmax_deg": abs(a), f"hubtoe_{w}_deg": 0.0,
                        f"wcz_{w}_m": z(t, w), f"inv_{w}": inv(t, w)})
        rows.append(row)
    return rows


def abuse_record(**params):
    return {"id": "abuse-x", "status": {"state": "done"}, "instability_events": 0,
            "params": dict({"event_s": 0.5}, **params)}


def test_abuse_check_passes_a_quiet_run():
    res = abuse.evaluate(abuse_rows(), abuse_record(), 33.6)
    assert res["pass"] and res["failures"] == []


@pytest.mark.parametrize(("rows", "record", "words"), [
    (abuse_rows(steer=lambda t, w: 40.0 if w == "FL" and t > 1 else 0.0), abuse_record(), "FL turned 40.0 deg"),
    (abuse_rows(steer=lambda t, w: 4.0 if w == "RR" and t > 1 else 0.0), abuse_record(), "RR turned 4.0 deg"),
    (abuse_rows(steer=lambda t, w: 5.0 * math.sin(2 * math.pi * 20 * t) if w == "FR" and t > 1 else 0.0),
     abuse_record(), "FR shook"),
    (abuse_rows(z=lambda t, w: 0.23 if w == "RL" and t > 1 else 0.2), abuse_record(), "RL lifted 30 mm"),
    (abuse_rows(inv=lambda t, w: 1 if w == "FL" and t > 2 else 0), abuse_record(), "FL upright turned inside out"),
    (abuse_rows(), dict(abuse_record(), instability_events=3), "3 instability events"),
    (abuse_rows(), dict(abuse_record(), status={"state": "failed"}), "run failed"),
])
def test_abuse_check_names_each_failure(rows, record, words):
    res = abuse.evaluate(rows, record, 33.6)
    assert not res["pass"]
    assert any(words in f for f in res["failures"]), res["failures"]


def test_abuse_front_limit_follows_the_steer_stop_margin(monkeypatch):
    from beamng.generator import build as b
    rows = abuse_rows(steer=lambda t, w: 37.2 if w == "FL" and t > 1 else 0.0)
    monkeypatch.setattr(b, "STEER_STOP_MARGIN_DEG", 2.0)
    assert abuse.front_margin_deg() == 3.0
    assert "FL turned 37.2 deg, beyond 36.6 deg" in abuse.evaluate(rows, abuse_record(), 33.6)["failures"]
    monkeypatch.setattr(b, "STEER_STOP_MARGIN_DEG", 3.0)
    assert not any("FL turned" in f for f in abuse.evaluate(rows, abuse_record(), 33.6)["failures"])
    rear = abuse_rows(steer=lambda t, w: 3.5 if w == "RL" and t > 1 else 0.0)
    assert "RL turned 3.5 deg, beyond 3.0 deg" in abuse.evaluate(rear, abuse_record(), 33.6)["failures"]


def test_abuse_check_ignores_shake_while_the_handwheel_moves():
    rows = abuse_rows(steer=lambda t, w: 30.0 * min(max(t - 1.0, 0.0) / 0.1, 1.0) if w.startswith("F") else 0.0)
    for r in rows:
        r["handwheel_deg"] = 120.0 * min(max(r["t_s"] - 1.0, 0.0) / 0.1, 1.0)
    assert abuse.evaluate(rows, abuse_record(), 33.6)["pass"]


def test_power_on_yaw_check_wants_the_swing_to_die_in_one_cycle():
    pedals = [{"t_s": 1.0, "throttle": 1.0, "brake": 0.0}]

    def ringing(decay):
        return lambda t: 0.3 + (0.2 * math.exp(-decay * (t - 1.0)) * math.sin(2 * math.pi * 2.0 * (t - 1.0)) if t > 1.0 else 0.0)
    calm = abuse.evaluate(abuse_rows(yaw=ringing(8.0)), abuse_record(pedals=pedals, yaw_check=True), 33.6)
    wild = abuse.evaluate(abuse_rows(yaw=ringing(0.2)), abuse_record(pedals=pedals, yaw_check=True), 33.6)
    assert calm["pass"], calm["failures"]
    assert any("yaw swing" in f for f in wild["failures"])


def test_run_maneuver_records_the_instability_count(tmp_path):
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=finish_after(1))
    backend = make_backend(game, clock)
    calls = []
    backend.instability = lambda clear: calls.append(clear) or (None if clear else 2)
    params = maneuvers.abuse(only=["abuse-launch-lock"])[0].params
    be.run_maneuver(backend, params, tmp_path, {"maneuver": "abuse"}, clock=clock, sleep=clock.sleep)
    record = json.loads((tmp_path / "abuse-launch-lock.json").read_text(encoding="utf-8"))
    assert calls == [True, False] and record["instability_events"] == 2


def test_cli_abuse_keeps_going_after_a_failed_run(tmp_path, monkeypatch):
    seen = []

    def run(backend, params, out, sidecar, **kwargs):
        seen.append(params["id"])
        if len(seen) == 1:
            raise be.DriveError("car broke")
        return out / f"{params['id']}.csv"

    class Backend:
        def prepare(self, *args):
            pass

    monkeypatch.setattr(cli, "run_maneuver", run)
    code = cli.main(["abuse", "--only", "abuse-launch-lock", "--only", "abuse-brake-27mps-steer0", "--out", str(tmp_path)],
                    backend_factory=lambda args: Backend(), stdout=io.StringIO())
    assert code == 1 and len(seen) == 2


def test_abuse_check_counts_shake_during_a_smooth_ramp():
    # A tightening turn moves the handwheel all the time. The shake still counts because the handwheel is smooth.
    rows = abuse_rows(steer=lambda t, w: 0.5 * t + (5.0 * math.sin(2 * math.pi * 15 * t) if w == "FL" and t > 2 else 0.0))
    for r in rows:
        r["handwheel_deg"] = 7.5 * r["t_s"]
    res = abuse.evaluate(rows, abuse_record(), 33.6)
    assert any("FL shook" in f for f in res["failures"]), res["failures"]
    calm = abuse_rows(steer=lambda t, w: 0.5 * t)
    for r in calm:
        r["handwheel_deg"] = 7.5 * r["t_s"]
    assert abuse.evaluate(calm, abuse_record(), 33.6)["pass"]


def cone_record(gap_m):
    record = abuse_record(cone={"ahead_m": 30.0, "config": "orange_small"})
    motion = None if gap_m is None else {"gap_m": gap_m, "gap_before_m": gap_m + 0.08, "moved_m": 0.03}
    record["cone"] = {"start": [30.0, 0.0, 0.0], "forward": [1.0, 0.0], "end": [40.0, 0.0, 0.0],
                      "first_motion": motion}
    record["nose_reach_m"] = 1.8
    return record


def test_cone_check_wants_the_nose_to_touch_the_cone_first():
    good = abuse.evaluate(abuse_rows(), cone_record(1.85), 33.6)
    assert good["pass"], good["failures"]
    assert good["cone_gap_m"] == pytest.approx(1.85) and good["cone_moved_m"] == pytest.approx(10.0)
    # The cone may sit up to 0.1 m inside the shell outline at the first touch.
    assert abuse.evaluate(abuse_rows(), cone_record(1.75), 33.6)["pass"]
    late = abuse.evaluate(abuse_rows(), cone_record(1.4), 33.6)
    assert any("inside the nose" in f for f in late["failures"]), late["failures"]
    missed = abuse.evaluate(abuse_rows(), cone_record(None), 33.6)
    assert any("never touched" in f for f in missed["failures"])


def test_nose_reach_is_the_shell_front_ahead_of_the_vehicle_position():
    from beamng.generator import build as b
    from beamng.generator.model import load_car
    front = b.shell_boxes()["nose"]["max"][0]
    assert abuse.nose_reach_m() == pytest.approx(front - float(load_car().sprung.cg[0]))


def test_run_maneuver_places_the_cone_and_records_where_it_ended(tmp_path):
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=finish_after(1))
    backend = make_backend(game, clock)
    params = maneuvers.abuse(only=["abuse-cone-nose"])[0].params
    be.run_maneuver(backend, params, tmp_path, {"maneuver": "abuse"}, clock=clock, sleep=clock.sleep)
    assert "lhr_fsae_cone" in game.cone_code and "orange_small.pc" in game.cone_code and "* 30.0" in game.cone_code
    # The game engine watcher starts with the cone and the car, and the record keeps its first-motion gap.
    from beamng.drive.mcp import lua_string
    assert f"extensions.load({lua_string('lhr_orion/conewatch')})" in game.cone_code
    assert "extensions.lhr__orion_conewatch.start(c:getID(), v:getID(), d.x, d.y)" in game.cone_code
    assert "extensions.lhr__orion_conewatch.result()" in game.cone_remove_code
    assert game.cone_removed
    record = json.loads((tmp_path / "abuse-cone-nose.json").read_text(encoding="utf-8"))
    assert record["cone"] == {"id": 42, "start": [10.0, 0.0, 0.01], "forward": [1.0, 0.0], "end": [35.0, 1.0, 0.0],
                              "first_motion": {"gap_m": 1.85, "gap_before_m": 1.93, "moved_m": 0.03}}


def test_cone_watcher_is_a_game_engine_extension_that_records_the_first_motion():
    lua = (paths.BEAMNG / "lua" / "ge" / "extensions" / "lhr_orion" / "conewatch.lua").read_text(encoding="utf-8")
    for key in ("M.onUpdate = onUpdate", "M.start = start", "M.result = result", "getObjectOOBBCenterXYZ",
                "moved > watch.threshold", "gap_m = gap"):
        assert key in lua, key
    # The generator copies it into the mod with the vehicle Lua.
    from beamng.generator import build as b
    assert "lua/ge/extensions/lhr_orion/conewatch.lua" in b.build(with_meshes=False).files


def test_run_maneuver_removes_the_cone_after_a_failed_run(tmp_path):
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=finish_after(1, state="failed"))
    backend = make_backend(game, clock)
    params = maneuvers.abuse(only=["abuse-cone-nose"])[0].params
    with pytest.raises(be.DriveError):
        be.run_maneuver(backend, params, tmp_path, {"maneuver": "abuse"}, clock=clock, sleep=clock.sleep)
    assert game.cone_removed
    assert json.loads((tmp_path / "abuse-cone-nose.json").read_text(encoding="utf-8"))["cone"]["end"] == [35.0, 1.0, 0.0]


def test_yaw_ripple_measures_a_steady_oscillation_under_power():
    pedals = [{"t_s": 1.0, "throttle": 1.0, "brake": 0.0}]
    ripple = abuse.evaluate(abuse_rows(yaw=lambda t: 0.3 + 0.02 * math.sin(2 * math.pi * 2.7 * t)),
                            abuse_record(pedals=pedals, yaw_check=True), 33.6)
    calm = abuse.evaluate(abuse_rows(yaw=lambda t: 0.3), abuse_record(pedals=pedals, yaw_check=True), 33.6)
    # A sine of amplitude a has an RMS of a / sqrt(2). The 0.5 s mean takes a little of it.
    assert ripple["yaw_ripple_radps"] == pytest.approx(0.02 / math.sqrt(2), rel=0.15)
    assert calm["yaw_ripple_radps"] == pytest.approx(0.0, abs=1e-9)


def test_gamepad_corner_runs_use_the_gamepad_filter_a_fast_trigger_and_the_logger():
    runs = {r.id: r.params for r in maneuvers.abuse()}
    for speed in maneuvers.GAMEPAD_CORNER_SPEEDS_MPS:
        for trigger in maneuvers.GAMEPAD_TRIGGERS:
            rid = f"abuse-gamepad-corner-{speed:g}mps-thr{trigger * 100:.0f}"
            p = runs[rid]
            assert p["input_filter"] == "gamepad" and p["pedal_filter"] == "gamepad"
            assert p["speed"]["target_mps"] == speed and p["yaw_check"] is True
            assert p["steer"] == {"mode": "step", "lock_fraction": maneuvers.GAMEPAD_CORNER_LOCK_FRACTION,
                                  "start_s": 0.0, "rise_s": maneuvers.GAMEPAD_STICK_RISE_S}
            assert p["pedals"] == [{"t_s": maneuvers.GAMEPAD_TRIGGER_S, "throttle": trigger, "brake": 0.0,
                                    "ramp_s": maneuvers.GAMEPAD_TRIGGER_RAMP_S}]
            assert p["logger"] == f"{maneuvers.MANEUVER_DIR}/{rid}.log.csv"
    # 36 to 54 km/h, the corner speeds Gray named.
    assert [round(v * 3.6) for v in maneuvers.GAMEPAD_CORNER_SPEEDS_MPS] == [36, 54]


def logger_script(polls, logger_csv, delay_polls=0):
    def script(game):
        p = game.started[-1]
        if game.polls >= polls:
            game.files[p["status"]] = json.dumps({"id": p["id"], "state": "done", "written": True, "rows": 2,
                                                  "message": "m", "logger_csv": logger_csv})
            game.files[p["csv"]] = CSV_TEXT
        else:
            game.files[p["status"]] = json.dumps({"id": p["id"], "state": "running", "written": False})
    return script


def test_run_maneuver_copies_the_drive_log_and_the_camera_log(tmp_path):
    clock = FakeClock()
    log_csv = "lhr_orion/maneuvers/x.log.csv"
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=logger_script(1, log_csv))
    game.files[log_csv] = "t_s,view_yaw_deg\n0,0.1"
    game.files["lhr_orion/maneuvers/x.log.camera.csv"] = "t_s,camera\n0,driver"
    backend = make_backend(game, clock)
    params = maneuvers.abuse(only=["abuse-gamepad-corner-10mps-thr100"])[0].params
    be.run_maneuver(backend, params, tmp_path, {"maneuver": "abuse"}, clock=clock, sleep=clock.sleep)
    rid = "abuse-gamepad-corner-10mps-thr100"
    assert (tmp_path / f"{rid}.log.csv").read_text(encoding="utf-8") == "t_s,view_yaw_deg\n0,0.1\n"
    assert (tmp_path / f"{rid}.camera.csv").read_text(encoding="utf-8") == "t_s,camera\n0,driver\n"


def test_a_missing_drive_log_does_not_fail_the_run(tmp_path):
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=logger_script(1, "lhr_orion/maneuvers/y.log.csv"))
    backend = make_backend(game, clock)
    params = maneuvers.abuse(only=["abuse-gamepad-corner-15mps-thr50"])[0].params
    assert be.run_maneuver(backend, params, tmp_path, {"maneuver": "abuse"}, clock=clock, sleep=clock.sleep).is_file()
    assert not (tmp_path / "abuse-gamepad-corner-15mps-thr50.log.csv").exists()


DRIVE_LOG = ("t_s,recording,steering_raw,steering_filter,throttle_raw,throttle_filter,brake_raw,speed_mps,yaw_rate_radps\n"
             "0.0,0,0,1,0,1,0,9.5,0\n0.004,0,-0.15,1,0.2,1,0,9.6,0.1\n0.008,1,-0.15,1,1,1,0,9.7,0.3\n"
             "0.012,1,-0.1,1,1,1,0,9.8,0.2\n")


def test_playback_inputs_keep_the_input_columns_in_the_window():
    text, speed = maneuvers.playback_inputs(DRIVE_LOG, 0.004, 0.012)
    lines = text.splitlines()
    assert lines[0] == ",".join(maneuvers.PLAYBACK_COLUMNS)
    assert lines[1:] == ["0.004,-0.15,1,0.2,1,0", "0.008,-0.15,1,1,1,0", "0.012,-0.1,1,1,1,0"]
    assert speed == pytest.approx(9.6)
    with pytest.raises(ValueError):
        maneuvers.playback_inputs(DRIVE_LOG, 5.0, 6.0)
    with pytest.raises(ValueError):
        maneuvers.playback_inputs("t_s,speed_mps\n0,1\n1,1\n", 0.0, 1.0)


def test_playback_run_drives_to_the_recorded_speed_and_replays_the_window():
    run = maneuvers.playback("drive_x", 2.0, 5.0, 9.6)
    p = run.params
    assert run.id == "playback-drive_x" and p["steer"] == {"mode": "playback"}
    assert p["speed"]["target_mps"] == 9.6 and p["duration_s"] == pytest.approx(3.0)
    assert p["playback"] == {"csv": f"{maneuvers.MANEUVER_DIR}/playback-drive_x.inputs.csv", "t_from_s": 2.0, "t_to_s": 5.0}
    assert p["logger"] == f"{maneuvers.MANEUVER_DIR}/playback-drive_x.log.csv"


def test_cli_playback_uploads_the_inputs_and_runs(tmp_path, monkeypatch):
    log = tmp_path / "drive_x.log.csv"
    log.write_text(DRIVE_LOG, encoding="utf-8")
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=finish_after(1))
    backend = make_backend(game, clock)
    monkeypatch.setattr(cli, "run_maneuver",
                        lambda *a, **k: be.run_maneuver(*a, clock=clock, sleep=clock.sleep, **k))
    out = io.StringIO()
    code = cli.main(["playback", "--log", str(log), "--from", "0.004", "--to", "0.012", "--out", str(tmp_path / "o")],
                    backend_factory=lambda args: backend, stdout=out)
    assert code == 0, out.getvalue()
    uploaded = game.files[f"{maneuvers.MANEUVER_DIR}/playback-drive_x.inputs.csv"]
    assert uploaded.splitlines()[1] == "0.004,-0.15,1,0.2,1,0"
    assert game.started[-1]["playback"]["t_from_s"] == pytest.approx(0.004)


def test_cli_replay_uploads_each_window_and_runs_it(tmp_path, monkeypatch):
    out_dir = tmp_path / "w"
    out_dir.mkdir()
    windows = [{"name": "w0002.00", "start": 0.004, "end": 0.008, "events": [0.006]},
               {"name": "w0003.00", "start": 0.008, "end": 0.012, "events": [0.01]}]
    (out_dir / "windows.json").write_text(json.dumps({"windows": windows}), encoding="utf-8")
    for w in windows:
        (out_dir / f"{w['name']}.log.csv").write_text(DRIVE_LOG, encoding="utf-8")
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=finish_after(1))
    backend = make_backend(game, clock)
    monkeypatch.setattr(cli, "run_maneuver",
                        lambda *a, **k: be.run_maneuver(*a, clock=clock, sleep=clock.sleep, **k))
    out = io.StringIO()
    code = cli.main(["replay", "--windows", str(out_dir), "--out", str(tmp_path / "o")],
                    backend_factory=lambda args: backend, stdout=out)
    assert code == 0, out.getvalue()
    for w in windows:
        assert f"{maneuvers.MANEUVER_DIR}/playback-{w['name']}.inputs.csv" in game.files
    assert [s["playback"]["t_from_s"] for s in game.started[-2:]] == [0.004, 0.008]


def test_cli_playback_needs_a_log_and_a_window():
    for argv in (["playback"], ["playback", "--log", "x.csv", "--from", "1"],
                 ["playback", "--log", "x.csv", "--from", "2", "--to", "1"]):
        with pytest.raises(SystemExit):
            cli.parse_args(argv)


def test_lua_runner_replays_raw_inputs_through_their_recorded_filters():
    lua = (paths.BEAMNG / "lua" / "vehicle" / "extensions" / "lhr_orion" / "maneuver.lua").read_text(encoding="utf-8")
    for key in ("loadPlayback", "playbackAt", '"steering_raw"', '"throttle_raw"', '"brake_raw"', "steering_filter",
                'input.event("steering", st, stf)', 'mode == "playback"'):
        assert key in lua, key


def test_filtered_runs_set_grays_assist_settings_and_only_those():
    runs = {r.id: r.params for r in maneuvers.abuse()}
    filtered = [rid for rid, p in runs.items() if p["input_filter"] != "direct"]
    assert len(filtered) == 8
    for rid, p in runs.items():
        if p["input_filter"] == "direct":
            assert "game_settings" not in p, rid
        else:
            assert p["game_settings"] == {"steeringStabilizationEnabled": False,
                                          "steeringUndersteerReductionEnabled": False}, rid


def run_with_settings(tmp_path, script):
    clock = FakeClock()
    game = FakeGame(level="smallgrid", vehicle="lhr_orion", script=script)
    backend = make_backend(game, clock)
    params = maneuvers.abuse(only=["abuse-gamepad-corner-10mps-thr50"])[0].params
    params.pop("logger")
    seen = {}

    def record(g):
        seen.update(g.settings)

    def both(g):
        record(g)
        script(g)
    game.script = both
    return game, seen, lambda: be.run_maneuver(backend, params, tmp_path, {}, clock=clock, sleep=clock.sleep,
                                               timeout_s=30)


def test_runner_sets_the_game_settings_for_the_run_and_restores_them(tmp_path):
    game, seen, go = run_with_settings(tmp_path, finish_after(2))
    go()
    assert seen == {"steeringStabilizationEnabled": False, "steeringUndersteerReductionEnabled": False}
    assert game.settings == {"steeringStabilizationEnabled": True, "steeringUndersteerReductionEnabled": True}
    assert len(game.settings_log) == 2


def test_runner_restores_the_game_settings_after_a_failed_run(tmp_path):
    game, seen, go = run_with_settings(tmp_path, finish_after(2, state="failed"))
    with pytest.raises(be.DriveError):
        go()
    assert game.settings == {"steeringStabilizationEnabled": True, "steeringUndersteerReductionEnabled": True}
