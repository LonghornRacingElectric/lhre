"""Vehicle selector tiles from the game: one screenshot of each config, with its livery and slots as the game draws them."""
import argparse
import json
import shutil
import time
from pathlib import Path

from beamng.drive.mcp import DEFAULT_URL, HttpTransport, McpClient
from beamng.paths import VEHICLE

LEVEL = "smallgrid"
# The orbit camera around the car: a front three-quarter view, a little above the car.
VIEW = {"yaw": 145.0, "pitch": -14.0, "distance": 3.3}
# smallgrid draws its axes at the origin, so the car moves off it.
PLACE = {"x": 25.0, "y": 25.0, "z": 0.3}
SETTLE_S = 4.0


def vehicle_folder(mod):
    folder = Path(mod) / "vehicles" / VEHICLE
    if not folder.is_dir():
        raise SystemExit(f"{folder} does not exist. Generate the mod first.")
    return folder


def tiles(mod, only=None):
    """Config name -> tile file names. The default config also gives the model tile."""
    folder = vehicle_folder(mod)
    default = json.loads((folder / "info.json").read_text(encoding="utf-8")).get("default_pc")
    names = sorted(pc.stem for pc in folder.glob("*.pc"))
    if only:
        missing = sorted(set(only) - set(names))
        if missing:
            raise SystemExit(f"no config {missing} in {folder}. The configs are {names}")
        names = [n for n in names if n in only]
    return {n: [f"{n}.png", *(["default.png"] if n == default else [])] for n in names}


def capture(client, config, view=VIEW, settle_s=SETTLE_S, sleep=time.sleep):
    client.call("spawn", model=VEHICLE, config=f"vehicles/{VEHICLE}/{config}.pc")
    client.call("set_position", pos=PLACE)
    sleep(settle_s)
    client.call("orbit_camera", **view)
    sleep(1.0)
    shot = Path(client.call("screenshot", jpg=False).strip().splitlines()[-1])
    # The game writes the file a few frames after it returns the path.
    for _ in range(20):
        if shot.exists():
            return shot
        sleep(0.5)
    raise SystemExit(f"the game did not write {shot}")


def load_level(client, level, timeout_s=120.0, sleep=time.sleep):
    code = "return getCurrentLevelIdentifier() or ''"
    if client.call("run_lua", code=code).strip() == level:
        return
    client.call("load_level", name=level)
    for _ in range(int(timeout_s)):
        sleep(1.0)
        if client.call("run_lua", code=code).strip() == level:
            return
    raise SystemExit(f"level {level} did not load in {timeout_s:g} s")


def run(client, mod, plan, level=LEVEL, sleep=time.sleep):
    load_level(client, level, sleep=sleep)
    client.call("toggle_ui", show=False)
    try:
        for config, files in plan.items():
            shot = capture(client, config, sleep=sleep)
            for name in files:
                shutil.copyfile(shot, vehicle_folder(mod) / name)
            print(f"{config}: {', '.join(files)} from {shot}")
    finally:
        client.call("toggle_ui", show=True)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m beamng.thumbnails",
                                description="Screenshots of each config into the mod, for the vehicle selector")
    p.add_argument("--mod", required=True, help="the mod root that the running game loads")
    p.add_argument("--config", action="append", help="only this config. Repeat for more (default: all)")
    p.add_argument("--level", default=LEVEL)
    p.add_argument("--url", default=DEFAULT_URL)
    args = p.parse_args(argv)
    plan = tiles(args.mod, args.config)
    client = McpClient(HttpTransport(args.url))
    client.initialize()
    run(client, args.mod, plan, args.level)


if __name__ == "__main__":
    main()
