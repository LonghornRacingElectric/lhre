#!/usr/bin/env python3
"""hil-mode: how much of hil the CI runner may take from everything else.

    hil-mode             show the mode and ci.slice's limits
    hil-mode idle        default: CI uses every idle thread, and about 11%
                         of hil when everything is busy
    hil-mode campaign    the same limits, named for scripts that start one
    hil-mode quiet       CI stays on NUMA node 1, for official gate campaigns
                         and timing runs pinned to node 0

setup.sh installs this as /usr/local/bin/hil-mode. The settings are runtime
only, so a reboot returns to idle. It re-runs itself under sudo when needed.
"""

import os
import subprocess
import sys
from pathlib import Path

SLICE = "ci.slice"
STATE = Path("/run/hil-mode")
NODE1_CPUS = Path("/sys/devices/system/node/node1/cpulist")
MODES = ("idle", "campaign", "quiet")
# Matches ci.slice. Weight only matters when CPUs are contended: against the
# campaign containers' default 100, CI is guaranteed about 11% of hil.
WEIGHT = "12"
SHOWN = ("CPUWeight", "AllowedCPUs", "AllowedMemoryNodes", "MemoryMax", "MemoryCurrent")


def properties(mode, node1_cpus):
    """The ci.slice properties a mode sets. Every mode sets every property,
    so switching never leaves an earlier mode's limit behind."""
    if mode in ("idle", "campaign"):
        # Not cpu.idle for campaigns: with only idle cycles, a job beside a
        # busy campaign starved and hit its timeout (12/5). The weight keeps
        # CI moving at a share the campaign can afford.
        return [f"CPUWeight={WEIGHT}", "AllowedCPUs=", "AllowedMemoryNodes="]
    if mode == "quiet":
        if not node1_cpus:
            raise ValueError("quiet needs NUMA node 1, and this host has none")
        return [f"CPUWeight={WEIGHT}", f"AllowedCPUs={node1_cpus}", "AllowedMemoryNodes=1"]
    raise ValueError(f"unknown mode {mode!r}: use one of {', '.join(MODES)}")


def set_mode(mode):
    node1 = NODE1_CPUS.read_text().strip() if NODE1_CPUS.exists() else ""
    props = properties(mode, node1)
    subprocess.run(["systemctl", "set-property", "--runtime", SLICE, *props], check=True)
    STATE.write_text(mode + "\n")
    print(f"hil-mode: {mode} ({' '.join(props)})")


def show():
    mode = STATE.read_text().strip() if STATE.exists() else "idle"
    print(f"hil-mode: {mode}", flush=True)
    args = ["systemctl", "show", SLICE] + [f"--property={p}" for p in SHOWN]
    subprocess.run(args, check=True)


def main(argv):
    if len(argv) > 1 or (argv and argv[0] not in MODES):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    if not argv:
        show()
        return 0
    if os.geteuid() != 0:
        os.execvp("sudo", ["sudo", sys.executable, os.path.abspath(__file__), *argv])
    set_mode(argv[0])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
