import os
from pathlib import Path

MOD_NAME = "lhr_orion"
VEHICLE = "lhr_orion"

BEAMNG = Path(__file__).resolve().parent
SIMULATION = BEAMNG.parent
REPO = SIMULATION.parent


def user_folder():
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise RuntimeError("LOCALAPPDATA is not set. Pass --out to choose the mod folder.")
    return Path(local) / "BeamNG" / "BeamNG.drive" / "current"


def default_mod_dir():
    return user_folder() / "mods" / "unpacked" / MOD_NAME
