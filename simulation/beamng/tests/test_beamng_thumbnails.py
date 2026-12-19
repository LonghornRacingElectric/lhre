import json

import pytest

from beamng import thumbnails as T


def mod_with(tmp_path, *configs, default="base"):
    folder = tmp_path / "vehicles" / "lhr_orion"
    folder.mkdir(parents=True)
    (folder / "info.json").write_text(json.dumps({"default_pc": default}), encoding="utf-8")
    for c in configs:
        (folder / f"{c}.pc").write_text("{}", encoding="utf-8")
    return folder


def test_every_config_gets_a_tile_and_the_default_gives_the_model_tile(tmp_path):
    mod_with(tmp_path, "base", "unveiling", "plain_carbon")
    assert T.tiles(tmp_path) == {"base": ["base.png", "default.png"], "plain_carbon": ["plain_carbon.png"],
                                 "unveiling": ["unveiling.png"]}
    assert T.tiles(tmp_path, ["unveiling"]) == {"unveiling": ["unveiling.png"]}
    with pytest.raises(SystemExit, match="no config"):
        T.tiles(tmp_path, ["comp"])
    with pytest.raises(SystemExit, match="Generate the mod first"):
        T.tiles(tmp_path / "nothing")


class FakeGame:
    def __init__(self, shot, level=""):
        self.shot, self.level, self.calls = shot, level, []

    def call(self, tool, **args):
        self.calls.append((tool, args))
        if tool == "load_level":
            self.level = args["name"]
        if tool == "run_lua":
            return self.level
        return str(self.shot) if tool == "screenshot" else "ok"


def test_run_spawns_each_config_and_copies_its_screenshot(tmp_path):
    folder = mod_with(tmp_path, "base", "unveiling")
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"\x89PNG")
    game = FakeGame(shot)
    T.run(game, tmp_path, T.tiles(tmp_path), sleep=lambda s: None)
    tools = [t for t, _ in game.calls if t not in ("run_lua",)]
    assert tools == ["load_level", "toggle_ui", "spawn", "set_position", "orbit_camera", "screenshot", "spawn",
                     "set_position", "orbit_camera", "screenshot", "toggle_ui"]
    assert next(a for t, a in game.calls if t == "spawn") == {"model": "lhr_orion", "config": "vehicles/lhr_orion/base.pc"}
    assert (folder / "default.png").read_bytes() == b"\x89PNG" and (folder / "unveiling.png").exists()


def test_a_loaded_level_is_kept_and_a_stuck_load_fails(tmp_path):
    game = FakeGame(tmp_path / "x.png", level="smallgrid")
    T.load_level(game, "smallgrid", sleep=lambda s: None)
    assert [t for t, _ in game.calls] == ["run_lua"]

    class Stuck(FakeGame):
        def call(self, tool, **args):
            return "" if tool == "run_lua" else "ok"
    with pytest.raises(SystemExit, match="did not load"):
        T.load_level(Stuck(None), "smallgrid", timeout_s=3, sleep=lambda s: None)


def test_a_screenshot_that_never_appears_fails(tmp_path):
    with pytest.raises(SystemExit, match="did not write"):
        T.capture(FakeGame(tmp_path / "missing.png"), "base", sleep=lambda s: None)
