import copy
from pathlib import Path

import yaml

from beamng import paths

OUT = paths.SIMULATION / "out" / "beamng" / "media" / "edit"


class EdlError(ValueError):
    pass


def deep_merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def check(edl, where="the EDL"):
    if not isinstance(edl, dict):
        raise EdlError(f"{where} is not a YAML mapping")
    shots = edl.get("shots")
    if not isinstance(shots, list) or not shots:
        raise EdlError(f"{where} has no shots: give a 'shots' list")
    for i, s in enumerate(shots):
        if not isinstance(s, dict):
            raise EdlError(f"{where}: shot {i} is not a mapping")
    for key in ("output", "beats", "music", "defaults"):
        if edl.get(key) is not None and not isinstance(edl[key], dict):
            raise EdlError(f"{where}: '{key}' is not a mapping")
    if edl.get("sfx") is not None and not isinstance(edl["sfx"], list):
        raise EdlError(f"{where}: 'sfx' is not a list")
    return edl


def load(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise EdlError(f"{path} does not exist")
    try:
        edl = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as err:
        raise EdlError(f"{path} is not valid YAML: {err}") from err
    return check(edl, str(path)), path


def output_path(edl, edl_path, override=None, draft=False):
    out_cfg = edl.get("output") or {}
    if override:
        return Path(override).resolve()
    if out_cfg.get("file"):
        out = Path(edl_path.parent, out_cfg["file"]).resolve()
    else:
        out = OUT / f"{edl_path.stem}.mp4"
    if draft:
        out = out.with_name(out.stem + "_draft" + out.suffix)
    return out


def work_dir(edl, edl_path):
    if edl.get("work_dir"):
        return Path(edl_path.parent, edl["work_dir"]).resolve()
    return OUT / "_work" / edl_path.stem
