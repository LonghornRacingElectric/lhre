"""Temperatures, power and disks. Nothing here starts a program."""

import glob
import re
import shutil
import sys

from lhre_machines.sample.files import number, plain, read
from lhre_machines.sample.graphics import hottest

# The rails that add up to the whole Orin module. Memory (VDDQ) is part of the 5 V rail.
_RAILS = {"VDD_GPU_SOC", "VDD_CPU_CV", "VIN_SYS_5V0"}
# File systems on a disk of this machine.
_REAL = {"ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "ntfs3"}


def temperatures(sys_, gpu):
    """The hottest sensor of the CPU and of the GPUs, in °C. None when there is none, or it is off."""
    cpu = hottest(sys_, {"x86_pkg_temp", "cpu-thermal"})
    if cpu is None:  # AMD has no zone, only a sensor chip
        for chip in glob.glob(f"{glob.escape(sys_)}/class/hwmon/hwmon*"):
            if (read(f"{chip}/name") or "").strip() == "k10temp":
                cpu = round(number(f"{chip}/temp1_input") / 1000, 1)
    return {"cpu": cpu, "gpu": max((card["temp"] for card in gpu if card["temp"] is not None), default=None)}


def power(sys_, root):
    """`watts`, `mode` and `clocks` of an Orin, or None on a PC."""
    modes = read(f"{root}/etc/nvpmodel.conf")
    if modes is None:
        return None
    watts = 0
    for label in glob.glob(f"{glob.escape(sys_)}/class/hwmon/hwmon*/in*_label"):
        if (read(label) or "").strip() in _RAILS:
            volts = label.removesuffix("_label")
            millivolt, milliamp = number(f"{volts}_input"), number(f"{volts.replace('/in', '/curr')}_input")
            # Without one rail, nobody knows the sum.
            watts = None if None in (watts, millivolt, milliamp) else watts + millivolt * milliamp / 1e6
    mode = re.search(r"pmode:(\d+)", read(f"{root}/var/lib/nvpmodel/status") or "")
    names = dict(re.findall(r"POWER_MODEL ID=(\d+) NAME=(\w+)", modes))
    return {"watts": round(watts, 1) if watts else None, "mode": mode and names.get(str(int(mode[1]))),
            "clocks": _clocks(sys_)}


def _clocks(sys_):
    """`pinned` when jetperf or jetson_clocks holds them, `gpu pinned`, or `stock`."""
    cpu = f"{sys_}/devices/system/cpu/cpu0/cpufreq/scaling"
    if read(f"{cpu}_min_freq") == read(f"{cpu}_max_freq"):
        return "pinned"
    for gpu in glob.glob(f"{glob.escape(sys_)}/class/devfreq/*.gpu"):
        if read(f"{gpu}/min_freq") == read(f"{gpu}/max_freq"):
            return "gpu pinned"
    return "stock"


def _rows(text):
    """The rows of /proc/mounts or /etc/fstab: device, mount point, kind, options. `\\040` is a space."""
    # Only these signs, because the name of a folder can hold others that `split()` takes for a space.
    rows = [re.split(r"[ \t]+", line.strip(" \t")) for line in (text or "").split("\n") if not line.startswith("#")]
    return [[re.sub(r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), part) for part in row[:4]]
            for row in rows if len(row) >= 4]


def mounts(proc):
    """Mount point and device of each real file system, each device once."""
    seen = {}
    for device, mount, kind, _ in _rows(read(f"{proc}/mounts")):
        # Only these kinds. A user can mount a file system of his own (FUSE) and call it /dev/sda.
        if device.startswith("/dev/") and kind in _REAL:
            seen.setdefault(device, mount)  # Docker and snap mount parts of a disk again
    return {mount: device for device, mount in seen.items()}


def disks(found, root):
    """Total and used bytes. `total` is what people can fill, without the reserve of root."""
    answer = []
    for mount, device in found.items():
        try:
            space = shutil.disk_usage(root + mount)
        except OSError as error:
            print(f"no size of {mount!r}: {error}", file=sys.stderr)
            continue
        answer.append({"mount": plain(mount, 200), "total": space.used + space.free, "used": space.used, "device": device})
    return answer


def missing_mounts(proc, root):
    """The mount points of /etc/fstab that are not mounted."""
    mounted = {mount for _, mount, _, _ in _rows(read(f"{proc}/mounts"))}
    wanted = {mount for _, mount, _, options in _rows(read(f"{root}/etc/fstab"))
              if mount.startswith("/") and "noauto" not in options.split(",")}
    return sorted(wanted - mounted)
