"""Graphics cards: each display device on the PCI bus, also without a driver, and the GPU of an Orin.

Each card gives its values and, for each value that nobody knows, the reason in words.
"""

import ctypes
import glob
import os
import re
import sys as system
import time

from lhre_machines.sample.files import number, read

VALUES = ("util", "mem_used", "mem_total", "temp")
# Small chips that only draw the console of a server (ASPEED, Matrox, Silicon Motion), and the
# screens of virtual machines.
_NO_CARDS = {"1a03", "102b", "126f", "1234", "1af4", "1b36", "15ad", "80ee", "1013", "1414"}
PCI_NAMES = "/usr/share/misc/pci.ids"
REST = 30


def board(proc):
    """The name of a board such as the Jetson, or None on a PC."""
    text = read(f"{proc}/device-tree/model")
    return text and re.sub(r"^NVIDIA | Developer Kit.*$", "", text.rstrip("\0 "))


def _orins(sys):
    return glob.glob(f"{glob.escape(sys)}/class/devfreq/*.gpu/device/load")


class Graphics:
    """All cards of this machine. They are found once, at the start."""

    def __init__(self, proc="/proc", sys="/sys", root="", clock=time.monotonic):
        self._cards = []
        orins = _orins(sys)
        if orins:  # NVIDIA's library knows the name of this GPU and no values
            self._cards = [_Orin(f"{board(proc)} GPU", path, sys) for path in orins]
            return
        nvidia = _Nvidia()
        for folder in sorted(glob.glob(f"{glob.escape(sys)}/bus/pci/devices/*")):
            vendor, device = ((read(f"{folder}/{name}") or "").strip().removeprefix("0x") for name in ("vendor", "device"))
            if not (read(f"{folder}/class") or "").startswith("0x03") or vendor in _NO_CARDS:
                continue
            handle = nvidia.cards.pop(folder.rpartition("/")[2], None)
            if handle:
                self._cards.append(_NvidiaCard(nvidia, handle, folder, clock))
            else:
                self._cards.append(_PciCard(_pci_name(root, vendor, device), folder, clock))
        # Inside Windows (WSL), the library knows a card that is not on the bus.
        self._cards += [_NvidiaCard(nvidia, handle, "", clock) for handle in nvidia.cards.values()]

    def names(self):
        return [card.name for card in self._cards]

    def read(self):
        """The entries of `gpu[]`, and {"gpu.util": why} for what is missing in them."""
        found, missing = [], {}
        for card in self._cards:
            values = card.read()
            known = {name: None if isinstance(values[name], str) else values[name] for name in VALUES}
            found.append({"name": card.name, **known})
            for name in ("util", "mem_used", "temp"):
                if known[name] is None:
                    missing.setdefault(f"gpu.{name}", values[name])
        return found, missing


# Each card has a `name` and `read()`, which gives for each of VALUES a number, or a text that says why not.

class _Orin:
    """The GPU inside an Orin."""

    def __init__(self, name, load, sys):
        self.name, self._load, self._sys = name, load, sys

    def read(self):
        load = number(self._load)  # in tenths of a percent
        shared = "shares the memory of the machine"
        # Its sensor gives an error while the GPU is off.
        return {"util": "the GPU does not say it" if load is None else load / 10, "mem_used": shared, "mem_total": shared,
                "temp": _or(hottest(self._sys, {"gpu-thermal"}), "the GPU sleeps")}


class _Card:
    """A card on the bus. We never wake it, and never keep it awake.

    To read a value from the driver wakes a card, or starts its time until sleep again. On a laptop
    that costs 20 W. So we do not ask a card that sleeps, and an idle one gets REST seconds of quiet.
    """

    def __init__(self, name, folder, clock):
        self.name, self._folder, self._clock = name, folder, clock
        self._last, self._quiet_until = None, 0

    def read(self):
        if (read(f"{self._folder}/power/runtime_status") or "").strip() == "suspended":
            self._quiet_until = 0
            why = "the GPU sleeps"
            # Switched off, it does no work.
            return {"util": 0, "mem_used": why, "mem_total": self._last["mem_total"] if self._last else why, "temp": why}
        if self._clock() >= self._quiet_until:
            self._last = self._values()
            # Only a card that slept before can sleep.
            can_sleep = number(f"{self._folder}/power/runtime_suspended_time")
            if can_sleep and (self._last["util"] == 0 or isinstance(self._last["util"], str)):
                self._quiet_until = self._clock() + REST
        return self._last


class _PciCard(_Card):
    """A card without NVIDIA's own driver. The driver amdgpu gives all values, and others give few."""

    def _values(self):
        driver = os.path.basename(os.path.realpath(f"{self._folder}/driver"))
        why = "no driver" if driver == "driver" else f"the driver {driver} does not say it"
        temps = [number(path) for path in glob.glob(f"{glob.escape(self._folder)}/hwmon/hwmon*/temp1_input")]
        return {"util": _or(number(f"{self._folder}/gpu_busy_percent"), why),
                "mem_used": _or(number(f"{self._folder}/mem_info_vram_used"), why),
                "mem_total": _or(number(f"{self._folder}/mem_info_vram_total"), why),
                "temp": why if not temps or temps[0] is None else round(temps[0] / 1000, 1)}


class _Nvidia:
    """NVIDIA's library, and the cards that it knows, by their address on the bus."""

    def __init__(self):
        self.cards = {}
        try:
            self.library = ctypes.CDLL("libnvidia-ml.so.1")
        except OSError:  # no NVIDIA driver on this machine
            return
        error = self.library.nvmlInit_v2()
        if error:  # for example after a driver update, until the next restart
            print(f"the NVIDIA library does not start: error {error}", file=system.stderr)
            return
        count = ctypes.c_uint()
        self.library.nvmlDeviceGetCount_v2(ctypes.byref(count))
        for index in range(count.value):
            card, place = ctypes.c_void_p(), _Place()
            self.library.nvmlDeviceGetHandleByIndex_v2(index, ctypes.byref(card))
            self.library.nvmlDeviceGetPciInfo_v3(card, ctypes.byref(place))
            self.cards[f"{place.domain:04x}:{place.bus:02x}:{place.device:02x}.0"] = card


class _Place(ctypes.Structure):
    """nvmlPciInfo_t"""
    _fields_ = [("old", ctypes.c_char * 16), ("domain", ctypes.c_uint), ("bus", ctypes.c_uint), ("device", ctypes.c_uint),
                ("kind", ctypes.c_uint), ("maker", ctypes.c_uint), ("address", ctypes.c_char * 32)]


class _Memory(ctypes.Structure):
    """nvmlMemory_v2_t. Here `used` leaves out what the driver keeps for itself, as in nvidia-smi."""
    _fields_ = [("version", ctypes.c_uint), ("total", ctypes.c_ulonglong), ("reserved", ctypes.c_ulonglong),
                ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _NvidiaCard(_Card):
    def __init__(self, nvidia, card, folder, clock):
        self._ask, self._card = nvidia.library, card
        name = ctypes.create_string_buffer(96)
        self._ask.nvmlDeviceGetName(card, name, len(name))
        super().__init__(name.value.decode().removeprefix("NVIDIA "), folder, clock)

    def _values(self):
        why = "the card does not say it"
        util, temp = (ctypes.c_uint * 2)(), ctypes.c_uint()  # util: of the cores, of the memory bus
        util_ok = self._ask.nvmlDeviceGetUtilizationRates(self._card, util) == 0
        temp_ok = self._ask.nvmlDeviceGetTemperature(self._card, 0, ctypes.byref(temp)) == 0
        total, used = self._memory() or (why, why)
        return {"util": util[0] if util_ok else why, "mem_used": used, "mem_total": total,
                "temp": temp.value if temp_ok else why}

    def _memory(self):
        """Total and used bytes, or None."""
        memory = _Memory(version=ctypes.sizeof(_Memory) | 2 << 24)
        try:
            if self._ask.nvmlDeviceGetMemoryInfo_v2(self._card, ctypes.byref(memory)) == 0:
                return memory.total, memory.used
        except AttributeError:  # a driver before 510
            pass
        old = (ctypes.c_ulonglong * 3)()  # total, free, used with what the driver keeps
        return (old[0], old[2]) if self._ask.nvmlDeviceGetMemoryInfo(self._card, old) == 0 else None


def _or(value, why):
    return why if value is None else value


def hottest(sys, kinds):
    """The hottest thermal zone of these kinds in °C, or None."""
    zones = glob.glob(f"{glob.escape(sys)}/class/thermal/thermal_zone*")
    values = [number(f"{zone}/temp") for zone in zones if (read(f"{zone}/type") or "").strip() in kinds]
    return max((round(value / 1000, 1) for value in values if value is not None), default=None)


def _pci_name(root, vendor, device):
    """`GM204GL [Quadro M4000]` in the list of all PCI devices gives `Quadro M4000`."""
    names = read(f"{root}{PCI_NAMES}", 8 * 2**20) or ""
    maker = re.search(rf"^{vendor}  .*\n((?:[\t#].*\n)*)", names, re.M)
    found = maker and re.search(rf"^\t{device}  (.*)$", maker[1], re.M)
    if not found:
        return f"Graphics card {vendor}:{device}"
    # `Cezanne [Radeon Vega Series / Radeon Vega Mobile Series]` has one name for each place to put it.
    return re.sub(r"^.*\[(.*)\].*$", r"\1", found[1]).partition(" / ")[0]
