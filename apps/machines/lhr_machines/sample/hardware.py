"""GPU, temperatures, power and disks. Nothing here starts a program."""

import ctypes
import glob
import re
import shutil
import sys

from lhr_machines.sample.files import number, plain, read

# The rails that add up to the whole Orin module. Memory (VDDQ) is part of the 5 V rail.
_RAILS = {"VDD_GPU_SOC", "VDD_CPU_CV", "VIN_SYS_5V0"}
# File systems on a disk of this machine.
_REAL = {"ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "ntfs3"}


def _loads(sys_):
    return glob.glob(f"{glob.escape(sys_)}/class/devfreq/*.gpu/device/load")


class Nvidia:
    """The graphics cards that the NVIDIA driver knows, through its library."""

    def __init__(self, sys_):
        self._cards = []
        if _loads(sys_):  # the library on an Orin has the name and no values
            return
        try:
            self._library = ctypes.CDLL("libnvidia-ml.so.1")
        except OSError:  # no NVIDIA driver on this machine
            return
        error = self._library.nvmlInit_v2()
        if error:  # for example after a driver update, until the next restart
            print(f"the NVIDIA library does not start: error {error}", file=sys.stderr)
            return
        count = ctypes.c_uint()
        self._library.nvmlDeviceGetCount_v2(ctypes.byref(count))
        for index in range(count.value):
            card, name = ctypes.c_void_p(), ctypes.create_string_buffer(96)
            self._library.nvmlDeviceGetHandleByIndex_v2(index, ctypes.byref(card))
            self._library.nvmlDeviceGetName(card, name, len(name))
            self._cards.append((card, name.value.decode()))

    def read(self):
        return [self._card(card, name) for card, name in self._cards]

    def _card(self, card, name):
        util, memory, temp = (ctypes.c_uint * 2)(), (ctypes.c_ulonglong * 3)(), ctypes.c_uint()
        ask = self._library
        util_ok = ask.nvmlDeviceGetUtilizationRates(card, util) == 0
        memory_ok = ask.nvmlDeviceGetMemoryInfo(card, memory) == 0  # total, free, used
        temp_ok = ask.nvmlDeviceGetTemperature(card, 0, ctypes.byref(temp)) == 0
        return {"name": name, "util": util[0] if util_ok else None,
                "mem_used": memory[2] if memory_ok else None, "mem_total": memory[0] if memory_ok else None,
                "temp": temp.value if temp_ok else None}


def board(proc):
    """The name of a board such as the Jetson, or None on a PC."""
    text = read(f"{proc}/device-tree/model")
    return text and re.sub(r"^NVIDIA | Developer Kit.*$", "", text.rstrip("\0 "))


def jetson_gpu(proc, sys_):
    """The GPU of an Orin. It uses the memory of the machine, so it has none of its own."""
    answer = []
    for path in _loads(sys_):
        load = number(path)  # in tenths of a percent
        answer.append({"name": f"{board(proc)} GPU", "util": load if load is None else load / 10,
                       "mem_used": None, "mem_total": None, "temp": _hottest(sys_, {"gpu-thermal"})})
    return answer


def temperatures(sys_, gpu):
    """The hottest sensor of the CPU and of the GPUs, in °C. None when there is none, or it is off."""
    cpu = _hottest(sys_, {"x86_pkg_temp", "cpu-thermal"})
    if cpu is None:  # AMD has no zone, only a sensor chip
        for chip in glob.glob(f"{glob.escape(sys_)}/class/hwmon/hwmon*"):
            if (read(f"{chip}/name") or "").strip() == "k10temp":
                cpu = round(number(f"{chip}/temp1_input") / 1000, 1)
    return {"cpu": cpu, "gpu": max((card["temp"] for card in gpu if card["temp"] is not None), default=None)}


def _hottest(sys_, kinds):
    zones = glob.glob(f"{glob.escape(sys_)}/class/thermal/thermal_zone*")
    values = [number(f"{zone}/temp") for zone in zones if (read(f"{zone}/type") or "").strip() in kinds]
    return max((round(value / 1000, 1) for value in values if value is not None), default=None)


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
