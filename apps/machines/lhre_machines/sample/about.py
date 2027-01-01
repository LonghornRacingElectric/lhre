"""What a machine is. It changes only when somebody changes the machine or its config."""

import logging
import re

from lhre_machines.sample import graphics
from lhre_machines.sample.files import read, table


def about(config, proc="/proc", sys="/sys", root="/"):
    """`role`, `os`, `cpu`, `threads`, `memory`, `gpu`, `booted_at`, `takes_jobs`, `yields`, `only_by_name`, `caps`, `version`."""
    root = root.rstrip("/")
    return {
        "role": config.get("role"),
        "os": _value(lambda: _system(root)),
        "cpu": _value(lambda: _cpu(proc)),
        "threads": _value(lambda: threads(read(f"{proc}/stat"))),
        "memory": _value(lambda: table(read(f"{proc}/meminfo"))["MemTotal"] * 1024),
        "gpu": _value(lambda: _gpu(proc, sys, root)),
        "booted_at": _value(lambda: int(re.search(r"^btime (\d+)", read(f"{proc}/stat"), re.M)[1])),
        "takes_jobs": config.get("takes_jobs", False),
        "yields": config.get("yields", False),
        "only_by_name": config.get("only_by_name", False),
        "caps": config.get("caps", {}),
        "version": (read(f"{root}/opt/lhre/current/VERSION") or "").strip() or None,  # deploy/install.sh
    }


def _value(call):
    """What `call` finds, or None. agentd must start also on a machine where one of these files is strange."""
    try:
        return call()
    except Exception:
        logging.exception("a part of `about` is missing")
        return None


def _system(root):
    system = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', read(f"{root}/etc/os-release"), re.M))
    return f"{system['NAME']} {system['VERSION_ID']}"


def _gpu(proc, sys, root):
    return ", ".join(graphics.Graphics(proc, sys, root).names()) or None


def threads(stat):
    """The threads in /proc/stat that are on. A low power mode of the Orin switches some off."""
    return len(re.findall(r"^cpu\d", stat, re.M))


def _cpu(proc):
    text = read(f"{proc}/cpuinfo")
    name = re.search(r"^model name\s*: (.*)$", text, re.M)
    if not name:  # ARM has only numbers there
        return graphics.board(proc)
    sockets = len(set(re.findall(r"^physical id\s*: (\d+)$", text, re.M)))
    short = re.sub(r"\((?:R|TM)\)|\bCPU\b|@.*|\d+-Cores?( Processor)?|\bProcessor\b|\bIntel\b|\bAMD\b"
                   r"|with Radeon Graphics", "", name[1])
    return ("2x " if sockets == 2 else "") + " ".join(short.split())
